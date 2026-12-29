import { mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { withScratch } from "../cleanup.ts";
import { FleeceError } from "../errors.ts";
import { fileUrl, runFfmpeg } from "../media/ffmpeg.ts";
import { probeDetails } from "../media/probe.ts";
import type { ResolvedClip, ResolvedVideo, SoundCue } from "../types.ts";
import { RATE } from "./dsp.ts";
import {
  applyTakeFades,
  ffmpegPipe,
  lufsFromStepEnergies,
  measureLoudness,
  measureTruePeak,
  mixMusicInto,
  readWav48kStereo,
  writeSilentWav24,
  writeWav24,
  type Loudness,
  type LoudnessDetail,
  type RunOptions,
} from "./process.ts";
import { soundFile } from "./sounds.ts";
import { isSoundName, synthesize } from "./synth.ts";

export interface MixOptions {
  /** Where built-in sounds are kept between renders. Default: made for this mix and thrown away. */
  cacheDir?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}

/** Speech and music are both brought to this loudness (LUFS) first, so a volume means the same for every recording. */
const WORKING_LEVEL = -16;
/** Below this a "voice" is room noise, and turning it up would only make hiss. */
const SILENCE = -50;
const FADE = 0.01;
const FORMAT = `aformat=sample_fmts=fltp:sample_rates=${RATE}:channel_layouts=stereo`;
const STEM = ["-c:a", "pcm_f32le", "-f", "wav"];
/** AAC does not keep the wave exactly: peaks in the finished video come out up to 0.25 dB higher than in the mix. */
const FOR_AAC = 0.4;
const CUE_LIMIT = 0.6;
/** Clips up to 3 minutes (~69 MB stereo f32) use the in-memory fast path; longer clips stream via FFmpeg scratch files. */
const MAX_MEMORY_FRAMES = 180 * RATE;
/** Cues separated by more than half a second never interact inside the 80 ms cue limiter, so each cluster gets a small bus. */
const CUE_CLUSTER_GAP = Math.round(0.5 * RATE);

/** Voice, music and sound cues to one 48 kHz stereo WAV, exactly as long as the video, at the target loudness. */
export async function mixSoundtrack(
  video: ResolvedVideo,
  out: string,
  options: MixOptions = {},
): Promise<{ inputLufs: number; outputLufs: number; truePeak: number }> {
  const signal = options.signal;
  signal?.throwIfAborted();
  const run: RunOptions = { signal, timeoutMs: options.timeoutMs };
  const length = Math.round((video.frames / video.fps) * RATE);
  const seconds = length / RATE;
  const { loudness: target, truePeak: ceiling, music, voice: voiceVolume } = video.audio;
  const cues = distinctCues(video.cues, seconds);

  await mkdir(dirname(out), { recursive: true });
  signal?.throwIfAborted();

  // Fast path: nothing audible at all.
  if (length === 0 || (video.clips.length === 0 && !music && cues.length === 0) || (voiceVolume === 0 && !music && cues.length === 0)) {
    await writeSilentWav24(out, length, signal);
    return { inputLufs: -70, outputLufs: -70, truePeak: -70 };
  }

  // Long videos (> 3 min) stay on the disk-backed FFmpeg pipeline so RAM stays bounded without custom file streaming.
  if (length > MAX_MEMORY_FRAMES) {
    return mixSoundtrackFfmpeg(video, out, length, options.cacheDir, run);
  }

  const stop = new AbortController();
  const decodeSignal = signal ? AbortSignal.any([signal, stop.signal]) : stop.signal;
  const decodeRun: RunOptions = { signal: decodeSignal, timeoutMs: options.timeoutMs };
  const decodeJobs = [
    decodeVoice(video, length, decodeRun),
    music ? decodeMusic(music.path, music.from, length, decodeRun) : Promise.resolve(undefined),
    cues.length ? loadCueSounds(cues, seconds, options.cacheDir, decodeRun) : Promise.resolve(undefined),
  ] as const;
  const [voiceRes, musicRes, cueSounds] = await Promise.all(decodeJobs).catch(async (error: unknown) => {
    stop.abort(error);
    await Promise.allSettled(decodeJobs);
    throw error;
  });
  signal?.throwIfAborted();

  const { pcm: mixBuf, takes, takeSamples, loudness: voiceLoudness, hasAudio: voiceHasAudio } = voiceRes;
  const musicLoudness: Loudness = musicRes?.loudness ?? { lufs: -Infinity, truePeak: -Infinity };
  const voiceWorkingGain = 10 ** (toWorkingLevel(voiceLoudness) / 20) * voiceVolume;
  const uniformVoice = takes.every((t) => t.volume === 1);

  let mixLufs: number;
  let mixTruePeak: number;
  let mixStepEnergies: Float64Array | undefined;
  let extraMasterGainDb = 0;

  // Voice-only fast path: reuse voice K-weighting energies and fold working gain into master gain.
  if (!musicRes && !cueSounds && uniformVoice) {
    if (!voiceHasAudio || voiceWorkingGain === 0) {
      await writeSilentWav24(out, length, signal);
      return { inputLufs: -70, outputLufs: -70, truePeak: -70 };
    }
    mixStepEnergies = voiceLoudness.stepEnergies;
    mixLufs = lufsFromStepEnergies(mixStepEnergies, voiceWorkingGain);
    const rawTp = measureTruePeak(mixBuf);
    const workingDb = 20 * Math.log10(voiceWorkingGain);
    mixTruePeak = Number.isFinite(rawTp) ? rawTp + workingDb : -Infinity;
    extraMasterGainDb = workingDb;
  } else {
    if (voiceHasAudio) {
      if (voiceWorkingGain === 0) {
        mixBuf.fill(0);
      } else {
        let frameOff = 0;
        for (let i = 0; i < takes.length; i++) {
          const endFrame = Math.min(length, frameOff + takeSamples[i]!);
          const g = takes[i]!.volume * voiceWorkingGain;
          if (g !== 1) for (let s = frameOff << 1, end = endFrame << 1; s < end; s++) mixBuf[s] = mixBuf[s]! * g;
          frameOff = endFrame;
        }
        if (frameOff < length) mixBuf.fill(0, frameOff << 1);
      }
    }

    if (music && musicRes && musicRes.frames > 0) {
      const musicGain = 10 ** (toWorkingLevel(musicLoudness) / 20) * music.volume;
      let loopFrames = 0;
      let musicPcm = musicRes.pcm;
      if (musicRes.frames < length) {
        loopFrames = Math.max(Math.round(0.1 * RATE), musicRes.frames);
        if (loopFrames > musicPcm.length >>> 1) {
          const padded = new Float32Array(loopFrames * 2);
          padded.set(musicPcm.subarray(0, musicRes.frames * 2));
          musicPcm = padded;
        }
        applyTakeFades(musicPcm, 0, loopFrames, Math.min(FADE, (loopFrames / RATE) / 4));
      }
      mixMusicInto(mixBuf, musicPcm.subarray(0, (loopFrames || musicRes.frames) * 2), {
        gain: musicGain, loopFrames, fadeIn: music.fadeIn, fadeOut: music.fadeOut, duck: music.duck,
      });
    }

    if (cueSounds && cues.length > 0) {
      await mixCuesInto(mixBuf, cues, cueSounds, length, run);
    }
    signal?.throwIfAborted();

    const mixDetail = measureLoudness(mixBuf, true);
    mixLufs = mixDetail.lufs;
    mixTruePeak = mixDetail.truePeak;
    mixStepEnergies = mixDetail.stepEnergies;
  }

  // Peaks up to 9 dB over the ceiling are caught by the limiter, which nobody hears on speech. A few lone effects are not
  // speech: those only get as loud as their own peaks allow.
  const continuous = voiceLoudness.lufs > SILENCE || musicLoudness.lufs > SILENCE;
  const headroom = ceiling - mixTruePeak;
  let gain = Number.isFinite(mixLufs) ? Math.min(target - mixLufs, headroom + (continuous ? 9 : 0)) : Math.min(0, headroom);

  const limitDb = ceiling - FOR_AAC;
  const totalGainDb = gain + extraMasterGainDb;

  // Fast path: when true peak after gain stays safely below the limiter ceiling, skip 192 kHz limiting completely.
  if (!Number.isFinite(mixTruePeak) || mixTruePeak + gain <= limitDb - 0.05) {
    if (!Number.isFinite(mixTruePeak)) {
      await writeSilentWav24(out, length, signal);
      return { inputLufs: floor(mixLufs), outputLufs: -70, truePeak: -70 };
    }
    const linGain = 10 ** (totalGainDb / 20);
    const outLufs = mixStepEnergies ? lufsFromStepEnergies(mixStepEnergies, linGain) : mixLufs + gain;
    await writeWav24(out, mixBuf, linGain, signal);
    return { inputLufs: floor(mixLufs), outputLufs: floor(outLufs), truePeak: floor(mixTruePeak + gain) };
  }

  // Limiting path: delegate to FFmpeg's 192 kHz alimiter via stdin pipe for exact parity and zero intermediate WAVs.
  let result = await masterPipe(mixBuf, totalGainDb, ceiling, length, out, run);
  const missing = Math.min(target - result.lufs, 2);
  if (missing > 0.3 && gain > headroom && continuous) {
    gain += missing;
    result = await masterPipe(mixBuf, gain + extraMasterGainDb, ceiling, length, out, run);
  }
  return { inputLufs: floor(mixLufs), outputLufs: floor(result.lufs), truePeak: floor(result.truePeak) };
}

/** Silence is minus infinity inside. -70 LUFS is where the standard stops counting. */
const floor = (value: number): number => Math.max(-70, value);

interface Take { path: string; from: number; speed: number; volume: number; start: number; end: number }

/** Clips that carry on where the last one ended (a new layout in mid-sentence) are one take: a fade there would be a hole in a word. */
export function joinContinuous(clips: ResolvedClip[], tolerance: number): Take[] {
  const takes: Take[] = [];
  for (const { path, from, speed, volume, start, end } of clips) {
    const last = takes.at(-1);
    const continues = last && last.path === path && last.speed === speed && last.volume === volume
      && Math.abs(last.from + (start - last.start) * speed - from) <= tolerance;
    if (continues) last.end = end;
    else takes.push({ path, from, speed, volume, start, end });
  }
  return takes;
}

/** Changes speed, not pitch. One atempo beyond 2x skips samples instead of blending them, so bigger changes are chained. */
export function tempo(speed: number): string {
  let [rest, filters] = [speed, ""];
  for (; rest > 2; rest /= 2) filters += ",atempo=2";
  for (; rest < 0.5; rest *= 2) filters += ",atempo=0.5";
  return rest === 1 ? filters : `${filters},atempo=${rest}`;
}

const toWorkingLevel = ({ lufs }: Loudness): number => (lufs > SILENCE ? Math.max(-30, Math.min(30, WORKING_LEVEL - lufs)) : 0);

/** The same sound twice at the same moment is only louder and hollow: the loudest one stays. */
export function distinctCues(cues: SoundCue[], seconds: number): SoundCue[] {
  const kept: SoundCue[] = [];
  for (const cue of cues.filter((c) => c.at < seconds && c.volume > 0).sort((a, b) => a.at - b.at || b.volume - a.volume)) {
    const twin = kept.findLast((k) => k.sound === cue.sound);
    if (twin && cue.at - twin.at < 0.015) twin.volume = Math.max(twin.volume, cue.volume);
    else kept.push({ ...cue });
  }
  return kept;
}

// ───────────────────────────── Fast in-memory helpers (<= 180 s clips) ─────────────────────────────

interface VoiceDecoded {
  pcm: Float32Array;
  takes: Take[];
  takeSamples: number[];
  loudness: LoudnessDetail;
  hasAudio: boolean;
}

/** Decodes voice takes in one FFmpeg launch; falls back to probing only when a clip has no audio stream. */
async function decodeVoice(video: ResolvedVideo, length: number, run: RunOptions): Promise<VoiceDecoded> {
  const takes = joinContinuous(video.clips, 0.5 / video.fps);
  const takeSamples = takes.map((take) => Math.round(take.end * RATE) - Math.round(take.start * RATE));
  const empty = { lufs: -Infinity, truePeak: -Infinity, stepEnergies: new Float64Array(0) };
  if (takes.length === 0) return { pcm: new Float32Array(length * 2), takes, takeSamples, loudness: empty, hasAudio: false };

  const runDecode = async (hasAudioMap?: Map<string, boolean>): Promise<{ pcm: Float32Array; anyAudio: boolean }> => {
    const inputs: string[] = [];
    const chains: string[] = [];
    let inputCount = 0;
    let anyAudio = false;
    takes.forEach((take, i) => {
      const samples = takeSamples[i]!;
      const seconds = samples / RATE;
      const early = Math.min(take.from, 0.1);
      const audible = hasAudioMap ? hasAudioMap.get(take.path)! : true;
      let source = `anullsrc=r=${RATE}:cl=stereo`;
      if (audible) {
        anyAudio = true;
        inputs.push("-ss", (take.from - early).toFixed(6), "-t", (seconds * take.speed + early + 0.5).toFixed(6), "-i", fileUrl(take.path));
        source = `[${inputCount++}:a:0]aresample=${RATE}:async=1:first_pts=0,${FORMAT},atrim=start=${early.toFixed(6)},asetpts=PTS-STARTPTS${tempo(take.speed)}`;
      }
      chains.push(`${source},apad,atrim=end_sample=${samples}[t${i}]`);
    });
    if (!anyAudio) return { pcm: new Float32Array(length * 2), anyAudio: false };

    const outLabel = takes.length === 1
      ? "[t0]"
      : (chains.push(`${takes.map((_, i) => `[t${i}]`).join("")}concat=n=${takes.length}:v=0:a=1[voice]`), "[voice]");
    const { pcm } = await ffmpegPipe(
      [...inputs, "-filter_complex", chains.join(";"), "-map", outLabel, "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"],
      { ...run, maxOutFrames: length },
    );
    return { pcm: pcm!, anyAudio: true };
  };

  let pcm: Float32Array;
  let anyAudio: boolean;
  try {
    ({ pcm, anyAudio } = await runDecode());
  } catch (error) {
    if (run.signal?.aborted || !(error instanceof FleeceError) || error.problems[0]?.code !== "ffmpeg-failed") throw error;
    const details = new Map(await Promise.all([...new Set(takes.map((t) => t.path))].map(async (path) => [path, (await probeDetails(path)).hasAudio] as const)));
    if ([...details.values()].every(Boolean)) throw error;
    ({ pcm, anyAudio } = await runDecode(details));
  }

  if (!anyAudio) return { pcm, takes, takeSamples, loudness: empty, hasAudio: false };

  let offset = 0;
  for (let i = 0; i < takes.length; i++) {
    const samples = takeSamples[i]!;
    const fade = Math.min(FADE, (samples / RATE) / 4);
    const count = Math.min(samples, length - offset);
    if (count > 0) applyTakeFades(pcm, offset, count, fade);
    offset += samples;
  }
  return { pcm, takes, takeSamples, loudness: measureLoudness(pcm, false), hasAudio: true };
}

/** Decodes music once (up to the video length) and measures its integrated loudness without spawning `ffprobe`. */
async function decodeMusic(
  path: string,
  from: number,
  maxFrames: number,
  run: RunOptions,
): Promise<{ pcm: Float32Array; frames: number; loudness: Loudness }> {
  const { pcm, frames } = await ffmpegPipe(
    ["-ss", from.toFixed(6), "-t", (maxFrames / RATE).toFixed(6), "-i", fileUrl(path), "-map", "0:a:0", "-af", `aresample=${RATE},${FORMAT}`, "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"],
    { ...run, maxOutFrames: maxFrames },
  );
  if (frames === 0) return { pcm: pcm!, frames: 0, loudness: { lufs: -Infinity, truePeak: -Infinity } };
  return { pcm: pcm!, frames, loudness: measureLoudness(pcm!.subarray(0, frames * 2), false) };
}

/** Loads each unique cue sound once: built-in / 48 kHz stereo WAVs via bounded reads, everything else via FFmpeg. */
async function loadCueSounds(
  cues: SoundCue[],
  seconds: number,
  cacheDir: string | undefined,
  run: RunOptions,
): Promise<Map<string, Float32Array>> {
  const byName = Map.groupBy(cues, (cue) => cue.sound);
  const entries = await Promise.all([...byName.entries()].map(async ([sound, same]) => {
    const earliest = Math.min(...same.map((c) => Math.max(0, c.at)));
    const maxNeeded = Math.max(1, Math.ceil((seconds - earliest) * RATE));
    if (!cacheDir && isSoundName(sound)) {
      const { left, right } = synthesize(sound);
      const n = Math.min(left.length, maxNeeded);
      const pcm = new Float32Array(n * 2);
      for (let i = 0; i < n; i++) { pcm[i << 1] = left[i]!; pcm[(i << 1) + 1] = right[i]!; }
      return [sound, pcm] as const;
    }
    const path = await soundFile(sound, cacheDir ?? "");
    const direct = await readWav48kStereo(path, maxNeeded);
    if (direct) return [sound, direct] as const;
    const { pcm, frames } = await ffmpegPipe(
      ["-t", (seconds - earliest + 0.05).toFixed(6), "-i", fileUrl(path), "-map", "0:a:0", "-af", `aresample=${RATE},${FORMAT}`, "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"],
      { ...run, maxOutFrames: maxNeeded },
    );
    return [sound, pcm!.subarray(0, frames * 2)] as const;
  }));
  return new Map(entries);
}

/** Groups overlapping cues into bounded clusters, runs FFmpeg's cue limiter only when peaks exceed 0.6, and sums onto `mix`. */
async function mixCuesInto(
  mix: Float32Array,
  cues: SoundCue[],
  sounds: Map<string, Float32Array>,
  totalFrames: number,
  run: RunOptions,
): Promise<void> {
  const spans: { start: number; end: number; src: Float32Array; volume: number }[] = [];
  for (const cue of cues) {
    const src = sounds.get(cue.sound);
    if (!src || src.length === 0) continue;
    const start = Math.round(Math.max(0, cue.at) * RATE);
    const end = Math.min(totalFrames, start + (src.length >>> 1));
    if (end > start) spans.push({ start, end, src, volume: cue.volume });
  }
  if (spans.length === 0) return;
  spans.sort((a, b) => a.start - b.start);

  const toLimit: { clusterStart: number; bus: Float32Array }[] = [];
  let idx = 0;
  while (idx < spans.length) {
    run.signal?.throwIfAborted();
    const clusterStart = spans[idx]!.start;
    let clusterEnd = spans[idx]!.end;
    let next = idx + 1;
    while (next < spans.length && spans[next]!.start <= clusterEnd + CUE_CLUSTER_GAP) {
      if (spans[next]!.end > clusterEnd) clusterEnd = spans[next]!.end;
      next++;
    }

    const clusterLen = clusterEnd - clusterStart;
    const bus = new Float32Array(clusterLen * 2);
    let peak = 0;
    for (let k = idx; k < next; k++) {
      const { start, end, src, volume } = spans[k]!;
      const dstBase = (start - clusterStart) << 1;
      const samples = (end - start) << 1;
      for (let i = 0; i < samples; i++) {
        const v = bus[dstBase + i]! + src[i]! * volume;
        bus[dstBase + i] = v;
        const a = v < 0 ? -v : v;
        if (a > peak) peak = a;
      }
    }

    if (peak > CUE_LIMIT) {
      toLimit.push({ clusterStart, bus });
    } else {
      const base = clusterStart << 1;
      for (let i = 0; i < bus.length; i++) mix[base + i] = mix[base + i]! + bus[i]!;
    }
    idx = next;
  }

  // Batch all cue clusters exceeding 0.6 into a single FFmpeg alimiter pass (separated by 0.5 s silence so release resets).
  if (toLimit.length > 0) {
    const gap = CUE_CLUSTER_GAP;
    const totalLimitFrames = toLimit.reduce((s, c, i) => s + (c.bus.length >>> 1) + (i > 0 ? gap : 0), 0);
    const joined = new Float32Array(totalLimitFrames * 2);
    let off = 0;
    for (let i = 0; i < toLimit.length; i++) {
      if (i > 0) off += gap;
      joined.set(toLimit[i]!.bus, off << 1);
      off += toLimit[i]!.bus.length >>> 1;
    }
    const { pcm } = await ffmpegPipe(
      ["-f", "wav", "-i", "pipe:0", "-af", `alimiter=limit=${CUE_LIMIT}:attack=2:release=80:level=0:latency=1,apad,atrim=end_sample=${totalLimitFrames}`, "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"],
      { ...run, stdinPcm: joined, maxOutFrames: totalLimitFrames },
    );
    off = 0;
    for (let i = 0; i < toLimit.length; i++) {
      if (i > 0) off += gap;
      const { clusterStart, bus } = toLimit[i]!;
      const base = clusterStart << 1;
      const srcBase = off << 1;
      for (let j = 0; j < bus.length; j++) mix[base + j] = mix[base + j]! + pcm![srcBase + j]!;
      off += bus.length >>> 1;
    }
  }
}

/** Pipes in-memory mix directly through FFmpeg's 192 kHz true-peak limiter to 24-bit WAV output. */
async function masterPipe(
  mixBuf: Float32Array,
  gainDb: number,
  ceiling: number,
  length: number,
  out: string,
  run: RunOptions,
): Promise<Loudness> {
  const limit = 10 ** ((ceiling - FOR_AAC) / 20);
  const chain = `[0:a]volume=${gainDb.toFixed(3)}dB,aresample=192000,alimiter=limit=${limit.toFixed(5)}:attack=5:release=60:level=0:latency=1,aresample=${RATE},apad,atrim=end_sample=${length},asplit[out][m];[m]${METER_PEAK}[meter]`;
  const { stderr } = await ffmpegPipe(
    ["-f", "wav", "-i", "pipe:0", "-filter_complex", chain, "-map", "[out]", "-c:a", "pcm_s24le", "-f", "wav", fileUrl(out), "-map", "[meter]", "-f", "null", "-"],
    { ...run, stdinPcm: mixBuf, loglevel: "info" },
  );
  return parseLoudness(stderr);
}

// ───────────────────────────── Long-clip FFmpeg pipeline (> 180 s) ─────────────────────────────

const METER_LUFS = "ebur128=peak=none:metadata=1:framelog=quiet,ametadata=print:key=lavfi.r128.I";
const METER_PEAK = "ebur128=peak=true:metadata=1:framelog=quiet,ametadata=print:key=lavfi.r128.I";

/** Disk-backed FFmpeg pipeline for clips longer than 3 minutes, keeping peak memory bounded. */
export async function mixSoundtrackFfmpeg(
  video: ResolvedVideo,
  out: string,
  length: number,
  cacheDir: string | undefined,
  run: RunOptions,
): Promise<{ inputLufs: number; outputLufs: number; truePeak: number }> {
  const { loudness: target, truePeak: ceiling } = video.audio;
  return withScratch("mix", async (scratch) => {
    const [voice, bed] = [join(scratch, "voice.wav"), join(scratch, "mix.wav")];
    const [voiceLoudness, musicLoudness] = await Promise.all([voiceStemFfmpeg(video, voice, run), measureMusicFfmpeg(video, run)]);
    const mix = await mixStemsFfmpeg(video, voice, voiceLoudness, musicLoudness, length, cacheDir ?? scratch, bed, run);

    const continuous = voiceLoudness.lufs > SILENCE || musicLoudness.lufs > SILENCE;
    const headroom = ceiling - mix.truePeak;
    let gain = Number.isFinite(mix.lufs) ? Math.min(target - mix.lufs, headroom + (continuous ? 9 : 0)) : Math.min(0, headroom);

    if (!Number.isFinite(mix.truePeak) || mix.truePeak + gain <= ceiling - FOR_AAC - 0.05) {
      const chain = `[0:a]volume=${gain.toFixed(3)}dB,apad,atrim=end_sample=${length}`;
      await runFfmpeg(["-i", fileUrl(bed), "-af", chain, "-c:a", "pcm_s24le", "-f", "wav", fileUrl(out)], run);
      return { inputLufs: floor(mix.lufs), outputLufs: floor(mix.lufs + gain), truePeak: floor(mix.truePeak + gain) };
    }

    let result = await masterFfmpeg(bed, gain, ceiling, length, out, run);
    const missing = Math.min(target - result.lufs, 2);
    if (missing > 0.3 && gain > headroom && continuous) result = await masterFfmpeg(bed, (gain += missing), ceiling, length, out, run);
    return { inputLufs: floor(mix.lufs), outputLufs: floor(result.lufs), truePeak: floor(result.truePeak) };
  });
}

async function voiceStemFfmpeg(video: ResolvedVideo, out: string, run: RunOptions): Promise<Loudness> {
  const details = new Map(await Promise.all([...new Set(video.clips.map((c) => c.path))].map(async (path) => [path, await probeDetails(path)] as const)));
  const inputs: string[] = [];
  const chains: string[] = [];
  const takes = joinContinuous(video.clips, 0.5 / video.fps);
  takes.forEach((take, i) => {
    const samples = Math.round(take.end * RATE) - Math.round(take.start * RATE);
    const seconds = samples / RATE;
    const early = Math.min(take.from, 0.1);
    let source = `anullsrc=r=${RATE}:cl=stereo`;
    if (details.get(take.path)!.hasAudio) {
      inputs.push("-ss", (take.from - early).toFixed(6), "-t", (seconds * take.speed + early + 0.5).toFixed(6), "-i", fileUrl(take.path));
      source = `[${inputs.filter((a) => a === "-i").length - 1}:a:0]aresample=${RATE}:async=1:first_pts=0,${FORMAT},atrim=start=${early.toFixed(6)},asetpts=PTS-STARTPTS${tempo(take.speed)}`;
    }
    const fade = Math.min(FADE, seconds / 4);
    chains.push(`${source},apad,atrim=end_sample=${samples},afade=t=in:d=${fade},afade=t=out:st=${seconds - fade}:d=${fade},asplit[r${i}][t${i}]`, `[t${i}]volume=${take.volume}[v${i}]`);
  });
  const all = (name: string) => takes.map((_, i) => `[${name}${i}]`).join("") + `concat=n=${takes.length}:v=0:a=1`;
  return measured([...inputs, "-filter_complex", [...chains, `${all("v")}[voice]`, `${all("r")},${METER_LUFS}[meter]`].join(";"), "-map", "[voice]", ...STEM, fileUrl(out), "-map", "[meter]", "-f", "null", "-"], run);
}

async function measureMusicFfmpeg(video: ResolvedVideo, run: RunOptions): Promise<Loudness> {
  const { music } = video.audio;
  if (!music) return { lufs: -Infinity, truePeak: -Infinity };
  return measured(["-ss", music.from.toFixed(6), "-t", String(video.duration), "-i", fileUrl(music.path), "-map", "0:a:0", "-af", METER_LUFS, "-f", "null", "-"], run);
}

async function mixStemsFfmpeg(video: ResolvedVideo, voicePath: string, voice: Loudness, bed: Loudness, length: number, cacheDir: string, out: string, run: RunOptions): Promise<Loudness> {
  const { music, voice: voiceVolume } = video.audio;
  const seconds = length / RATE;
  const exact = `apad,atrim=end_sample=${length}`;
  const inputs = ["-i", fileUrl(voicePath)];
  let count = 1;
  const chains = [`[0:a]${FORMAT},volume=${toWorkingLevel(voice)}dB,volume=${voiceVolume},${exact}${music?.duck ? ",asplit[voice][key]" : "[voice]"}`];
  const buses = ["[voice]"];

  if (music) {
    inputs.push("-ss", music.from.toFixed(6), "-i", fileUrl(music.path));
    const { duration } = await probeDetails(music.path);
    const loop = Math.max(0.1, duration - music.from);
    const fades = [
      music.fadeIn > 0 ? `,afade=t=in:d=${music.fadeIn}` : "",
      music.fadeOut > 0 ? `,afade=t=out:st=${Math.max(0, seconds - music.fadeOut)}:d=${music.fadeOut}` : "",
    ].join("");
    const repeat = loop < seconds
      ? `atrim=end=${loop},afade=t=in:d=${FADE},afade=t=out:st=${loop - FADE}:d=${FADE},aloop=loop=-1:size=${Math.round(loop * RATE)},asetpts=N/SR/TB,`
      : "";
    chains.push(`[${count++}:a:0]aresample=${RATE},${FORMAT},${repeat}${exact},volume=${toWorkingLevel(bed)}dB,volume=${music.volume}${fades}[music]`);
    if (music.duck) {
      chains.push("[music][key]sidechaincompress=threshold=0.04:ratio=4:knee=4:attack=20:release=400:detection=rms[ducked]");
      buses.push("[ducked]");
    } else buses.push("[music]");
  }

  const cues = distinctCues(video.cues, seconds);
  if (cues.length) {
    const labels: string[] = [];
    for (const [sound, same] of Map.groupBy(cues, (cue) => cue.sound)) {
      inputs.push("-i", fileUrl(await soundFile(sound, cacheDir)));
      const input = count++;
      const copies = same.map((_, i) => `[s${input}_${i}]`);
      chains.push(`[${input}:a:0]aresample=${RATE},${FORMAT},asplit=${same.length}${copies.join("")}`);
      same.forEach((cue, i) => {
        const label = `[q${input}_${i}]`;
        chains.push(`${copies[i]}volume=${cue.volume},adelay=delays=${Math.round(Math.max(0, cue.at) * RATE)}S:all=1${label}`);
        labels.push(label);
      });
    }
    chains.push(`${labels.join("")}amix=inputs=${labels.length}:normalize=0:duration=longest,alimiter=limit=${CUE_LIMIT}:attack=2:release=80:level=0:latency=1,${exact}[cues]`);
    buses.push("[cues]");
  }

  chains.push(`${buses.join("")}amix=inputs=${buses.length}:normalize=0:duration=longest,${exact},asplit[mix][m]`, `[m]${METER_PEAK}[meter]`);
  return measured([...inputs, "-filter_complex", chains.join(";"), "-map", "[mix]", ...STEM, fileUrl(out), "-map", "[meter]", "-f", "null", "-"], run);
}

function masterFfmpeg(input: string, gain: number, ceiling: number, length: number, out: string, run: RunOptions): Promise<Loudness> {
  const limit = 10 ** ((ceiling - FOR_AAC) / 20);
  const chain = `[0:a]volume=${gain.toFixed(3)}dB,aresample=192000,alimiter=limit=${limit.toFixed(5)}:attack=5:release=60:level=0:latency=1,aresample=${RATE},apad,atrim=end_sample=${length},asplit[out][m];[m]${METER_PEAK}[meter]`;
  return measured(["-i", fileUrl(input), "-filter_complex", chain, "-map", "[out]", "-c:a", "pcm_s24le", "-f", "wav", fileUrl(out), "-map", "[meter]", "-f", "null", "-"], run);
}

async function measured(args: string[], run: RunOptions): Promise<Loudness> {
  const { stderr } = await runFfmpeg(args, { ...run, loglevel: "info" });
  return parseLoudness(stderr);
}

function parseLoudness(stderr: string): Loudness {
  const lufs = Number(/^.*lavfi\.r128\.I=(\S+)/s.exec(stderr)?.[1]);
  const peak = / Peak: +(\S+) dBFS/.exec(stderr)?.[1];
  return { lufs: lufs > -70 ? lufs : -Infinity, truePeak: peak === undefined || peak === "-inf" ? -Infinity : Number(peak) };
}

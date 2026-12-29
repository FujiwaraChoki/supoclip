import { mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { withScratch } from "../cleanup.ts";
import { FleeceError } from "../errors.ts";
import { fileUrl } from "../media/ffmpeg.ts";
import { probeDetails } from "../media/probe.ts";
import type { ResolvedClip, ResolvedVideo, SoundCue } from "../types.ts";
import { RATE } from "./dsp.ts";
import {
  applyTakeFades,
  CHUNK_FRAMES,
  ffmpegToStore,
  limitCuesInPlace,
  lufsFromStepEnergies,
  masterLimitToWav,
  MAX_MEMORY_FRAMES,
  measureStoreLoudness,
  measureStoreTruePeak,
  mixMusicStoreInto,
  readWav48kStereo,
  StereoStore,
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
/** AAC does not keep the wave exactly: peaks in the finished video come out up to 0.25 dB higher than in the mix. */
const FOR_AAC = 0.4;
const CUE_LIMIT = 0.6;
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

  // Only create a scratch folder when the clip exceeds the in-memory ceiling (3 min) and streams PCM to disk.
  const execute = async (scratch?: string): Promise<{ inputLufs: number; outputLufs: number; truePeak: number }> => {
    const voiceScratch = scratch ? join(scratch, "voice.f32") : undefined;
    const musicScratch = scratch ? join(scratch, "music.f32") : undefined;

    const [voiceRes, musicRes, cueSounds] = await Promise.all([
      decodeVoice(video, length, voiceScratch, run),
      music ? decodeMusic(music.path, music.from, length, musicScratch, run) : Promise.resolve(undefined),
      cues.length ? loadCueSounds(cues, seconds, options.cacheDir, run) : Promise.resolve(undefined),
    ]);

    try {
      signal?.throwIfAborted();
      const { store: mixStore, takes, takeSamples, loudness: voiceLoudness, hasAudio: voiceHasAudio } = voiceRes;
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
        const rawTp = await measureStoreTruePeak(mixStore, signal);
        const workingDb = 20 * Math.log10(voiceWorkingGain);
        mixTruePeak = Number.isFinite(rawTp) ? rawTp + workingDb : -Infinity;
        extraMasterGainDb = workingDb;
      } else {
        if (voiceHasAudio) {
          await applyVoiceGains(mixStore, takes, takeSamples, voiceWorkingGain, length, signal);
        }

        if (music && musicRes && musicRes.frames > 0) {
          const musicGain = 10 ** (toWorkingLevel(musicLoudness) / 20) * music.volume;
          let loopFrames = 0;
          if (musicRes.frames < length) {
            loopFrames = Math.max(Math.round(0.1 * RATE), musicRes.frames);
            await applyStoreBoundaryFades(musicRes.store, 0, Math.min(loopFrames, musicRes.frames), Math.min(FADE, (loopFrames / RATE) / 4));
          }
          await mixMusicStoreInto(mixStore, musicRes.store, musicRes.frames, {
            gain: musicGain,
            loopFrames,
            fadeIn: music.fadeIn,
            fadeOut: music.fadeOut,
            duck: music.duck,
          }, signal);
        }
        // Release music buffer promptly once mixed so peak memory stays bounded during cue mixing and mastering.
        await musicRes?.store.close();

        if (cueSounds && cues.length > 0) {
          await mixCuesIntoStore(mixStore, cues, cueSounds, length, signal);
        }

        const mixDetail = await measureStoreLoudness(mixStore, length, true, signal);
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
      const limit = 10 ** (limitDb / 20);
      const totalGainDb = gain + extraMasterGainDb;

      // Fast path: when true peak after gain stays safely below the limiter threshold, the limiter is a no-op.
      if (!Number.isFinite(mixTruePeak) || mixTruePeak + gain <= limitDb - 0.05) {
        if (!Number.isFinite(mixTruePeak)) {
          await writeSilentWav24(out, length, signal);
          return { inputLufs: floor(mixLufs), outputLufs: -70, truePeak: -70 };
        }
        const linGain = 10 ** (totalGainDb / 20);
        const outLufs = mixStepEnergies ? lufsFromStepEnergies(mixStepEnergies, linGain) : mixLufs + gain;
        await writeWav24(out, mixStore, linGain, signal);
        return { inputLufs: floor(mixLufs), outputLufs: floor(outLufs), truePeak: floor(mixTruePeak + gain) };
      }

      let result = await masterLimitToWav(mixStore, totalGainDb, limit, out, signal);
      // Limiting takes a little loudness away; give it back once.
      const missing = Math.min(target - result.lufs, 2);
      if (missing > 0.3 && gain > headroom && continuous) {
        gain += missing;
        result = await masterLimitToWav(mixStore, gain + extraMasterGainDb, limit, out, signal);
      }
      return { inputLufs: floor(mixLufs), outputLufs: floor(result.lufs), truePeak: floor(result.truePeak) };
    } finally {
      await Promise.all([voiceRes.store.close(), musicRes?.store.close()]);
    }
  };

  return length > MAX_MEMORY_FRAMES ? withScratch("mix", execute) : execute();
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

interface VoiceDecoded {
  store: StereoStore;
  takes: Take[];
  takeSamples: number[];
  loudness: LoudnessDetail;
  hasAudio: boolean;
}

/**
 * Decodes all voice takes in one FFmpeg launch, applies boundary fades, and measures raw loudness in JS.
 * Avoids spawning `ffprobe` in the common case where every clip has an audio track; falls back to probing only when a clip is mute.
 */
async function decodeVoice(
  video: ResolvedVideo,
  length: number,
  scratchPath: string | undefined,
  run: RunOptions,
): Promise<VoiceDecoded> {
  const takes = joinContinuous(video.clips, 0.5 / video.fps);
  const takeSamples = takes.map((take) => Math.round(take.end * RATE) - Math.round(take.start * RATE));
  const empty = { lufs: -Infinity, truePeak: -Infinity, stepEnergies: new Float64Array(0) };
  if (takes.length === 0) {
    return { store: await StereoStore.create(length, scratchPath), takes, takeSamples, loudness: empty, hasAudio: false };
  }

  const runDecode = async (hasAudioMap?: Map<string, boolean>): Promise<{ store: StereoStore; anyAudio: boolean }> => {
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
        // async=1 and first_pts fill holes in the timestamps with silence, so sound stays with its picture.
        source = `[${inputCount++}:a:0]aresample=${RATE}:async=1:first_pts=0,${FORMAT},atrim=start=${early.toFixed(6)},asetpts=PTS-STARTPTS${tempo(take.speed)}`;
      }
      chains.push(`${source},apad,atrim=end_sample=${samples}[t${i}]`);
    });
    if (!anyAudio) return { store: await StereoStore.create(length, scratchPath), anyAudio: false };

    const outLabel = takes.length === 1
      ? "[t0]"
      : (chains.push(`${takes.map((_, i) => `[t${i}]`).join("")}concat=n=${takes.length}:v=0:a=1[voice]`), "[voice]");
    const { store } = await ffmpegToStore([...inputs, "-filter_complex", chains.join(";"), "-map", outLabel], length, scratchPath, run);
    return { store, anyAudio: true };
  };

  let store: StereoStore;
  let anyAudio: boolean;
  try {
    ({ store, anyAudio } = await runDecode());
  } catch (error) {
    if (run.signal?.aborted || !(error instanceof FleeceError) || error.problems[0]?.code !== "ffmpeg-failed") throw error;
    const details = new Map(await Promise.all([...new Set(takes.map((t) => t.path))].map(async (path) => [path, (await probeDetails(path)).hasAudio] as const)));
    if ([...details.values()].every(Boolean)) throw error;
    ({ store, anyAudio } = await runDecode(details));
  }

  if (!anyAudio) return { store, takes, takeSamples, loudness: empty, hasAudio: false };

  // Apply cut fades (no clicks at non-continuous joins) before measuring raw loudness.
  let offset = 0;
  for (let i = 0; i < takes.length; i++) {
    run.signal?.throwIfAborted();
    const samples = takeSamples[i]!;
    const fade = Math.min(FADE, (samples / RATE) / 4);
    const count = Math.min(samples, length - offset);
    if (count > 0) await applyStoreBoundaryFades(store, offset, count, fade);
    offset += samples;
  }

  const loudness = await measureStoreLoudness(store, length, false, run.signal);
  return { store, takes, takeSamples, loudness, hasAudio: true };
}

/** Applies linear fade-in and fade-out at `[startFrame, startFrame + count)` on either a RAM or disk-backed `StereoStore`. */
async function applyStoreBoundaryFades(store: StereoStore, startFrame: number, count: number, fadeSeconds: number): Promise<void> {
  if (store.inMemory) {
    applyTakeFades(store.inMemory, startFrame, count, fadeSeconds);
    return;
  }
  const fadeFrames = Math.min(Math.round(fadeSeconds * RATE), count);
  if (fadeFrames <= 0) return;
  const inv = 1 / Math.round(fadeSeconds * RATE);
  const buf = new Float32Array(fadeFrames * 2);
  await store.read(startFrame, fadeFrames, buf);
  for (let i = 0; i < fadeFrames; i++) {
    const g = i * inv;
    buf[i << 1] = buf[i << 1]! * g;
    buf[(i << 1) + 1] = buf[(i << 1) + 1]! * g;
  }
  await store.write(startFrame, buf, fadeFrames);
  const outStart = startFrame + count - fadeFrames;
  await store.read(outStart, fadeFrames, buf);
  for (let i = 0; i < fadeFrames; i++) {
    const g = (fadeFrames - i) * inv;
    buf[i << 1] = buf[i << 1]! * g;
    buf[(i << 1) + 1] = buf[(i << 1) + 1]! * g;
  }
  await store.write(outStart, buf, fadeFrames);
}

/** Applies per-take volume and working voice gain across a `StereoStore` in chunks. */
async function applyVoiceGains(
  store: StereoStore,
  takes: Take[],
  takeSamples: number[],
  voiceWorkingGain: number,
  length: number,
  signal?: AbortSignal,
): Promise<void> {
  if (store.inMemory) {
    const buf = store.inMemory;
    if (voiceWorkingGain === 0) { buf.fill(0); return; }
    let frameOff = 0;
    for (let i = 0; i < takes.length; i++) {
      const endFrame = Math.min(length, frameOff + takeSamples[i]!);
      const g = takes[i]!.volume * voiceWorkingGain;
      if (g !== 1) {
        for (let s = frameOff << 1, end = endFrame << 1; s < end; s++) buf[s] = buf[s]! * g;
      }
      frameOff = endFrame;
    }
    if (frameOff < length) buf.fill(0, frameOff << 1);
    return;
  }

  const scratch = new Float32Array(CHUNK_FRAMES * 2);
  let frameOff = 0;
  for (let i = 0; i < takes.length && frameOff < length; i++) {
    const endFrame = Math.min(length, frameOff + takeSamples[i]!);
    const g = takes[i]!.volume * voiceWorkingGain;
    if (g !== 1) {
      for (let pos = frameOff; pos < endFrame; pos += CHUNK_FRAMES) {
        signal?.throwIfAborted();
        const n = Math.min(CHUNK_FRAMES, endFrame - pos);
        const chunk = await store.read(pos, n, scratch);
        if (g === 0) chunk.fill(0);
        else for (let s = 0, end = n << 1; s < end; s++) chunk[s] = chunk[s]! * g;
        await store.write(pos, chunk, n);
      }
    }
    frameOff = endFrame;
  }
  if (frameOff < length) {
    scratch.fill(0);
    for (let pos = frameOff; pos < length; pos += CHUNK_FRAMES) {
      signal?.throwIfAborted();
      await store.write(pos, scratch, Math.min(CHUNK_FRAMES, length - pos));
    }
  }
}

/** Decodes music once (up to the video length) and measures its integrated loudness without spawning `ffprobe`. */
async function decodeMusic(
  path: string,
  from: number,
  maxFrames: number,
  scratchPath: string | undefined,
  run: RunOptions,
): Promise<{ store: StereoStore; frames: number; loudness: Loudness }> {
  const seconds = maxFrames / RATE;
  const { store, frames } = await ffmpegToStore(
    ["-ss", from.toFixed(6), "-t", seconds.toFixed(6), "-i", fileUrl(path), "-map", "0:a:0", "-af", `aresample=${RATE},${FORMAT}`],
    maxFrames,
    scratchPath,
    run,
  );
  if (frames === 0) return { store, frames: 0, loudness: { lufs: -Infinity, truePeak: -Infinity } };
  const loudness = await measureStoreLoudness(store, frames, false, run.signal);
  return { store, frames, loudness };
}

/** Loads each unique cue sound once: built-in / 48 kHz stereo WAVs via bounded header+slice reads, everything else via FFmpeg. */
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
    const { store, frames } = await ffmpegToStore(
      ["-t", (seconds - earliest + 0.05).toFixed(6), "-i", fileUrl(path), "-map", "0:a:0", "-af", `aresample=${RATE},${FORMAT}`],
      maxNeeded,
      undefined,
      run,
    );
    const data = store.inMemory!.subarray(0, frames * 2);
    await store.close();
    return [sound, data] as const;
  }));
  return new Map(entries);
}

/**
 * Groups overlapping/nearby cues into independent time clusters so cue bus memory stays proportional to active
 * cue spans rather than total video duration, applies the cue limiter when needed, and sums each cluster onto `mix`.
 */
async function mixCuesIntoStore(
  mix: StereoStore,
  cues: SoundCue[],
  sounds: Map<string, Float32Array>,
  totalFrames: number,
  signal?: AbortSignal,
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

  const scratch = mix.inMemory ? new Float32Array(0) : new Float32Array(CHUNK_FRAMES * 2);
  let idx = 0;
  while (idx < spans.length) {
    signal?.throwIfAborted();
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

    // A limiter of their own: when many effects land together they hold each other back, not the voice.
    if (peak > CUE_LIMIT) {
      limitCuesInPlace(bus, CUE_LIMIT, 2, 80);
    }

    if (mix.inMemory) {
      const dst = mix.inMemory;
      const base = clusterStart << 1;
      for (let i = 0; i < bus.length; i++) dst[base + i] = dst[base + i]! + bus[i]!;
    } else {
      for (let off = 0; off < clusterLen; off += CHUNK_FRAMES) {
        signal?.throwIfAborted();
        const n = Math.min(CHUNK_FRAMES, clusterLen - off);
        const chunk = await mix.read(clusterStart + off, n, scratch);
        const bOff = off << 1;
        for (let i = 0, end = n << 1; i < end; i++) chunk[i] = chunk[i]! + bus[bOff + i]!;
        await mix.write(clusterStart + off, chunk, n);
      }
    }
    idx = next;
  }
}

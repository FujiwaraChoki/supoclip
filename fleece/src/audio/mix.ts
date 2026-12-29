import { mkdir } from "node:fs/promises";
import { dirname } from "node:path";
import { FleeceError } from "../errors.ts";
import { fileUrl } from "../media/ffmpeg.ts";
import { probeDetails } from "../media/probe.ts";
import type { ResolvedClip, ResolvedVideo, SoundCue } from "../types.ts";
import { RATE } from "./dsp.ts";
import {
  applyTakeFades,
  ffmpegToPcm,
  limitCuesInPlace,
  lufsFromStepEnergies,
  masterLimitToWav,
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
/** AAC does not keep the wave exactly: peaks in the finished video come out up to 0.25 dB higher than in the mix. */
const FOR_AAC = 0.4;
const CUE_LIMIT = 0.6;

/** Voice, music and sound cues to one 48 kHz stereo WAV, exactly as long as the video, at the target loudness. */
export async function mixSoundtrack(
  video: ResolvedVideo,
  out: string,
  options: MixOptions = {},
): Promise<{ inputLufs: number; outputLufs: number; truePeak: number }> {
  options.signal?.throwIfAborted();
  const run: RunOptions = { signal: options.signal, timeoutMs: options.timeoutMs };
  const length = Math.round((video.frames / video.fps) * RATE);
  const seconds = length / RATE;
  const { loudness: target, truePeak: ceiling, music, voice: voiceVolume } = video.audio;
  const cues = distinctCues(video.cues, seconds);

  await mkdir(dirname(out), { recursive: true });

  // Fast path: nothing audible at all.
  if (length === 0 || (video.clips.length === 0 && !music && cues.length === 0) || (voiceVolume === 0 && !music && cues.length === 0)) {
    await writeSilentWav24(out, length);
    return { inputLufs: -70, outputLufs: -70, truePeak: -70 };
  }

  // Decode voice, optional music, and any unique cue assets in parallel (1 FFmpeg for voice, 1 for music).
  const [voiceRes, musicRes, cueSounds] = await Promise.all([
    decodeVoice(video, length, run),
    music ? decodeMusic(music.path, music.from, length, run) : Promise.resolve(undefined),
    cues.length ? loadCueSounds(cues, seconds, options.cacheDir, run) : Promise.resolve(undefined),
  ]);

  const { pcm: mixBuf, takes, takeSamples, loudness: voiceLoudness, hasAudio: voiceHasAudio } = voiceRes;
  const musicLoudness: Loudness = musicRes?.loudness ?? { lufs: -Infinity, truePeak: -Infinity };

  const voiceWorkingGain = 10 ** (toWorkingLevel(voiceLoudness) / 20) * voiceVolume;
  const uniformVoice = takes.every((t) => t.volume === 1);

  // Voice-only fast path: reuse voice K-weighting energies and fold working gain into master gain.
  let mixLufs: number;
  let mixTruePeak: number;
  let mixStepEnergies: Float64Array | undefined;
  let extraMasterGainDb = 0;

  if (!musicRes && !cueSounds && uniformVoice) {
    if (!voiceHasAudio || voiceWorkingGain === 0) {
      await writeSilentWav24(out, length);
      return { inputLufs: -70, outputLufs: -70, truePeak: -70 };
    }
    mixStepEnergies = voiceLoudness.stepEnergies;
    mixLufs = lufsFromStepEnergies(mixStepEnergies, voiceWorkingGain);
    const rawTp = measureTruePeak(mixBuf);
    const workingDb = 20 * Math.log10(voiceWorkingGain);
    mixTruePeak = Number.isFinite(rawTp) ? rawTp + workingDb : -Infinity;
    extraMasterGainDb = workingDb;
  } else {
    // Apply per-take volume and working voice level in-place.
    if (voiceHasAudio) {
      if (voiceWorkingGain === 0) {
        mixBuf.fill(0);
      } else {
        let frameOff = 0;
        for (let i = 0; i < takes.length; i++) {
          const count = takeSamples[i]!;
          const g = takes[i]!.volume * voiceWorkingGain;
          const endFrame = Math.min(length, frameOff + count);
          if (g !== 1) {
            for (let s = frameOff << 1, end = endFrame << 1; s < end; s++) mixBuf[s] = mixBuf[s]! * g;
          }
          frameOff = endFrame;
        }
        if (frameOff < length) mixBuf.fill(0, frameOff << 1);
      }
    }

    // Mix looped, faded, and optionally sidechain-ducked music directly onto `mixBuf`.
    if (music && musicRes && musicRes.frames > 0) {
      const musicGain = 10 ** (toWorkingLevel(musicLoudness) / 20) * music.volume;
      let loopFrames = 0;
      let musicPcm = musicRes.pcm;
      if (musicRes.frames < length) {
        // Music ends before the video: loop with tiny fades at the loop boundary.
        loopFrames = Math.max(Math.round(0.1 * RATE), musicRes.frames);
        if (loopFrames > musicPcm.length >>> 1) {
          const padded = new Float32Array(loopFrames * 2);
          padded.set(musicPcm.subarray(0, musicRes.frames * 2));
          musicPcm = padded;
        }
        applyTakeFades(musicPcm, 0, loopFrames, Math.min(FADE, (loopFrames / RATE) / 4));
      }
      mixMusicInto(mixBuf, musicPcm.subarray(0, (loopFrames || musicRes.frames) * 2), {
        gain: musicGain,
        loopFrames,
        fadeIn: music.fadeIn,
        fadeOut: music.fadeOut,
        duck: music.duck,
      });
    }

    // Mix sound cues into their own bounded bus, apply the cue limiter when needed, then sum onto `mixBuf`.
    if (cueSounds && cues.length > 0) {
      mixCuesInto(mixBuf, cues, cueSounds, length);
    }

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
  const limit = 10 ** (limitDb / 20);
  const totalGainDb = gain + extraMasterGainDb;

  // Fast path: when true peak after gain stays safely below the limiter threshold, the limiter is a no-op.
  if (!Number.isFinite(mixTruePeak) || mixTruePeak + gain <= limitDb - 0.05) {
    if (!Number.isFinite(mixTruePeak)) {
      await writeSilentWav24(out, length);
      return { inputLufs: floor(mixLufs), outputLufs: -70, truePeak: -70 };
    }
    const linGain = 10 ** (totalGainDb / 20);
    const outLufs = mixStepEnergies ? lufsFromStepEnergies(mixStepEnergies, 10 ** (totalGainDb / 20)) : mixLufs + gain;
    await writeWav24(out, mixBuf, linGain);
    return { inputLufs: floor(mixLufs), outputLufs: floor(outLufs), truePeak: floor(mixTruePeak + gain) };
  }

  let result = await masterLimitToWav(mixBuf, totalGainDb, limit, out);
  // Limiting takes a little loudness away; give it back once.
  const missing = Math.min(target - result.lufs, 2);
  if (missing > 0.3 && gain > headroom && continuous) {
    gain += missing;
    result = await masterLimitToWav(mixBuf, gain + extraMasterGainDb, limit, out);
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

interface VoiceDecoded {
  pcm: Float32Array;
  takes: Take[];
  takeSamples: number[];
  loudness: LoudnessDetail;
  hasAudio: boolean;
}

/**
 * Decodes all voice takes in one FFmpeg launch, applies boundary fades, and measures raw loudness in JS.
 * Avoids spawning `ffprobe` in the common case where every clip has an audio track; falls back to probing only when a clip is mute.
 */
async function decodeVoice(video: ResolvedVideo, length: number, run: RunOptions): Promise<VoiceDecoded> {
  const takes = joinContinuous(video.clips, 0.5 / video.fps);
  const takeSamples = takes.map((take) => Math.round(take.end * RATE) - Math.round(take.start * RATE));
  if (takes.length === 0) {
    return { pcm: new Float32Array(length * 2), takes, takeSamples, loudness: { lufs: -Infinity, truePeak: -Infinity, stepEnergies: new Float64Array(0) }, hasAudio: false };
  }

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
        // async=1 and first_pts fill holes in the timestamps with silence, so sound stays with its picture.
        source = `[${inputCount++}:a:0]aresample=${RATE}:async=1:first_pts=0,${FORMAT},atrim=start=${early.toFixed(6)},asetpts=PTS-STARTPTS${tempo(take.speed)}`;
      }
      chains.push(`${source},apad,atrim=end_sample=${samples}[t${i}]`);
    });
    if (!anyAudio) return { pcm: new Float32Array(length * 2), anyAudio: false };

    const outLabel = takes.length === 1
      ? "[t0]"
      : (chains.push(`${takes.map((_, i) => `[t${i}]`).join("")}concat=n=${takes.length}:v=0:a=1[voice]`), "[voice]");
    const { pcm } = await ffmpegToPcm([...inputs, "-filter_complex", chains.join(";"), "-map", outLabel], length, run);
    return { pcm, anyAudio: true };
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

  if (!anyAudio) {
    return { pcm, takes, takeSamples, loudness: { lufs: -Infinity, truePeak: -Infinity, stepEnergies: new Float64Array(0) }, hasAudio: false };
  }

  // Apply cut fades (no clicks at non-continuous joins) before measuring raw loudness.
  let offset = 0;
  for (let i = 0; i < takes.length; i++) {
    const samples = takeSamples[i]!;
    const seconds = samples / RATE;
    const fade = Math.min(FADE, seconds / 4);
    const count = Math.min(samples, length - offset);
    if (count > 0) applyTakeFades(pcm, offset, count, fade);
    offset += samples;
  }

  const loudness = measureLoudness(pcm, false);
  return { pcm, takes, takeSamples, loudness, hasAudio: true };
}

/** Decodes music once (up to the video length) and measures its integrated loudness without spawning `ffprobe`. */
async function decodeMusic(
  path: string,
  from: number,
  maxFrames: number,
  run: RunOptions,
): Promise<{ pcm: Float32Array; frames: number; loudness: Loudness }> {
  const seconds = maxFrames / RATE;
  const { pcm, frames } = await ffmpegToPcm(
    ["-ss", from.toFixed(6), "-t", seconds.toFixed(6), "-i", fileUrl(path), "-map", "0:a:0", "-af", `aresample=${RATE},${FORMAT}`],
    maxFrames,
    run,
  );
  if (frames === 0) return { pcm, frames: 0, loudness: { lufs: -Infinity, truePeak: -Infinity } };
  const loudness = measureLoudness(pcm.subarray(0, frames * 2), false);
  return { pcm, frames, loudness };
}

/** Loads each unique cue sound once: built-in / 48 kHz WAVs directly in JS, other formats via FFmpeg. */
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
    const { pcm, frames } = await ffmpegToPcm(
      ["-t", (seconds - earliest + 0.05).toFixed(6), "-i", fileUrl(path), "-map", "0:a:0", "-af", `aresample=${RATE},${FORMAT}`],
      maxNeeded,
      run,
    );
    return [sound, pcm.subarray(0, frames * 2)] as const;
  }));
  return new Map(entries);
}

/** Mixes cues into a bounded bus spanning only their active range, applies the cue limiter when needed, and sums into `mix`. */
function mixCuesInto(mix: Float32Array, cues: SoundCue[], sounds: Map<string, Float32Array>, totalFrames: number): void {
  let minStart = totalFrames;
  let maxEnd = 0;
  for (const cue of cues) {
    const src = sounds.get(cue.sound);
    if (!src || src.length === 0) continue;
    const start = Math.round(Math.max(0, cue.at) * RATE);
    const end = Math.min(totalFrames, start + (src.length >>> 1));
    if (end <= start) continue;
    if (start < minStart) minStart = start;
    if (end > maxEnd) maxEnd = end;
  }
  if (maxEnd <= minStart) return;

  const span = maxEnd - minStart;
  const bus = new Float32Array(span * 2);
  let peak = 0;
  for (const cue of cues) {
    const src = sounds.get(cue.sound)!;
    if (!src || src.length === 0) continue;
    const start = Math.round(Math.max(0, cue.at) * RATE);
    const count = Math.min(src.length >>> 1, totalFrames - start);
    if (count <= 0) continue;
    const vol = cue.volume;
    const dstBase = (start - minStart) << 1;
    const srcEnd = count << 1;
    for (let i = 0; i < srcEnd; i++) {
      const v = bus[dstBase + i]! + src[i]! * vol;
      bus[dstBase + i] = v;
      const a = v < 0 ? -v : v;
      if (a > peak) peak = a;
    }
  }

  // A limiter of their own: when many effects land together they hold each other back, not the voice.
  if (peak > CUE_LIMIT) {
    limitCuesInPlace(bus, CUE_LIMIT, 2, 80);
  }

  const mixBase = minStart << 1;
  for (let i = 0; i < bus.length; i++) mix[mixBase + i] = mix[mixBase + i]! + bus[i]!;
}

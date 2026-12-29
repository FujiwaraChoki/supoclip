import { spawn } from "node:child_process";
import { open, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { onProcessEnd, withScratch } from "../cleanup.ts";
import { FleeceError } from "../errors.ts";
import { CONFINED, ffmpegVersion, usefulLine } from "../media/ffmpeg.ts";
import { RATE } from "./dsp.ts";

export interface Loudness { lufs: number; truePeak: number }
export interface LoudnessDetail extends Loudness { stepEnergies: Float64Array }
export interface RunOptions { signal?: AbortSignal; timeoutMs?: number }

// ITU-R BS.1770-4 K-weighting biquad coefficients at 48 kHz (Stage 1: +4 dB high-shelf, Stage 2: RLB high-pass).
const PRE_B0 = 1.53512485958697, PRE_B1 = -2.69169618940638, PRE_B2 = 1.19839281085285;
const PRE_A1 = -1.69065929318241, PRE_A2 = 0.73248077421585;
const RLB_B0 = 1.0, RLB_B1 = -2.0, RLB_B2 = 1.0;
const RLB_A1 = -1.99004745483398, RLB_A2 = 0.99007225036621;

const STEP_FRAMES = RATE / 10; // 4800 frames = 100 ms
const BLOCK_FRAMES = STEP_FRAMES * 4; // 19200 frames = 400 ms
const ABS_GATE_POWER = 10 ** ((-70 + 0.691) / 10);

/** 12-tap Kaiser-windowed sinc 4x polyphase FIR (phases 1/4, 2/4; phase 3/4 is the reverse of 1/4). */
function buildTruePeakFilter(): { h1: Float64Array; h2: Float64Array; l1Max: number } {
  const taps = 12, half = 6, beta = 5.0;
  const i0 = (x: number): number => {
    let sum = 1, term = 1;
    for (let k = 1; k < 25; k++) { term *= (x / (2 * k)) ** 2; sum += term; }
    return sum;
  };
  const den = i0(beta);
  const phases: Float64Array[] = [];
  let l1Max = 1;
  for (let p = 1; p <= 2; p++) {
    const h = new Float64Array(taps);
    let sum = 0;
    for (let k = 0; k < taps; k++) {
      const n = k - (half - 1) - p / 4;
      const u = n / half;
      const w = Math.abs(u) <= 1 ? i0(beta * Math.sqrt(1 - u * u)) / den : 0;
      const s = n === 0 ? 1 : Math.sin(Math.PI * n) / (Math.PI * n);
      h[k] = s * w;
      sum += h[k]!;
    }
    let l1 = 0;
    for (let k = 0; k < taps; k++) { h[k] = h[k]! / sum; l1 += Math.abs(h[k]!); }
    if (l1 > l1Max) l1Max = l1;
    phases.push(h);
  }
  return { h1: phases[0]!, h2: phases[1]!, l1Max };
}

const TP = buildTruePeakFilter();
const H10 = TP.h1[0]!, H11 = TP.h1[1]!, H12 = TP.h1[2]!, H13 = TP.h1[3]!, H14 = TP.h1[4]!, H15 = TP.h1[5]!;
const H16 = TP.h1[6]!, H17 = TP.h1[7]!, H18 = TP.h1[8]!, H19 = TP.h1[9]!, H1A = TP.h1[10]!, H1B = TP.h1[11]!;
const H20 = TP.h2[0]!, H21 = TP.h2[1]!, H22 = TP.h2[2]!, H23 = TP.h2[3]!, H24 = TP.h2[4]!, H25 = TP.h2[5]!;
const TP_L1 = TP.l1Max;

/** Integrated ITU-R BS.1770-4 loudness from precomputed 100 ms K-weighted energies, scaled by linear gain. */
export function lufsFromStepEnergies(stepEnergies: Float64Array, gainLin: number): number {
  const numBlocks = stepEnergies.length - 3;
  if (numBlocks <= 0 || gainLin <= 0) return -Infinity;
  const g2 = gainLin * gainLin;
  let sumAbs = 0, countAbs = 0;
  for (let b = 0; b < numBlocks; b++) {
    const p = (stepEnergies[b]! + stepEnergies[b + 1]! + stepEnergies[b + 2]! + stepEnergies[b + 3]!) * g2;
    if (p > ABS_GATE_POWER) { sumAbs += p; countAbs++; }
  }
  if (countAbs === 0) return -Infinity;
  const relPower = (sumAbs / countAbs) * 0.1; // -10 LU relative gate
  let sumRel = 0, countRel = 0;
  for (let b = 0; b < numBlocks; b++) {
    const p = (stepEnergies[b]! + stepEnergies[b + 1]! + stepEnergies[b + 2]! + stepEnergies[b + 3]!) * g2;
    if (p > ABS_GATE_POWER && p > relPower) { sumRel += p; countRel++; }
  }
  if (countRel === 0) return -Infinity;
  const lufs = -0.691 + 10 * Math.log10(sumRel / countRel);
  return lufs > -70 ? lufs : -Infinity;
}

/** Exact 4x oversampled true peak (dBTP) using L1-norm bound skipping so quiet samples do zero FIR work. */
export function measureTruePeak(stereo: Float32Array): number {
  const frames = stereo.length >>> 1;
  let maxAbs = 0;
  for (let i = 0; i < stereo.length; i++) {
    const a = stereo[i]!;
    if (a > maxAbs) maxAbs = a;
    else if (-a > maxAbs) maxAbs = -a;
  }
  if (maxAbs <= 0) return -Infinity;

  let peak = maxAbs;
  let thresh = peak / TP_L1;
  const at = (idx: number, ch: number): number => (idx >= 0 && idx < frames ? stereo[(idx << 1) + ch]! : 0);

  for (let ch = 0; ch < 2; ch++) {
    let lastC = -1;
    for (let f = 0; f < frames; f++) {
      const v = stereo[(f << 1) + ch]!;
      if (v > thresh || v < -thresh) {
        const cStart = Math.max(0, lastC + 1, f - 6);
        const cEnd = Math.min(frames - 1, f + 5);
        for (let c = cStart; c <= cEnd; c++) {
          const b = c - 5;
          let s0: number, s1: number, s2: number, s3: number, s4: number, s5: number;
          let s6: number, s7: number, s8: number, s9: number, sa: number, sb: number;
          if (b >= 0 && b + 11 < frames) {
            const o = (b << 1) + ch;
            s0 = stereo[o]!; s1 = stereo[o + 2]!; s2 = stereo[o + 4]!; s3 = stereo[o + 6]!;
            s4 = stereo[o + 8]!; s5 = stereo[o + 10]!; s6 = stereo[o + 12]!; s7 = stereo[o + 14]!;
            s8 = stereo[o + 16]!; s9 = stereo[o + 18]!; sa = stereo[o + 20]!; sb = stereo[o + 22]!;
          } else {
            s0 = at(b, ch); s1 = at(b + 1, ch); s2 = at(b + 2, ch); s3 = at(b + 3, ch);
            s4 = at(b + 4, ch); s5 = at(b + 5, ch); s6 = at(b + 6, ch); s7 = at(b + 7, ch);
            s8 = at(b + 8, ch); s9 = at(b + 9, ch); sa = at(b + 10, ch); sb = at(b + 11, ch);
          }
          let p = s5 < 0 ? -s5 : s5;
          let y1 = s0 * H10 + s1 * H11 + s2 * H12 + s3 * H13 + s4 * H14 + s5 * H15 + s6 * H16 + s7 * H17 + s8 * H18 + s9 * H19 + sa * H1A + sb * H1B;
          if (y1 < 0) y1 = -y1;
          if (y1 > p) p = y1;
          let y2 = (s0 + sb) * H20 + (s1 + sa) * H21 + (s2 + s9) * H22 + (s3 + s8) * H23 + (s4 + s7) * H24 + (s5 + s6) * H25;
          if (y2 < 0) y2 = -y2;
          if (y2 > p) p = y2;
          let y3 = sb * H10 + sa * H11 + s9 * H12 + s8 * H13 + s7 * H14 + s6 * H15 + s5 * H16 + s4 * H17 + s3 * H18 + s2 * H19 + s1 * H1A + s0 * H1B;
          if (y3 < 0) y3 = -y3;
          if (y3 > p) p = y3;
          if (p > peak) { peak = p; thresh = peak / TP_L1; }
        }
        if (cEnd > lastC) lastC = cEnd;
      }
    }
  }
  return 20 * Math.log10(peak);
}

/** Measures ITU-R BS.1770-4 integrated loudness (LUFS) and optionally 4x true peak (dBTP). */
export function measureLoudness(stereo: Float32Array, needTruePeak: boolean): LoudnessDetail {
  const frames = stereo.length >>> 1;
  const numSteps = Math.floor(frames / STEP_FRAMES);
  const stepEnergies = new Float64Array(numSteps);
  let p1L = 0, p2L = 0, r1L = 0, r2L = 0;
  let p1R = 0, p2R = 0, r1R = 0, r2R = 0;

  for (let s = 0; s < numSteps; s++) {
    let e = 0;
    for (let i = (s * STEP_FRAMES) << 1, end = ((s + 1) * STEP_FRAMES) << 1; i < end; i += 2) {
      const xl = stereo[i]!, xr = stereo[i + 1]!;
      const yl1 = PRE_B0 * xl + p1L;
      p1L = PRE_B1 * xl - PRE_A1 * yl1 + p2L;
      p2L = PRE_B2 * xl - PRE_A2 * yl1;
      const yl = RLB_B0 * yl1 + r1L;
      r1L = RLB_B1 * yl1 - RLB_A1 * yl + r2L;
      r2L = RLB_B2 * yl1 - RLB_A2 * yl;

      const yr1 = PRE_B0 * xr + p1R;
      p1R = PRE_B1 * xr - PRE_A1 * yr1 + p2R;
      p2R = PRE_B2 * xr - PRE_A2 * yr1;
      const yr = RLB_B0 * yr1 + r1R;
      r1R = RLB_B1 * yr1 - RLB_A1 * yr + r2R;
      r2R = RLB_B2 * yr1 - RLB_A2 * yr;

      e += yl * yl + yr * yr;
    }
    stepEnergies[s] = e / BLOCK_FRAMES;
  }

  return { lufs: lufsFromStepEnergies(stepEnergies, 1), truePeak: needTruePeak ? measureTruePeak(stereo) : -Infinity, stepEnergies };
}

/** Applies linear fade-in and fade-out at `[startFrame, startFrame + countFrames)` matching FFmpeg's triangular `afade`. */
export function applyTakeFades(stereo: Float32Array, startFrame: number, countFrames: number, fadeSeconds: number): void {
  const fadeFrames = Math.round(fadeSeconds * RATE);
  if (fadeFrames <= 0 || countFrames <= 0) return;
  const n = Math.min(fadeFrames, countFrames);
  const inv = 1 / fadeFrames;
  for (let i = 0; i < n; i++) {
    const g = i * inv;
    const o = (startFrame + i) << 1;
    stereo[o] = stereo[o]! * g;
    stereo[o + 1] = stereo[o + 1]! * g;
  }
  const outStart = startFrame + countFrames - n;
  for (let i = 0; i < n; i++) {
    const g = (n - i) * inv;
    const o = (outStart + i) << 1;
    stereo[o] = stereo[o]! * g;
    stereo[o + 1] = stereo[o + 1]! * g;
  }
}

export interface MusicMixOptions {
  gain: number;
  loopFrames: number;
  fadeIn: number;
  fadeOut: number;
  duck: boolean;
}

/**
 * Loops, fades, optionally ducks (matching FFmpeg's `sidechaincompress=threshold=0.04:ratio=4:knee=4:attack=20:release=400:detection=rms`),
 * and adds `music` directly into `mix` (which holds the key voice signal on entry).
 */
export function mixMusicInto(mix: Float32Array, music: Float32Array, options: MusicMixOptions): void {
  const totalFrames = mix.length >>> 1;
  const musicFrames = music.length >>> 1;
  if (musicFrames === 0 || options.gain === 0) return;

  const { gain, loopFrames, fadeIn, fadeOut, duck } = options;
  const fadeInFrames = fadeIn > 0 ? Math.round(fadeIn * RATE) : 0;
  const fadeOutFrames = fadeOut > 0 ? Math.round(fadeOut * RATE) : 0;
  const fadeOutStart = Math.max(0, totalFrames - fadeOutFrames);
  const invFadeIn = fadeInFrames > 0 ? 1 / fadeInFrames : 0;
  const invFadeOut = fadeOutFrames > 0 ? 1 / fadeOutFrames : 0;
  const needsLoop = loopFrames > 0 && loopFrames < totalFrames;

  // Exact constants from FFmpeg af_sidechaincompress.c (threshold=0.04, ratio=4, knee=4, attack=20 ms, release=400 ms, rms).
  const thresholdSq = 0.04 * 0.04;
  const attackCoeff = Math.min(1, 4000 / (20 * RATE));
  const releaseCoeff = Math.min(1, 4000 / (400 * RATE));
  const kneeStartSq = 0.02 * 0.02;
  const kneeStopSq = 0.08 * 0.08;
  const kneeStartLog = Math.log(0.02);
  const width = Math.log(4);
  const invWidth = 1 / width;
  const slopeStop = Math.log(0.04) + (Math.log(0.08) - Math.log(0.04)) * 0.25;
  const ct1 = width * 0.25;

  let linSlope = 0;
  let srcFrame = 0;
  for (let f = 0; f < totalFrames; f++) {
    let mL = 0, mR = 0;
    if (srcFrame < musicFrames) {
      const mo = srcFrame << 1;
      let g = gain;
      if (f < fadeInFrames) g *= f * invFadeIn;
      if (fadeOutFrames > 0 && f >= fadeOutStart) g *= Math.max(0, fadeOutFrames - (f - fadeOutStart)) * invFadeOut;
      mL = music[mo]! * g;
      mR = music[mo + 1]! * g;
    }
    if (needsLoop) {
      if (++srcFrame === loopFrames) srcFrame = 0;
    } else {
      srcFrame++;
    }

    const o = f << 1;
    const kl = mix[o]!, kr = mix[o + 1]!;
    if (duck) {
      const a = 0.5 * ((kl < 0 ? -kl : kl) + (kr < 0 ? -kr : kr));
      const absSample = a * a;
      linSlope += (absSample - linSlope) * (absSample > linSlope ? attackCoeff : releaseCoeff);
      if (linSlope > kneeStartSq) {
        let dg: number;
        if (linSlope >= kneeStopSq) {
          const s = Math.sqrt(thresholdSq / linSlope);
          dg = Math.sqrt(s * Math.sqrt(s));
        } else {
          const slopeLog = 0.5 * Math.log(linSlope);
          const t = (slopeLog - kneeStartLog) * invWidth;
          const t2 = t * t, t3 = t2 * t;
          const outLog = (2 * t3 - 3 * t2 + 1) * kneeStartLog + (t3 - 2 * t2 + t) * width + (-2 * t3 + 3 * t2) * slopeStop + (t3 - t2) * ct1;
          dg = Math.exp(outLog - slopeLog);
        }
        mL *= dg;
        mR *= dg;
      }
    }
    mix[o] = kl + mL;
    mix[o + 1] = kr + mR;
  }
}

/** 44-byte RIFF/WAVE header for 48 kHz 24-bit stereo PCM or 32-bit IEEE float stereo. */
function wavHeader(frames: number, float32 = false): Buffer {
  const bytesPerFrame = float32 ? 8 : 6;
  const dataBytes = frames * bytesPerFrame;
  const header = Buffer.alloc(44);
  header.write("RIFF", 0);
  header.writeUInt32LE(36 + dataBytes, 4);
  header.write("WAVEfmt ", 8);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(float32 ? 3 : 1, 20);
  header.writeUInt16LE(2, 22);
  header.writeUInt32LE(RATE, 24);
  header.writeUInt32LE(RATE * bytesPerFrame, 28);
  header.writeUInt16LE(bytesPerFrame, 32);
  header.writeUInt16LE(float32 ? 32 : 24, 34);
  header.write("data", 36);
  header.writeUInt32LE(dataBytes, 40);
  return header;
}

/** Streams a 48 kHz stereo Float32Array scaled by `gainLin` directly to a 24-bit stereo WAV file, honoring `signal`. */
export async function writeWav24(outPath: string, stereo: Float32Array, gainLin: number, signal?: AbortSignal): Promise<void> {
  const frames = stereo.length >>> 1;
  const chunkFrames = 16_384;
  const pcmBuf = Buffer.allocUnsafe(chunkFrames * 6);
  signal?.throwIfAborted();
  const fh = await open(outPath, "w");
  try {
    await fh.write(wavHeader(frames));
    for (let f = 0; f < frames; f += chunkFrames) {
      signal?.throwIfAborted();
      const n = Math.min(chunkFrames, frames - f);
      let p = 0;
      for (let i = f << 1, end = (f + n) << 1; i < end; i++) {
        const x = stereo[i]! * gainLin;
        const v = x >= 1 ? 8_388_607 : x <= -1 ? -8_388_608 : Math.round(x * 8_388_607);
        pcmBuf[p++] = v & 0xff;
        pcmBuf[p++] = (v >> 8) & 0xff;
        pcmBuf[p++] = (v >> 16) & 0xff;
      }
      await fh.write(pcmBuf, 0, p);
    }
  } finally {
    await fh.close();
  }
}

/** Writes a silent 48 kHz 24-bit stereo WAV of `frames` samples, honoring `signal` between chunks. */
export async function writeSilentWav24(outPath: string, frames: number, signal?: AbortSignal): Promise<void> {
  const chunkBytes = 65_532; // multiple of 6
  const zeros = Buffer.alloc(chunkBytes);
  signal?.throwIfAborted();
  const fh = await open(outPath, "w");
  try {
    await fh.write(wavHeader(frames));
    let remaining = frames * 6;
    while (remaining > 0) {
      signal?.throwIfAborted();
      const n = Math.min(chunkBytes, remaining);
      await fh.write(zeros, 0, n);
      remaining -= n;
    }
  } finally {
    await fh.close();
  }
}

/**
 * Bounded direct reader for 48 kHz **stereo** PCM (16/24/32-bit) or IEEE float32 WAV files (all built-in sounds).
 * Reads only the RIFF/chunk headers and at most `maxFrames` of PCM data — never reads full untrusted files.
 * Returns `undefined` for non-WAV files, mono/multi-channel WAVs (leaving rematrixing to FFmpeg), or other rates.
 */
export async function readWav48kStereo(path: string, maxFrames?: number): Promise<Float32Array | undefined> {
  const fh = await open(path, "r");
  try {
    const fileSize = (await fh.stat()).size;
    if (fileSize < 44) return undefined;

    const head = Buffer.allocUnsafe(12);
    if ((await fh.read(head, 0, 12, 0)).bytesRead < 12) return undefined;
    if (head.toString("ascii", 0, 4) !== "RIFF" || head.toString("ascii", 8, 12) !== "WAVE") return undefined;

    let audioFormat = 0, channels = 0, sampleRate = 0, bitsPerSample = 0;
    let dataOffset = -1, dataSize = 0;
    const chunkHdr = Buffer.allocUnsafe(8);
    const fmtBuf = Buffer.allocUnsafe(16);
    let off = 12;
    for (let chunks = 0; chunks < 32 && off + 8 <= fileSize; chunks++) {
      if ((await fh.read(chunkHdr, 0, 8, off)).bytesRead < 8) break;
      const id = chunkHdr.toString("ascii", 0, 4);
      const size = chunkHdr.readUInt32LE(4);
      const body = off + 8;
      if (body + size > fileSize) break;
      if (id === "fmt " && size >= 16) {
        if ((await fh.read(fmtBuf, 0, 16, body)).bytesRead < 16) return undefined;
        audioFormat = fmtBuf.readUInt16LE(0);
        channels = fmtBuf.readUInt16LE(2);
        sampleRate = fmtBuf.readUInt32LE(4);
        bitsPerSample = fmtBuf.readUInt16LE(14);
      } else if (id === "data") {
        dataOffset = body;
        dataSize = size;
        break;
      }
      off = body + size + (size & 1);
    }

    if (dataOffset < 0 || sampleRate !== RATE || channels !== 2) return undefined;
    const isPcm = audioFormat === 1 && (bitsPerSample === 16 || bitsPerSample === 24 || bitsPerSample === 32);
    const isFloat = audioFormat === 3 && bitsPerSample === 32;
    if (!isPcm && !isFloat) return undefined;

    const bytesPerSample = bitsPerSample >> 3;
    const bytesPerFrame = bytesPerSample * 2;
    const availBytes = Math.min(dataSize, fileSize - dataOffset);
    const totalFrames = Math.floor(availBytes / bytesPerFrame);
    const frames = maxFrames === undefined ? totalFrames : Math.min(totalFrames, maxFrames);
    const neededBytes = frames * bytesPerFrame;
    const out = new Float32Array(frames * 2);
    if (frames === 0) return out;

    const buf = Buffer.allocUnsafe(neededBytes);
    let read = 0;
    while (read < neededBytes) {
      const { bytesRead } = await fh.read(buf, read, neededBytes - read, dataOffset + read);
      if (bytesRead === 0) break;
      read += bytesRead;
    }
    const decodedFrames = Math.floor(read / bytesPerFrame);
    const samples = decodedFrames * 2;

    if (isPcm && bitsPerSample === 24) {
      const scale = 1 / 8_388_608;
      for (let i = 0, p = 0; i < samples; i++, p += 3) {
        let v = buf[p]! | (buf[p + 1]! << 8) | (buf[p + 2]! << 16);
        if (v & 0x800000) v |= ~0xffffff;
        out[i] = v * scale;
      }
    } else if (isFloat) {
      for (let i = 0, p = 0; i < samples; i++, p += 4) out[i] = buf.readFloatLE(p);
    } else if (bitsPerSample === 16) {
      const scale = 1 / 32_768;
      for (let i = 0, p = 0; i < samples; i++, p += 2) out[i] = buf.readInt16LE(p) * scale;
    } else {
      const scale = 1 / 2_147_483_648;
      for (let i = 0, p = 0; i < samples; i++, p += 4) out[i] = buf.readInt32LE(p) * scale;
    }
    return decodedFrames === frames ? out : out.subarray(0, samples);
  } finally {
    await fh.close();
  }
}

const MAX_ARGUMENT = 100_000;
const KEEP_STDERR = 256 * 1024;

/**
 * Runs FFmpeg with optional raw f32le stereo PCM input (`stdinPcm`) and/or raw f32le stereo PCM output (`maxOutFrames`).
 * Never pauses `stdout`, always cleans up on abort/timeout/EPIPE, and returns captured stderr for loudness parsing.
 */
export async function ffmpegPipe(
  args: string[],
  options: RunOptions & { stdinPcm?: Float32Array; maxOutFrames?: number; loglevel?: "error" | "info" } = {},
): Promise<{ pcm?: Float32Array; frames: number; stderr: string }> {
  const full = [
    "-nostdin", "-hide_banner", "-v", options.loglevel ?? "error", "-nostats", "-y",
    ...args.flatMap((arg) => (arg === "-i" ? [...CONFINED, arg] : [arg])),
  ];
  const graph = full.indexOf("-filter_complex") + 1;
  if (graph > 0 && full[graph]!.length > MAX_ARGUMENT) {
    return withScratch("graph", async (dir) => {
      const file = join(dir, "graph.txt");
      await writeFile(file, full[graph]!);
      const opt = Number.parseInt(await ffmpegVersion()) < 7 ? "-filter_complex_script" : "-/filter_complex";
      return spawnPipe(full.with(graph - 1, opt).with(graph, file), options);
    });
  }
  return spawnPipe(full, options);
}

function spawnPipe(
  args: string[],
  options: RunOptions & { stdinPcm?: Float32Array; maxOutFrames?: number },
): Promise<{ pcm?: Float32Array; frames: number; stderr: string }> {
  return new Promise((resolve, reject) => {
    options.signal?.throwIfAborted();
    const { stdinPcm, maxOutFrames } = options;
    const pcm = maxOutFrames === undefined ? undefined : new Float32Array(maxOutFrames * 2);
    const outDst = pcm ? new Uint8Array(pcm.buffer) : undefined;
    const maxBytes = outDst?.byteLength ?? 0;
    let written = 0;
    let stderr = "";
    let timedOut = false;

    const child = spawn("ffmpeg", args, { stdio: [stdinPcm ? "pipe" : "ignore", pcm ? "pipe" : "ignore", "pipe"] });

    if (outDst && child.stdout) {
      child.stdout.on("data", (chunk: Buffer) => {
        if (written >= maxBytes) return;
        const take = Math.min(chunk.length, maxBytes - written);
        outDst.set(take === chunk.length ? chunk : chunk.subarray(0, take), written);
        written += take;
      });
    }

    if (stdinPcm && child.stdin) {
      const stdin = child.stdin;
      stdin.on("error", () => {}); // ignore EPIPE when FFmpeg exits early or is killed
      const src = new Uint8Array(stdinPcm.buffer, stdinPcm.byteOffset, stdinPcm.byteLength);
      const CHUNK = 65_536;
      let offset = 0;
      let sentHeader = false;
      const pump = () => {
        if (!sentHeader && !stdin.destroyed && !child.killed) {
          sentHeader = true;
          if (!stdin.write(wavHeader(stdinPcm.length >>> 1, true))) return;
        }
        while (offset < src.byteLength && !stdin.destroyed && !child.killed) {
          const slice = src.subarray(offset, Math.min(src.byteLength, offset + CHUNK));
          offset += slice.byteLength;
          if (!stdin.write(slice)) return;
        }
        if (offset >= src.byteLength && !stdin.destroyed) stdin.end();
      };
      stdin.on("drain", pump);
      pump();
    }

    child.stderr!.setEncoding("utf8").on("data", (text: string) => { stderr = (stderr + text).slice(-KEEP_STDERR); });

    const kill = () => {
      child.stdin?.destroy();
      child.kill("SIGKILL");
    };
    const forget = onProcessEnd(kill);
    const timer = options.timeoutMs === undefined ? undefined : setTimeout(() => { timedOut = true; kill(); }, options.timeoutMs);
    options.signal?.addEventListener("abort", kill, { once: true });

    const done = (settle: () => void) => {
      forget();
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", kill);
      settle();
    };
    child.on("error", (error: NodeJS.ErrnoException) => done(() => reject(
      error.code === "ENOENT"
        ? new FleeceError({ code: "ffmpeg-missing", severity: "error", where: "ffmpeg", message: "ffmpeg is not installed or not on PATH.", fix: "Install FFmpeg 6.1 or newer, including ffprobe, and make sure it is on PATH." })
        : error,
    )));
    child.on("close", (code) => done(() => {
      if (options.signal?.aborted) reject(options.signal.reason);
      else if (timedOut) reject(new FleeceError({ code: "ffmpeg-timeout", severity: "error", where: "ffmpeg", message: `ffmpeg was stopped after ${options.timeoutMs! / 1000} s.`, fix: "Shorten the video, allow more threads or raise timeoutMs." }));
      else if (code !== 0) reject(new FleeceError({ code: "ffmpeg-failed", severity: "error", where: "ffmpeg", message: `ffmpeg failed: ${usefulLine(stderr)}`, fix: "Check that the file named in the message exists and plays, then render again." }));
      else resolve({ pcm, frames: Math.floor(written / 8), stderr });
    }));
  });
}

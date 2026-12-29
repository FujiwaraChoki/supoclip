import { spawn } from "node:child_process";
import { open, writeFile, type FileHandle } from "node:fs/promises";
import { join } from "node:path";
import { onProcessEnd, withScratch } from "../cleanup.ts";
import { FleeceError } from "../errors.ts";
import { CONFINED, ffmpegVersion, usefulLine } from "../media/ffmpeg.ts";
import { RATE } from "./dsp.ts";

export interface Loudness { lufs: number; truePeak: number }
export interface LoudnessDetail extends Loudness { stepEnergies: Float64Array }
export interface RunOptions { signal?: AbortSignal; timeoutMs?: number }

/** Videos up to 3 minutes (~69 MB per stereo f32 buffer) stay in memory; longer inputs stream through scratch storage. */
export const MAX_MEMORY_FRAMES = 180 * RATE;
export const CHUNK_FRAMES = 65_536;

// ITU-R BS.1770-4 K-weighting biquad coefficients at 48 kHz (Stage 1: +4 dB high-shelf, Stage 2: RLB high-pass).
const PRE_B0 = 1.53512485958697, PRE_B1 = -2.69169618940638, PRE_B2 = 1.19839281085285;
const PRE_A1 = -1.69065929318241, PRE_A2 = 0.73248077421585;
const RLB_B0 = 1.0, RLB_B1 = -2.0, RLB_B2 = 1.0;
const RLB_A1 = -1.99004745483398, RLB_A2 = 0.99007225036621;

const STEP_FRAMES = RATE / 10; // 4800 frames = 100 ms
const BLOCK_FRAMES = STEP_FRAMES * 4; // 19200 frames = 400 ms
const ABS_GATE_POWER = 10 ** ((-70 + 0.691) / 10);

/** 12-tap Kaiser-windowed sinc 4x polyphase FIR (phases 1/4, 2/4, 3/4) for ITU-R BS.1770-4 true-peak estimation. */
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
// Phase 2 (t + 0.5) is symmetric (H2[k] === H2[11 - k]); Phase 3 (t + 0.75) is the reverse of Phase 1.
const H20 = TP.h2[0]!, H21 = TP.h2[1]!, H22 = TP.h2[2]!, H23 = TP.h2[3]!, H24 = TP.h2[4]!, H25 = TP.h2[5]!;
const TP_L1 = TP.l1Max;

/** 4x oversampled true peak of one sample frame `c` on channel `ch` (0 or 1), with zero-padded edges. */
function evalTruePeak4x(stereo: Float32Array, frames: number, c: number, ch: number): number {
  const b = c - 5;
  let s0: number, s1: number, s2: number, s3: number, s4: number, s5: number;
  let s6: number, s7: number, s8: number, s9: number, sa: number, sb: number;
  if (b >= 0 && b + 11 < frames) {
    const o = (b << 1) + ch;
    s0 = stereo[o]!; s1 = stereo[o + 2]!; s2 = stereo[o + 4]!; s3 = stereo[o + 6]!;
    s4 = stereo[o + 8]!; s5 = stereo[o + 10]!; s6 = stereo[o + 12]!; s7 = stereo[o + 14]!;
    s8 = stereo[o + 16]!; s9 = stereo[o + 18]!; sa = stereo[o + 20]!; sb = stereo[o + 22]!;
  } else {
    s0 = b >= 0 && b < frames ? stereo[(b << 1) + ch]! : 0;
    s1 = b + 1 >= 0 && b + 1 < frames ? stereo[((b + 1) << 1) + ch]! : 0;
    s2 = b + 2 >= 0 && b + 2 < frames ? stereo[((b + 2) << 1) + ch]! : 0;
    s3 = b + 3 >= 0 && b + 3 < frames ? stereo[((b + 3) << 1) + ch]! : 0;
    s4 = b + 4 >= 0 && b + 4 < frames ? stereo[((b + 4) << 1) + ch]! : 0;
    s5 = b + 5 >= 0 && b + 5 < frames ? stereo[((b + 5) << 1) + ch]! : 0;
    s6 = b + 6 >= 0 && b + 6 < frames ? stereo[((b + 6) << 1) + ch]! : 0;
    s7 = b + 7 >= 0 && b + 7 < frames ? stereo[((b + 7) << 1) + ch]! : 0;
    s8 = b + 8 >= 0 && b + 8 < frames ? stereo[((b + 8) << 1) + ch]! : 0;
    s9 = b + 9 >= 0 && b + 9 < frames ? stereo[((b + 9) << 1) + ch]! : 0;
    sa = b + 10 >= 0 && b + 10 < frames ? stereo[((b + 10) << 1) + ch]! : 0;
    sb = b + 11 >= 0 && b + 11 < frames ? stereo[((b + 11) << 1) + ch]! : 0;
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
  return p;
}

/**
 * Stereo 48 kHz float32 buffer backed by RAM for normal clips (<= 180 s) or a scratch file for longer videos,
 * keeping peak memory bounded even at `maxDuration = 900`.
 */
export class StereoStore {
  readonly frames: number;
  private readonly mem?: Float32Array;
  private readonly fh?: FileHandle;

  private constructor(frames: number, mem?: Float32Array, fh?: FileHandle) {
    this.frames = frames;
    this.mem = mem;
    this.fh = fh;
  }

  static async create(frames: number, scratchPath?: string, forceFile = false): Promise<StereoStore> {
    if (!scratchPath || (!forceFile && frames <= MAX_MEMORY_FRAMES)) {
      return new StereoStore(frames, new Float32Array(frames * 2));
    }
    const fh = await open(scratchPath, "w+");
    await fh.truncate(frames * 8);
    return new StereoStore(frames, undefined, fh);
  }

  static fromArray(data: Float32Array): StereoStore {
    return new StereoStore(data.length >>> 1, data);
  }

  get inMemory(): Float32Array | undefined {
    return this.mem;
  }

  /** Returns a zero-copy view in memory mode, or reads into `scratch` (which must hold `>= count * 2` floats) in file mode. */
  async read(startFrame: number, count: number, scratch: Float32Array): Promise<Float32Array> {
    if (this.mem) return this.mem.subarray(startFrame << 1, (startFrame + count) << 1);
    const bytes = count * 8;
    const dst = new Uint8Array(scratch.buffer, scratch.byteOffset, bytes);
    let done = 0;
    while (done < bytes) {
      const { bytesRead } = await this.fh!.read(dst, done, bytes - done, startFrame * 8 + done);
      if (bytesRead === 0) { dst.fill(0, done); break; }
      done += bytesRead;
    }
    return scratch.subarray(0, count << 1);
  }

  async write(startFrame: number, src: Float32Array, count = src.length >>> 1): Promise<void> {
    if (this.mem) {
      const dstStart = startFrame << 1;
      if (src.buffer !== this.mem.buffer || src.byteOffset !== this.mem.byteOffset + dstStart * 4) {
        this.mem.set(src.subarray(0, count << 1), dstStart);
      }
      return;
    }
    const bytes = count * 8;
    const view = new Uint8Array(src.buffer, src.byteOffset, bytes);
    let done = 0;
    while (done < bytes) {
      const { bytesWritten } = await this.fh!.write(view, done, bytes - done, startFrame * 8 + done);
      done += bytesWritten;
    }
  }

  async writeBytes(byteOffset: number, chunk: Uint8Array): Promise<void> {
    if (this.mem) {
      new Uint8Array(this.mem.buffer, this.mem.byteOffset).set(chunk, byteOffset);
      return;
    }
    let done = 0;
    while (done < chunk.length) {
      const { bytesWritten } = await this.fh!.write(chunk, done, chunk.length - done, byteOffset + done);
      done += bytesWritten;
    }
  }

  async close(): Promise<void> {
    await this.fh?.close();
  }
}

/** Streaming ITU-R BS.1770-4 K-weighted integrated loudness accumulator for 48 kHz interleaved stereo. */
export class LufsMeter {
  private p1L = 0; private p2L = 0; private r1L = 0; private r2L = 0;
  private p1R = 0; private p2R = 0; private r1R = 0; private r2R = 0;
  private stepSum = 0;
  private stepCount = 0;
  private stepIdx = 0;
  readonly stepEnergies: Float64Array;

  constructor(totalFrames: number) {
    this.stepEnergies = new Float64Array(Math.floor(totalFrames / STEP_FRAMES));
  }

  push(stereo: Float32Array, frameCount = stereo.length >>> 1): void {
    let { p1L, p2L, r1L, r2L, p1R, p2R, r1R, r2R, stepSum, stepCount, stepIdx } = this;
    const energies = this.stepEnergies;
    const maxSteps = energies.length;
    let f = 0;
    while (f < frameCount && stepIdx < maxSteps) {
      const take = Math.min(frameCount - f, STEP_FRAMES - stepCount);
      for (let i = f << 1, end = (f + take) << 1; i < end; i += 2) {
        const xl = stereo[i]!;
        const xr = stereo[i + 1]!;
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

        stepSum += yl * yl + yr * yr;
      }
      f += take;
      stepCount += take;
      if (stepCount === STEP_FRAMES) {
        energies[stepIdx++] = stepSum / BLOCK_FRAMES;
        stepSum = 0;
        stepCount = 0;
      }
    }
    this.p1L = p1L; this.p2L = p2L; this.r1L = r1L; this.r2L = r2L;
    this.p1R = p1R; this.p2R = p2R; this.r1R = r1R; this.r2R = r2R;
    this.stepSum = stepSum; this.stepCount = stepCount; this.stepIdx = stepIdx;
  }

  lufs(): number {
    return lufsFromStepEnergies(this.stepEnergies, 1);
  }
}

/** Streaming 4x oversampled true-peak meter with 12-frame boundary overlap and L1-norm skip bound. */
class TruePeakMeter {
  private static readonly OVERLAP = 12;
  private readonly window: Float32Array;
  private readonly skipFloor: number;
  private peak = 0;
  private thresh: number;
  private tailLen = 0;

  constructor(maxChunkFrames: number, skipFloor = 0) {
    this.window = new Float32Array((maxChunkFrames + TruePeakMeter.OVERLAP) * 2);
    this.skipFloor = skipFloor;
    this.thresh = skipFloor / TP_L1;
  }

  push(chunk: Float32Array, frameCount: number, isLast: boolean, knownChunkMax?: number): void {
    let chunkMax = knownChunkMax ?? 0;
    if (knownChunkMax === undefined) {
      for (let i = 0, n = frameCount << 1; i < n; i++) {
        const a = chunk[i]!;
        if (a > chunkMax) chunkMax = a;
        else if (-a > chunkMax) chunkMax = -a;
      }
    }
    if (chunkMax > this.peak) {
      this.peak = chunkMax;
      if (this.peak > this.skipFloor) this.thresh = this.peak / TP_L1;
    }

    const winFrames = this.tailLen + frameCount;
    this.window.set(chunk.subarray(0, frameCount << 1), this.tailLen << 1);
    if (this.peak > 0 && (chunkMax > this.thresh || this.tailLen > 0)) {
      const evalMin = this.tailLen > 0 ? 6 : 0;
      const evalMax = isLast ? winFrames - 1 : winFrames - 7;
      for (let ch = 0; ch < 2; ch++) {
        let lastC = evalMin - 1;
        for (let f = 0; f < winFrames; f++) {
          const v = this.window[(f << 1) + ch]!;
          if (v > this.thresh || v < -this.thresh) {
            let cStart = Math.max(evalMin, lastC + 1, f - 6);
            let cEnd = Math.min(evalMax, f + 5);
            for (let c = cStart; c <= cEnd; c++) {
              const p = evalTruePeak4x(this.window, winFrames, c, ch);
              if (p > this.peak) {
                this.peak = p;
                if (this.peak > this.skipFloor) this.thresh = this.peak / TP_L1;
              }
            }
            if (cEnd > lastC) lastC = cEnd;
          }
        }
      }
    }

    this.tailLen = Math.min(TruePeakMeter.OVERLAP, winFrames);
    if (this.tailLen > 0) {
      this.window.copyWithin(0, (winFrames - this.tailLen) << 1, winFrames << 1);
    }
  }

  db(): number {
    return this.peak > 0 ? 20 * Math.log10(this.peak) : -Infinity;
  }
}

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

/** Exact 4x oversampled true peak (dBTP) for a stereo Float32Array. */
export function measureTruePeak(stereo: Float32Array): number {
  const frames = stereo.length >>> 1;
  let maxAbs = 0;
  for (let i = 0; i < stereo.length; i++) {
    const a = stereo[i]!;
    if (a > maxAbs) maxAbs = a;
    else if (-a > maxAbs) maxAbs = -a;
  }
  if (maxAbs <= 0) return -Infinity;
  const tp = new TruePeakMeter(Math.min(frames, CHUNK_FRAMES), maxAbs);
  for (let start = 0; start < frames; start += CHUNK_FRAMES) {
    const count = Math.min(CHUNK_FRAMES, frames - start);
    tp.push(stereo.subarray(start << 1, (start + count) << 1), count, start + count >= frames);
  }
  return tp.db();
}

/** Measures ITU-R BS.1770-4 integrated loudness (LUFS) and optionally 4x true peak (dBTP) on an in-memory buffer. */
export function measureLoudness(stereo: Float32Array, needTruePeak: boolean): LoudnessDetail {
  const frames = stereo.length >>> 1;
  const meter = new LufsMeter(frames);
  meter.push(stereo, frames);
  return { lufs: meter.lufs(), truePeak: needTruePeak ? measureTruePeak(stereo) : -Infinity, stepEnergies: meter.stepEnergies };
}

/** Streaming loudness (and optional 4x true peak) over a `StereoStore`, checking `signal` between chunks. */
export async function measureStoreLoudness(
  store: StereoStore,
  frames: number,
  needTruePeak: boolean,
  signal?: AbortSignal,
): Promise<LoudnessDetail> {
  if (store.inMemory && frames === store.frames) {
    signal?.throwIfAborted();
    return measureLoudness(store.inMemory, needTruePeak);
  }
  const meter = new LufsMeter(frames);
  const tp = needTruePeak ? new TruePeakMeter(CHUNK_FRAMES) : undefined;
  const scratch = store.inMemory ? new Float32Array(0) : new Float32Array(CHUNK_FRAMES * 2);
  for (let start = 0; start < frames; start += CHUNK_FRAMES) {
    signal?.throwIfAborted();
    const count = Math.min(CHUNK_FRAMES, frames - start);
    const chunk = await store.read(start, count, scratch);
    meter.push(chunk, count);
    tp?.push(chunk, count, start + count >= frames);
  }
  return { lufs: meter.lufs(), truePeak: tp ? tp.db() : -Infinity, stepEnergies: meter.stepEnergies };
}

/** Streaming 4x true peak over a `StereoStore`, checking `signal` between chunks. */
export async function measureStoreTruePeak(store: StereoStore, signal?: AbortSignal): Promise<number> {
  if (store.inMemory) {
    signal?.throwIfAborted();
    return measureTruePeak(store.inMemory);
  }
  const tp = new TruePeakMeter(CHUNK_FRAMES);
  const scratch = new Float32Array(CHUNK_FRAMES * 2);
  for (let start = 0; start < store.frames; start += CHUNK_FRAMES) {
    signal?.throwIfAborted();
    const count = Math.min(CHUNK_FRAMES, store.frames - start);
    const chunk = await store.read(start, count, scratch);
    tp.push(chunk, count, start + count >= store.frames);
  }
  return tp.db();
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
 * Exact FFmpeg `sidechaincompress=threshold=0.04:ratio=4:knee=4:attack=20:release=400:detection=rms` state,
 * carried seamlessly across streamed chunks.
 */
class SidechainDucker {
  private static readonly THRESHOLD = 0.04;
  private static readonly THRESHOLD_SQ = 0.0016;
  private static readonly ATTACK = Math.min(1, 4000 / (20 * RATE));
  private static readonly RELEASE = Math.min(1, 4000 / (400 * RATE));
  private static readonly KNEE_START_SQ = (0.04 / 2) ** 2; // threshold / sqrt(4)
  private static readonly KNEE_STOP_SQ = (0.04 * 2) ** 2; // threshold * sqrt(4)
  private static readonly THRES_LOG = Math.log(0.04);
  private static readonly KNEE_START_LOG = Math.log(0.02);
  private static readonly KNEE_STOP_LOG = Math.log(0.08);
  private static readonly WIDTH = Math.log(4);
  private static readonly INV_WIDTH = 1 / Math.log(4);
  private static readonly SLOPE_STOP = Math.log(0.04) + (Math.log(0.08) - Math.log(0.04)) * 0.25;
  private static readonly CT1 = Math.log(4) * 0.25;

  private linSlope = 0;

  gainFor(kl: number, kr: number): number {
    const a = 0.5 * ((kl < 0 ? -kl : kl) + (kr < 0 ? -kr : kr));
    const absSample = a * a;
    this.linSlope += (absSample - this.linSlope) * (absSample > this.linSlope ? SidechainDucker.ATTACK : SidechainDucker.RELEASE);
    const ls = this.linSlope;
    if (ls <= SidechainDucker.KNEE_START_SQ) return 1;
    if (ls >= SidechainDucker.KNEE_STOP_SQ) {
      const s = Math.sqrt(SidechainDucker.THRESHOLD_SQ / ls);
      return Math.sqrt(s * Math.sqrt(s));
    }
    const slopeLog = 0.5 * Math.log(ls);
    const t = (slopeLog - SidechainDucker.KNEE_START_LOG) * SidechainDucker.INV_WIDTH;
    const t2 = t * t, t3 = t2 * t;
    const outLog = (2 * t3 - 3 * t2 + 1) * SidechainDucker.KNEE_START_LOG
      + (t3 - 2 * t2 + t) * SidechainDucker.WIDTH
      + (-2 * t3 + 3 * t2) * SidechainDucker.SLOPE_STOP
      + (t3 - t2) * SidechainDucker.CT1;
    return Math.exp(outLog - slopeLog);
  }
}

/**
 * Loops, fades, optionally ducks (exact FFmpeg `sidechaincompress`), and adds `music` into `mix` in-place
 * (on an in-memory buffer).
 */
export function mixMusicInto(mix: Float32Array, music: Float32Array, options: MusicMixOptions): void {
  const totalFrames = mix.length >>> 1;
  const musicFrames = music.length >>> 1;
  if (musicFrames === 0 || options.gain === 0) return;
  mixMusicRange(mix, 0, totalFrames, totalFrames, music, musicFrames, options, options.duck ? new SidechainDucker() : undefined);
}

/** Streams music looping, fades, and optional sidechain ducking onto `mix` (in-memory or disk-backed). */
export async function mixMusicStoreInto(
  mix: StereoStore,
  music: StereoStore,
  musicFrames: number,
  options: MusicMixOptions,
  signal?: AbortSignal,
): Promise<void> {
  if (musicFrames === 0 || options.gain === 0) return;
  if (mix.inMemory && music.inMemory) {
    signal?.throwIfAborted();
    mixMusicInto(mix.inMemory, music.inMemory.subarray(0, musicFrames << 1), options);
    return;
  }
  const ducker = options.duck ? new SidechainDucker() : undefined;
  const mixScratch = mix.inMemory ? new Float32Array(0) : new Float32Array(CHUNK_FRAMES * 2);
  const musScratch = music.inMemory ? new Float32Array(0) : new Float32Array(CHUNK_FRAMES * 2);
  const { loopFrames } = options;
  const needsLoop = loopFrames > 0 && loopFrames < mix.frames;

  for (let start = 0; start < mix.frames; start += CHUNK_FRAMES) {
    signal?.throwIfAborted();
    const count = Math.min(CHUNK_FRAMES, mix.frames - start);
    const mixChunk = await mix.read(start, count, mixScratch);
    let done = 0;
    while (done < count) {
      const globalF = start + done;
      const srcPos = needsLoop ? globalF % loopFrames : globalF;
      const avail = needsLoop ? Math.min(count - done, loopFrames - srcPos) : Math.min(count - done, Math.max(0, musicFrames - srcPos));
      if (avail <= 0) {
        if (ducker) {
          for (let i = done; i < count; i++) ducker.gainFor(mixChunk[i << 1]!, mixChunk[(i << 1) + 1]!);
        }
        break;
      }
      const musAvail = Math.min(avail, Math.max(0, musicFrames - srcPos));
      if (musAvail > 0) {
        const musChunk = await music.read(srcPos, musAvail, musScratch);
        mixMusicRange(mixChunk.subarray(done << 1, (done + musAvail) << 1), globalF, musAvail, mix.frames, musChunk, musAvail, { ...options, loopFrames: 0 }, ducker);
      }
      if (musAvail < avail && ducker) {
        for (let i = done + musAvail; i < done + avail; i++) ducker.gainFor(mixChunk[i << 1]!, mixChunk[(i << 1) + 1]!);
      }
      done += avail;
    }
    await mix.write(start, mixChunk, count);
  }
}

function mixMusicRange(
  mix: Float32Array,
  globalStart: number,
  count: number,
  totalFrames: number,
  music: Float32Array,
  musicFrames: number,
  options: MusicMixOptions,
  ducker?: SidechainDucker,
): void {
  const { gain, loopFrames, fadeIn, fadeOut } = options;
  const fadeInFrames = fadeIn > 0 ? Math.round(fadeIn * RATE) : 0;
  const fadeOutFrames = fadeOut > 0 ? Math.round(fadeOut * RATE) : 0;
  const fadeOutStart = Math.max(0, totalFrames - fadeOutFrames);
  const invFadeIn = fadeInFrames > 0 ? 1 / fadeInFrames : 0;
  const invFadeOut = fadeOutFrames > 0 ? 1 / fadeOutFrames : 0;
  const needsLoop = loopFrames > 0 && loopFrames < totalFrames;
  let srcFrame = needsLoop ? globalStart % loopFrames : 0;

  for (let i = 0; i < count; i++) {
    const f = globalStart + i;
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

    const o = i << 1;
    const kl = mix[o]!, kr = mix[o + 1]!;
    if (ducker) {
      const dg = ducker.gainFor(kl, kr);
      mL *= dg;
      mR *= dg;
    }
    mix[o] = kl + mL;
    mix[o + 1] = kr + mR;
  }
}

/**
 * Shared O(N) lookahead limiter gain smoother: sliding minimum over `[i, i + W]` via a power-of-2 monotonic deque,
 * followed by a `W`-sample boxcar average, guaranteeing `gain[i] <= rel[i]` with smooth linear attack ramps.
 */
class LookaheadSmoother {
  readonly W: number;
  private readonly deqMask: number;
  private readonly deqIdx: Int32Array;
  private readonly deqVal: Float32Array;
  private readonly minRing: Float32Array;
  private ringPos = 0;
  private ringSum = 0;
  private ringInit = false;

  constructor(attackMs: number) {
    this.W = Math.max(1, Math.round(attackMs * 0.001 * RATE));
    let deqSize = 1;
    while (deqSize < this.W + 2) deqSize <<= 1;
    this.deqMask = deqSize - 1;
    this.deqIdx = new Int32Array(deqSize);
    this.deqVal = new Float32Array(deqSize);
    this.minRing = new Float32Array(this.W);
  }

  get isActive(): boolean {
    return this.ringInit && this.ringSum < this.W - 1e-5;
  }

  markIdle(): void {
    if (!this.ringInit) {
      this.minRing.fill(1);
      this.ringSum = this.W;
      this.ringInit = true;
    }
  }

  /** Applies smoothed lookahead gain from `relBuf[0..validLen)` to `src` -> `dst` (scaling by `gainLin`) and returns chunk max abs. */
  applyChunk(
    relBuf: Float32Array,
    validLen: number,
    chunkLen: number,
    src: Float32Array,
    srcStartFrame: number,
    dst: Float32Array,
    dstStartFrame: number,
    gainLin: number,
  ): number {
    const { W, deqMask, deqIdx, deqVal, minRing } = this;
    let head = 0, tail = 0;
    const initWin = Math.min(validLen, W);
    for (let j = 0; j < initWin; j++) {
      const v = relBuf[j]!;
      while (tail !== head && deqVal[(tail - 1) & deqMask]! >= v) tail = (tail - 1) & deqMask;
      deqIdx[tail] = j;
      deqVal[tail] = v;
      tail = (tail + 1) & deqMask;
    }

    const invW = 1 / W;
    let { ringPos, ringSum, ringInit } = this;
    let chunkMax = 0;
    for (let i = 0; i < chunkLen; i++) {
      const add = i + W;
      if (add < validLen) {
        const v = relBuf[add]!;
        while (tail !== head && deqVal[(tail - 1) & deqMask]! >= v) tail = (tail - 1) & deqMask;
        deqIdx[tail] = add;
        deqVal[tail] = v;
        tail = (tail + 1) & deqMask;
      }
      if (deqIdx[head]! < i) head = (head + 1) & deqMask;
      const mg = deqVal[head]!;
      if (!ringInit) {
        minRing.fill(mg);
        ringSum = mg * W;
        ringInit = true;
      }
      ringSum += mg - minRing[ringPos]!;
      minRing[ringPos] = mg;
      if (++ringPos === W) ringPos = 0;

      const g = ringSum * invW * gainLin;
      const so = (srcStartFrame + i) << 1;
      const doff = (dstStartFrame + i) << 1;
      const yL = src[so]! * g;
      const yR = src[so + 1]! * g;
      dst[doff] = yL;
      dst[doff + 1] = yR;
      const aL = yL < 0 ? -yL : yL;
      const aR = yR < 0 ? -yR : yR;
      if (aL > chunkMax) chunkMax = aL;
      if (aR > chunkMax) chunkMax = aR;
    }
    this.ringPos = ringPos;
    this.ringSum = ringSum;
    this.ringInit = ringInit;
    return chunkMax;
  }
}

/** Lookahead sample-peak limiter (in-place) for cue clusters (`alimiter=limit=0.6:attack=2:release=80:latency=1`). */
export function limitCuesInPlace(stereo: Float32Array, limit: number, attackMs: number, releaseMs: number): void {
  const frames = stereo.length >>> 1;
  if (frames === 0) return;

  const smoother = new LookaheadSmoother(attackMs);
  const W = smoother.W;
  const relCoeff = Math.exp(-2.2 / (releaseMs * 0.001 * RATE));
  const relBuf = new Float32Array(CHUNK_FRAMES + W);
  let relCur = 1;
  let computedUpTo = 0;

  const fillRel = (fromFrame: number, toFrame: number, dstOffset: number): boolean => {
    let active = relCur < 1;
    for (let f = fromFrame, k = dstOffset; f < toFrame; f++, k++) {
      const o = f << 1;
      const al = Math.abs(stereo[o]!);
      const ar = Math.abs(stereo[o + 1]!);
      const p = al > ar ? al : ar;
      const r = p > limit ? limit / p : 1;
      if (r < relCur) { relCur = r; active = true; }
      else if (relCur < 1) {
        relCur = 1 - (1 - relCur) * relCoeff;
        if (relCur > 0.999999) relCur = 1;
        else active = true;
      }
      relBuf[k] = relCur;
    }
    return active;
  };

  for (let start = 0; start < frames; start += CHUNK_FRAMES) {
    const end = Math.min(frames, start + CHUNK_FRAMES);
    const chunkLen = end - start;
    const lookEnd = Math.min(frames, end + W);
    const keep = computedUpTo - start;
    let chunkActive = smoother.isActive;
    if (keep > 0) {
      relBuf.copyWithin(0, CHUNK_FRAMES, CHUNK_FRAMES + keep);
      for (let k = 0; k < keep; k++) if (relBuf[k]! < 1) { chunkActive = true; break; }
    }
    if (fillRel(computedUpTo, lookEnd, keep)) chunkActive = true;
    computedUpTo = lookEnd;

    if (!chunkActive) { smoother.markIdle(); continue; }
    smoother.applyChunk(relBuf, lookEnd - start, chunkLen, stereo, start, stereo, start, 1);
  }
}

/** 44-byte RIFF/WAVE header for 48 kHz 24-bit stereo PCM. */
function wavHeader24(frames: number): Buffer {
  const dataBytes = frames * 6;
  const header = Buffer.alloc(44);
  header.write("RIFF", 0);
  header.writeUInt32LE(36 + dataBytes, 4);
  header.write("WAVEfmt ", 8);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20); // PCM
  header.writeUInt16LE(2, 22); // stereo
  header.writeUInt32LE(RATE, 24);
  header.writeUInt32LE(RATE * 6, 28);
  header.writeUInt16LE(6, 32);
  header.writeUInt16LE(24, 34);
  header.write("data", 36);
  header.writeUInt32LE(dataBytes, 40);
  return header;
}

/** Encodes `frameCount` interleaved stereo floats (scaled by `gainLin`) into 24-bit signed LE PCM bytes in `dst`. */
function encodePcm24(stereo: Float32Array, startFrame: number, frameCount: number, gainLin: number, dst: Buffer): number {
  let p = 0;
  for (let i = startFrame << 1, end = (startFrame + frameCount) << 1; i < end; i++) {
    const x = stereo[i]! * gainLin;
    const v = x >= 1 ? 8_388_607 : x <= -1 ? -8_388_608 : Math.round(x * 8_388_607);
    dst[p++] = v & 0xff;
    dst[p++] = (v >> 8) & 0xff;
    dst[p++] = (v >> 16) & 0xff;
  }
  return p;
}

/** Streams a `StereoStore` (or `Float32Array`) scaled by `gainLin` directly to a 24-bit stereo WAV file. */
export async function writeWav24(
  outPath: string,
  source: StereoStore | Float32Array,
  gainLin: number,
  signal?: AbortSignal,
): Promise<void> {
  const store = source instanceof Float32Array ? StereoStore.fromArray(source) : source;
  const chunkFrames = 16_384;
  const pcmBuf = Buffer.allocUnsafe(chunkFrames * 6);
  const scratch = store.inMemory ? new Float32Array(0) : new Float32Array(chunkFrames * 2);
  signal?.throwIfAborted();
  const fh = await open(outPath, "w");
  try {
    await fh.write(wavHeader24(store.frames));
    for (let f = 0; f < store.frames; f += chunkFrames) {
      signal?.throwIfAborted();
      const n = Math.min(chunkFrames, store.frames - f);
      const chunk = await store.read(f, n, scratch);
      const bytes = encodePcm24(chunk, 0, n, gainLin, pcmBuf);
      await fh.write(pcmBuf, 0, bytes);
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
    await fh.write(wavHeader24(frames));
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
 * Applies constant `gainDb` + 4x oversampled true-peak lookahead limiting (`attackMs=5`, `releaseMs=60`),
 * streams directly to 24-bit stereo WAV `outPath` without mutating `source`, honors `signal` between chunks,
 * and returns exact output loudness & true peak.
 */
export async function masterLimitToWav(
  source: StereoStore | Float32Array,
  gainDb: number,
  limit: number,
  outPath: string,
  signal?: AbortSignal,
): Promise<Loudness> {
  const store = source instanceof Float32Array ? StereoStore.fromArray(source) : source;
  const frames = store.frames;
  if (frames === 0) {
    await writeSilentWav24(outPath, 0, signal);
    return { lufs: -Infinity, truePeak: -Infinity };
  }

  const gainLin = 10 ** (gainDb / 20);
  const limitUnscaled = limit / gainLin;
  const sampleThresh = limitUnscaled / TP_L1;

  const smoother = new LookaheadSmoother(5); // 5 ms = 240 frames
  const W = smoother.W;
  const relCoeff = Math.exp(-2.2 / (0.060 * RATE)); // 60 ms release
  const FIR_PAD = 6;

  const reqBuf = new Float32Array(CHUNK_FRAMES + W);
  const relBuf = new Float32Array(CHUNK_FRAMES + W);
  const outChunk = new Float32Array(CHUNK_FRAMES * 2);
  const pcmBuf = Buffer.allocUnsafe(16_384 * 6);
  // Reusable scratch buffer for disk-backed reads (holds up to CHUNK_FRAMES + W + 2*FIR_PAD frames).
  const srcScratch = store.inMemory ? new Float32Array(0) : new Float32Array((CHUNK_FRAMES + W + FIR_PAD * 2) * 2);

  const meter = new LufsMeter(frames);
  const tpMeter = new TruePeakMeter(CHUNK_FRAMES, limit * 0.85);

  let relCur = 1;
  let computedUpTo = 0;

  const computeRelRange = async (fromFrame: number, toFrame: number, dstOffset: number): Promise<boolean> => {
    const count = toFrame - fromFrame;
    if (count <= 0) return false;

    const scanStart = Math.max(0, fromFrame - FIR_PAD);
    const scanEnd = Math.min(frames, toFrame + FIR_PAD);
    const scanLen = scanEnd - scanStart;
    const win = await store.read(scanStart, scanLen, srcScratch);

    let anyCandidate = false;
    for (let i = 0, endI = scanLen << 1; i < endI; i++) {
      const v = win[i]!;
      if (v > sampleThresh || v < -sampleThresh) { anyCandidate = true; break; }
    }

    let anyOver = false;
    if (anyCandidate) {
      reqBuf.fill(1, dstOffset, dstOffset + count);
      const localFrom = fromFrame - scanStart;
      const localTo = toFrame - scanStart;
      for (let ch = 0; ch < 2; ch++) {
        let lastC = localFrom - 1;
        for (let f = 0; f < scanLen; f++) {
          const v = win[(f << 1) + ch]!;
          if (v > sampleThresh || v < -sampleThresh) {
            const cStart = Math.max(localFrom, lastC + 1, f - 6);
            const cEnd = Math.min(localTo - 1, f + 5);
            for (let c = cStart; c <= cEnd; c++) {
              const p = evalTruePeak4x(win, scanLen, c, ch);
              if (p > limitUnscaled) {
                const g = limitUnscaled / p;
                const idx = dstOffset + (c - localFrom);
                if (g < reqBuf[idx]!) { reqBuf[idx] = g; anyOver = true; }
              }
            }
            if (cEnd > lastC) lastC = cEnd;
          }
        }
      }
    }

    if (!anyOver && relCur >= 1) {
      relBuf.fill(1, dstOffset, dstOffset + count);
      return false;
    }
    for (let k = dstOffset, end = dstOffset + count; k < end; k++) {
      const r = anyOver ? reqBuf[k]! : 1;
      if (r < relCur) relCur = r;
      else if (relCur < 1) {
        relCur = 1 - (1 - relCur) * relCoeff;
        if (relCur > 0.999999) relCur = 1;
      }
      relBuf[k] = relCur;
    }
    return true;
  };

  signal?.throwIfAborted();
  const fh = await open(outPath, "w");
  try {
    await fh.write(wavHeader24(frames));

    for (let start = 0; start < frames; start += CHUNK_FRAMES) {
      signal?.throwIfAborted();
      const end = Math.min(frames, start + CHUNK_FRAMES);
      const chunkLen = end - start;
      const lookEnd = Math.min(frames, end + W);
      const keep = computedUpTo - start;
      let chunkActive = smoother.isActive;
      if (keep > 0) {
        relBuf.copyWithin(0, CHUNK_FRAMES, CHUNK_FRAMES + keep);
        for (let k = 0; k < keep; k++) if (relBuf[k]! < 1) { chunkActive = true; break; }
      }
      if (await computeRelRange(computedUpTo, lookEnd, keep)) chunkActive = true;
      computedUpTo = lookEnd;

      const srcChunk = await store.read(start, chunkLen, srcScratch);
      let chunkMax = 0;
      if (!chunkActive) {
        smoother.markIdle();
        for (let i = 0, n = chunkLen << 1; i < n; i++) {
          const y = srcChunk[i]! * gainLin;
          outChunk[i] = y;
          const a = y < 0 ? -y : y;
          if (a > chunkMax) chunkMax = a;
        }
      } else {
        chunkMax = smoother.applyChunk(relBuf, lookEnd - start, chunkLen, srcChunk, 0, outChunk, 0, gainLin);
      }

      meter.push(outChunk, chunkLen);
      tpMeter.push(outChunk, chunkLen, end === frames, chunkMax);

      for (let off = 0; off < chunkLen; off += 16_384) {
        signal?.throwIfAborted();
        const n = Math.min(16_384, chunkLen - off);
        const bytes = encodePcm24(outChunk, off, n, 1, pcmBuf);
        await fh.write(pcmBuf, 0, bytes);
      }
    }
  } finally {
    await fh.close();
  }

  return { lufs: meter.lufs(), truePeak: tpMeter.db() };
}

/**
 * Bounded direct reader for 48 kHz **stereo** PCM (16/24/32-bit) or IEEE float32 WAV files (all built-in sounds).
 * Reads only the RIFF/chunk headers and at most `maxFrames` of PCM data — never reads full untrusted files.
 * Returns `undefined` for non-WAV files, mono/multi-channel WAVs (so FFmpeg applies its standard rematrixing),
 * or other sample rates/formats.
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

    // Stereo 48 kHz only; mono and other layouts fall through to FFmpeg for exact swresample rematrixing.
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
const KEEP_STDERR = 64 * 1024;

/**
 * Runs FFmpeg and streams raw 48 kHz interleaved float32 stereo PCM (`-f f32le pipe:1`) into a `StereoStore`
 * (RAM for normal clips, scratch file for long videos) with backpressure and full cancellation support.
 */
export async function ffmpegToStore(
  args: string[],
  maxFrames: number,
  scratchPath: string | undefined,
  options: RunOptions = {},
): Promise<{ store: StereoStore; frames: number }> {
  const full = [
    "-nostdin", "-hide_banner", "-v", "error", "-nostats",
    ...args.flatMap((arg) => (arg === "-i" ? [...CONFINED, arg] : [arg])),
    "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1",
  ];
  const graph = full.indexOf("-filter_complex") + 1;
  if (graph > 0 && full[graph]!.length > MAX_ARGUMENT) {
    return withScratch("graph", async (dir) => {
      const file = join(dir, "graph.txt");
      await writeFile(file, full[graph]!);
      const opt = Number.parseInt(await ffmpegVersion()) < 7 ? "-filter_complex_script" : "-/filter_complex";
      return spawnStore(full.with(graph - 1, opt).with(graph, file), maxFrames, scratchPath, options);
    });
  }
  return spawnStore(full, maxFrames, scratchPath, options);
}

async function spawnStore(
  args: string[],
  maxFrames: number,
  scratchPath: string | undefined,
  options: RunOptions,
): Promise<{ store: StereoStore; frames: number }> {
  options.signal?.throwIfAborted();
  const store = await StereoStore.create(maxFrames, scratchPath);
  const maxBytes = maxFrames * 8;
  const memDst = store.inMemory ? new Uint8Array(store.inMemory.buffer, store.inMemory.byteOffset) : undefined;

  try {
    const written = await new Promise<number>((resolve, reject) => {
      const child = spawn("ffmpeg", args, { stdio: ["ignore", "pipe", "pipe"] });
      let bytes = 0;
      let stderr = "";
      let timedOut = false;
      let writeErr: unknown;
      let pendingWrite = Promise.resolve();

      child.stdout.on("data", (chunk: Buffer) => {
        if (bytes >= maxBytes || writeErr) return;
        const take = Math.min(chunk.length, maxBytes - bytes);
        const slice = take === chunk.length ? chunk : chunk.subarray(0, take);
        const pos = bytes;
        bytes += take;
        if (memDst) {
          memDst.set(slice, pos);
        } else {
          // Pause pipe while writing to scratch file so memory stays bounded under slow disk I/O.
          child.stdout.pause();
          pendingWrite = pendingWrite
            .then(() => store.writeBytes(pos, slice))
            .then(() => { if (!child.killed) child.stdout.resume(); }, (err: unknown) => { writeErr = err; kill(); });
        }
      });
      child.stderr.setEncoding("utf8").on("data", (text: string) => { stderr = (stderr + text).slice(-KEEP_STDERR); });

      const kill = () => void child.kill("SIGKILL");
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
      child.on("close", (code) => {
        void pendingWrite.finally(() => done(() => {
          if (writeErr) reject(writeErr);
          else if (options.signal?.aborted) reject(options.signal.reason);
          else if (timedOut) reject(new FleeceError({ code: "ffmpeg-timeout", severity: "error", where: "ffmpeg", message: `ffmpeg was stopped after ${options.timeoutMs! / 1000} s.`, fix: "Shorten the video, allow more threads or raise timeoutMs." }));
          else if (code !== 0) reject(new FleeceError({ code: "ffmpeg-failed", severity: "error", where: "ffmpeg", message: `ffmpeg failed: ${usefulLine(stderr)}`, fix: "Check that the file named in the message exists and plays, then render again." }));
          else resolve(bytes);
        }));
      });
    });
    return { store, frames: Math.floor(written / 8) };
  } catch (error) {
    await store.close();
    throw error;
  }
}

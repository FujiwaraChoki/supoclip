import { spawn } from "node:child_process";
import { open, readFile, writeFile } from "node:fs/promises";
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

/** 12-tap Kaiser-windowed sinc 4x polyphase FIR (phases 1/4, 2/4, 3/4) for ITU-R BS.1770-4 true-peak estimation. */
function buildTruePeakFilter(): { h1: Float64Array; h2: Float64Array; h3: Float64Array; l1Max: number } {
  const taps = 12, half = 6, beta = 5.0;
  const i0 = (x: number): number => {
    let sum = 1, term = 1;
    for (let k = 1; k < 25; k++) { term *= (x / (2 * k)) ** 2; sum += term; }
    return sum;
  };
  const den = i0(beta);
  const phases: Float64Array[] = [];
  let l1Max = 1;
  for (let p = 1; p <= 3; p++) {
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
  return { h1: phases[0]!, h2: phases[1]!, h3: phases[2]!, l1Max };
}

const TP = buildTruePeakFilter();
const H10 = TP.h1[0]!, H11 = TP.h1[1]!, H12 = TP.h1[2]!, H13 = TP.h1[3]!, H14 = TP.h1[4]!, H15 = TP.h1[5]!;
const H16 = TP.h1[6]!, H17 = TP.h1[7]!, H18 = TP.h1[8]!, H19 = TP.h1[9]!, H1A = TP.h1[10]!, H1B = TP.h1[11]!;
// Phase 2 (t + 0.5) is symmetric: H2[k] === H2[11 - k]; Phase 3 (t + 0.75) is the reverse of Phase 1: H3[k] === H1[11 - k].
const H20 = TP.h2[0]!, H21 = TP.h2[1]!, H22 = TP.h2[2]!, H23 = TP.h2[3]!, H24 = TP.h2[4]!, H25 = TP.h2[5]!;
const TP_L1 = TP.l1Max;

/** Streaming ITU-R BS.1770-4 K-weighted integrated loudness accumulator for 48 kHz interleaved stereo. */
class LufsMeter {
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
      const start = f << 1;
      const end = (f + take) << 1;
      for (let i = start; i < end; i += 2) {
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

/** Exact 4x oversampled true peak (dBTP) using L1-norm bound skipping so quiet samples do zero FIR work. */
export function measureTruePeak(stereo: Float32Array, knownMaxAbs?: number): number {
  const frames = stereo.length >>> 1;
  let maxAbs = knownMaxAbs ?? 0;
  if (knownMaxAbs === undefined) {
    for (let i = 0; i < stereo.length; i++) {
      const a = stereo[i]!;
      if (a > maxAbs) maxAbs = a;
      else if (-a > maxAbs) maxAbs = -a;
    }
  }
  if (maxAbs <= 0) return -Infinity;

  let peak = maxAbs;
  let thresh = peak / TP_L1;
  for (let ch = 0; ch < 2; ch++) {
    let lastC = -1;
    for (let f = 0; f < frames; f++) {
      const v = stereo[(f << 1) + ch]!;
      if (v > thresh || v < -thresh) {
        let cStart = f - 6;
        if (cStart <= lastC) cStart = lastC + 1;
        if (cStart < 0) cStart = 0;
        let cEnd = f + 5;
        if (cEnd >= frames) cEnd = frames - 1;
        for (let c = cStart; c <= cEnd; c++) {
          const p = evalTruePeak4x(stereo, frames, c, ch);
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
  const meter = new LufsMeter(frames);
  meter.push(stereo, frames);
  const lufs = meter.lufs();
  const truePeak = needTruePeak ? measureTruePeak(stereo) : -Infinity;
  return { lufs, truePeak, stepEnergies: meter.stepEnergies };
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
 * Loops, fades, optionally ducks (exact FFmpeg `sidechaincompress=threshold=0.04:ratio=4:knee=4:attack=20:release=400:detection=rms`),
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

  // Sidechain compressor constants matching FFmpeg af_sidechaincompress.c
  const threshold = 0.04;
  const thresholdSq = threshold * threshold;
  const ratio = 4;
  const knee = 4;
  const attackCoeff = Math.min(1, 4000 / (20 * RATE));
  const releaseCoeff = Math.min(1, 4000 / (400 * RATE));
  const kneeStart = threshold / Math.sqrt(knee); // 0.02
  const kneeStop = threshold * Math.sqrt(knee); // 0.08
  const kneeStartSq = kneeStart * kneeStart;
  const kneeStopSq = kneeStop * kneeStop;
  const thresLog = Math.log(threshold);
  const kneeStartLog = Math.log(kneeStart);
  const kneeStopLog = Math.log(kneeStop);
  const invRatio = 1 / ratio;
  const width = kneeStopLog - kneeStartLog;
  const invWidth = 1 / width;
  const slopeStop = thresLog + (kneeStopLog - thresLog) * invRatio;
  const ct0 = width;
  const ct1 = invRatio * width;

  let linSlope = 0;
  const needsLoop = loopFrames > 0 && loopFrames < totalFrames;
  let srcFrame = 0;

  if (!duck) {
    for (let f = 0; f < totalFrames; f++) {
      if (srcFrame < musicFrames) {
        const mo = srcFrame << 1;
        let g = gain;
        if (f < fadeInFrames) g *= f * invFadeIn;
        if (fadeOutFrames > 0 && f >= fadeOutStart) g *= Math.max(0, fadeOutFrames - (f - fadeOutStart)) * invFadeOut;
        const o = f << 1;
        mix[o] = mix[o]! + music[mo]! * g;
        mix[o + 1] = mix[o + 1]! + music[mo + 1]! * g;
      }
      if (needsLoop) {
        if (++srcFrame === loopFrames) srcFrame = 0;
      } else {
        srcFrame++;
      }
    }
    return;
  }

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
    const a = 0.5 * ((kl < 0 ? -kl : kl) + (kr < 0 ? -kr : kr));
    const absSample = a * a;
    linSlope += (absSample - linSlope) * (absSample > linSlope ? attackCoeff : releaseCoeff);
    if (linSlope > kneeStartSq) {
      let dg: number;
      if (linSlope >= kneeStopSq) {
        // Above knee: (threshold / sqrt(linSlope))^(1 - 1/4) = (threshold^2 / linSlope)^(3/8)
        const s = Math.sqrt(thresholdSq / linSlope);
        dg = Math.sqrt(s * Math.sqrt(s));
      } else {
        const slopeLog = 0.5 * Math.log(linSlope);
        const t = (slopeLog - kneeStartLog) * invWidth;
        const t2 = t * t, t3 = t2 * t;
        const outLog = (2 * t3 - 3 * t2 + 1) * kneeStartLog + (t3 - 2 * t2 + t) * ct0 + (-2 * t3 + 3 * t2) * slopeStop + (t3 - t2) * ct1;
        dg = Math.exp(outLog - slopeLog);
      }
      mL *= dg;
      mR *= dg;
    }
    mix[o] = kl + mL;
    mix[o + 1] = kr + mR;
  }
}

/**
 * Lookahead sample-peak limiter (in-place) for the cue bus (`alimiter=limit=0.6:attack=2:release=80:latency=1`).
 * Runs in O(N) time with tiny ring-buffer scratch memory.
 */
export function limitCuesInPlace(stereo: Float32Array, limit: number, attackMs: number, releaseMs: number): void {
  const frames = stereo.length >>> 1;
  if (frames === 0) return;

  const W = Math.max(1, Math.round(attackMs * 0.001 * RATE));
  const relCoeff = Math.exp(-2.2 / (releaseMs * 0.001 * RATE));
  const CHUNK = 65_536;
  const relBuf = new Float32Array(CHUNK + W);
  let deqSize = 1;
  while (deqSize < W + 2) deqSize <<= 1;
  const deqMask = deqSize - 1;
  const deqIdx = new Int32Array(deqSize);
  const deqVal = new Float32Array(deqSize);
  const minRing = new Float32Array(W);

  let relCur = 1;
  let computedUpTo = 0;
  let ringPos = 0, ringSum = 0, ringInit = false;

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

  for (let start = 0; start < frames; start += CHUNK) {
    const end = Math.min(frames, start + CHUNK);
    const chunkLen = end - start;
    const lookEnd = Math.min(frames, end + W);
    const keep = computedUpTo - start;
    let chunkActive = ringInit && ringSum < W - 1e-5;
    if (keep > 0) {
      relBuf.copyWithin(0, CHUNK, CHUNK + keep);
      for (let k = 0; k < keep; k++) if (relBuf[k]! < 1) { chunkActive = true; break; }
    }
    if (fillRel(computedUpTo, lookEnd, keep)) chunkActive = true;
    computedUpTo = lookEnd;

    if (!chunkActive) {
      if (!ringInit) { minRing.fill(1); ringSum = W; ringInit = true; }
      continue;
    }

    const validLen = lookEnd - start;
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
      const g = ringSum * invW;
      const o = (start + i) << 1;
      stereo[o] = stereo[o]! * g;
      stereo[o + 1] = stereo[o + 1]! * g;
    }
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
  const start = startFrame << 1;
  const end = (startFrame + frameCount) << 1;
  let p = 0;
  for (let i = start; i < end; i++) {
    const x = stereo[i]! * gainLin;
    const v = x >= 1 ? 8_388_607 : x <= -1 ? -8_388_608 : Math.round(x * 8_388_607);
    dst[p++] = v & 0xff;
    dst[p++] = (v >> 8) & 0xff;
    dst[p++] = (v >> 16) & 0xff;
  }
  return p;
}

/** Streams a 48 kHz stereo Float32Array scaled by `gainLin` directly to a 24-bit stereo WAV file. */
export async function writeWav24(outPath: string, stereo: Float32Array, gainLin: number): Promise<void> {
  const frames = stereo.length >>> 1;
  const chunkFrames = 16_384;
  const pcmBuf = Buffer.allocUnsafe(chunkFrames * 6);
  const fh = await open(outPath, "w");
  try {
    await fh.write(wavHeader24(frames));
    for (let f = 0; f < frames; f += chunkFrames) {
      const n = Math.min(chunkFrames, frames - f);
      const bytes = encodePcm24(stereo, f, n, gainLin, pcmBuf);
      await fh.write(pcmBuf, 0, bytes);
    }
  } finally {
    await fh.close();
  }
}

/** Writes a silent 48 kHz 24-bit stereo WAV of `frames` samples. */
export async function writeSilentWav24(outPath: string, frames: number): Promise<void> {
  const chunkBytes = 65_532; // multiple of 6
  const zeros = Buffer.alloc(chunkBytes);
  const fh = await open(outPath, "w");
  try {
    await fh.write(wavHeader24(frames));
    let remaining = frames * 6;
    while (remaining > 0) {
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
 * streams directly to 24-bit stereo WAV `outPath` without mutating `src`, and returns exact output loudness & true peak.
 */
export async function masterLimitToWav(
  src: Float32Array,
  gainDb: number,
  limit: number,
  outPath: string,
): Promise<Loudness> {
  const frames = src.length >>> 1;
  if (frames === 0) {
    await writeSilentWav24(outPath, 0);
    return { lufs: -Infinity, truePeak: -Infinity };
  }

  const gainLin = 10 ** (gainDb / 20);
  const limitUnscaled = limit / gainLin;
  const sampleThresh = limitUnscaled / TP_L1;

  const W = Math.max(1, Math.round(0.005 * RATE)); // 5 ms = 240 frames
  const relCoeff = Math.exp(-2.2 / (0.060 * RATE)); // 60 ms release
  const CHUNK = 65_536;

  const reqBuf = new Float32Array(CHUNK + W);
  const relBuf = new Float32Array(CHUNK + W);
  const outChunk = new Float32Array(CHUNK * 2);
  const pcmBuf = Buffer.allocUnsafe(16_384 * 6);
  let deqSize = 1;
  while (deqSize < W + 2) deqSize <<= 1;
  const deqMask = deqSize - 1;
  const deqIdx = new Int32Array(deqSize);
  const deqVal = new Float32Array(deqSize);
  const minRing = new Float32Array(W);

  // Streaming output meters: exact LUFS + exact 4x true peak with 12-frame overlap across chunk boundaries.
  const meter = new LufsMeter(frames);
  const OVERLAP = 12;
  const tpWindow = new Float32Array((CHUNK + OVERLAP) * 2);
  let tpPeak = 0;
  // Since mastering only enters the limiter when peaks approach/exceed `limit`, pre-seeding the skip threshold
  // avoids wasted 4x FIR evaluations on quiet intro chunks; if final tpPeak stays below floor, we never missed a higher peak.
  const tpSkipFloor = limit * 0.85;
  let tpThresh = tpSkipFloor / TP_L1;
  let prevTailLen = 0;

  let relCur = 1;
  let computedUpTo = 0;
  let ringPos = 0, ringSum = 0, ringInit = false;

  const computeRelRange = (fromFrame: number, toFrame: number, dstOffset: number): boolean => {
    const count = toFrame - fromFrame;
    if (count <= 0) return false;

    // Fast pre-scan: if no sample in the FIR neighborhood can exceed `limitUnscaled`, skip all 4x FIR work.
    const scanStart = Math.max(0, fromFrame - 6);
    const scanEnd = Math.min(frames, toFrame + 6);
    let anyCandidate = false;
    for (let i = scanStart << 1, endI = scanEnd << 1; i < endI; i++) {
      const v = src[i]!;
      if (v > sampleThresh || v < -sampleThresh) { anyCandidate = true; break; }
    }

    let anyOver = false;
    if (anyCandidate) {
      reqBuf.fill(1, dstOffset, dstOffset + count);
      for (let ch = 0; ch < 2; ch++) {
        let lastC = fromFrame - 1;
        for (let f = scanStart; f < scanEnd; f++) {
          const v = src[(f << 1) + ch]!;
          if (v > sampleThresh || v < -sampleThresh) {
            let cStart = f - 6;
            if (cStart <= lastC) cStart = lastC + 1;
            if (cStart < fromFrame) cStart = fromFrame;
            let cEnd = f + 5;
            if (cEnd >= toFrame) cEnd = toFrame - 1;
            for (let c = cStart; c <= cEnd; c++) {
              const p = evalTruePeak4x(src, frames, c, ch);
              if (p > limitUnscaled) {
                const g = limitUnscaled / p;
                const idx = dstOffset + (c - fromFrame);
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
    if (!anyOver) {
      for (let k = dstOffset, end = dstOffset + count; k < end; k++) {
        if (relCur < 1) {
          relCur = 1 - (1 - relCur) * relCoeff;
          if (relCur > 0.999999) relCur = 1;
        }
        relBuf[k] = relCur;
      }
      return true;
    }
    for (let k = dstOffset, end = dstOffset + count; k < end; k++) {
      const r = reqBuf[k]!;
      if (r < relCur) relCur = r;
      else if (relCur < 1) {
        relCur = 1 - (1 - relCur) * relCoeff;
        if (relCur > 0.999999) relCur = 1;
      }
      relBuf[k] = relCur;
    }
    return true;
  };

  const fh = await open(outPath, "w");
  try {
    await fh.write(wavHeader24(frames));

    for (let start = 0; start < frames; start += CHUNK) {
      const end = Math.min(frames, start + CHUNK);
      const chunkLen = end - start;
      const lookEnd = Math.min(frames, end + W);
      const keep = computedUpTo - start;
      let chunkActive = ringInit && ringSum < W - 1e-5;
      if (keep > 0) {
        relBuf.copyWithin(0, CHUNK, CHUNK + keep);
        for (let k = 0; k < keep; k++) if (relBuf[k]! < 1) { chunkActive = true; break; }
      }
      if (computeRelRange(computedUpTo, lookEnd, keep)) chunkActive = true;
      computedUpTo = lookEnd;

      let chunkMax = 0;
      if (!chunkActive) {
        if (!ringInit) { minRing.fill(1); ringSum = W; ringInit = true; }
        for (let i = 0, so = start << 1, n = chunkLen << 1; i < n; i++, so++) {
          const y = src[so]! * gainLin;
          outChunk[i] = y;
          const a = y < 0 ? -y : y;
          if (a > chunkMax) chunkMax = a;
        }
      } else {
        const validLen = lookEnd - start;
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
          const so = (start + i) << 1;
          const doff = i << 1;
          const yL = src[so]! * g;
          const yR = src[so + 1]! * g;
          outChunk[doff] = yL;
          outChunk[doff + 1] = yR;
          const aL = yL < 0 ? -yL : yL;
          const aR = yR < 0 ? -yR : yR;
          if (aL > chunkMax) chunkMax = aL;
          if (aR > chunkMax) chunkMax = aR;
        }
      }

      // Update streaming LUFS & 4x true peak on the limited output chunk.
      meter.push(outChunk, chunkLen);
      if (chunkMax > tpPeak) {
        tpPeak = chunkMax;
        if (tpPeak > tpSkipFloor) tpThresh = tpPeak / TP_L1;
      }
      const winFrames = prevTailLen + chunkLen;
      tpWindow.set(outChunk.subarray(0, chunkLen * 2), prevTailLen * 2);
      if (chunkMax > tpThresh || prevTailLen > 0) {
        // Only evaluate centers strictly inside the safe interior (plus edges on first/last chunk).
        const isLast = end === frames;
        const evalMin = prevTailLen > 0 ? 6 : 0;
        const evalMax = isLast ? winFrames - 1 : winFrames - 7;
        for (let ch = 0; ch < 2; ch++) {
          let lastC = evalMin - 1;
          for (let f = 0; f < winFrames; f++) {
            const v = tpWindow[(f << 1) + ch]!;
            if (v > tpThresh || v < -tpThresh) {
              let cStart = f - 6;
              if (cStart <= lastC) cStart = lastC + 1;
              if (cStart < evalMin) cStart = evalMin;
              let cEnd = f + 5;
              if (cEnd > evalMax) cEnd = evalMax;
              for (let c = cStart; c <= cEnd; c++) {
                const p = evalTruePeak4x(tpWindow, winFrames, c, ch);
                if (p > tpPeak) {
                  tpPeak = p;
                  if (tpPeak > tpSkipFloor) tpThresh = tpPeak / TP_L1;
                }
              }
              if (cEnd > lastC) lastC = cEnd;
            }
          }
        }
      }
      prevTailLen = Math.min(OVERLAP, winFrames);
      if (prevTailLen > 0) {
        tpWindow.copyWithin(0, (winFrames - prevTailLen) * 2, winFrames * 2);
      }

      // Stream 24-bit PCM to disk in 16k-frame writes.
      for (let off = 0; off < chunkLen; off += 16_384) {
        const n = Math.min(16_384, chunkLen - off);
        const bytes = encodePcm24(outChunk, off, n, 1, pcmBuf);
        await fh.write(pcmBuf, 0, bytes);
      }
    }
  } finally {
    await fh.close();
  }

  return { lufs: meter.lufs(), truePeak: tpPeak > 0 ? 20 * Math.log10(tpPeak) : -Infinity };
}

/**
 * Fast direct reader for 48 kHz PCM (16/24/32-bit) or IEEE float32 mono/stereo WAV files (including all built-in sounds).
 * Returns `undefined` for non-WAV files or other sample rates/formats so the caller can fall back to FFmpeg.
 */
export async function readWav48kStereo(path: string, maxFrames?: number): Promise<Float32Array | undefined> {
  const buf = await readFile(path);
  if (buf.length < 44 || buf.toString("ascii", 0, 4) !== "RIFF" || buf.toString("ascii", 8, 12) !== "WAVE") return undefined;

  let audioFormat = 0, channels = 0, sampleRate = 0, bitsPerSample = 0;
  let dataOffset = -1, dataSize = 0;
  let off = 12;
  while (off + 8 <= buf.length) {
    const id = buf.toString("ascii", off, off + 4);
    const size = buf.readUInt32LE(off + 4);
    const body = off + 8;
    if (body + size > buf.length) break;
    if (id === "fmt " && size >= 16) {
      audioFormat = buf.readUInt16LE(body);
      channels = buf.readUInt16LE(body + 2);
      sampleRate = buf.readUInt32LE(body + 4);
      bitsPerSample = buf.readUInt16LE(body + 14);
    } else if (id === "data") {
      dataOffset = body;
      dataSize = size;
      break;
    }
    off = body + size + (size & 1);
  }

  if (dataOffset < 0 || sampleRate !== RATE || (channels !== 1 && channels !== 2)) return undefined;
  const isPcm = audioFormat === 1 && (bitsPerSample === 16 || bitsPerSample === 24 || bitsPerSample === 32);
  const isFloat = audioFormat === 3 && bitsPerSample === 32;
  if (!isPcm && !isFloat) return undefined;

  const bytesPerSample = bitsPerSample >> 3;
  const bytesPerFrame = bytesPerSample * channels;
  const totalFrames = Math.floor(dataSize / bytesPerFrame);
  const frames = maxFrames === undefined ? totalFrames : Math.min(totalFrames, maxFrames);
  const out = new Float32Array(frames * 2);

  if (isPcm && bitsPerSample === 24 && channels === 2) {
    const scale = 1 / 8_388_608;
    for (let i = 0, p = dataOffset, end = frames * 2; i < end; i++, p += 3) {
      let v = buf[p]! | (buf[p + 1]! << 8) | (buf[p + 2]! << 16);
      if (v & 0x800000) v |= ~0xffffff;
      out[i] = v * scale;
    }
    return out;
  }

  const readSample = (p: number): number => {
    if (isFloat) return buf.readFloatLE(p);
    if (bitsPerSample === 16) return buf.readInt16LE(p) / 32_768;
    if (bitsPerSample === 24) {
      let v = buf[p]! | (buf[p + 1]! << 8) | (buf[p + 2]! << 16);
      if (v & 0x800000) v |= ~0xffffff;
      return v / 8_388_608;
    }
    return buf.readInt32LE(p) / 2_147_483_648;
  };

  if (channels === 2) {
    for (let i = 0, p = dataOffset, end = frames * 2; i < end; i++, p += bytesPerSample) out[i] = readSample(p);
  } else {
    for (let f = 0, p = dataOffset; f < frames; f++, p += bytesPerSample) {
      const s = readSample(p);
      out[f << 1] = s;
      out[(f << 1) + 1] = s;
    }
  }
  return out;
}

const MAX_ARGUMENT = 100_000;
const KEEP_STDERR = 64 * 1024;

/**
 * Runs FFmpeg and streams raw 48 kHz interleaved float32 stereo PCM (`-f f32le pipe:1`) directly into a
 * pre-allocated `Float32Array(maxFrames * 2)` without intermediate disk files or `Buffer.concat`.
 */
export async function ffmpegToPcm(
  args: string[],
  maxFrames: number,
  options: RunOptions = {},
): Promise<{ pcm: Float32Array; frames: number }> {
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
      return spawnPcm(full.with(graph - 1, opt).with(graph, file), maxFrames, options);
    });
  }
  return spawnPcm(full, maxFrames, options);
}

function spawnPcm(args: string[], maxFrames: number, options: RunOptions): Promise<{ pcm: Float32Array; frames: number }> {
  return new Promise((resolve, reject) => {
    options.signal?.throwIfAborted();
    const pcm = new Float32Array(maxFrames * 2);
    const dst = new Uint8Array(pcm.buffer);
    const maxBytes = dst.byteLength;
    let written = 0;
    let stderr = "";
    let timedOut = false;

    const child = spawn("ffmpeg", args, { stdio: ["ignore", "pipe", "pipe"] });
    child.stdout.on("data", (chunk: Buffer) => {
      if (written >= maxBytes) return;
      const take = Math.min(chunk.length, maxBytes - written);
      dst.set(take === chunk.length ? chunk : chunk.subarray(0, take), written);
      written += take;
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
    child.on("close", (code) => done(() => {
      if (options.signal?.aborted) reject(options.signal.reason);
      else if (timedOut) reject(new FleeceError({ code: "ffmpeg-timeout", severity: "error", where: "ffmpeg", message: `ffmpeg was stopped after ${options.timeoutMs! / 1000} s.`, fix: "Shorten the video, allow more threads or raise timeoutMs." }));
      else if (code !== 0) reject(new FleeceError({ code: "ffmpeg-failed", severity: "error", where: "ffmpeg", message: `ffmpeg failed: ${usefulLine(stderr)}`, fix: "Check that the file named in the message exists and plays, then render again." }));
      else resolve({ pcm, frames: Math.floor(written / 8) });
    }));
  });
}

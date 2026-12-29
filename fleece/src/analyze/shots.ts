import type { Shot } from "../types.ts";
import { readFrames, type Frame, type View } from "./frames.ts";

const WIDTH = 64, HEIGHT = 36;
const ROW_STRIDE = WIDTH * 3;
/** A frame is compared in blocks of this size, each looking for its best match this far away in the other frame. */
const BLOCK = 6, REACH_X = 16, REACH_Y = 6;
const BLOCK_STRIDE = BLOCK * 3;
const BLOCK_BYTES = BLOCK * BLOCK * 3;
const BLOCKS = Math.floor(WIDTH / BLOCK) * Math.floor(HEIGHT / BLOCK);
const SUM_COLS = WIDTH - BLOCK + 1;
const SUM_ROWS = HEIGHT - BLOCK + 1;
const SUM_LEN = SUM_ROWS * SUM_COLS * 3;
/** Scratch row-sums shared across lazy block-sum computations (single-threaded JS). */
const ROW_SUMS = new Int32Array(HEIGHT * SUM_COLS * 3);
/** Colour difference (0 to 255) left after motion is taken out. Fast pans reach 13, cuts between two similar framings start at 14. */
const CUT = 13.5;
/** A cut is one odd frame among its neighbours; fast motion lasts. */
const SPIKE = 2, NEIGHBOURS = 4;
/** Within this many frames the old picture must not be back. If it is, it was a flash. */
const FLASH = 8;
const WINDOW = FLASH + 1 + FLASH;
const SHORTEST_SHOT = 0.2;

export interface ShotOptions { /** Source seconds. */ from?: number; to?: number; signal?: AbortSignal }

interface Sample { t: number; pixels: Buffer; contrast: number; change: number; sums?: Int32Array; sumsReady: boolean }

/** Hard cuts. A flash, a strobe, a whip pan or something rushing past the camera is not a cut. */
export async function detectShots(path: string, options: ShotOptions = {}): Promise<Shot[]> {
  return shotsIn(readFrames(path, { ...SHOT_VIEW, from: options.from, to: options.to, signal: options.signal }));
}

/** What shotsIn wants to see: every frame, tiny. */
export const SHOT_VIEW: View = { width: WIDTH, height: HEIGHT };

export async function shotsIn(frames: AsyncIterable<Frame>): Promise<Shot[]> {
  const shots: Shot[] = [];
  const window: Sample[] = [];
  let start: number | undefined, end = 0, step = 1 / 30;
  const judge = (index: number) => {
    const t = window[index]?.t ?? 0;
    if (start === undefined || t - start < SHORTEST_SHOT || !isCut(window, index)) return;
    shots.push({ start, end: t });
    start = t;
  };

  for await (const { t, pixels } of frames) {
    const previous = window.at(-1);
    if (previous) step = t - previous.t;
    start ??= t;
    end = t;
    const spread = contrast(pixels);
    const recycled = window.length >= WINDOW ? window.shift() : undefined;
    const copy = recycled && recycled.pixels.length === pixels.length ? recycled.pixels : Buffer.allocUnsafe(pixels.length);
    pixels.copy(copy);
    const current: Sample = { t, pixels: copy, contrast: spread, change: 0, sums: recycled?.sums, sumsReady: false };
    if (previous) current.change = difference(previous, current);
    window.push(current);
    judge(window.length - 1 - FLASH);
  }
  for (let left = FLASH; left > 0; left--) judge(window.length - left);
  if (start !== undefined) shots.push({ start, end: end + step });
  return shots;
}

function isCut(window: Sample[], index: number): boolean {
  const at = window[index], before = window[index - 1];
  if (!at || !before || at.change < CUT) return false;
  const around = [...window.slice(Math.max(0, index - NEIGHBOURS), index), ...window.slice(index + 1, index + 1 + NEIGHBOURS)];
  const usual = around.map((s) => s.change).sort((a, b) => a - b)[Math.floor(around.length / 2)] ?? 0;
  if (at.change < SPIKE * usual) return false;
  // Into the flash the picture before it returns later; out of the flash the new picture was there earlier.
  const limit = at.change / 2;
  const alike = (a: Sample, b: Sample) => difference(a, b, limit) < limit;
  return !window.slice(index + 1).some((later) => alike(before, later)) && !window.slice(0, index - 1).some((earlier) => alike(earlier, at));
}

/** How much of frame b cannot be found near the same place in frame a. Dark, flat pictures are judged on their own scale. */
function difference(sampleA: Sample, sampleB: Sample, limit?: number): number {
  const a = sampleA.pixels, b = sampleB.pixels;
  const len = a.length;
  let plain = 0;
  for (let i = 0; i < len; i++) {
    const d = a[i]! - b[i]!;
    plain += d < 0 ? -d : d;
  }
  const gain = Math.min(4, Math.max(1, 40 / Math.max(sampleA.contrast, sampleB.contrast, 1)));
  const scaledPlain = (plain / len) * gain;
  if (scaledPlain < CUT) return scaledPlain;
  const sumsA = blockSums(sampleA), sumsB = blockSums(sampleB);
  const maxTotal = limit === undefined ? Infinity : (limit * BLOCKS) / gain;
  let total = 0, predDx = 0, predDy = 0;
  for (let y = 0; y + BLOCK <= HEIGHT; y += BLOCK) {
    for (let x = 0; x + BLOCK <= WIDTH; x += BLOCK) {
      const minY = y > REACH_Y ? y - REACH_Y : 0;
      const maxY = y + REACH_Y < HEIGHT - BLOCK ? y + REACH_Y : HEIGHT - BLOCK;
      const minX = x > REACH_X ? x - REACH_X : 0;
      const maxX = x + REACH_X < WIDTH - BLOCK ? x + REACH_X : WIDTH - BLOCK;
      // Checking the zero-motion and previous-block offsets first tightens the pruning bound immediately,
      // and per-channel block sums prune candidates by the triangle inequality without changing the exact minimum.
      let bestX = x, bestY = y;
      let best = blockSad(a, b, x, y, x, y, Infinity);
      if ((predDx !== 0 || predDy !== 0) && best > 0) {
        const px = x + predDx, py = y + predDy;
        if (px >= minX && px <= maxX && py >= minY && py <= maxY) {
          const s = blockSad(a, b, px, py, x, y, best);
          if (s < best) { best = s; bestX = px; bestY = py; }
        }
      }
      if (best > 0) {
        const bIdx = (y * SUM_COLS + x) * 3;
        const br = sumsB[bIdx]!, bg = sumsB[bIdx + 1]!, bb = sumsB[bIdx + 2]!;
        for (let ay = minY; ay <= maxY; ay++) {
          let aIdx = (ay * SUM_COLS + minX) * 3;
          for (let ax = minX; ax <= maxX; ax++, aIdx += 3) {
            const dr = sumsA[aIdx]! - br;
            const dg = sumsA[aIdx + 1]! - bg;
            const db = sumsA[aIdx + 2]! - bb;
            if ((dr < 0 ? -dr : dr) + (dg < 0 ? -dg : dg) + (db < 0 ? -db : db) >= best) continue;
            const s = blockSad(a, b, ax, ay, x, y, best);
            if (s < best) {
              best = s; bestX = ax; bestY = ay;
              if (best === 0) break;
            }
          }
          if (best === 0) break;
        }
      }
      predDx = bestX - x;
      predDy = bestY - y;
      total += best / BLOCK_BYTES;
      if (total >= maxTotal) return (total / BLOCKS) * gain;
    }
  }
  return (total / BLOCKS) * gain;
}

function blockSad(a: Buffer, b: Buffer, ax: number, ay: number, x: number, y: number, limit: number): number {
  let sum = 0;
  let p = (ay * WIDTH + ax) * 3;
  let q = (y * WIDTH + x) * 3;
  for (let row = 0; row < BLOCK; row++) {
    for (let i = 0; i < BLOCK_STRIDE; i++) {
      const d = a[p + i]! - b[q + i]!;
      sum += d < 0 ? -d : d;
    }
    if (sum >= limit) return sum;
    p += ROW_STRIDE;
    q += ROW_STRIDE;
  }
  return sum;
}

/** Lazy 6×6 per-channel block sums for Successive Elimination (exact lower bound on block SAD). */
function blockSums(sample: Sample): Int32Array {
  if (sample.sumsReady && sample.sums) return sample.sums;
  const out = sample.sums ?? (sample.sums = new Int32Array(SUM_LEN));
  const pixels = sample.pixels;
  for (let y = 0; y < HEIGHT; y++) {
    const rowBase = y * ROW_STRIDE;
    let r = 0, g = 0, b = 0;
    for (let x = 0; x < BLOCK; x++) {
      const p = rowBase + x * 3;
      r += pixels[p]!; g += pixels[p + 1]!; b += pixels[p + 2]!;
    }
    let dst = y * SUM_COLS * 3;
    ROW_SUMS[dst] = r; ROW_SUMS[dst + 1] = g; ROW_SUMS[dst + 2] = b;
    for (let x = 1; x < SUM_COLS; x++) {
      const leave = rowBase + (x - 1) * 3, enter = rowBase + (x + BLOCK - 1) * 3;
      r += pixels[enter]! - pixels[leave]!;
      g += pixels[enter + 1]! - pixels[leave + 1]!;
      b += pixels[enter + 2]! - pixels[leave + 2]!;
      dst += 3;
      ROW_SUMS[dst] = r; ROW_SUMS[dst + 1] = g; ROW_SUMS[dst + 2] = b;
    }
  }
  const stride = SUM_COLS * 3;
  for (let x = 0; x < SUM_COLS; x++) {
    const col = x * 3;
    let r = 0, g = 0, b = 0;
    for (let y = 0; y < BLOCK; y++) {
      const p = y * stride + col;
      r += ROW_SUMS[p]!; g += ROW_SUMS[p + 1]!; b += ROW_SUMS[p + 2]!;
    }
    let dst = col;
    out[dst] = r; out[dst + 1] = g; out[dst + 2] = b;
    for (let y = 1; y < SUM_ROWS; y++) {
      const leave = (y - 1) * stride + col, enter = (y + BLOCK - 1) * stride + col;
      r += ROW_SUMS[enter]! - ROW_SUMS[leave]!;
      g += ROW_SUMS[enter + 1]! - ROW_SUMS[leave + 1]!;
      b += ROW_SUMS[enter + 2]! - ROW_SUMS[leave + 2]!;
      dst += stride;
      out[dst] = r; out[dst + 1] = g; out[dst + 2] = b;
    }
  }
  sample.sumsReady = true;
  return out;
}

/** Average distance from the average brightness. */
function contrast(pixels: Buffer): number {
  const len = pixels.length;
  let sum = 0;
  for (let i = 0; i < len; i++) sum += pixels[i]!;
  const mean = sum / len;
  let spread = 0;
  for (let i = 0; i < len; i++) {
    const d = pixels[i]! - mean;
    spread += d < 0 ? -d : d;
  }
  return spread / len;
}

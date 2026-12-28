import type { Shot } from "../types.ts";
import { readFrames, type Frame, type View } from "./frames.ts";

const WIDTH = 64, HEIGHT = 36;
/** A frame is compared in blocks of this size, each looking for its best match this far away in the other frame. */
const BLOCK = 6, REACH_X = 16, REACH_Y = 6;
/** Colour difference (0 to 255) left after motion is taken out. Fast pans reach 13, cuts between two similar framings start at 14. */
const CUT = 13.5;
/** A cut is one odd frame among its neighbours; fast motion lasts. */
const SPIKE = 2, NEIGHBOURS = 4;
/** Within this many frames the old picture must not be back. If it is, it was a flash. */
const FLASH = 8;
const SHORTEST_SHOT = 0.2;

export interface ShotOptions { /** Source seconds. */ from?: number; to?: number; signal?: AbortSignal }

interface Sample { t: number; pixels: Buffer; change: number }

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
    window.push({ t, pixels: Buffer.from(pixels), change: previous ? difference(previous.pixels, pixels) : 0 });
    if (window.length > FLASH + 1 + FLASH) window.shift();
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
  const alike = (a: Sample, b: Sample) => difference(a.pixels, b.pixels) < at.change / 2;
  return !window.slice(index + 1).some((later) => alike(before, later)) && !window.slice(0, index - 1).some((earlier) => alike(earlier, at));
}

/** How much of frame b cannot be found near the same place in frame a. Dark, flat pictures are judged on their own scale. */
function difference(a: Buffer, b: Buffer): number {
  let plain = 0;
  for (let i = 0; i < a.length; i++) plain += Math.abs((a[i] ?? 0) - (b[i] ?? 0));
  const gain = Math.min(4, Math.max(1, 40 / Math.max(contrast(a), contrast(b), 1)));
  if ((plain / a.length) * gain < CUT) return (plain / a.length) * gain;
  let total = 0, blocks = 0;
  for (let y = 0; y + BLOCK <= HEIGHT; y += BLOCK) {
    for (let x = 0; x + BLOCK <= WIDTH; x += BLOCK, blocks++) total += bestMatch(a, b, x, y);
  }
  return (total / blocks) * gain;
}

function bestMatch(a: Buffer, b: Buffer, x: number, y: number): number {
  let best = Infinity;
  for (let ay = Math.max(0, y - REACH_Y); ay <= Math.min(HEIGHT - BLOCK, y + REACH_Y); ay++) {
    for (let ax = Math.max(0, x - REACH_X); ax <= Math.min(WIDTH - BLOCK, x + REACH_X); ax++) {
      let sum = 0;
      for (let row = 0; row < BLOCK && sum < best; row++) {
        const p = ((ay + row) * WIDTH + ax) * 3, q = ((y + row) * WIDTH + x) * 3;
        for (let i = 0; i < BLOCK * 3; i++) sum += Math.abs((a[p + i] ?? 0) - (b[q + i] ?? 0));
      }
      if (sum < best) best = sum;
    }
  }
  return best / (BLOCK * BLOCK * 3);
}

/** Average distance from the average brightness. */
function contrast(pixels: Buffer): number {
  let sum = 0;
  for (const value of pixels) sum += value;
  const mean = sum / pixels.length;
  let spread = 0;
  for (const value of pixels) spread += Math.abs(value - mean);
  return spread / pixels.length;
}

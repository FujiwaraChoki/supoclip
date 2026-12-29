import assert from "node:assert/strict";
import { test } from "node:test";
import type { Frame } from "../../../src/analyze/frames.ts";
import { shotsIn } from "../../../src/analyze/shots.ts";
import type { Shot } from "../../../src/types.ts";

const W = 64, H = 36, FPS = 30;
const BLOCK = 6, REACH_X = 16, REACH_Y = 6, CUT = 13.5, SPIKE = 2, NEIGHBOURS = 4, FLASH = 8, SHORTEST_SHOT = 0.2;

/** Verbatim brute-force reference implementation of shotsIn for exact parity checks. */
async function referenceShotsIn(frames: AsyncIterable<Frame>): Promise<Shot[]> {
  const shots: Shot[] = [];
  const window: { t: number; pixels: Buffer; change: number }[] = [];
  let start: number | undefined, end = 0, step = 1 / 30;
  const refContrast = (pixels: Buffer): number => {
    let sum = 0;
    for (const value of pixels) sum += value;
    const mean = sum / pixels.length;
    let spread = 0;
    for (const value of pixels) spread += Math.abs(value - mean);
    return spread / pixels.length;
  };
  const refBestMatch = (a: Buffer, b: Buffer, x: number, y: number): number => {
    let best = Infinity;
    for (let ay = Math.max(0, y - REACH_Y); ay <= Math.min(H - BLOCK, y + REACH_Y); ay++) {
      for (let ax = Math.max(0, x - REACH_X); ax <= Math.min(W - BLOCK, x + REACH_X); ax++) {
        let sum = 0;
        for (let row = 0; row < BLOCK && sum < best; row++) {
          const p = ((ay + row) * W + ax) * 3, q = ((y + row) * W + x) * 3;
          for (let i = 0; i < BLOCK * 3; i++) sum += Math.abs((a[p + i] ?? 0) - (b[q + i] ?? 0));
        }
        if (sum < best) best = sum;
      }
    }
    return best / (BLOCK * BLOCK * 3);
  };
  const refDiff = (a: Buffer, b: Buffer): number => {
    let plain = 0;
    for (let i = 0; i < a.length; i++) plain += Math.abs((a[i] ?? 0) - (b[i] ?? 0));
    const gain = Math.min(4, Math.max(1, 40 / Math.max(refContrast(a), refContrast(b), 1)));
    if ((plain / a.length) * gain < CUT) return (plain / a.length) * gain;
    let total = 0, blocks = 0;
    for (let y = 0; y + BLOCK <= H; y += BLOCK) {
      for (let x = 0; x + BLOCK <= W; x += BLOCK, blocks++) total += refBestMatch(a, b, x, y);
    }
    return (total / blocks) * gain;
  };
  const judge = (index: number) => {
    const t = window[index]?.t ?? 0;
    if (start === undefined || t - start < SHORTEST_SHOT) return;
    const at = window[index], before = window[index - 1];
    if (!at || !before || at.change < CUT) return;
    const around = [...window.slice(Math.max(0, index - NEIGHBOURS), index), ...window.slice(index + 1, index + 1 + NEIGHBOURS)];
    const usual = around.map((s) => s.change).sort((a, b) => a - b)[Math.floor(around.length / 2)] ?? 0;
    if (at.change < SPIKE * usual) return;
    const alike = (a: { pixels: Buffer }, b: { pixels: Buffer }) => refDiff(a.pixels, b.pixels) < at.change / 2;
    if (window.slice(index + 1).some((later) => alike(before, later)) || window.slice(0, index - 1).some((earlier) => alike(earlier, at))) return;
    shots.push({ start, end: t });
    start = t;
  };
  for await (const { t, pixels } of frames) {
    const previous = window.at(-1);
    if (previous) step = t - previous.t;
    start ??= t;
    end = t;
    window.push({ t, pixels: Buffer.from(pixels), change: previous ? refDiff(previous.pixels, pixels) : 0 });
    if (window.length > FLASH + 1 + FLASH) window.shift();
    judge(window.length - 1 - FLASH);
  }
  for (let left = FLASH; left > 0; left--) judge(window.length - left);
  if (start !== undefined) shots.push({ start, end: end + step });
  return shots;
}

function scene(seed: number, panX = 0, panY = 0, light = 1, ball?: number): Buffer {
  const buf = Buffer.alloc(W * H * 3);
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = (y * W + x) * 3;
      const sx = x + panX, sy = y + panY;
      const wave = (k: number) => 127 + 60 * Math.sin((sx + seed * 41) / (3.5 + k * 2) + k) + 60 * Math.cos((sy * (1 + (seed % 3)) + seed * 17) / (2.8 + k * 1.6) + seed);
      const rgb = ball !== undefined && Math.hypot(x - ball, y - 18) < 13 ? [235, 60, 40] : [wave(1), wave(2 + (seed % 2)), wave(3)];
      buf[i] = Math.min(255, Math.max(0, Math.round(rgb[0]! * light)));
      buf[i + 1] = Math.min(255, Math.max(0, Math.round(rgb[1]! * light)));
      buf[i + 2] = Math.min(255, Math.max(0, Math.round(rgb[2]! * light)));
    }
  }
  return buf;
}

async function* stream(frames: Buffer[]): AsyncGenerator<Frame> {
  // Reuse one backing buffer to verify shotsIn copies frames safely into its sliding window.
  const shared = Buffer.alloc(W * H * 3);
  for (let i = 0; i < frames.length; i++) {
    frames[i]!.copy(shared);
    yield { t: i / FPS, pixels: shared, picture: { width: W, height: H } };
  }
}

test("shotsIn matches the brute-force reference exactly across cuts, pans, flashes, dark scenes and short shots", async () => {
  const sequences: [string, Buffer[], number[]][] = [
    ["pan-cuts", Array.from({ length: 90 }, (_, n) => scene(n < 25 ? 1 : n < 61 ? 2 : 5, n * 2.5)), [0, 25, 61]],
    ["flash", Array.from({ length: 60 }, (_, n) => (n === 20 || n === 40 || n === 41 ? Buffer.alloc(W * H * 3, 250) : scene(1))), [0]],
    ["flash-cut", Array.from({ length: 60 }, (_, n) => (n === 30 || n === 31 ? Buffer.alloc(W * H * 3, 250) : scene(n < 32 ? 1 : 4))), [0, 30]],
    ["strobe", Array.from({ length: 60 }, (_, n) => scene(1, 0, 0, n > 15 && n % 4 < 2 ? 1.8 : 0.7)), [0]],
    ["whip", Array.from({ length: 60 }, (_, n) => scene(2, 168 / (1 + Math.exp(-(n - 30) / 3)))), [0]],
    ["ball", Array.from({ length: 60 }, (_, n) => scene(3, 0, 0, 1, (n % 30) * 5.6 - 16)), [0]],
    ["dark-cut", Array.from({ length: 60 }, (_, n) => scene(n < 30 ? 1 : 4, 0, 0, 0.15)), [0, 30]],
    ["short-shot", Array.from({ length: 70 }, (_, n) => scene(n < 20 ? 1 : n < 23 ? 2 : n < 45 ? 3 : 4)), [0, 20, 45]],
  ];

  for (const [name, frames, expectedStarts] of sequences) {
    const [got, ref] = await Promise.all([shotsIn(stream(frames)), referenceShotsIn(stream(frames))]);
    assert.deepEqual(got, ref, `${name}: exact parity with brute-force reference`);
    assert.deepEqual(got.map((s) => Math.round(s.start * FPS)), expectedStarts, `${name}: expected starts`);
  }
});

test("shotsIn matches the brute-force reference on deterministic noisy multi-shot frames", async () => {
  // Deterministic LCG noise added over drifting scenes exercises SEA bounds on near-threshold blocks.
  let rng = 0x12345678;
  const next = () => { rng = (Math.imul(rng, 1664525) + 1013904223) >>> 0; return (rng >>> 24) - 128; };
  const frames = Array.from({ length: 120 }, (_, n) => {
    const base = scene(n < 35 ? 1 : n < 78 ? 3 : 7, n * 1.7, n * 0.4);
    for (let i = 0; i < base.length; i++) base[i] = Math.min(255, Math.max(0, base[i]! + (next() >> 3)));
    return base;
  });
  const [got, ref] = await Promise.all([shotsIn(stream(frames)), referenceShotsIn(stream(frames))]);
  assert.deepEqual(got, ref);
  assert.deepEqual(got.map((s) => Math.round(s.start * FPS)), [0, 35, 78]);
});

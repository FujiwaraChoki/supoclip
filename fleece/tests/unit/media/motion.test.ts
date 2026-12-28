import assert from "node:assert/strict";
import { test } from "node:test";
import { expression, focusTrack, punchTrack, sample } from "../../../src/media/motion.ts";
import type { Track } from "../../../src/media/motion.ts";
import type { FocusKey } from "../../../src/types.ts";

const x = (key: FocusKey) => key.x;
const key = (t: number, at: number, ease?: FocusKey["ease"]): FocusKey => ({ t, x: at, y: 0.5, ease });

/** Evaluates FFmpeg's expression language far enough to compare with sample(). */
function evaluate(source: string, frame: number): number {
  const memory: number[] = [];
  const scope = {
    n: frame,
    clip: (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v)),
    lt: (a: number, b: number) => a < b,
    st: (i: number, v: number) => (memory[i] = v),
    ld: (i: number) => memory[i]!,
  };
  const js = source.replace(/\bif\(/g, "_if(");
  return new Function(...Object.keys(scope), "_if", `return ${js}`)(...Object.values(scope), (c: boolean, a: number, b: number) => (c ? a : b)) as number;
}

test("a cut jumps on the frame its shot starts and holds until then", () => {
  const track = focusTrack([key(2, 0.2), key(3, 0.7, "cut")], 2, 30, x);
  assert.equal(sample(track, 29), 0.2);
  assert.equal(sample(track, 30), 0.7);
  assert.equal(sample(track, 500), 0.7);
});

test("two smooth keys ease in and out and arrive on time", () => {
  const track = focusTrack([key(0, 0), key(1, 1)], 0, 30, x);
  assert.equal(sample(track, 0), 0);
  assert.ok(Math.abs(sample(track, 15) - 0.5) < 1e-9);
  assert.ok(sample(track, 1) < 0.01, "starts slowly");
  assert.equal(sample(track, 30), 1);
});

test("a run of smooth keys keeps moving through the middle keys and never overshoots", () => {
  const track = focusTrack([key(0, 0), key(1, 0.3, "smooth"), key(2, 0.6, "smooth"), key(3, 0.6, "smooth"), key(4, 0.2, "smooth")], 0, 30, x);
  const values = Array.from({ length: 121 }, (_, f) => sample(track, f));
  const step = values.slice(1).map((v, i) => v - values[i]!);
  assert.ok(step[29]! > 0.005 && step[30]! > 0.005, "no stop at the second key");
  assert.ok(Math.max(...values) <= 0.6 + 1e-12);
  assert.ok(Math.max(...step.slice(1).map((s, i) => Math.abs(s - step[i]!))) < 0.003, "no sudden change of speed");
});

test("several keys on one frame, keys out of the clip and a single key do not break a track", () => {
  const same = focusTrack([key(0, 0.1), key(0.001, 0.2), key(0.002, 0.3, "smooth"), key(1, 0.4, "cut")], 0, 30, x);
  assert.equal(sample(same, 0), 0.3);
  assert.equal(sample(same, 30), 0.4);
  assert.equal(sample(focusTrack([key(5, 0.4)], 5, 30, x), 100), 0.4);
  for (let f = 0; f < 60; f++) assert.ok(Number.isFinite(sample(same, f)));
});

test("a punch is in within three frames, holds, eases out and leaves nothing behind", () => {
  const track = punchTrack([{ at: 1, amount: 0.1, hold: 0.2 }], 0, 90, 30);
  assert.equal(sample(track, 28), 1);
  assert.ok(sample(track, 30) > 1.05);
  assert.ok(Math.abs(sample(track, 33) - 1.1) < 1e-9);
  assert.equal(sample(track, 60), 1);
});

test("punches that overlap join up without a jump", () => {
  const track = punchTrack([{ at: 1.3, amount: 0.05, hold: 0 }, { at: 1, amount: 0.2, hold: 0.1 }, { at: 1.3, amount: 0.05, hold: 0 }], 0, 90, 30);
  const values = Array.from({ length: 90 }, (_, f) => sample(track, f));
  assert.ok(Math.max(...values.slice(1).map((v, i) => Math.abs(v - values[i]!))) < 0.16);
  assert.equal(values[89], 1);
});

test("a punch that began in the clip before continues into this one", () => {
  const track = punchTrack([{ at: 1, amount: 0.1, hold: 0.5 }], 1.2, 60, 30);
  assert.ok(Math.abs(sample(track, 0) - 1.1) < 1e-9);
  assert.equal(sample(track, 40), 1);
});

test("the FFmpeg expression of a track gives the numbers Node works with", () => {
  const tracks: Track[] = [
    focusTrack(Array.from({ length: 60 }, (_, i) => key(i / 10, (i * 7 % 10) / 10, i % 4 ? "smooth" : "cut")), 0, 30, x),
    punchTrack([{ at: 0, amount: 0.1, hold: 0 }, { at: 0.2, amount: 0.2, hold: 1 }, { at: 4, amount: 0.08, hold: 0.2 }], 0, 180, 30),
  ];
  for (const track of tracks) {
    const text = expression(track, "n");
    for (let f = 0; f < 180; f++) assert.ok(Math.abs(evaluate(text, f) - sample(track, f)) < 1e-6, `frame ${f}`);
    let depth = 0, deepest = 0;
    for (const c of text) deepest = Math.max(deepest, (depth += c === "(" ? 1 : c === ")" ? -1 : 0));
    assert.ok(deepest < 40, "stays far from the parser's limit of 100");
  }
});

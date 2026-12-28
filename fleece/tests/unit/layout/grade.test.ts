import assert from "node:assert/strict";
import { test } from "node:test";
import { gradeShots } from "../../../src/layout/index.ts";
import type { FaceSample } from "../../../src/types.ts";

const seen = (from: number, to: number, low: number, mid: number, high: number): FaceSample[] =>
  Array.from({ length: Math.round((to - from) * 5) }, (_, i) => ({ t: from + i / 5, faces: [], light: { low, mid, high } }));

test("a dull picture gets its range, a good one is left nearly alone, and nothing is pushed too far", () => {
  const [dull] = gradeShots([{ start: 0, end: 4 }], seen(0, 4, 0.06, 0.25, 0.75));
  assert.ok(dull!.stretch > 1.1 && dull!.gamma > 1 && dull!.black > 0, JSON.stringify(dull));
  const [good] = gradeShots([{ start: 0, end: 4 }], seen(0, 4, 0.02, 0.4, 0.97));
  assert.deepEqual([good!.black, good!.stretch, good!.gamma], [0, 1, 1]);
  const [night] = gradeShots([{ start: 0, end: 4 }], seen(0, 4, 0, 0.03, 0.3));
  assert.ok(night!.stretch <= 1.33 && night!.gamma <= 1.2 + 1e-9, "night stays night");
});

test("shots of one camera are one correction, another camera has its own, and black frames have none", () => {
  const samples = [...seen(0, 2, 0.06, 0.25, 0.75), ...seen(2, 4, 0.061, 0.251, 0.751), ...seen(4, 6, 0.02, 0.4, 0.97), ...seen(6, 7, 0, 0, 0.01)];
  const grades = gradeShots([{ start: 0, end: 2 }, { start: 2, end: 4 }, { start: 4, end: 6 }, { start: 6, end: 7 }], samples);
  assert.deepEqual(grades.map((g) => [g.start, g.end]), [[0, 4], [4, 6]]);
  assert.deepEqual(gradeShots([{ start: 0, end: 2 }], [{ t: 1, faces: [] }]), [], "without a measurement nothing is touched");
});

test("a flare over the whole picture goes, light things on a good picture stay", () => {
  const [hazy] = gradeShots([{ start: 0, end: 4 }], seen(0, 4, 0.25, 0.6, 0.97));
  assert.ok(hazy!.black > 0.15 && hazy!.gamma < 1 && hazy!.stretch > 1.1, JSON.stringify(hazy));
  const [snow] = gradeShots([{ start: 0, end: 4 }], seen(0, 4, 0.08, 0.7, 0.97));
  assert.ok(snow!.black <= 0.1 && snow!.gamma >= 1);
});

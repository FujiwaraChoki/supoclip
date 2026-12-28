import assert from "node:assert/strict";
import { test } from "node:test";
import { distinctCues, joinContinuous, tempo } from "../../../src/audio/mix.ts";
import type { ResolvedClip } from "../../../src/types.ts";

const clip = (from: number, to: number, start: number, extra: Partial<ResolvedClip> = {}): ResolvedClip =>
  ({ source: "main", path: "a.mp4", from, to, speed: 1, start, end: start + to - from, layout: "fill", focus: [], focus2: [], volume: 1, ...extra });

test("clips that go on in the source are one take, everything else is a cut", () => {
  const takes = joinContinuous([
    clip(5, 7, 0), clip(7.005, 9, 2, { layout: "split" }), // the sentence goes on in another layout
    clip(9.5, 10, 4), // half a second left out
    clip(10, 11, 4.5, { volume: 0.5 }), clip(11, 12, 5.5, { path: "b.mp4", volume: 0.5 }),
  ], 1 / 60);
  assert.deepEqual(takes.map((t) => [t.from, t.start, t.end]), [[5, 0, 3.995], [9.5, 4, 4.5], [10, 4.5, 5.5], [11, 5.5, 6.5]]);
});

test("small rounding errors do not add up inside a take", () => {
  const clips = Array.from({ length: 10 }, (_, i) => clip(i * 1.01, i * 1.01 + 1, i));
  assert.ok(joinContinuous(clips, 1 / 60).length > 1);
});

test("speeds outside one atempo's good range are chained", () => {
  assert.equal(tempo(1), "");
  assert.equal(tempo(1.5), ",atempo=1.5");
  assert.equal(tempo(5), ",atempo=2,atempo=2,atempo=1.25");
  assert.equal(tempo(0.25), ",atempo=0.5,atempo=0.5");
});

test("doubled cues become one, the loudest; cues outside the video are dropped", () => {
  const cues = distinctCues([
    { sound: "pop", at: 1, volume: 0.3 }, { sound: "pop", at: 1.004, volume: 0.6 }, { sound: "tick", at: 1, volume: 0.5 },
    { sound: "pop", at: 1.2, volume: 0.3 }, { sound: "pop", at: 9, volume: 1 }, { sound: "ding", at: 2, volume: 0 },
  ], 5);
  assert.deepEqual(cues, [{ sound: "tick", at: 1, volume: 0.5 }, { sound: "pop", at: 1, volume: 0.6 }, { sound: "pop", at: 1.2, volume: 0.3 }]);
});

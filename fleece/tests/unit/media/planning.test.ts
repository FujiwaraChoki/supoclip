import assert from "node:assert/strict";
import { test } from "node:test";
import { groupPlanningSamples } from "../../../src/media/render.ts";

const hd30 = { frameWidth: 1920, frameHeight: 1080, fps: 30, noIndex: false, still: false };
const hd60 = { frameWidth: 1920, frameHeight: 1080, fps: 60, noIndex: false, still: false };
const uhd30 = { frameWidth: 3840, frameHeight: 2160, fps: 30, noIndex: false, still: false };
const noIndex = { frameWidth: 1920, frameHeight: 1080, fps: 30, noIndex: true, still: false };
const frames = (...seconds: number[]) => seconds.map((s) => Math.round(s * 30));

test("samples inside the same GOP always share one decoder, even with wide gaps or 4K", () => {
  // 8.33 s GOP (x264 default -g 250): samples 3.75 s apart inside the same GOP stay grouped.
  const kfs = [0, 8.333, 16.667, 25];
  const groups = groupPlanningSamples(frames(1.875, 5.625, 9.375, 13.125, 16.875, 20.625, 24.375), 0, hd30, 30, kfs);
  assert.deepEqual(groups, [
    frames(1.875, 5.625),
    frames(9.375, 13.125),
    frames(16.875, 20.625, 24.375),
  ]);

  // Same rule holds for 4K with 5 s GOPs (with non-zero clip.from offset): same-GOP samples stay grouped.
  const kfs4k = [10, 15, 20, 25];
  const groups4k = groupPlanningSamples(frames(0.9, 2.8, 4.7, 6.6, 8.4, 11.2), 10, uhd30, 30, kfs4k);
  assert.deepEqual(groups4k, [
    frames(0.9, 2.8, 4.7),
    frames(6.6, 8.4),
    frames(11.2),
  ]);
});

test("short GOP (-g 30) and 60 fps sources seek across keyframes instead of decoding empty gaps", () => {
  const kfs1s = Array.from({ length: 61 }, (_, i) => i);
  // 60 s clip, 2.5 s spacing: every jump crosses keyframes with >17 skipped frames -> separate seeks.
  assert.equal(groupPlanningSamples(frames(1.25, 3.75, 6.25, 8.75), 0, hd30, 30, kfs1s).length, 4);

  // 14 s clip, 1.0 s spacing at 0.5, 1.5, 2.5: only 15 frames wasted per jump (<= 17.4 break-even) -> 1 take.
  assert.equal(groupPlanningSamples(frames(0.5, 1.5, 2.5, 3.5), 0, hd30, 30, kfs1s).length, 1);

  // Same 1.0 s spacing at 60 fps wastes 30 source frames per jump (> 17.4 break-even) -> seeks every time.
  assert.equal(groupPlanningSamples(frames(0.5, 1.5, 2.5, 3.5), 0, hd60, 30, kfs1s).length, 4);
});

test("missing keyframe index falls back conservatively; unindexed streams respect lead threshold", () => {
  assert.equal(groupPlanningSamples(frames(0.5, 0.8, 3.0), 0, hd30, 30, undefined).length, 2);
  assert.equal(groupPlanningSamples(frames(0.5, 0.8, 3.0), 0, uhd30, 30, undefined).length, 3);
  assert.deepEqual(
    groupPlanningSamples(frames(1, 3.5, 10), 0, noIndex, 30, undefined).map((g) => g.length),
    [2, 1],
  );
  assert.deepEqual(groupPlanningSamples([], 0, hd30, 30, [0]), []);
});

test("samples at or past the last video packet continue the previous group instead of seeking past EOF", () => {
  const kfs1s = Array.from({ length: 30 }, (_, i) => i);
  // 30 s audio with picture ending at 29.167 s: 29.375 s stays in 28.125 s's group so tpad holds the last frame.
  const groups = groupPlanningSamples(frames(25.625, 28.125, 29.375), 0, hd30, 30, kfs1s, 29.167);
  assert.deepEqual(groups, [frames(25.625), frames(28.125, 29.375)]);
});

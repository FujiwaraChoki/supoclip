import assert from "node:assert/strict";
import { test } from "node:test";
import { groupSamplesByKeyframes } from "../../../src/media/render.ts";

const hd30 = { frameWidth: 1920, frameHeight: 1080, fps: 30, noIndex: false, still: false };
const hd60 = { frameWidth: 1920, frameHeight: 1080, fps: 60, noIndex: false, still: false };
const uhd30 = { frameWidth: 3840, frameHeight: 2160, fps: 30, noIndex: false, still: false };
const noIndex = { frameWidth: 1920, frameHeight: 1080, fps: 30, noIndex: true, still: false };
const at = (...times: number[]) => times.map((sourceTime) => ({ sourceTime }));

test("samples inside the same GOP always share one decoder, even with wide gaps or 4K", () => {
  // 8.33 s GOP (x264 default -g 250): samples 3.75 s apart inside the same GOP stay grouped.
  const kfs = [0, 8.333, 16.667, 25];
  const takes = groupSamplesByKeyframes(at(1.875, 5.625, 9.375, 13.125, 16.875, 20.625, 24.375), hd30, 30, kfs);
  assert.deepEqual(takes.map((t) => t.samples.map((s) => s.sourceTime)), [
    [1.875, 5.625],
    [9.375, 13.125],
    [16.875, 20.625, 24.375],
  ]);

  // Same rule holds for 4K with 5 s GOPs: same-GOP samples share a decoder, across-GOP skips the tail.
  const kfs4k = [0, 5, 10, 15];
  const takes4k = groupSamplesByKeyframes(at(0.9, 2.8, 4.7, 6.6, 8.4, 11.2), uhd30, 30, kfs4k);
  assert.deepEqual(takes4k.map((t) => t.samples.map((s) => s.sourceTime)), [
    [0.9, 2.8, 4.7],
    [6.6, 8.4],
    [11.2],
  ]);
});

test("short GOP (-g 30) and 60 fps sources seek across keyframes instead of decoding empty gaps", () => {
  const kfs1s = Array.from({ length: 61 }, (_, i) => i);
  // 60 s clip, 2.5 s spacing: every jump crosses keyframes with >17 skipped frames -> separate seeks.
  const sparse = groupSamplesByKeyframes(at(1.25, 3.75, 6.25, 8.75), hd30, 30, kfs1s);
  assert.equal(sparse.length, 4);

  // 14 s clip, 1.0 s spacing at 0.5, 1.5, 2.5: only 15 frames wasted per jump (<= 17.4 break-even) -> 1 take.
  const dense = groupSamplesByKeyframes(at(0.5, 1.5, 2.5, 3.5), hd30, 30, kfs1s);
  assert.equal(dense.length, 1);

  // Same 1.0 s spacing at 60 fps wastes 30 source frames per jump (> 17.4 break-even) -> seeks every time.
  const highFps = groupSamplesByKeyframes(at(0.5, 1.5, 2.5, 3.5), hd60, 30, kfs1s);
  assert.equal(highFps.length, 4);
});

test("missing keyframe index falls back conservatively; unindexed streams respect lead threshold", () => {
  // Without keyframes, only very close samples stay together so unknown short-GOP streams do not regress.
  assert.equal(groupSamplesByKeyframes(at(0.5, 0.8, 3.0), hd30, 30, undefined).length, 2);
  assert.equal(groupSamplesByKeyframes(at(0.5, 0.8, 3.0), uhd30, 30, undefined).length, 3);
  // Unindexed streams pay a 10 s seek lead, so gaps up to 3 s stay in one take.
  assert.deepEqual(
    groupSamplesByKeyframes(at(1, 3.5, 10), noIndex, 30, undefined).map((t) => t.samples.length),
    [2, 1],
  );
  assert.deepEqual(groupSamplesByKeyframes([], hd30, 30, [0]), []);
});

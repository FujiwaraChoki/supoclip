import assert from "node:assert/strict";
import { test } from "node:test";
import { cutBands } from "../../../src/capture/bands.ts";
import { cutPieces, type Film } from "../../../src/capture/overlay.ts";
import { momentsToInspect } from "../../../src/capture/stills.ts";

const film = (frames: number, layers: [number, number][], fps = 30): Film => ({
  width: 1080, height: 1920, scale: 1, fps, frames,
  layers: layers.map(([start, end], i) => ({ id: `s${i}`, kind: "scene", start, end })),
});
const cut = (...args: Parameters<typeof film>): string => cutPieces(film(...args)).map(({ from, to }) => `${from}-${to}`).join(" ");

test("only frames with a layer are drawn; touching and overlapping layers share pieces", () => {
  assert.equal(cut(300, []), "");
  assert.equal(cut(300, [[1, 2], [1.5, 2.5], [5, 5.5]]), "30-76 150-166");
  assert.equal(cut(300, [[2, 3], [1, 2]]), "30-91");
});

test("layers outside the video, or shorter than a frame, do no harm", () => {
  assert.equal(cut(60, [[-1, 0.1], [1.9, 9], [20, 30]]), "0-4 57-60");
  assert.equal(cut(60, [[0.51, 0.52]]), "");
  assert.equal(cut(0, [[0, 1]]), "");
});

test("a time that is a hair off a frame still counts as that frame", () => {
  assert.equal(cut(60, [[1 / 3 + 1e-9, 0.5]]), "10-16");
  assert.equal(cut(100, [[0.1001, 1]], 29.97), "3-30");
});

test("long stretches are cut the same way whatever comes later", () => {
  assert.equal(cut(300, [[0, 10]]), "0-90 90-180 180-270 270-300");
  assert.equal(cut(200, [[0, 10]]), "0-90 90-180 180-200");
});

test("pieces with repeats count drawn frames and never split inside a repeat run", () => {
  const repeat = new Uint8Array(300).fill(1);
  for (let f = 0; f < 300; f += 30) repeat[f] = 0;
  // Only 10 drawn frames over 300 frames -> stays in a single piece.
  const narrow = new Uint8Array(300).fill(1);
  assert.deepEqual(cutPieces(film(300, [[0, 10]]), narrow, repeat), [{ from: 0, to: 300, narrow: true }]);
  // With a tight narrowLimit of 3 drawn frames, cuts land strictly on repeat === 0 frames.
  const pieces = cutPieces(film(300, [[0, 10]]), narrow, repeat, 3);
  assert.deepEqual(pieces.map(({ from, to }) => `${from}-${to}`), ["0-90", "90-180", "180-270", "270-300"]);
  for (const { from } of pieces) assert.equal(repeat[from], 0);
});

test("inspection looks when all has landed and between landings, never in the fade out", () => {
  const moments = momentsToInspect({ start: 10, end: 14, anchors: { "items.0": 0, "items.1": 2, late: 5 }, expanded: { html: "", css: "", cues: [], assets: {}, settled: 2.4 } });
  assert.deepEqual(moments.map((t) => Number(t.toFixed(2))), [12.4, 11, 12.92]);
  const short = momentsToInspect({ start: 0, end: 0.1, anchors: {}, expanded: { html: "", css: "", cues: [], assets: {}, settled: 0.3 } });
  assert.deepEqual(short, [0]);
});

test("a video is blended in stretches that cover every used row, and as few of the others as is worth it", () => {
  const blank = { top: 1920, bottom: 0 };
  const caption = (f: number) => ({ top: 1301 - (f % 3), bottom: 1420 });
  const frames = Array.from({ length: 600 }, (_, f) => (f < 200 || f >= 590 ? blank : f >= 300 && f < 360 ? { top: 200, bottom: 1420 } : f === 400 ? blank : caption(f)));
  const bands = cutBands(frames, 1920);
  assert.deepEqual(bands, [
    { from: 200, to: 300, top: 1296, bottom: 1422 }, { from: 300, to: 360, top: 198, bottom: 1422 }, { from: 360, to: 600, top: 1296, bottom: 1422 },
  ]);
  assert.deepEqual(cutBands([{ top: 0, bottom: 1919 }], 1920), [{ from: 0, to: 1, top: 0, bottom: 1920 }]);
  assert.deepEqual(cutBands([blank, blank], 1920), []);
  // An hour that jumps between top and bottom every second.
  const long = Array.from({ length: 108_000 }, (_, f) => (f % 60 < 30 ? { top: 0, bottom: 300 } : { top: 1600, bottom: 1900 }));
  const many = cutBands(long, 1920);
  assert.ok(many.length <= 200);
  assert.ok(many.every((band, i) => band.from === (many[i - 1]?.to ?? 0)) && many.at(-1)!.to === 108_000);
});

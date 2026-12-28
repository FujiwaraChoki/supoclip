import assert from "node:assert/strict";
import { test } from "node:test";
import { cutSizes } from "../../../src/layout/index.ts";
import type { FaceSample } from "../../../src/types.ts";

const FACE = { x: 0.4, y: 0.2, w: 0.2, h: 0.2, score: 0.9, id: "f1" };
const faces = (to: number, face = FACE): FaceSample[] => Array.from({ length: to * 5 }, (_, i) => ({ t: i / 5, faces: [face] }));
/** A sentence of six words every 2.4 seconds. The words in `strong` are counted from 0. */
const beats = (to: number, strong: number[] = []) => Array.from({ length: Math.floor(to / 0.4) }, (_, i) => ({ text: i % 6 === 5 ? "end." : "word", start: i * 0.4, end: i * 0.4 + 0.3, strong: strong.includes(i) }));
type Input = Parameters<typeof cutSizes>[0];
const cut = (more: Partial<Input> = {}) => cutSizes({
  focus: [{ t: 0, x: 0.5, y: 0.5, zoom: 1 }], shots: [{ start: 0, end: 20 }], beats: beats(20), faces: faces(20), jumps: [], panels: [], crop: { w: 1, h: 1 }, fps: 30, energy: "bold", ...more,
});
const cuts = (keys: ReturnType<typeof cutSizes>) => keys.filter((k) => k.ease === "cut").map((k) => k.t);

test("somebody talking is cut every few seconds, on words, by hard cuts between clearly different sizes", () => {
  const keys = cut(), at = cuts(keys), sizes = keys.filter((k) => k.ease === "cut").map((k) => k.zoom!);
  assert.ok(at.length >= 5 && at.length <= 12, at.join(" "));
  for (let i = 1; i < at.length; i++) {
    assert.ok(at[i]! - at[i - 1]! >= 1.3 - 0.04, `held ${at[i]! - at[i - 1]!}`);
    assert.ok(Math.max(sizes[i]! / sizes[i - 1]!, sizes[i - 1]! / sizes[i]!) > 1.08, `${sizes[i - 1]} to ${sizes[i]}`);
    assert.ok(beats(20).some((b) => b.start - at[i]! >= -1e-6 && b.start - at[i]! < 0.07), `${at[i]} is no word`);
  }
  assert.ok(cuts(cut({ energy: "calm" })).length < at.length && cuts(cut({ energy: "max" })).length > at.length);
});

test("the picture goes close on a strong word, and changes on the frame where speech was cut out", () => {
  const keys = cut({ beats: beats(20, [18]) });
  const close = keys.find((k) => k.ease === "cut" && Math.abs(k.t - 7.2) < 0.07);
  assert.ok(close && close.zoom! > 1.3, JSON.stringify(cuts(keys)));
  assert.ok(cuts(cut({ jumps: [9.1] })).some((t) => Math.abs(t - 9.1) < 0.02));
});

test("a face that fills the picture, a picture without anybody, and a stack of pictures keep their crop", () => {
  assert.deepEqual(cuts(cut({ faces: faces(20, { ...FACE, y: 0.1, h: 0.5 }) })), [0]);
  assert.deepEqual(cuts(cut({ faces: [] })), [0]);
  assert.deepEqual(cuts(cut({ panels: [{ start: 0, end: 20 }], beats: beats(20, [10]) })), [0]);
});

test("a stack of pictures that begins without a cut in the footage keeps its crop, and the rest of the shot does not", () => {
  const keys = cut({ panels: [{ start: 12, end: 20, still: true }] });
  const inside = keys.filter((k) => k.t >= 12 - 1e-6);
  assert.ok(inside.length > 0 && inside.every((k) => k.zoom === 1), JSON.stringify(inside));
  assert.ok(cuts(keys).some((t) => t > 0 && t < 12));
  assert.deepEqual(cuts(cut({ panels: [{ start: 0.1, end: 19.9 }] })), [0], "an edge beside a cut is that cut");
});

test("a streamer's camera fills the screen when they react, unless they lean out of it", () => {
  const panel = { start: 0, end: 20, face: { x: 0, y: 0, w: 1, h: 0.35 } }, inside = { ...FACE, y: 0.1, h: 0.2 };
  const keys = cut({ panels: [panel], beats: beats(20, [10, 12, 32]), faces: faces(20, inside) });
  const full = keys.filter((k) => k.ease === "cut" && k.zoom! > 2);
  assert.equal(full.length, 2, "two reactions close together are one");
  for (const { y, zoom } of full) assert.ok(y - 0.5 / zoom! >= -1e-6 && y + 0.5 / zoom! <= 0.35 + 1e-6, "nothing of the game shows");
  assert.equal(cut({ panels: [panel], beats: beats(20, [10]), faces: faces(20, { ...inside, y: 0.25 }) }).filter((k) => k.zoom! > 2).length, 0);
  assert.equal(cut({ panels: [{ ...panel, still: true }], beats: beats(20, [10]), faces: faces(20, inside) }).filter((k) => k.zoom! > 2).length, 0, "a call is no stream");
  assert.equal(cut({ panels: [panel], beats: beats(20, [10]), faces: faces(20, { ...inside, w: 0.3 }) }).filter((k) => k.zoom! > 2).length, 0, "a face wider than the frame");
});

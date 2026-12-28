import assert from "node:assert/strict";
import { test } from "node:test";
import { focusAt, toFrame, widestCrop } from "../../../src/layout/crop.ts";
import { clipFocus, type FocusInput } from "../../../src/layout/focus.ts";
import type { FocusKey } from "../../../src/types.ts";
import { faces, near } from "../project/fixture.ts";

const HD = { w: 1920, h: 1080 }, TALL = { x: 0, y: 0, w: 1080, h: 1920 };
const crop = widestCrop(HD, TALL);
const run = (extra: Partial<FocusInput> = {}) => clipFocus({
  clip: { from: 0, to: 10, speed: 1, start: 0, end: 10 }, layout: "fill", focus: "auto", push: 0, source: HD, frame: TALL, faces: [], shots: [], fps: 30, ...extra,
});
/** Every crop must stay inside the source, or the renderer would have to move it. */
const valid = (keys: FocusKey[]) => {
  assert.ok(keys.length > 0);
  keys.forEach((k, i) => {
    const half = crop.w / (k.zoom ?? 1) / 2;
    assert.ok(k.x >= half - 1e-9 && k.x <= 1 - half + 1e-9, `x ${k.x}`);
    assert.ok(k.ease, "ease is always written out");
    if (i > 0) assert.ok(k.t > keys[i - 1]!.t);
  });
};

test("no faces: the middle, one key", () => {
  assert.deepEqual(run().focus, [{ t: 0, x: 0.5, y: 0.5, zoom: 1, ease: "cut" }]);
  assert.equal(run({ faces: faces(0, 10, () => []) }).focus.length, 1);
  assert.equal(run({ faces: faces(0, 10, (t) => (t < 1 ? [{ x: 0.1 }] : [])) }).focus[0]!.x, 0.5, "a face seen for a moment is not the subject");
});

test("someone who sits still, with trembling detection, gets one still crop", () => {
  const { focus } = run({ faces: faces(0, 10, (t) => [{ x: 0.7 + Math.sin(t * 40) * 0.01 }]) });
  assert.equal(focus.length, 1);
  near(focus[0]!.x, 0.7, 0.01);
});

test("a big gesture that stays in view does not move the camera", () => {
  assert.equal(run({ faces: faces(0, 10, (t) => [{ x: 0.5 + (t > 4 && t < 5 ? 0.08 : 0) }]) }).focus.length, 1);
});

test("two people close together share the crop; two far apart do not", () => {
  near(run({ faces: faces(0, 10, () => [{ x: 0.44, size: 0.08 }, { x: 0.58, size: 0.08 }]) }).focus[0]!.x, 0.51, 0.01);
  const apart = run({ faces: faces(0, 10, () => [{ x: 0.2, size: 0.14 }, { x: 0.8 }]) }).focus;
  assert.equal(apart.length, 1);
  near(apart[0]!.x, 0.2, 0.01);
});

/** The longest run of samples, in seconds, with a face cut by the edge of the crop. */
const cutFor = (focus: FocusKey[], track: ReturnType<typeof faces>) => {
  let run = 0, most = 0;
  for (const s of track) {
    const { x } = focusAt(focus, s.t);
    const cut = s.faces.some((f) => { const part = (Math.min(x + crop.w / 2, f.x + f.w) - Math.max(x - crop.w / 2, f.x)) / f.w; return part > 0.1 && part < 0.9; });
    most = Math.max(most, (run = cut ? run + 0.2 : 0));
  }
  return most;
};

test("nobody is cut in half at the edge: a neighbour is shown whole or not at all", () => {
  const beside = faces(0, 10, () => [{ x: 0.5, size: 0.1 }, { x: 0.68, size: 0.09 }]);
  assert.equal(cutFor(run({ faces: beside }).focus, beside), 0);
  assert.equal(cutFor(run({ faces: faces(0, 10, () => [{ x: 0.5, size: 0.14 }, { x: 0.74, size: 0.12 }]) }).focus, faces(0, 10, () => [{ x: 0.5, size: 0.14 }, { x: 0.74, size: 0.12 }])), 0);
});

test("two people who drift through the picture together stay whole", () => {
  const pair = faces(0, 3, (t) => [{ x: 0.42 + 0.05 * t, size: 0.06 }, { x: 0.62 + 0.05 * t, size: 0.07 }]);
  const { focus } = run({ clip: { from: 0, to: 3, speed: 1, start: 0, end: 3 }, faces: pair });
  valid(focus);
  assert.ok(focus.length > 1 && cutFor(focus, pair) <= 0.4);
});

test("someone who steps out of a still crop for most of a second is followed", () => {
  const away = faces(0, 10, (t) => [{ x: t >= 5 && t < 6 ? 0.85 : 0.5 }]);
  const { focus } = run({ faces: away });
  assert.ok(Math.abs(focusAt(focus, 5.5).x - 0.5) > 0.1);
});

test("bystanders do not pull the crop away", () => {
  near(run({ faces: faces(0, 10, () => [{ x: 0.7 }, ...[0.1, 0.2, 0.25, 0.3].map((x) => ({ x, size: 0.02 }))]) }).focus[0]!.x, 0.7, 0.01);
});

test("someone who walks across is followed smoothly and stays in view", () => {
  const track = faces(0, 10, (t) => [{ x: t < 2 ? 0.25 : t > 7 ? 0.75 : 0.25 + ((t - 2) / 5) * 0.5 }]);
  const { focus } = run({ faces: track });
  valid(focus);
  assert.ok(focus.length >= 2 && focus.length <= 6, `${focus.length} keys`);
  for (const s of track) {
    const { x } = focusAt(focus, s.t), face = s.faces[0]!;
    assert.ok(Math.abs(face.x + face.w / 2 - x) < crop.w / 2 - face.w / 2, `out of view at ${s.t}`);
  }
  let fastest = 0;
  for (let f = 1; f < 300; f++) fastest = Math.max(fastest, Math.abs(focusAt(focus, f / 30).x - focusAt(focus, (f - 1) / 30).x) * 30);
  assert.ok(fastest < 0.3, `${fastest} widths per second`);
});

test("each shot has its own crop, and it changes on the frame of the cut", () => {
  const { focus } = run({
    clip: { from: 10, to: 20, speed: 2, start: 3, end: 8 },
    shots: [{ start: 0, end: 13.01 }, { start: 13.01, end: 17 }, { start: 17, end: 19.98 }, { start: 19.98, end: 30 }],
    faces: faces(10, 20, (t) => [{ x: t < 13 ? 0.3 : t < 17 ? 0.7 : 0.4 }]),
  });
  assert.deepEqual(focus.map((k) => k.ease), ["cut", "cut", "cut"], "a last piece of half a frame is not a shot");
  assert.equal(focus[0]!.t, 3);
  assert.equal(focus[1]!.t, Math.round((3 + 3.01 / 2) * 30) / 30);
  near(focus[1]!.x, 0.7, 0.01);
  near(focus[2]!.t, 6.5, 1e-9);
});

test("push grows over each shot and starts again after the cut", () => {
  const { focus } = run({ push: 0.05, shots: [{ start: 0, end: 4 }, { start: 4, end: 10 }], faces: faces(0, 10, () => [{ x: 0.95 }]) });
  valid(focus);
  assert.deepEqual(focus.map((k) => [k.ease, k.zoom]), [["cut", 1], ["smooth", 1.05], ["cut", 1], ["smooth", 1.05]]);
  assert.ok(focus[1]!.x > focus[0]!.x, "zoomed in there is more room to go to the edge");
});

test("written keys are source seconds and become output seconds", () => {
  const { focus } = run({ clip: { from: 10, to: 14, speed: 2, start: 5, end: 7 }, focus: [{ t: 8, x: 0.3, y: 0.5 }, { t: 12, x: 0.6, y: 0.5 }, { t: 13, x: 0.99, y: 0.5, ease: "cut" }] });
  valid(focus);
  assert.deepEqual(focus.map((k) => [Number(k.t.toFixed(3)), k.ease]), [[5, "cut"], [6, "smooth"], [6.5, "cut"]]);
  near(focus[0]!.x, 0.45, 0.001);
});

test("split shows the left person on top; fit never crops", () => {
  const split = run({ layout: "split", faces: faces(0, 10, () => [{ x: 0.8, size: 0.1 }, { x: 0.22, size: 0.09 }]) });
  assert.equal(split.missingPerson, false);
  assert.ok(split.focus[0]!.x < 0.4 && split.focus2[0]!.x > 0.6);
  assert.ok(split.focus[0]!.zoom! > 1);
  assert.equal(run({ layout: "split", faces: faces(0, 10, () => [{ x: 0.8 }]) }).missingPerson, true);
  assert.deepEqual(run({ layout: "fit", push: 0.1, faces: faces(0, 10, () => [{ x: 0.8 }]) }).focus, [{ t: 0, x: 0.5, y: 0.5, zoom: 1, ease: "cut" }]);
});

test("a face lands where the crop puts it", () => {
  const face = { x: 0.6, y: 0.3, w: 0.1, h: 0.2 };
  const shot = { layout: "fill" as const, focus: [{ t: 0, x: 0.65, y: 0.5 }], focus2: [] };
  const [box] = toFrame(face, shot, HD, TALL, 0);
  near(box!.x + box!.w / 2, 540, 0.1);
  near(box!.y, 576, 0.1);
  near(box!.h, 384, 0.1);
  assert.deepEqual(toFrame({ ...face, x: 0 }, shot, HD, TALL, 0), [], "outside the crop");
  const [small] = toFrame({ x: 0, y: 0, w: 1, h: 1 }, { ...shot, layout: "fit" }, HD, TALL, 0);
  assert.deepEqual([small!.x, small!.w, Math.round(small!.h), Math.round(small!.y)], [0, 1080, 608, 656]);
  const both = toFrame(face, { layout: "split", focus: shot.focus, focus2: shot.focus }, HD, TALL, 0);
  assert.ok(both.length === 2 && both[1]!.y - both[0]!.y === 960);
});

import assert from "node:assert/strict";
import { test } from "node:test";
import { nearest } from "../../../src/analyze/faces.ts";
import { linkFaces } from "../../../src/analyze/link.ts";
import { decodeFaces, overlap, type Outputs } from "../../../src/analyze/yunet.ts";

/** Empty model output with some cells filled in: [stride, column, row, score, width, height]. */
function outputs(...cells: [number, number, number, number, number, number][]): Outputs {
  const out: Outputs = {};
  for (const stride of [8, 16, 32]) {
    const count = (640 / stride) ** 2;
    out[`cls_${stride}`] = new Float32Array(count);
    out[`obj_${stride}`] = new Float32Array(count);
    out[`bbox_${stride}`] = new Float32Array(count * 4);
  }
  for (const [stride, column, row, score, w, h] of cells) {
    const i = row * (640 / stride) + column;
    out[`cls_${stride}`]?.set([score], i);
    out[`obj_${stride}`]?.set([score], i);
    out[`bbox_${stride}`]?.set([0.5, 0.25, Math.log(w / stride), Math.log(h / stride)], i * 4);
  }
  return out;
}

test("boxes are decoded around their grid cell", () => {
  const [face, ...rest] = decodeFaces(outputs([16, 10, 5, 0.9, 40, 48]), 640, 0.7);
  assert.equal(rest.length, 0);
  assert.ok(face);
  // centre (10.5 * 16, 5.25 * 16) = (168, 84)
  for (const [got, want] of [[face.x, 148], [face.y, 60], [face.w, 40], [face.h, 48], [face.score, 0.9]] as const) assert.ok(Math.abs(got - want) < 0.01, `${got} ≈ ${want}`);
});

test("the same face found by several cells is kept once, neighbours stay", () => {
  const faces = decodeFaces(outputs([8, 20, 20, 0.8, 60, 60], [8, 21, 20, 0.95, 60, 60], [16, 10, 10, 0.75, 64, 60], [8, 40, 20, 0.9, 60, 60], [8, 60, 60, 0.5, 60, 60]), 640, 0.7);
  assert.deepEqual(faces.map((f) => Math.round(f.score * 100)), [95, 90]);
});

test("overlap of boxes", () => {
  assert.equal(overlap({ x: 0, y: 0, w: 2, h: 2 }, { x: 1, y: 0, w: 2, h: 2 }), 1 / 3);
  assert.equal(overlap({ x: 0, y: 0, w: 1, h: 1 }, { x: 1, y: 0, w: 1, h: 1 }), 0);
});

const box = (x: number, w = 0.1) => ({ x, y: 0.2, w, h: w * 1.8 });
const ids = (samples: ReturnType<typeof linkFaces>) => samples.map((s) => s.faces.map((f) => f.id).join(" "));

test("ids follow faces even when the detector changes their order", () => {
  assert.deepEqual(ids(linkFaces([{ t: 0, faces: [box(0.1), box(0.6)] }, { t: 0.2, faces: [box(0.58), box(0.12)] }, { t: 0.4, faces: [box(0.14)] }])), ["f1 f2", "f2 f1", "f1"]);
});

test("a face survives a short miss but not a long one", () => {
  const seen = [{ t: 0, faces: [box(0.1)] }, { t: 0.2, faces: [] }, { t: 0.4, faces: [box(0.11)] }, { t: 2, faces: [box(0.11)] }];
  assert.deepEqual(ids(linkFaces(seen)), ["f1", "", "f1", "f2"]);
});

test("a cut, a jump across the frame or a different size is another face", () => {
  const still = [{ t: 0, faces: [box(0.1)] }, { t: 0.2, faces: [box(0.1)] }];
  assert.deepEqual(ids(linkFaces(still, [{ start: 0, end: 0.1 }, { start: 0.1, end: 1 }])), ["f1", "f2"]);
  assert.deepEqual(ids(linkFaces([{ t: 0, faces: [box(0.1)] }, { t: 0.2, faces: [box(0.5)] }, { t: 0.4, faces: [box(0.45, 0.25)] }])), ["f1", "f2", "f3"]);
});

test("of a crowd only the largest faces are kept", () => {
  const crowd = Array.from({ length: 54 }, (_, i) => ({ w: 0.01 + i / 1000, h: 0.02 }));
  const kept = nearest([...crowd]);
  assert.equal(kept.length, 40);
  assert.ok(Math.min(...kept.map((f) => f.w)) > crowd[13]!.w);
  assert.deepEqual(nearest(crowd.slice(0, 3)), crowd.slice(0, 3));
});

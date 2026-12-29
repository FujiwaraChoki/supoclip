import assert from "node:assert/strict";
import { test } from "node:test";
import { facesIn, nearest, type Model } from "../../../src/analyze/faces.ts";
import type { Frame } from "../../../src/analyze/frames.ts";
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

test("decodeFaces preserves exact threshold boundaries and clamping", () => {
  const out = outputs([16, 10, 5, 0.75, 40, 48]);
  // 0.75 is exact in float32: test exact boundary (0.75 * 0.75), just below, > 1 clamping, and < 0 clamping.
  out.cls_16![5 * 40 + 10] = 0.75;
  out.obj_16![5 * 40 + 10] = 0.75;
  out.cls_16![5 * 40 + 15] = 0.7499;
  out.obj_16![5 * 40 + 15] = 0.75;
  out.cls_16![5 * 40 + 20] = 1.5;
  out.obj_16![5 * 40 + 20] = 0.64;
  out.bbox_16!.set([0.5, 0.5, Math.log(40 / 16), Math.log(40 / 16)], (5 * 40 + 20) * 4);
  out.cls_16![5 * 40 + 25] = -0.5;
  out.obj_16![5 * 40 + 25] = 0.99;

  const faces = decodeFaces(out, 640, 0.75);
  // Cell 10: sqrt(0.75 * 0.75) = 0.75 (kept); cell 20: sqrt(1 * 0.64) = 0.8 (kept); cells 15 & 25 rejected.
  assert.equal(faces.length, 2);
  assert.ok(Math.abs(faces[0]!.score - 0.8) < 1e-5);
  assert.ok(Math.abs(faces[1]!.score - 0.75) < 1e-5);
  // Zero threshold still decodes cells with 0 score.
  assert.ok(decodeFaces(outputs([32, 0, 0, 0, 32, 32]), 640, 0).length > 0);
});

function frameWith(r: number, g: number, b: number, picture = { width: 360, height: 640 }): Buffer {
  const pixels = Buffer.alloc(640 * 640 * 3);
  for (let y = 0; y < picture.height; y++) {
    for (let x = 0; x < picture.width; x++) {
      const i = (y * 640 + x) * 3;
      pixels[i] = r;
      pixels[i + 1] = g;
      pixels[i + 2] = b;
    }
  }
  return pixels;
}

test("facesIn deduplicates exact repeated frames, clones results, and clears letterbox on shrink", async () => {
  const input = new Float32Array(640 * 640 * 3);
  const runs: { b0: number; g0: number; r0: number; barPixel: number }[] = [];
  const model: Model = {
    input,
    run: async () => {
      runs.push({ b0: input[0]!, g0: input[640 * 640]!, r0: input[640 * 640 * 2]!, barPixel: input[500]! });
      return outputs([16, 10, 5, 0.9, 40, 48]);
    },
    close: async () => {},
  };

  const portrait = { width: 360, height: 640 };
  const wide = { width: 640, height: 360 };
  const a1 = frameWith(10, 20, 30, portrait);
  const b1 = frameWith(40, 50, 60, portrait);
  const a2 = Buffer.from(a1); // alternating repeat of a1
  const b2 = Buffer.from(b1); // alternating repeat of b1
  const w1 = frameWith(70, 80, 90, wide);
  const p2 = frameWith(11, 22, 33, portrait); // shrinks width back from 640 -> 360

  const stream = async function* (): AsyncGenerator<Frame> {
    yield { t: 0.0, pixels: a1, picture: portrait };
    yield { t: 0.2, pixels: b1, picture: portrait };
    yield { t: 0.4, pixels: a2, picture: portrait };
    yield { t: 0.6, pixels: b2, picture: portrait };
    yield { t: 0.8, pixels: w1, picture: wide };
    yield { t: 1.0, pixels: p2, picture: portrait };
  };

  const samples = await facesIn(stream(), model);
  assert.equal(samples.length, 6);
  // Only a1, b1, w1, p2 ran inference; a2 and b2 reused exact cached results.
  assert.equal(runs.length, 4);
  assert.deepEqual(runs[0], { b0: 30, g0: 20, r0: 10, barPixel: 0 });
  assert.deepEqual(runs[2], { b0: 90, g0: 80, r0: 70, barPixel: 90 });
  // Shrinking width back to 360 cleared stale pixels at x=500.
  assert.deepEqual(runs[3], { b0: 33, g0: 22, r0: 11, barPixel: 0 });
  // Cached samples match exactly and do not share mutable references.
  assert.deepEqual(samples[2]!.faces, samples[0]!.faces);
  assert.deepEqual(samples[2]!.light, samples[0]!.light);
  assert.notEqual(samples[2]!.faces, samples[0]!.faces);
  assert.notEqual(samples[2]!.faces[0], samples[0]!.faces[0]);
  assert.notEqual(samples[2]!.light, samples[0]!.light);
});

test("facesIn does not serve stale results when a caller mutates one shared buffer", async () => {
  const input = new Float32Array(640 * 640 * 3);
  let calls = 0;
  const model: Model = {
    input,
    run: async () => { calls++; return outputs(); },
    close: async () => {},
  };
  const shared = frameWith(10, 20, 30);
  const picture = { width: 360, height: 640 };
  const stream = async function* (): AsyncGenerator<Frame> {
    yield { t: 0.0, pixels: shared, picture };
    shared[0] = 99;
    yield { t: 0.2, pixels: shared, picture };
  };
  await facesIn(stream(), model);
  assert.equal(calls, 2);
});

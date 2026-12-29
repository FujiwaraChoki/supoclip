import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { nearest } from "../../../src/analyze/faces.ts";
import { linkFaces } from "../../../src/analyze/link.ts";
import { decodeFaces, overlap, prepareYunetModel, type Outputs } from "../../../src/analyze/yunet.ts";
import { packageFile } from "../../../src/package.ts";

/** Empty model output with some cells filled in: [stride, column, row, score, width, height]. */
function outputs(...cells: [number, number, number, number, number, number][]): Outputs {
  return outputsFor(640, 640, ...cells);
}

function outputsFor(width: number, height: number, ...cells: [number, number, number, number, number, number][]): Outputs {
  const out: Outputs = {};
  for (const stride of [8, 16, 32]) {
    const count = (width / stride) * (height / stride);
    out[`cls_${stride}`] = new Float32Array(count);
    out[`obj_${stride}`] = new Float32Array(count);
    out[`bbox_${stride}`] = new Float32Array(count * 4);
  }
  for (const [stride, column, row, score, w, h] of cells) {
    const i = row * (width / stride) + column;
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

test("rectangular outputs decode around their non-square grid width", () => {
  const [face, ...rest] = decodeFaces(outputsFor(384, 640, [16, 12, 20, 0.9, 40, 48]), 384, 0.7);
  assert.equal(rest.length, 0);
  assert.ok(face);
  // centre (12.5 * 16, 20.25 * 16) = (200, 324)
  for (const [got, want] of [[face.x, 180], [face.y, 300], [face.w, 40], [face.h, 48], [face.score, 0.9]] as const) {
    assert.ok(Math.abs(got - want) < 0.01, `${got} ≈ ${want}`);
  }
});

test("prepareYunetModel falls back safely on invalid bytes and patches the bundled model for dynamic shapes", async () => {
  const bogus = new Uint8Array([0xff, 0xff, 0xff]);
  assert.equal(prepareYunetModel(bogus), bogus);

  const raw = readFileSync(packageFile("models", "yunet.onnx"));
  const patched = prepareYunetModel(raw);
  assert.notEqual(patched, raw);
  assert.ok(patched.length < raw.length);

  let ort: typeof import("onnxruntime-node");
  try {
    ort = await import("onnxruntime-node");
  } catch {
    return;
  }
  const [baseSession, dynSession] = await Promise.all([
    ort.InferenceSession.create(raw, { intraOpNumThreads: 1, executionProviders: ["cpu"] }),
    ort.InferenceSession.create(patched, { intraOpNumThreads: 1, executionProviders: ["cpu"] }),
  ]);
  try {
    assert.deepEqual(dynSession.outputNames.filter((n) => n.startsWith("kps_")), []);
    assert.equal(dynSession.outputNames.length, 9);

    // At 640x640, patched outputs must match the unpatched model closely across all 9 tensors.
    const square = new Float32Array(3 * 640 * 640);
    for (let i = 0; i < square.length; i++) square[i] = (i * 29) & 255;
    const baseOut = await baseSession.run({ input: new ort.Tensor("float32", square, [1, 3, 640, 640]) });
    const dynOut = await dynSession.run({ input: new ort.Tensor("float32", square, [1, 3, 640, 640]) });
    try {
      for (const name of dynSession.outputNames) {
        const a = baseOut[name]!.data as Float32Array;
        const b = dynOut[name]!.data as Float32Array;
        assert.equal(a.length, b.length);
        let maxDiff = 0;
        for (let i = 0; i < a.length; i++) maxDiff = Math.max(maxDiff, Math.abs(a[i]! - b[i]!));
        assert.ok(maxDiff < 1e-5, `${name} maxDiff=${maxDiff}`);
      }
    } finally {
      for (const t of Object.values(baseOut)) t.dispose();
      for (const t of Object.values(dynOut)) t.dispose();
    }

    // Dynamic rectangular inputs (e.g. 9:16 portrait and 16:9 landscape at 1/2 scale) succeed with exact grid lengths.
    for (const [h, w] of [[320, 192], [192, 320], [160, 96]] as const) {
      const rect = new Float32Array(3 * h * w);
      const out = await dynSession.run({ input: new ort.Tensor("float32", rect, [1, 3, h, w]) });
      try {
        assert.equal((out.cls_8!.data as Float32Array).length, (h / 8) * (w / 8));
        assert.equal((out.bbox_32!.data as Float32Array).length, (h / 32) * (w / 32) * 4);
      } finally {
        for (const t of Object.values(out)) t.dispose();
      }
    }
  } finally {
    await baseSession.release();
    await dynSession.release();
  }
});

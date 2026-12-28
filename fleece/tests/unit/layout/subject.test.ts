import assert from "node:assert/strict";
import { test } from "node:test";
import { focusAt, widestCrop } from "../../../src/layout/crop.ts";
import { clipFocus, trackSubjects } from "../../../src/layout/index.ts";
import type { FaceSample, Shot, Subject } from "../../../src/types.ts";
import { faces, near } from "../project/fixture.ts";

const HD = { w: 1920, h: 1080 }, TALL = { x: 0, y: 0, w: 1080, h: 1920 };
const crop = widestCrop(HD, TALL);
const box = (t: number, x: number, w = 0.2): Subject => ({ t, x: x - w / 2, y: 0.3, w, h: 0.4 });
const whole: Shot[] = [{ start: 0, end: 10 }];
const middleAt = (track: Subject[], t: number) => { const s = track.findLast((one) => one.t <= t + 1e-6)!; return s.x + s.w / 2; };
const focus = (subjects: Subject[], seen: FaceSample[] = [], shots = whole) => clipFocus({
  clip: { from: 0, to: 10, speed: 1, start: 0, end: 10 }, layout: "fill", focus: "auto", push: 0, source: HD, frame: TALL, faces: seen, subjects: trackSubjects(subjects, seen, shots), shots, fps: 30,
}).focus;

test("between two moments a subject glides, and jumps halfway when the boxes lie apart", () => {
  near(middleAt(trackSubjects([box(2, 0.4), box(6, 0.5)], [], whole), 4), 0.45, 0.01);
  const jump = trackSubjects([box(2, 0.2), box(6, 0.8)], [], whole);
  assert.deepEqual([middleAt(jump, 3.8), middleAt(jump, 4.2)].map((x) => x.toFixed(2)), ["0.20", "0.80"]);
  assert.equal(middleAt(jump, 0).toFixed(2), "0.20", "before the first moment it is where it will be");
});

test("a face takes its box along", () => {
  const walking = faces(0, 10, (t) => [{ x: 0.3 + 0.04 * t }]).map((s) => ({ ...s, faces: s.faces.map((f) => ({ ...f, id: "a" })) }));
  const track = trackSubjects([box(0, 0.3)], walking, whole);
  near(middleAt(track, 5), 0.5, 0.01);
});

test("a subject belongs to its own shot", () => {
  const shots = [{ start: 0, end: 5 }, { start: 5, end: 10 }];
  assert.ok(trackSubjects([box(2, 0.2)], [], shots).every((s) => s.t < 5));
  const keys = focus([box(2, 0.25)], faces(5, 10, () => [{ x: 0.7 }]), shots);
  near(keys[0]!.x, 0.25, 0.02);
  near(keys[1]!.x, 0.7, 0.02);
});

test("the crop shows the subject and not the biggest face, but cuts nobody in half for no reason", () => {
  near(focus([box(5, 0.75)], faces(0, 10, () => [{ x: 0.25, size: 0.2 }]))[0]!.x, 0.75, 0.02);
  const beside = { x: 0.62, size: 0.08 };
  const [still, ...rest] = focus([box(5, 0.5, 0.1)], faces(0, 10, () => [beside]));
  assert.equal(rest.length, 0);
  const inView = (Math.min(still!.x + crop.w / 2, beside.x + 0.04) - Math.max(still!.x - crop.w / 2, beside.x - 0.04)) / 0.08;
  assert.ok(inView >= 0.9 || inView <= 0.1, `${inView} of the face is in view`);
  assert.ok(still!.x - crop.w / 2 <= 0.45 && still!.x + crop.w / 2 >= 0.55);
});

test("a bystander whose face would fit in beside the subject does not pull the crop over", () => {
  const [still] = focus([box(5, 0.4, 0.15)], faces(0, 10, () => [{ x: 0.36, size: 0.05 }, { x: 0.6, size: 0.05 }]));
  near(still!.x, 0.4, 0.03);
});

test("a subject that moves on to another place is cut to, one that drifts is followed", () => {
  const jump = focus([box(2, 0.2), box(6, 0.8)]);
  assert.deepEqual(jump.map((k) => k.ease), ["cut", "cut"]);
  near(jump[1]!.t, 4, 0.25);
  const drift = focus([box(0, 0.3, 0.3), box(5, 0.5, 0.3), box(9.8, 0.7, 0.3)]);
  assert.ok(drift.length > 1 && drift.slice(1).every((k) => k.ease === "smooth"));
  near(focusAt(drift, 5).x, 0.5, 0.05);
});

test("a box beside a small head means that head, and a face half in the box is taken whole", () => {
  const head = faces(0, 10, () => [{ x: 0.25, y: 0.27, size: 0.08 }]);
  near(middleAt(trackSubjects([{ t: 5, x: 0.06, y: 0.14, w: 0.12, h: 0.22 }], head, whole), 5), 0.25, 0.01);
  const far = trackSubjects([{ t: 5, x: 0.6, y: 0.14, w: 0.12, h: 0.22 }], head, whole);
  near(middleAt(far, 5), 0.66, 0.01);
  const wide = trackSubjects([{ t: 5, x: 0.13, y: 0, w: 0.31, h: 0.6 }], faces(0, 10, () => [{ x: 0.38, size: 0.23 }]), whole)[0]!;
  near(wide.x + wide.w, 0.495, 0.001);
});

test("what is held out to the side stays in view", () => {
  const keys = focus([box(1, 0.34, 0.24), box(3, 0.36, 0.26), box(5, 0.45, 0.3), box(8, 0.3, 0.2)]);
  for (const s of [box(1, 0.34, 0.24), box(5, 0.45, 0.3)]) {
    const { x } = focusAt(keys, s.t);
    assert.ok(x - crop.w / 2 <= s.x + 0.03 && x + crop.w / 2 >= s.x + s.w - 0.03, `at ${s.t}`);
  }
});

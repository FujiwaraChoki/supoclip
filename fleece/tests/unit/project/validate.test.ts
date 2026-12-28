import assert from "node:assert/strict";
import { test } from "node:test";
import { validateProject } from "../../../src/project/index.ts";
import { project } from "./fixture.ts";

const check = (extra: object) => validateProject({ ...project(), ...extra });

test("a full project passes", () => {
  const { project: ok, problems } = check({
    size: { width: 1080, height: 1920 }, fps: 29.97, theme: "neon",
    scenes: [{ id: "a", template: "stat@1", start: "@w1", end: 4, region: "auto", props: { value: "9" }, at: { value: "@w2" }, evidence: { kind: "speech", text: "nine" }, colors: { accent: "#f80" } }],
    media: [{ id: "b", path: "/x.jpg", start: 1, end: 2, region: "top", fit: "contain" }],
    captions: { template: "caption-pop@1", position: "auto", highlight: ["@w1", "@'half a million'"], replace: { "@w3": "" } },
    punches: [{ at: "@w1" }], audio: { sfx: false, music: { path: "/m.mp3", duck: true }, sounds: [{ sound: "riser", at: 1 }, { sound: "/a.wav", at: 1 }] },
  });
  assert.deepEqual(problems, []);
  assert.ok(ok);
});

test("unknown keys are errors that name the right one", () => {
  const { project: bad, problems } = check({ clips: [{ form: 0, to: 2 }], captoins: {} });
  assert.equal(bad, undefined);
  assert.deepEqual(problems.map((p) => [p.code, p.where, p.fix]), [
    ["unknown-key", "clips.0.form", 'Use "from".'],
    ["missing-key", "clips.0.from", 'Add "from".'],
    ["unknown-key", "captoins", 'Use "captions".'],
  ]);
});

test("a wrong scene keeps the project, a wrong clip does not", () => {
  const scenes = check({ scenes: [{ id: "a", template: "stat", start: "@w1", end: "soon", props: {} }, null, { id: "c", template: "stat@1", start: 0, end: 2, props: {} }] });
  assert.ok(scenes.project);
  assert.deepEqual(scenes.problems.map((p) => [p.scene, p.where]), [["a", "scenes.a.template"], ["a", "scenes.a.end"], ["1", "scenes.1"]]);
  assert.equal(check({ clips: [{ from: 0, to: 2, speed: 0 }] }).project, undefined);
});

test("junk never throws", () => {
  for (const junk of [undefined, null, 3, "x", [], {}, { fleece: 1, sources: [], clips: {} }, { ...project(), scenes: "x", media: 3, audio: [], captions: true, size: { width: 1081 } }]) {
    const { project: none, problems } = validateProject(junk);
    assert.equal(none, undefined);
    assert.ok(problems.length > 0 && problems.every((p) => p.where && p.message && p.fix));
  }
});

test("a transcript in the wrong shape gives a few problems, not thousands", () => {
  const { problems } = check({ sources: { main: { path: "/a.mp4", words: Array.from({ length: 500 }, () => ({ word: "x", start: 0, end: 1 })) } } });
  assert.ok(problems.length < 10);
});

test("the same id twice, an unknown sound and odd sizes", () => {
  const item = { path: "/x.jpg", start: 0, end: 1 };
  assert.equal(check({ media: [{ id: "a", ...item }, { id: "a", ...item }] }).problems[0]!.code, "duplicate-id");
  assert.match(check({ audio: { sounds: [{ sound: "wosh", at: 0 }] } }).problems[0]!.fix, /"whoosh"/);
  assert.match(check({ size: { width: 1081, height: 1920 } }).problems[0]!.fix, /1082/);
});

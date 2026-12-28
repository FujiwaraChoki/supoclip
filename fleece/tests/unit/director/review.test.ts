import assert from "node:assert/strict";
import { test } from "node:test";
import { reviewVideo } from "../../../src/director/review.ts";
import { FleeceError } from "../../../src/errors.ts";
import type { ModelRequest } from "../../../src/types.ts";
import { projectSaying } from "./fixtures.ts";

const project = projectSaying("This kite cost one point five million dollars and it still crashed");
project.scenes = [{ id: "stat1", template: "stat@1", start: "@w3", end: "@w7.end", props: { value: "$1.5M" } }];
const defect = (more: object) => ({ time: 1, kind: "overlap", severity: "major", what: "Two texts collide.", shown: "", fix: "Move one.", scene: "stat1", ...more });

async function review(json: unknown) {
  const asked: ModelRequest[] = [];
  const result = await reviewVideo({ project, frames: ["/tmp/sheet.jpg"] }, async (request) => { asked.push(request); return { json }; });
  return { result, asked: asked[0]! };
}

test("the model gets the words and the scenes with their times", async () => {
  const { asked, result } = await review({ score: 8, defects: [] });
  assert.equal(asked.step, "review");
  assert.match(asked.text, /point@1\.6/);
  assert.match(asked.text, /stat1 \(stat@1\), 1\.2 to 3\.2 s/);
  assert.deepEqual(result, { score: 8, defects: [], usage: { inputTokens: 0, outputTokens: 0 } });
});

test("a corrected name is the right one, so the model is not told the misheard one", async () => {
  const asked: ModelRequest[] = [];
  const corrected = { ...project, captions: { replace: { "@w1": "Kyte" } } };
  await reviewVideo({ project: corrected, frames: [] }, async (request) => { asked.push(request); return { json: { score: 8, defects: [] } }; });
  assert.match(asked[0]!.text, /This@0\.0 Kyte@0\.4/);
});

test("defects are sorted and tidied, and correct facts are not defects", async () => {
  const { result } = await review({ score: 14, defects: [
    defect({ time: 99, scene: "made-up" }), defect({ time: 2, kind: "wrong-fact", shown: "$1.5M" }), defect({ time: 0.5, kind: "wrong-fact", shown: "$2M" }), defect({ time: "x", kind: "weird", severity: "?" }),
  ] });
  assert.equal(result.score, 10);
  assert.deepEqual(result.defects.map((d) => [d.time, d.kind, d.severity, d.scene]), [[0, "other", "minor", "stat1"], [0.5, "wrong-fact", "major", "stat1"], [4.8, "overlap", "major", undefined]]);
});

test("an answer without a score is a failure, not a zero", async () => {
  for (const json of [null, {}, { score: null, defects: [] }, { score: 5 }]) await assert.rejects(review(json), FleeceError);
});

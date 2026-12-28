import assert from "node:assert/strict";
import { test } from "node:test";
import { createTimeline, resolveProject, validateProject } from "../../../src/project/index.ts";
import type { Project } from "../../../src/types.ts";
import { library, probe, probes, project, speak } from "./fixture.ts";

const codes = (value: unknown) => validateProject(value).problems.map((p) => `${p.code} ${p.where}`);
const quick = (what: string, most: number, work: () => void) => {
  const start = performance.now();
  work();
  assert.ok(performance.now() - start < most, `${what} took ${Math.round(performance.now() - start)} ms`);
};

test("a small file cannot ask for hours of video", () => {
  const long = project({ clips: Array.from({ length: 40 }, () => ({ from: 0, to: 60, speed: 0.5 })) });
  const timeline = createTimeline(long, probes);
  assert.deepEqual(timeline.problems.map((p) => p.code), ["video-too-long"]);
  assert.throws(() => resolveProject(long, { library: library(), probes }), /video-too-long/);
  assert.equal(createTimeline(long, probes, 5000).problems.length, 0, "the host decides");
});

test("lists have a limit, and it is named", () => {
  const scene = { id: "a", template: "stat@1", start: 0, end: 2, props: { value: "9" } };
  assert.deepEqual(codes(project({ clips: Array(501).fill({ from: 0, to: 0.1 }) })), ["too-many clips"]);
  assert.deepEqual(codes(project({ scenes: Array.from({ length: 301 }, (_, i) => ({ ...scene, id: `s${i}` })) })), ["too-many scenes"]);
  assert.deepEqual(codes(project({ captions: { highlight: Array(4000).fill("@'nothing'") } })), ["too-many captions.highlight"]);
});

test("props nested ten thousand deep are a problem, not a crash", () => {
  let deep: unknown = 1;
  for (let i = 0; i < 10_000; i++) deep = [deep];
  assert.deepEqual(codes(project({ scenes: [{ id: "a", template: "stat@1", start: 0, end: 2, props: { value: deep } }] })), ["too-deep project"]);
});

test("hundreds of phrases that are never said are looked up quickly", () => {
  const words = speak(Array.from({ length: 2400 }, (_, i) => `word${i}`).join(" "), 0, 0.3);
  const input: Project = project({
    sources: { main: { path: "/footage/talk.mp4", words } }, clips: [{ from: 0, to: 720 }],
    captions: { highlight: Array.from({ length: 500 }, (_, i) => `@'phrase ${i} nobody says'`) },
  });
  quick("resolving", 2500, () => resolveProject(input, { library: library(), probes: { "/footage/talk.mp4": probe(800) } }));
});

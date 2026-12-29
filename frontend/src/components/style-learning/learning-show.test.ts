import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { LearnedClip, LearningRun } from "@/lib/style-learning";
import { clip, runOf } from "@/test/fake-learning";

import { LearningShow, type Stage } from "./learning-show";

const learned = (id: string, note = `About ${id}.`, changes: Partial<LearnedClip> = {}) => clip(id, { status: "learned", note, mood: "look", group: 0, ...changes });

let said: string[];
let calls: string[];
let view: { revealed: number; finished: boolean };
let show: LearningShow;

function start(run: LearningRun) {
  const stage = new Proxy({ animated: true }, {
    get: (target, name: string) => name in target ? target[name as "animated"] : (...args: unknown[]) => {
      if (["look", "settle", "release", "morph", "dispose"].includes(name)) calls.push(`${name} ${args.slice(0, 2).join(" ")}`.trim());
    },
  }) as Stage;
  show = new LearningShow(run, stage, {
    start: "start", welcome: "welcome", again: "again", comparing: "comparing", last: "last",
    looking: (at, total) => `looking ${at}/${total}`, found: (count) => `found ${count}`, failed: (code) => `failed ${code}`,
  }, {
    say: (text) => { if (said.at(-1) !== text) said.push(text); },
    layOutStyles: () => [], reveal: (count) => { view.revealed = count; }, finished: () => { view.finished = true; },
  });
  void show.play();
}
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms);

beforeEach(() => {
  vi.useFakeTimers();
  [said, calls, view] = [[], [], { revealed: 0, finished: false }];
});
afterEach(() => {
  show.stop();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("plays notes one at a time, then says what it is really looking at while it waits", async () => {
  start(runOf([clip("a"), clip("b"), clip("c")]));
  show.update(runOf([learned("a"), learned("b"), clip("c")]));
  await pass(2600);
  expect(said).toEqual(["start", "About a."]);
  await pass(20_000);
  expect(said).toEqual(["start", "About a.", "About b.", "looking 3/3"]);
  expect(calls.filter((call) => !call.startsWith("look null"))).toEqual(["look a", "settle a 0", "look b", "settle b 0", "look c"]);
});

it("hears a note once, though it comes as an event and with the run", async () => {
  const run = runOf([clip("a"), clip("b")]);
  start(run);
  await pass(2400);
  show.hear({ type: "note", clip_id: "a", text: "About a.", mood: "found", group: 0, learned: 1, total: 2 });
  await pass(500);
  show.update(runOf([learned("a"), clip("b")]));
  await pass(20_000);
  expect(said.filter((text) => text === "About a.")).toHaveLength(1);
});

it("doesn't replay what it already said when somebody comes back", async () => {
  start(runOf([learned("a"), learned("b"), clip("c", { status: "looking" })]));
  await pass(6000);
  expect(said).toEqual(["welcome", "looking 3/3"]);
});

it("shows the steps after the last clip, and keeps the last one up", async () => {
  start(runOf([learned("a")]));
  await pass(3000);
  expect(said).toEqual(["welcome", "comparing"]);
  show.hear({ type: "step", text: "Naming your styles." });
  await pass(30_000);
  expect(said).toEqual(["welcome", "comparing", "Naming your styles."]);
});

it("moves a clip whose style turned out to be another, and takes back one that is looked at again", async () => {
  start(runOf([learned("a"), learned("b"), clip("c")]));
  await pass(3000);
  calls = [];
  show.update(runOf([learned("a", undefined, { group: 1 }), clip("b"), clip("c")]));
  expect(calls).toEqual(["settle a 1", "release b"]);
});

it("ends with the styles once the run is ready, without a long queue in front of it", async () => {
  const ids = ["a", "b", "c", "d", "e", "f"];
  start(runOf(ids.map((id) => clip(id))));
  const style = { id: "s", position: 0, name: "Style", settings: {}, logo: null, limits: [], kept: true, preset_id: null };
  show.update(runOf(ids.map((id) => learned(id)), { status: "ready", styles: [style] }));
  await pass(13_000);
  expect(said).toEqual(["start", "About f.", "last", "found 1"]);
  expect(calls.filter((call) => call.startsWith("settle"))).toHaveLength(6);
  expect(view).toEqual({ revealed: 1, finished: true });
});

it("says why it stopped, and goes on when it is started again", async () => {
  const clips = [clip("a"), clip("b"), clip("c")];
  start(runOf(clips));
  await pass(5000);
  show.update(runOf(clips, { status: "failed", error_code: "learner_unavailable" }));
  await pass(5000);
  expect(said.at(-1)).toBe("failed learner_unavailable");
  show.update(runOf(clips));
  await pass(3000);
  expect(said.slice(-2)).toEqual(["again", "looking 1/3"]);
});

it("waits while nobody can see it", async () => {
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  start(runOf([clip("a"), clip("b")]));
  show.update(runOf([learned("a"), clip("b")]));
  await pass(30_000);
  expect(said).toEqual(["start"]);
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  await pass(1000);
  expect(said).toEqual(["start", "About a."]);
});

it("is over at once when the page is left", async () => {
  start(runOf([clip("a")]));
  show.stop();
  await pass(60_000);
  expect(said).toEqual(["start"]);
  expect(calls).toEqual(["dispose"]);
});

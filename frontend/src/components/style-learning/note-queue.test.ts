import { expect, it } from "vitest";

import type { Mood } from "@/lib/style-learning";

import { nextRemark } from "./note-queue";

const remarks = (...moods: Mood[]) => moods.map((mood, index) => ({ clip: String(index), text: `note ${index}`, mood }));
const ids = (list: { clip: string }[]) => list.map(({ clip }) => clip);

it("says notes in the order they came while few are waiting", () => {
  const { say, quiet, rest } = nextRemark(remarks("look", "odd", "found"), 4);
  expect([say?.clip, ids(quiet), ids(rest)]).toEqual(["0", [], ["1", "2"]]);
  expect(nextRemark([], 4)).toEqual({ say: null, quiet: [], rest: [] });
});

it("catches up after a burst: found styles are said, then the newest, and every clip still gets its place", () => {
  const waiting = remarks("look", "look", "found", "look", "odd", "look", "found", "look");
  const { say, quiet, rest } = nextRemark(waiting, 4);
  expect([say?.clip, ...ids(rest)]).toEqual(["2", "4", "6", "7"]);
  expect(ids(quiet)).toEqual(["0", "1", "3", "5"]);
});

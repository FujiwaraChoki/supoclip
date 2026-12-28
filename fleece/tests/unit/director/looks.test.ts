import assert from "node:assert/strict";
import { test } from "node:test";
import { looks } from "../../../src/director/looks.ts";
import { timelineOf } from "../../../src/director/spoken.ts";
import type { Project, Shot } from "../../../src/types.ts";

function at(duration: number, cuts: number[], most?: number): number[] {
  const edges = [0, ...cuts, duration];
  const shots: Shot[] = edges.slice(1).map((end, i) => ({ start: edges[i]!, end }));
  const project: Project = { fleece: 1, sources: { main: { path: "/media/talk.mp4", shots } }, clips: [{ from: 0, to: duration }] };
  return looks(timelineOf(project), project, most);
}
const seen = (moments: number[], from: number, to: number) => moments.filter((t) => t > from && t < to).length;

test("every shot is looked at, a long one every second", () => {
  const moments = at(10, [0.4, 1.2, 6.2]);
  assert.deepEqual([seen(moments, 0, 0.4), seen(moments, 0.4, 1.2), seen(moments, 1.2, 6.2), seen(moments, 6.2, 10)], [1, 1, 5, 4]);
  assert.deepEqual(moments, moments.toSorted((a, b) => a - b));
});

test("a long video spreads its pictures, and a frantic one leaves out shots rather than ask for hundreds", () => {
  const long = at(180, [10, 90]);
  assert.ok(long.length <= 48 && long.length > 38, `${long.length}`);
  assert.ok(seen(long, 0, 10) >= 2);
  assert.ok(at(60, Array.from({ length: 119 }, (_, i) => (i + 1) / 2)).length <= 48);
});

import type { Project, Subject } from "../types.ts";
import type { Timeline } from "../project/index.ts";
import { pictureCuts } from "./spoken.ts";

/** More pictures than this are more than a model looks at with care. */
const MOST = 48;

/** Moments of the finished video that show every shot, one a second as long as there are not too many. People, things and the camera move. */
export function looks(timeline: Timeline, project: Project, most = MOST): number[] {
  const edges = [0, ...pictureCuts(timeline, project), timeline.duration];
  const shots = edges.slice(1).map((end, i) => ({ start: edges[i]!, length: end - edges[i]! })).filter((s) => s.length > 2 / timeline.fps);
  const counts = (every: number): number[] => shots.map((s) => Math.max(1, Math.round(s.length / every)));
  let every = 1;
  while (every < timeline.duration && counts(every).reduce((a, b) => a + b, 0) > most) every *= 1.2;
  const moments = shots.flatMap(({ start, length }, i) => {
    const count = counts(every)[i]!;
    return Array.from({ length: count }, (_, n) => start + (length * (n + 0.5)) / count);
  });
  return moments.filter((_, i) => i % Math.ceil(moments.length / most) === 0);
}

/** What the model says about one numbered picture, in percent of it. */
export interface Look { picture: number; left: number; top: number; right: number; bottom: number }

/** The subjects as each source keeps them: fractions of its frame at its own seconds. */
export function toSubjects(answers: Look[], moments: number[], timeline: Timeline): Record<string, Subject[]> {
  const subjects: Record<string, Subject[]> = {};
  for (const { picture, left, top, right, bottom } of answers) {
    const at = moments[picture - 1], place = at === undefined ? undefined : timeline.toSource(at);
    if (!place || left < 0 || top < 0 || right > 100 || bottom > 100 || right - left < 1 || bottom - top < 1) continue;
    (subjects[place.source] ??= []).push({ t: Math.round(place.seconds * 1000) / 1000, x: left / 100, y: top / 100, w: (right - left) / 100, h: (bottom - top) / 100 });
  }
  return subjects;
}

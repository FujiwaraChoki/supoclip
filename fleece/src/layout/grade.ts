import type { FaceSample, Grade, Shot } from "../types.ts";

/** What a phone needs to see something in daylight: blacks that are black, lights that are bright, a middle that is not mud. */
const WANTED = { low: 0.025, mid: 0.36, high: 0.94 };
/** More than this looks processed, and shows the noise. Night stays night. */
const MOST = { stretch: 1.32, gamma: 1.2 };
const COLOUR = 1.14;
/** Nothing in the picture is dark, though its middle is light: a flare or a fogged lens lies over it. That goes, or most of it. */
const HAZE = { low: 0.14, mid: 0.45, black: 0.18, gamma: 0.85 };

const median = (values: number[]): number => values.toSorted((a, b) => a - b)[values.length >> 1]!;
const round = (value: number, step: number): number => Math.round(value / step) * step;

/** One correction per shot, from how light its pictures are. Shots that measure alike get the same. Times are output seconds. */
export function gradeShots(shots: Shot[], samples: FaceSample[]): Grade[] {
  const grades: Grade[] = [];
  for (const { start, end } of shots) {
    const seen = samples.filter((s) => s.t >= start && s.t < end).flatMap((s) => s.light ?? []);
    if (seen.length === 0) continue;
    const [low, mid, high] = [median(seen.map((l) => l.low)), median(seen.map((l) => l.mid)), median(seen.map((l) => l.high))];
    // Nothing to see at all, such as a black frame between two shots.
    if (high < 0.08) continue;
    const hazy = low >= HAZE.low && mid >= HAZE.mid;
    const from = round(Math.max(0, Math.min(hazy ? HAZE.black : 0.1, low - WANTED.low)), 0.01);
    const stretch = round(Math.min(MOST.stretch, Math.max(1, WANTED.high / Math.max(0.05, high - from))), 0.04);
    const middle = Math.min(0.98, Math.max(0.01, (mid - from) * stretch));
    const gamma = round(Math.min(MOST.gamma, Math.max(hazy ? HAZE.gamma : 1, Math.log(middle) / Math.log(WANTED.mid))), hazy ? 0.05 : 0.1);
    // Two shots of one camera never measure quite the same, and must not look different.
    const like = grades.find((g) => Math.abs(g.black - from) < 0.015 && Math.abs(g.stretch - stretch) < 0.06 && Math.abs(g.gamma - gamma) < 0.15);
    const last = grades.at(-1);
    if (last && last === like && Math.abs(last.end - start) < 1e-3) last.end = end;
    else grades.push(like ? { ...like, start, end } : { start, end, black: from, stretch, gamma, colour: COLOUR });
  }
  return grades;
}

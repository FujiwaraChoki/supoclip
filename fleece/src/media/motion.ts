import type { FocusKey } from "../types.ts";

/**
 * A value over time as cubic pieces, in frames. The same pieces become FFmpeg expressions for the render and
 * numbers for everything decided in Node, so the two cannot disagree.
 */
export interface Piece {
  from: number;
  to: number;
  /** c0 + c1·u + c2·u² + c3·u³ with u running from 0 at `from` to 1 at `to`. */
  c: readonly [number, number, number, number];
}
export type Track = Piece[];

const hold = (from: number, to: number, value: number): Piece => ({ from, to, c: [value, 0, 0, 0] });
const isConstant = (p: Piece): boolean => p.c[1] === 0 && p.c[2] === 0 && p.c[3] === 0;

export const constant = (value: number): Track => [hold(0, Infinity, value)];
export const ramp = (frames: number, from: number, to: number): Track => [{ from: 0, to: frames, c: [from, to - from, 0, 0] }];
/** One value per frame. */
export function held(values: number[]): Track {
  const track: Track = [];
  values.forEach((value, f) => {
    if (track.at(-1)?.c[0] === value) track.at(-1)!.to = f + 1;
    else track.push(hold(f, f + 1, value));
  });
  return track;
}
export const isStepped = (track: Track): boolean => track.every(isConstant);

export function sample(track: Track, frame: number): number {
  const p = track.find((piece) => frame < piece.to) ?? track.at(-1)!;
  if (isConstant(p)) return p.c[0];
  const u = Math.min(1, Math.max(0, (frame - p.from) / (p.to - p.from)));
  return p.c[0] + u * (p.c[1] + u * (p.c[2] + u * p.c[3]));
}

/**
 * One coordinate of the focus. `ease` says how a key is reached: "cut" jumps when its time comes, "smooth" (the
 * default) glides there from the key before. A run of smooth keys becomes one curve that does not stop at every key
 * and never overshoots (monotone cubic interpolation); two keys alone give a plain ease in and out. src/layout works
 * out where faces end up with the same curve, so the two must change together.
 */
export function focusTrack(keys: FocusKey[], start: number, fps: number, value: (key: FocusKey) => number): Track {
  // Rounded like the fps filter rounds footage, so a crop changes on the very frame the shot does.
  const points = keys.map((key) => ({ f: Math.round((key.t - start) * fps + 1e-3), v: value(key), smooth: key.ease !== "cut" }));
  const slopes = points.map((p, i) => {
    const before = points[i - 1], after = points[i + 1];
    if (!before || !after || !p.smooth || !after.smooth) return 0;
    const [h0, h1] = [p.f - before.f, after.f - p.f];
    const [d0, d1] = [(p.v - before.v) / h0, (after.v - p.v) / h1];
    if (!(h0 > 0 && h1 > 0) || d0 * d1 <= 0) return 0;
    const [w0, w1] = [2 * h1 + h0, h1 + 2 * h0];
    return (w0 + w1) / (w0 / d0 + w1 / d1);
  });
  const track: Track = [];
  points.forEach((p, i) => {
    const next = points[i + 1];
    const from = i === 0 ? 0 : p.f;
    const to = next ? next.f : Infinity;
    if (to <= from) return;
    if (!next?.smooth || next.v === p.v) return void track.push(hold(from, to, p.v));
    const [length, rise] = [to - p.f, next.v - p.v];
    const [m0, m1] = [slopes[i]! * length, slopes[i + 1]! * length];
    track.push({ from: p.f, to, c: [p.v, m0, 3 * rise - 2 * m0 - m1, m0 + m1 - 2 * rise] });
  });
  return track.length ? track : [hold(0, Infinity, points.at(-1)!.v)];
}

const PUNCH_IN = 0.1;
const PUNCH_OUT = 0.35;

/** Zoom factor of the punches: about three frames in, held, then eased back. A new punch starts from wherever the last one is. */
export function punchTrack(punches: { at: number; amount: number; hold: number }[], start: number, frames: number, fps: number): Track {
  const track: Track = [];
  const push = (from: number, to: number, c: Piece["c"]) => { if (to > from) track.push({ from, to, c }); };
  let level = 0;
  let end = 0;
  for (const { at, amount, hold: held } of [...punches].sort((a, b) => a.at - b.at)) {
    // One frame early: the frame on the word itself already shows the zoom begin.
    const from = Math.round((at - start) * fps) - 1;
    const releaseEnd = from + (PUNCH_IN + held + PUNCH_OUT) * fps;
    if (releaseEnd <= 0 || from >= frames) continue;
    level = track.length ? sample(track, from) - 1 : 0;
    while (track.length && track.at(-1)!.from >= from) track.pop();
    const last = track.at(-1);
    if (last && last.to > from) {
      // Cut the running piece short without changing its shape.
      const k = (from - last.from) / (last.to - last.from);
      last.to = from;
      last.c = [last.c[0], last.c[1] * k, last.c[2] * k * k, last.c[3] * k * k * k];
    } else push(end, from, [1, 0, 0, 0]);
    const rise = amount - level;
    const top = from + PUNCH_IN * fps;
    push(from, top, [1 + level, 3 * rise, -3 * rise, rise]);
    push(top, top + held * fps, [1 + amount, 0, 0, 0]);
    push(top + held * fps, releaseEnd, [1 + amount, 0, -3 * amount, 2 * amount]);
    end = releaseEnd;
  }
  push(end, Infinity, [1, 0, 0, 0]);
  return track;
}

/** Something that arrives: a third too large at first, and in its place after a fifth of a second. */
export const arrival = (fps: number): Track => [
  { from: 0, to: 0.22 * fps, c: [1.32, -3 * 0.32, 3 * 0.32, -0.32] },
  { from: 0.22 * fps, to: Infinity, c: [1, 0, 0, 0] },
];

export const number = (value: number): string => String(+value.toFixed(9));

/** FFmpeg expression for a track, given the expression of the frame number. A balanced tree: its parser allows 100 nested levels. */
export function expression(track: Track, frame: string): string {
  if (track.length > 1) {
    const middle = track.length >> 1;
    return `if(lt(${frame},${number(track[middle]!.from)}),${expression(track.slice(0, middle), frame)},${expression(track.slice(middle), frame)})`;
  }
  const { from, to, c } = track[0]!;
  if (isConstant(track[0]!)) return number(c[0]);
  const u = `clip((${frame}+${number(-from)})/${number(to - from)},0,1)`;
  return `(st(9,${u})*0+${number(c[0])}+ld(9)*(${number(c[1])}+ld(9)*(${number(c[2])}+ld(9)*${number(c[3])})))`;
}

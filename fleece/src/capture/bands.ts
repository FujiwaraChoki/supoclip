import type { Strip } from "./captions.ts";
import type { Rows } from "./png.ts";

/** Frames `from` up to but not including `to`, and the only rows that are not transparent during them. */
export interface Band extends Rows { from: number; to: number; strip?: Strip }

/** Getting another band ready costs FFmpeg about as much as blending this many whole frames. */
const WORTH_A_BAND = 8;
/** Keeps the filter graph of an hour of captions within reason. */
const MOST_BANDS = 200;

/**
 * Splits a video into stretches of time that each get by with few rows, so that FFmpeg only blends those: captions need a
 * tenth of the frame, and a blank stretch nothing. Neighbours are joined, the cheapest first, until every join would cost
 * more than a band of its own.
 */
export function cutBands(frames: Rows[], height: number): Band[] {
  const bands: Band[] = [];
  frames.forEach(({ top, bottom }, f) => {
    const last = bands.at(-1);
    // Whole pairs of rows, because chroma has half as many, and a pair to spare for the filter that halves them.
    const rows = bottom > top ? { top: Math.max(0, top - (top % 2) - 2), bottom: Math.min(height, bottom + (bottom % 2) + 2) } : { top: height, bottom: 0 };
    if (last && last.top === rows.top && last.bottom === rows.bottom) last.to = f + 1;
    else bands.push({ from: f, to: f + 1, ...rows });
  });
  const join = (a: Band, b: Band): Band => ({ from: a.from, to: b.to, top: Math.min(a.top, b.top), bottom: Math.max(a.bottom, b.bottom) });
  const size = ({ from, to, top, bottom }: Band): number => (to - from) * Math.max(0, bottom - top);
  const extra = bands.slice(1).map((band, i) => size(join(bands[i]!, band)) - size(bands[i]!) - size(band));
  while (extra.length) {
    const i = extra.reduce((best, cost, at) => (cost < extra[best]! ? at : best), 0);
    if (extra[i]! > WORTH_A_BAND * height && bands.length <= MOST_BANDS) break;
    bands.splice(i, 2, join(bands[i]!, bands[i + 1]!));
    extra.splice(i, 1);
    for (const at of [i - 1, i]) {
      if (at >= 0 && at < extra.length) extra[at] = size(join(bands[at]!, bands[at + 1]!)) - size(bands[at]!) - size(bands[at + 1]!);
    }
  }
  return bands.filter((band) => band.bottom > band.top);
}

/** Fits a sentence into a box: as large as it goes, in as few and as even rows as possible. Pure. */

export const LINE_HEIGHT = 1.12;
const MAX_ROWS = 7;
const MAX_LENGTH = 240;
// Chinese and Japanese have no spaces: any character can start a row, except closing punctuation.
const WIDE = /[\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF]/;
const CLOSING = /^[、。，．：；！？）】》」』”’…%,.!?;:)]/;

export const isWide = (text: string) => WIDE.test(text);

/** Chinese in words where the browser knows them, or in characters. */
function wideParts(text: string): string[] {
  if (typeof Intl !== "undefined" && "Segmenter" in Intl) {
    return [...new Intl.Segmenter("zh", { granularity: "word" }).segment(text)].map(({ segment }) => segment);
  }
  return text.match(new RegExp(`${WIDE.source}|[^${WIDE.source.slice(1, -1)}]+`, "g")) ?? [];
}

/** The pieces a row can break between. `gap` says whether a space goes in front. */
function pieces(text: string): { text: string; gap: boolean }[] {
  const out: { text: string; gap: boolean }[] = [];
  for (const word of text.trim().split(/\s+/)) {
    let first = true;
    for (const part of WIDE.test(word) ? wideParts(word) : word.match(/.{1,28}/gu) ?? []) {
      const last = out.at(-1);
      if (last && !first && CLOSING.test(part)) last.text += part;
      else out.push({ text: part, gap: first });
      first = false;
    }
  }
  return out;
}

/** `measure` is the width of a text at size 1. `size` is the largest the letters may be. */
export function fitWords(
  text: string, measure: (text: string) => number, box: { width: number; height: number; size: number },
): { rows: string[]; size: number } {
  const clean = text.trim();
  const parts = pieces(clean.length > MAX_LENGTH ? `${clean.slice(0, MAX_LENGTH).trimEnd()}…` : clean);
  if (!parts.length) return { rows: [], size: box.size };
  const space = measure("n n") - measure("nn");
  const widths = parts.map((part) => measure(part.text));
  // at[i]: where piece i begins when everything is on one row
  const at = [0];
  parts.forEach((_, index) => at.push(at[index] + (index && parts[index].gap ? space : 0) + widths[index]));
  const width = (from: number, to: number) => at[to] - at[from] - (from && parts[from].gap ? space : 0);

  let best = { size: 0, cuts: [0, parts.length] };
  let widest: number[] = parts.map((_, index) => width(0, index + 1));
  let from: number[][] = [];
  for (let rows = 1; rows <= Math.min(MAX_ROWS, parts.length); rows++) {
    if (rows > 1) {
      // The most even way to set the first pieces in `rows` rows, from the most even way in one row less.
      const next = widest.map(() => Infinity);
      const cut = widest.map(() => 0);
      for (let end = rows - 1; end < parts.length; end++) {
        for (let start = end; start >= rows - 1; start--) {
          const last = width(start, end + 1);
          if (last >= next[end]) break;
          const whole = Math.max(widest[start - 1], last);
          if (whole < next[end]) { next[end] = whole; cut[end] = start; }
        }
      }
      widest = next;
      from = [...from, cut];
    }
    const size = Math.min(box.size, box.width / widest[parts.length - 1], box.height / (rows * LINE_HEIGHT));
    if (size > best.size * 1.02) {
      const cuts = [parts.length];
      for (let row = from.length - 1; row >= 0; row--) cuts.unshift(from[row][cuts[0] - 1]);
      best = { size, cuts: [0, ...cuts] };
    }
  }
  const rows = best.cuts.slice(1).map((end, row) =>
    parts.slice(best.cuts[row], end).map((part, index) => (index && part.gap ? " " : "") + part.text).join(""));
  return { rows, size: best.size };
}

/** How long a sentence stays before the next one may come, in milliseconds. */
export function readingTime(text: string) {
  let units = 0;
  for (const character of text) units += WIDE.test(character) ? 2.6 : 1;
  return Math.max(1600, Math.min(6500, 900 + units * 46));
}

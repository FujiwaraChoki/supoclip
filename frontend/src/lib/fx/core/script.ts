// Text rules for scripts whose letters join, combine or run right to left (Arabic, Hebrew, Hindi, Tamil, Thai, ...).
// Pure. Latin, Cyrillic, Greek and CJK text comes back unchanged from every function here.

/** Hebrew to Myanmar, Khmer to Mongolian, the Arabic presentation forms, and any letter with a combining mark. */
const JOINED = /[\u0590-\u109F\u1780-\u18AF\uFB1D-\uFDFF\uFE70-\uFEFC]|\p{L}\p{M}/u;
const RTL = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC]/u;
const RTL_LETTER = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC]/gu;
const LETTER = /\p{L}/gu;
const RLM = "\u200F";

/** Letters that must be drawn as one word: letter spacing or one glyph at a time breaks them apart. */
export const joinsLetters = (text: string): boolean => JOINED.test(text);

/** Letter spacing for `text`: none where it would tear joined letters apart. */
export const letterSpacingFor = (text: string, spacing: number): number => (spacing !== 0 && joinsLetters(text) ? 0 : spacing);

/** Width that letter spacing adds to `text`. */
export const spacingWidth = (text: string, spacing: number): number =>
  letterSpacingFor(text, spacing) * Math.max(0, Array.from(text).length - 1);

/** True when at least half of the letters are written right to left. */
export function readsRightToLeft(text: string): boolean {
  if (!RTL.test(text)) return false;
  return 2 * (text.match(RTL_LETTER)?.length ?? 0) >= (text.match(LETTER)?.length ?? 0);
}

/** `text` for a canvas that lays text out left to right: closing punctuation of an Arabic word goes to its left. */
export const directedText = (text: string): string => (readsRightToLeft(text) ? `${RLM}${text}${RLM}` : text);

/**
 * The order in which a line's words stand from left to right. A line that reads right to left is reversed, with runs
 * of left-to-right words ("New York") kept in their own order; an Arabic phrase in an English line is reversed alone.
 */
export function visualOrder(words: readonly string[]): number[] {
  const order = words.map((_, i) => i);
  if (!words.some((w) => RTL.test(w))) return order;
  const base = readsRightToLeft(words.join(" "));
  const against = words.map((w) => readsRightToLeft(w) !== base && /\p{L}/u.test(w));
  const out: number[] = [];
  for (let i = 0; i < words.length; i++) {
    let end = i;
    while (against[i] && end + 1 < words.length && against[end + 1]) end++;
    const run = order.slice(i, end + 1);
    out.push(...run.reverse());   // reversed against the base; for a right-to-left line the whole is turned below
    i = end;
  }
  return base ? out.reverse() : out;
}

/** `text` up to its last letter, digit or character of `keep`, with the vowel signs that belong to it. */
export const trimAfterWord = (text: string, keep: string): string =>
  new RegExp(`^.*[\\p{L}\\p{N}${keep}]\\p{M}*`, "su").exec(text)?.[0] ?? "";

/** Left edge of each word (in reading order) on a line that starts at `left`. */
export function wordLefts(words: readonly string[], widths: readonly number[], space: number, left: number): number[] {
  const lefts: number[] = [];
  let x = left;
  for (const i of visualOrder(words)) { lefts[i] = x; x += widths[i] + space; }
  return lefts;
}

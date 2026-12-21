// Where written text has a space between two spoken words (mirror of backend/src/word_spacing.py). Captions keep one
// word per entry so each can light up on its own; Chinese, Japanese, Thai, Lao, Khmer and Burmese put no space between
// them. A word in another script (or a number) next to one of these keeps its spaces.

import { letterSpacingFor, visualOrder } from "./script.ts";

const NO_SPACE = "\\u3005\\u3007\\u3040-\\u30ff\\u31f0-\\u31ff\\uff66-\\uff9f\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff"
  + "\\u{20000}-\\u{2fa1f}\\u0e00-\\u0eff\\u1780-\\u17ff\\u1000-\\u109f";
/** Full-width marks bring their own blank, so no space goes next to them. */
const OPENING = "（「『【《〈", CLOSING = "。，、！？；：）」』】》〉";
const HAS_NO_SPACE = new RegExp(`[${NO_SPACE}]`, "u");
const ENDS_TIGHT = new RegExp(`[${NO_SPACE}][^\\p{L}\\p{N}]*$|[${OPENING}${CLOSING}]$`, "u");
const STARTS_TIGHT = new RegExp(`^[^\\p{L}\\p{N}]*[${NO_SPACE}]|^[${OPENING}${CLOSING}]`, "u");
const NO_LETTERS = /^[^\p{L}\p{N}]*$/u;
/** One word of a script without spaces with the marks that belong to it, or a run of anything else. */
const ATOMS = new RegExp(
  `[${OPENING}“‘]*[${NO_SPACE}]\\p{M}*[${CLOSING}”’,.!?;:…]*|[${OPENING}“‘]*[^${NO_SPACE}${OPENING}${CLOSING}]+[${CLOSING}]*|.`, "gu");

const fullWidth = (char: string) => OPENING.includes(char) || CLOSING.includes(char);

/** Whether a space is written between two neighbouring words. */
export function needsSpace(left: string, right: string): boolean {
  if (!HAS_NO_SPACE.test(left) && !HAS_NO_SPACE.test(right)
    && !fullWidth(left.slice(-1)) && !fullWidth(right.charAt(0))) return true;
  if (fullWidth(left.slice(-1)) || fullWidth(right.charAt(0))) return false;
  const tightLeft = ENDS_TIGHT.test(left), tightRight = STARTS_TIGHT.test(right);
  // A mark on its own (a dash, a quote) goes with its neighbour.
  return !((tightLeft || NO_LETTERS.test(left)) && (tightRight || NO_LETTERS.test(right)));
}

/** Words as one written line. */
export const joinWords = (words: readonly string[]): string =>
  words.reduce((line, word, i) => line + (i && needsSpace(words[i - 1], word) ? " " : "") + word, "");

/** Width of a laid-out line: its words and the gaps between them (`gaps[i]` stands after word i). */
export const lineWidth = (line: readonly number[], widths: readonly number[], gaps: readonly number[]): number =>
  line.reduce((sum, i, k) => sum + widths[i] + (k ? gaps[line[k - 1]] : 0), 0);

/** The gap after each word: `space`, or the letter spacing `tight` where the script writes none (not for joined letters). */
export const wordGaps = (texts: readonly string[], space: number, tight = 0): number[] =>
  texts.map((text, i) => (i + 1 < texts.length && !needsSpace(text, texts[i + 1]) ? letterSpacingFor(text + texts[i + 1], tight) : space));

/**
 * Left edge of each word (in reading order) on a line that starts at `left`; `gaps[i]` stands after word i. Words
 * written without a space between them stay together, left to right, wherever a right-to-left line puts them.
 */
export function wordLefts(words: readonly string[], widths: readonly number[], gaps: readonly number[], left: number): number[] {
  const runs: number[][] = [];
  words.forEach((word, i) => { if (i && !needsSpace(words[i - 1], word)) runs[runs.length - 1].push(i); else runs.push([i]); });
  const between = runs.map((run) => gaps[run[run.length - 1]]);
  const lefts: number[] = [];
  let x = left;
  visualOrder(runs.map((run) => run.map((i) => words[i]).join(""))).forEach((r, at) => {
    runs[r].forEach((i, k) => { lefts[i] = x; x += widths[i] + (k + 1 < runs[r].length ? gaps[i] : 0); });
    x += between[at];
  });
  return lefts;
}

/** `text` without the spaces its script does not write ("今 天 用 iPhone" → "今天用 iPhone"). */
export function writtenText(text: string): string {
  return HAS_NO_SPACE.test(text) ? joinWords(text.trim().split(/\s+/)) : text;
}

/**
 * The words of a typed line. Text without spaces is cut back into the words of `spoken` (in their order) where it still
 * says them, so their timing is kept; anything new becomes one word per character, or per run of another script.
 */
export function splitWords(text: string, spoken: readonly string[] = []): string[] {
  const parts = text.trim().split(/\s+/).filter(Boolean);
  if (!HAS_NO_SPACE.test(text)) return parts;
  const known = [...new Set(spoken.filter(Boolean))].sort((a, b) => b.length - a.length);
  const out: string[] = [];
  let next = 0;
  for (const part of parts) {
    let rest = part;
    while (rest) {
      let word = spoken[next] && rest.startsWith(spoken[next]) ? spoken[next] : undefined;
      if (word === undefined) word = known.find((candidate) => HAS_NO_SPACE.test(candidate) && rest.startsWith(candidate));
      // A shorter known word must not cut another script's word in two.
      if (word !== undefined && word !== rest && !HAS_NO_SPACE.test(word) && /^[\p{L}\p{N}]/u.test(rest.slice(word.length))
        && !STARTS_TIGHT.test(rest.slice(word.length))) word = undefined;
      word ??= rest.match(ATOMS)![0];
      const at = spoken.indexOf(word, next);
      if (at >= 0) next = at + 1;
      out.push(word);
      rest = rest.slice(word.length);
    }
  }
  return out;
}

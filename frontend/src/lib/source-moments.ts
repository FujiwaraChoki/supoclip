export type Interval = [number, number];
export interface TimedWord { text: string; start: number; end: number }
export interface MomentJob {
  id: string;
  status: "queued" | "rendering" | "completed" | "failed" | "cancelled";
  progress: number;
  clip_id?: string;
  error?: string;
  start: number;
  end: number;
}
export interface MomentSource {
  duration: number;
  available: Interval[];
  words: TimedWord[];
  transcript: string;
  min_seconds: number;
  max_seconds: number;
  active: MomentJob | null;
}

export function clockText(seconds: number) {
  const ms = Math.round(seconds * 1000);
  const minutes = Math.floor(ms / 60_000);
  const whole = String(Math.floor(ms % 60_000 / 1000)).padStart(2, "0");
  const fraction = String(ms % 1000).padStart(3, "0").replace(/0+$/, "");
  return minutes + ":" + whole + (fraction ? "." + fraction : "");
}

/** Accept seconds, M:SS or H:MM:SS including milliseconds. */
export function parseClock(value: string) {
  const clean = value.trim().replace(",", ".");
  if (!/^(?:\d+:){0,2}\d+(?:\.\d{1,3})?$/.test(clean)) return NaN;
  const parts = clean.split(":").map(Number);
  if (parts.slice(1).some(n => n >= 60)) return NaN;
  return Math.round(parts.reduce((total, n) => total * 60 + n, 0) * 1000) / 1000;
}

export function rangeIssue(source: MomentSource, start: number, end: number) {
  if (!(0 <= start && start < end && end <= source.duration)) return "invalid";
  const length = Math.round((end - start) * 1000) / 1000;
  if (length < source.min_seconds || length > source.max_seconds) return "length";
  if (!source.available.some(([a, b]) => a <= start && b >= end)) return "unavailable";
  return null;
}

/** Offer only parts of the requested cut. Never extend it into other footage. */
export function availableCuts(source: MomentSource, start: number, end: number): Interval[] {
  const result: Interval[] = [];
  for (const [left, right] of source.available) {
    const a = Math.max(left, start);
    const b = Math.min(right, end);
    const seconds = Math.round((b - a) * 1000) / 1000;
    if (seconds >= source.min_seconds && seconds <= source.max_seconds) result.push([a, b]);
  }
  return result;
}

const normalized = (text: string) => text.normalize("NFKD").toLowerCase()
  .replace(/[\p{M}\p{P}\p{Z}\s]/gu, "");

/** Index once per recording. A match addresses either the first and last
 * timed words or an exact slice of untimed text, never invented word times. */
export function transcriptFinder(words: TimedWord[], transcript = "") {
  let text = "";
  const starts: number[] = [];
  const ends: number[] = [];
  function append(value: string, start: number, end: number) {
    const part = normalized(value);
    text += part;
    for (let n = 0; n < part.length; n++) {
      starts.push(start);
      ends.push(end);
    }
  }
  if (words.length) {
    words.forEach((word, i) => append(word.text, i, i));
  } else {
    // Keep astral characters and combining accents intact when highlighting.
    for (const match of transcript.matchAll(/\P{M}\p{M}*/gu)) {
      append(match[0], match.index, match.index + match[0].length);
    }
  }
  return (query: string): Interval[] => {
    const term = normalized(query);
    const matches: Interval[] = [];
    if (!term) return matches;
    for (let i = text.indexOf(term); i >= 0; i = text.indexOf(term, i + term.length)) {
      const first = starts[i];
      if (matches.at(-1)?.[0] !== first) matches.push([first, ends[i + term.length - 1]]);
    }
    return matches;
  };
}

function finishesSentence(words: TimedWord[], i: number) {
  return /[.!?。！？…][”’"'»)]*$/u.test(words[i].text.trim()) ||
    !words[i + 1] || words[i + 1].start - words[i].end >= 1.2;
}

/** Extend to a sentence boundary, including any partial sentence at the cut. */
export function sentenceEdge(words: TimedWord[], edge: "start" | "end", at: number) {
  if (edge === "start") {
    let i = words.length - 1;
    while (i >= 0 && words[i].start >= at - .001) i--;
    if (i < 0) return null;
    while (i > 0 && !finishesSentence(words, i - 1)) i--;
    return words[i].start;
  }
  let i = words.findIndex(word => word.end > at + .001);
  if (i < 0) return null;
  while (!finishesSentence(words, i)) i++;
  return words[i].end;
}

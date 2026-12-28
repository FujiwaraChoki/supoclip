import type { TimeExpr } from "../types.ts";

/** What a TimeExpr says, before anyone knows where the words are. */
export type TimeRef =
  | { kind: "seconds"; value: number }
  | { kind: "video"; edge: "start" | "end" }
  | { kind: "word"; source?: string; index: number; edge: "start" | "end"; nth?: number }
  | { kind: "phrase"; source?: string; text: string; edge: "start" | "end"; nth?: number };

export interface ParsedTime { ref: TimeRef; offset: number }

/** The patterns below are only quick on short texts. */
const MAX_LENGTH = 300;

const NUMBER = String.raw`(?:\d+(?:\.\d*)?|\.\d+)`;
const OFFSET = new RegExp(String.raw`\s*([+-])\s*(${NUMBER})\s*(ms|s)?$`);
const PLAIN = new RegExp(String.raw`^(${NUMBER})\s*(ms|s)?$`);
const SUFFIX = String.raw`((?:\.start|\.end|#\d+)*)`;
const SOURCE = String.raw`(?:([^:'"‘’“”]+):)?`;
const WORD = new RegExp(String.raw`^@${SOURCE}w(\d+)${SUFFIX}$`, "i");
// Greedy up to the last quote, so an apostrophe inside ("@'don't'") is part of the phrase.
const PHRASE = new RegExp(String.raw`^@${SOURCE}['"‘’“”](.+)['"‘’“”]${SUFFIX}$`, "iu");

const amount = (digits: string, unit: string | undefined): number => Number(digits) / (unit === "ms" ? 1000 : 1);

function suffix(text: string): { edge: "start" | "end"; nth?: number } {
  const nth = /#(\d+)/.exec(text)?.[1];
  return { edge: /\.end/i.test(text) ? "end" : "start", ...(nth === undefined ? {} : { nth: Number(nth) }) };
}

function parseBase(text: string): TimeRef | undefined {
  const plain = PLAIN.exec(text);
  if (plain) return { kind: "seconds", value: amount(plain[1]!, plain[2]) };
  if (/^@(start|end)$/i.test(text)) return { kind: "video", edge: text.toLowerCase() === "@end" ? "end" : "start" };
  const word = WORD.exec(text);
  if (word) return { kind: "word", ...(word[1] ? { source: word[1].trim() } : {}), index: Number(word[2]), ...suffix(word[3]!) };
  const phrase = PHRASE.exec(text);
  if (phrase) return { kind: "phrase", ...(phrase[1] ? { source: phrase[1].trim() } : {}), text: phrase[2]!, ...suffix(phrase[3]!) };
  return undefined;
}

export function parseTime(expr: TimeExpr): ParsedTime | undefined {
  if (typeof expr === "number") return Number.isFinite(expr) ? { ref: { kind: "seconds", value: expr }, offset: 0 } : undefined;
  if (expr.length > MAX_LENGTH) return undefined;
  const text = expr.trim();
  const whole = parseBase(text);
  if (whole) return { ref: whole, offset: 0 };
  const offset = OFFSET.exec(text);
  const ref = offset && parseBase(text.slice(0, offset.index).trim());
  if (!ref) return undefined;
  return { ref, offset: amount(offset[2]!, offset[3]) * (offset[1] === "-" ? -1 : 1) };
}

/** What to write instead of an expression that cannot be read. */
export function timeHint(expr: unknown): string {
  const bare = typeof expr === "string" && expr.length <= MAX_LENGTH ? /^@?([\p{L}\p{N}][\p{L}\p{N}' ]*)$/u.exec(expr.trim())?.[1] : undefined;
  if (bare !== undefined && /^\d+$/.test(bare)) return `Write "@w${bare}" for word ${bare}, or "${bare}s" for seconds.`;
  if (bare !== undefined) return `Put spoken words in quotes: "@'${bare}'".`;
  return `Write seconds ("1.5s"), a word ("@w12", "@w12.end"), spoken text ("@'thousand'"), "@start" or "@end", with an optional offset ("@w12 +0.3s").`;
}

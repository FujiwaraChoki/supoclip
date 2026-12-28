import { SPACELESS } from "../text/scripts.ts";
import { FleeceError } from "../errors.ts";
import type { Word } from "../types.ts";

/** One piece of text with the times it came with, in the provider's own unit. */
interface Piece { text: string; start?: number; end?: number; speaker?: string; /** Split off a phrase, so never the rest of the word before it. */ apart?: true }

type Json = Record<string, unknown>;

const isObject = (v: unknown): v is Json => typeof v === "object" && v !== null && !Array.isArray(v);
const objects = (v: unknown): Json[] => (Array.isArray(v) ? v.filter(isObject) : []);
const time = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
const speakerOf = (v: unknown): string | undefined => (typeof v === "string" || typeof v === "number" ? String(v) : undefined);

/**
 * Reads the words of a transcript: AssemblyAI, Whisper (OpenAI, faster-whisper, WhisperX, whisper.cpp), Deepgram,
 * YouTube json3 or Fleece's own list. The result is in seconds, ordered, and no two words overlap.
 */
export function importWords(json: unknown): Word[] {
  const groups = readGroups(json);
  if (!groups) {
    throw new FleeceError({
      code: "words-format", severity: "error", where: "words",
      message: "This is not a transcript format Fleece knows.",
      fix: 'Pass a list like [{"text": "hello", "start": 0.12, "end": 0.4}] with times in seconds, or the untouched JSON from AssemblyAI, Whisper, Deepgram or YouTube (json3).',
    });
  }
  const pieces = groups.flatMap((group) => joinPieces(group.flatMap(splitPhrase)));
  return tidyTimes(toSeconds(pieces));
}

// ── Formats. Each returns groups (sentences, segments or events); pieces are only ever joined inside a group. ──

function readGroups(json: unknown): Piece[][] | undefined {
  if (Array.isArray(json)) {
    if (json.length === 0) return [];
    const items = objects(json);
    if (items.length !== json.length) return undefined;
    if (items.some((item) => Array.isArray(item.words))) return segmentGroups(items); // faster-whisper: a list of segments
    return items.every((item) => wordText(item) !== undefined) ? [items.map(wordPiece)] : undefined;
  }
  if (!isObject(json)) return undefined;
  if (Array.isArray(json.events)) return json3Groups(objects(json.events));
  if (Array.isArray(json.transcription)) return whisperCppGroups(objects(json.transcription));
  if (isObject(json.results) && Array.isArray(json.results.channels)) return deepgramGroups(objects(json.results.channels));
  if (Array.isArray(json.words) && (json.words.length > 0 || !Array.isArray(json.segments))) return readGroups(json.words);
  if (Array.isArray(json.segments)) return segmentGroups(objects(json.segments));
  return undefined;
}

const wordText = (item: Json): string | undefined =>
  [item.punctuated_word, item.text, item.word].find((v): v is string => typeof v === "string");

const wordPiece = (item: Json): Piece => ({ text: wordText(item) ?? "", start: time(item.start), end: time(item.end), speaker: speakerOf(item.speaker) });

function segmentGroups(segments: Json[]): Piece[][] {
  return segments.map((segment) => Array.isArray(segment.words)
    ? objects(segment.words).map((w) => ({ ...wordPiece(w), speaker: speakerOf(w.speaker ?? segment.speaker) }))
    : [wordPiece(segment)]);
}

function deepgramGroups(channels: Json[]): Piece[][] {
  const perChannel = channels.map((channel, index) =>
    objects(objects(channel.alternatives)[0]?.words).map(wordPiece).map((p) => (channels.length > 1 ? { ...p, speaker: p.speaker ?? String(index) } : p)));
  return [perChannel.flat().sort((a, b) => (a.start ?? 0) - (b.start ?? 0))];
}

/** whisper.cpp: tokens with `-ojf`, otherwise one entry per word with `-ml 1`. */
function whisperCppGroups(entries: Json[]): Piece[][] {
  const piece = (item: Json): Piece => {
    const offsets = isObject(item.offsets) ? item.offsets : {};
    return { text: String(item.text ?? ""), start: time(offsets.from), end: time(offsets.to) };
  };
  if (entries.some((entry) => Array.isArray(entry.tokens))) {
    return entries.map((entry) => objects(entry.tokens).map(piece).filter((p) => !/^\s*(\[_.*\]|<\|.*\|>)\s*$/.test(p.text)));
  }
  return [entries.map(piece)];
}

function json3Groups(events: Json[]): Piece[][] {
  const groups = events.map((event) => {
    const start = time(event.tStartMs) ?? 0;
    const segs = objects(event.segs).filter((s) => typeof s.utf8 === "string" && s.utf8.trim() !== "");
    const offset = (index: number) => { const s = segs[index]; return s ? start + (time(s.tOffsetMs) ?? 0) : undefined; };
    return segs.map((s, i): Piece => ({ text: String(s.utf8), start: offset(i), end: offset(i + 1) ?? start + (time(event.dDurationMs) ?? 0) }));
  }).filter((group) => group.length > 0);
  // Rolling captions stay on screen long after the word was said, so an event ends where the next one starts.
  groups.forEach((group, i) => {
    const last = group.at(-1), next = groups[i + 1]?.[0]?.start;
    if (!last || last.start === undefined || last.end === undefined) return;
    last.end = Math.min(last.end, next ?? Infinity, last.start + 200 + 90 * last.text.trim().length);
  });
  return groups;
}

// ── Pieces to words ──

/** Subtitles and unaligned segments carry one time for a whole phrase. A few words can be spread; more would only be a guess. */
function splitPhrase(piece: Piece): Piece[] {
  const parts = piece.text.trim().split(/\s+/).filter(Boolean);
  if (parts.length < 2) return parts.length === 1 ? [piece] : [];
  if (parts.length > 4 || piece.start === undefined || piece.end === undefined) {
    throw new FleeceError({
      code: "no-word-times", severity: "error", where: "words",
      message: `This transcript has one time for a whole phrase ("${parts.slice(0, 6).join(" ")}…") instead of one per word.`,
      fix: "Transcribe again with word timestamps: word_timestamps=True for Whisper, -ojf for whisper.cpp, or use YouTube's automatic captions instead of uploaded ones.",
    });
  }
  const total = parts.reduce((sum, part) => sum + part.length, 0);
  const length = piece.end - piece.start;
  let at = piece.start;
  return parts.map((part, i) => {
    const start = at;
    at += (length * part.length) / total;
    // Keep the leading space of the first part: joinPieces reads it.
    return i === 0 ? { ...piece, text: /^\s/.test(piece.text) ? ` ${part}` : part, start, end: at } : { ...piece, text: part, start, end: at, apart: true };
  });
}

const CONTINUES = /^([.,:]\d|%|°|['’]\p{L}{1,2}\b|[-–]\p{L}|[.,!?;:…)\]"”]+$)/u;

/** Speech models split "$1,000" into "$1" and ",000", and "20-year-old" into three. They show it by leaving out the space in front. */
function joinPieces(pieces: Piece[]): Piece[] {
  const marksSpaces = pieces.some((p, i) => i > 0 && /^\s/.test(p.text));
  const out: Piece[] = [];
  for (const piece of pieces) {
    const text = piece.text.trim();
    if (text === "") continue;
    const previous = out.at(-1);
    const glued = marksSpaces && !piece.apart && !/^\s/.test(piece.text) && !SPACELESS.test(text);
    if (previous && (glued || CONTINUES.test(text) || (/^[$€£¥#]$/.test(previous.text) && /^\d/.test(text)) || (/^\d+$/.test(previous.text) && /^[-–]\d/.test(text)))) {
      previous.text += text;
      previous.start ??= piece.start;
      previous.end = piece.end ?? previous.end;
    } else out.push({ text, start: piece.start, end: piece.end, speaker: piece.speaker });
  }
  return out;
}

// ── Times ──

/** Milliseconds and seconds are told apart by the typical word: nobody speaks for ten seconds per word. */
function toSeconds(pieces: Piece[]): Piece[] {
  const lengths = pieces.map((p) => (p.end ?? 0) - (p.start ?? 0)).filter((n) => n > 0).sort((a, b) => a - b);
  const typical = lengths[Math.floor(lengths.length / 2)] ?? 0;
  if (typical <= 10) return pieces;
  return pieces.map((p) => ({ ...p, start: p.start === undefined ? undefined : p.start / 1000, end: p.end === undefined ? undefined : p.end / 1000 }));
}

const SHORTEST = 0.02;
const round = (n: number) => Math.round(n * 1000) / 1000;

function tidyTimes(pieces: Piece[]): Word[] {
  const words: Word[] = [];
  // The next piece that has a time, by position.
  const known = new Array<number>(pieces.length + 1).fill(Infinity);
  for (let i = pieces.length - 1; i >= 0; i--) known[i] = pieces[i]!.start === undefined ? known[i + 1]! : i;
  pieces.forEach((piece, i) => {
    const previous = words.at(-1);
    let start = piece.start;
    if (start === undefined) { // WhisperX leaves out the times of words it could not align, such as "2014"
      const next = known[i]!, from = previous?.end ?? 0;
      const to = pieces[next]?.start ?? from + 0.3;
      start = from;
      piece = { ...piece, end: from + Math.max(0, to - from) / (next === Infinity ? 1 : next - i) };
    }
    start = Math.max(start, 0, previous ? previous.start + SHORTEST : 0);
    if (previous && previous.end > start) previous.end = start;
    const word: Word = { text: piece.text, start, end: Math.max(piece.end ?? start, start + SHORTEST) };
    if (piece.speaker !== undefined) word.speaker = piece.speaker;
    words.push(word);
  });
  return words.map((w) => ({ ...w, start: round(w.start), end: round(w.end) }));
}

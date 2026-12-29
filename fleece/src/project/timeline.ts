import type { Problem } from "../errors.ts";
import type { OutputWord, ProbeInfo, Project, TimeExpr } from "../types.ts";
import { prepareNearest, suggest } from "../nearest.ts";
import { show } from "./checks.ts";
import { error, seconds, warning } from "./problems.ts";
import { parseTime, timeHint, type TimeRef } from "./time-expr.ts";

export interface TimelineClip {
  /** Position in project.clips. */
  index: number;
  source: string;
  path: string;
  /** Source seconds. `to` is adjusted so that the length is a whole number of output frames. */
  from: number;
  to: number;
  speed: number;
  /** Output seconds, on frame boundaries. */
  start: number;
  end: number;
}

export type TimeResult = { seconds: number; problem?: undefined } | { seconds?: undefined; problem: Problem };
export interface TimeOptions {
  scene?: string;
  /** When the words are spoken more than once, take the first time from here on. */
  after?: number;
}

export interface Timeline {
  fps: number;
  frames: number;
  duration: number;
  clips: TimelineClip[];
  /** Spoken words that are still in the video, in output seconds. A word used by two clips is here twice, with the same ref. */
  words: OutputWord[];
  /** Output times where the footage jumps from one clip to another. */
  cuts: number[];
  /** Problems with the clips themselves. */
  problems: Problem[];
  time(expr: TimeExpr, where: string, options?: TimeOptions): TimeResult;
  /** The words an expression names: every use of "@w12", the first use of "@'half a million'". */
  find(expr: string, where: string): { words: OutputWord[]; problem?: Problem };
  /** Every output moment that shows this source moment. */
  toOutput(source: string, sourceSeconds: number): number[];
  toSource(outputSeconds: number): { clip: TimelineClip; source: string; seconds: number } | undefined;
  /** Nearest frame boundary. */
  snap(outputSeconds: number): number;
}

/** A word on some timeline, remembering which word of which source it is. */
interface Spoken { source: string; index: number; word: OutputWord; /** Its text as phrases are compared. */ plain: string }

const PLAIN_RE = /(?<!\p{N})[.]|[.](?!\p{N})|[^\p{L}\p{M}\p{N}.]/gu;
const EDGE_PUNCT_RE = /^\P{L}+|[^\p{L}\p{N}%]+$/gu;
const isAsciiLetter = (c: number): boolean => (c >= 65 && c <= 90) || (c >= 97 && c <= 122);
const isAsciiEdgeEnd = (c: number): boolean => isAsciiLetter(c) || (c >= 48 && c <= 57) || c === 37;

/** "Half-a-Million!" and "half a million" are the same phrase; "1.5" and "15" are not the same number. */
function plain(text: string): string {
  let out = "";
  let dirty = false;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    if (c >= 128) return text.normalize("NFKC").toLowerCase().replace(PLAIN_RE, "");
    if ((c >= 97 && c <= 122) || (c >= 48 && c <= 57)) {
      if (dirty) out += text[i]!;
    } else if (c >= 65 && c <= 90) {
      if (!dirty) { out = text.slice(0, i); dirty = true; }
      out += String.fromCharCode(c + 32);
    } else if (c === 46) {
      const prev = i > 0 ? text.charCodeAt(i - 1) : 0;
      const next = i + 1 < text.length ? text.charCodeAt(i + 1) : 0;
      if (prev >= 48 && prev <= 57 && next >= 48 && next <= 57) {
        if (dirty) out += ".";
      } else if (!dirty) {
        out = text.slice(0, i);
        dirty = true;
      }
    } else if (!dirty) {
      out = text.slice(0, i);
      dirty = true;
    }
  }
  return dirty ? out : text;
}

function cleanEdge(text: string): string {
  const len = text.length;
  if (len === 0) return "";
  if (isAsciiLetter(text.charCodeAt(0)) && isAsciiEdgeEnd(text.charCodeAt(len - 1))) return text;
  return text.replace(EDGE_PUNCT_RE, "");
}

const refOf = (source: string, index: number): string => (source === "main" ? `@w${index}` : `@${source}:w${index}`);
const quote = ({ word }: Spoken): string => `"${word.ref}" (“${word.text}”)`;

/** Concatenated normalized words with boundary maps so phrase search uses native `indexOf`. */
interface PhraseIndex {
  spoken: Spoken[];
  concat: string;
  startWord: Int32Array;
  endWord: Int32Array;
}

function buildPhraseIndex(spoken: Spoken[]): PhraseIndex {
  let total = 0;
  for (let i = 0; i < spoken.length; i++) total += spoken[i]!.plain.length;
  const parts = new Array<string>(spoken.length);
  const startWord = new Int32Array(total + 1).fill(-1);
  const endWord = new Int32Array(total + 1).fill(-1);
  let pos = 0;
  for (let i = 0; i < spoken.length; i++) {
    const p = spoken[i]!.plain;
    parts[i] = p;
    if (p.length > 0) {
      startWord[pos] = i;
      pos += p.length;
      endWord[pos] = i;
    }
  }
  return { spoken, concat: parts.join(""), startWord, endWord };
}

/** Runs of words that together spell the phrase, however the transcript split it. */
function findPhraseIn(index: PhraseIndex, wanted: string): Spoken[][] {
  const found: Spoken[][] = [];
  if (wanted === "" || wanted.length > index.concat.length) return found;
  const { spoken, concat, startWord, endWord } = index;
  let pos = concat.indexOf(wanted, 0);
  while (pos !== -1) {
    const start = startWord[pos]!;
    if (start !== -1) {
      const end = endWord[pos + wanted.length]!;
      if (end !== -1) found.push(spoken.slice(start, end + 1));
    }
    pos = concat.indexOf(wanted, pos + 1);
  }
  return found;
}

function findFirstPhraseIn(index: PhraseIndex, wanted: string): Spoken | undefined {
  if (wanted === "" || wanted.length > index.concat.length) return undefined;
  const { spoken, concat, startWord, endWord } = index;
  let pos = concat.indexOf(wanted, 0);
  while (pos !== -1) {
    const start = startWord[pos]!;
    if (start !== -1 && endWord[pos + wanted.length]! !== -1) return spoken[start];
    pos = concat.indexOf(wanted, pos + 1);
  }
  return undefined;
}

/** Lazily indexed view of a `Spoken[]` sequence (either one source for clip edges or the output timeline). */
class SpokenIndex {
  readonly spoken: Spoken[];
  readonly singleSource: string | undefined;
  readonly sameAsAll: boolean;
  private allPhrases?: PhraseIndex;
  private bySourcePhrases?: Map<string, PhraseIndex>;
  private byWordMap?: Map<string, Map<number, Spoken[][]>>;
  private bySourceSorted?: Map<string, Spoken[]>;
  private cleaned?: string[];
  private matchers?: Map<number, (phrase: string) => string | undefined>;

  constructor(spoken: Spoken[], options: { singleSource?: string; sameAsAll?: boolean } = {}) {
    this.spoken = spoken;
    this.singleSource = options.singleSource;
    this.sameAsAll = options.sameAsAll ?? false;
  }

  phrases(source?: string): PhraseIndex {
    if (source === undefined || this.singleSource === source) {
      return (this.allPhrases ??= buildPhraseIndex(this.spoken));
    }
    if (this.singleSource !== undefined) {
      return buildPhraseIndex([]);
    }
    this.bySourcePhrases ??= new Map();
    let idx = this.bySourcePhrases.get(source);
    if (!idx) {
      idx = buildPhraseIndex(this.spoken.filter((s) => s.source === source));
      this.bySourcePhrases.set(source, idx);
    }
    return idx;
  }

  words(source: string, index: number): Spoken[][] {
    if (this.singleSource !== undefined) {
      if (source !== this.singleSource || index < 0 || index >= this.spoken.length) return [];
      const item = this.spoken[index];
      return item && item.index === index ? [[item]] : [];
    }
    if (!this.byWordMap) {
      this.byWordMap = new Map();
      for (let i = 0; i < this.spoken.length; i++) {
        const s = this.spoken[i]!;
        let perSource = this.byWordMap.get(s.source);
        if (!perSource) {
          perSource = new Map();
          this.byWordMap.set(s.source, perSource);
        }
        const list = perSource.get(s.index);
        if (list) list.push([s]);
        else perSource.set(s.index, [[s]]);
      }
    }
    return this.byWordMap.get(source)?.get(index) ?? [];
  }

  neighbours(source: string, index: number): [Spoken | undefined, Spoken | undefined] {
    this.bySourceSorted ??= new Map();
    let list = this.bySourceSorted.get(source);
    if (!list) {
      const seen = new Map<number, Spoken>();
      for (let i = 0; i < this.spoken.length; i++) {
        const s = this.spoken[i]!;
        if (s.source === source && !seen.has(s.index)) seen.set(s.index, s);
      }
      list = [...seen.values()].sort((a, b) => a.index - b.index);
      this.bySourceSorted.set(source, list);
    }
    let lo = 0;
    let hi = list.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (list[mid]!.index < index) lo = mid + 1;
      else hi = mid;
    }
    const before = lo > 0 ? list[lo - 1] : undefined;
    const after = lo < list.length && list[lo]!.index === index ? list[lo + 1] : list[lo];
    return [before, after];
  }

  nearestPhrase(phrase: string): string | undefined {
    if (phrase.length > 60 || this.spoken.length === 0) return undefined;
    const size = phrase.trim().split(/\s+/).length;
    this.matchers ??= new Map();
    let matcher = this.matchers.get(size);
    if (!matcher) {
      if (!this.cleaned) {
        this.cleaned = new Array<string>(this.spoken.length);
        for (let i = 0; i < this.spoken.length; i++) this.cleaned[i] = cleanEdge(this.spoken[i]!.word.text);
      }
      const cleaned = this.cleaned;
      const n = cleaned.length;
      const unique = new Set<string>();
      for (let i = 0; i < n; i++) {
        let cand = cleaned[i]!;
        const end = i + size < n ? i + size : n;
        for (let j = i + 1; j < end; j++) cand += ` ${cleaned[j]!}`;
        unique.add(cand);
      }
      matcher = prepareNearest(unique);
      this.matchers.set(size, matcher);
    }
    return matcher(phrase);
  }
}

/** 15 minutes. Fleece makes short videos, and memory and temporary files grow with every frame. */
const MAX_DURATION = 900;
/** A guess at what was meant compares it with the whole transcript, so only the first mistakes get one. */
const MAX_GUESSES = 20;

export function createTimeline(project: Project, probes: Record<string, ProbeInfo>, maxDuration = MAX_DURATION): Timeline {
  const fps = project.fps ?? 30;
  const problems: Problem[] = [];

  const sourceWords = new Map(Object.entries(project.sources).map(([name, source]) =>
    [name, (source.words ?? []).map((w, index): Spoken => ({ source: name, index, plain: plain(w.text), word: { ref: refOf(name, index), ...w } }))]));

  const sourceIndices = new Map<string, SpokenIndex>();
  const getSourceIndex = (name: string): SpokenIndex => {
    let idx = sourceIndices.get(name);
    if (!idx) {
      idx = new SpokenIndex(sourceWords.get(name) ?? [], { singleSource: name });
      sourceIndices.set(name, idx);
    }
    return idx;
  };

  let allSourceWords: Spoken[] | undefined;
  const getAllSourceWords = (): Spoken[] => {
    if (!allSourceWords) {
      allSourceWords = sourceWords.size === 1 ? sourceWords.values().next().value! : [...sourceWords.values()].flat();
    }
    return allSourceWords;
  };
  let allSourcePhraseIndex: PhraseIndex | undefined;
  const getAllPhraseIndex = (source: string | undefined): PhraseIndex => {
    if (source !== undefined) return getSourceIndex(source).phrases(source);
    if (sourceWords.size === 1) {
      const only = sourceWords.keys().next().value!;
      return getSourceIndex(only).phrases(only);
    }
    return (allSourcePhraseIndex ??= buildPhraseIndex(getAllSourceWords()));
  };

  let guesses = 0;
  /** `target` is where to look: one source for clip edges, the finished video for everything else. */
  function lookUp(ref: Extract<TimeRef, { kind: "word" | "phrase" }>, target: SpokenIndex, where: string, scene?: string): { uses: Spoken[][]; problem?: Problem } {
    const fail = (code: string, message: string, fix: string) => ({ uses: [], problem: error(code, where, message, fix, scene) });
    if (ref.source !== undefined && !sourceWords.has(ref.source)) {
      return fail("unknown-source", `There is no source called "${ref.source}".`, suggest(ref.source, [...sourceWords.keys()]));
    }
    const name = ref.source ?? "main";
    const all = ref.kind === "word" ? sourceWords.get(name) ?? [] : (ref.source === undefined ? getAllSourceWords() : sourceWords.get(name)!);
    if (all.length === 0) {
      return fail("no-words", `Source "${name}" has no words, so spoken words cannot be used as times.`, `Give sources.${name} its words, or write the time in seconds.`);
    }
    const wanted = ref.kind === "phrase" ? plain(ref.text) : "";
    const uses = ref.kind === "word"
      ? target.words(name, ref.index)
      : findPhraseIn(target.phrases(ref.source), wanted);
    if (uses.length > 0 && (ref.nth ?? 1) >= 1 && uses.length >= (ref.nth ?? 1)) return { uses: ref.nth === undefined ? uses : [uses[ref.nth - 1]!] };

    const label = ref.kind === "word" ? `Word w${ref.index}` : `“${ref.text}”`;
    if (uses.length > 0) return fail("unknown-word", `${label} is in the video ${uses.length === 1 ? "once" : `${uses.length} times`}, not ${ref.nth} times.`, `Use a number from #1 to #${uses.length}.`);

    const original = ref.kind === "word"
      ? all[ref.index]
      : ((target.sameAsAll && ref.source === undefined) || (target.singleSource !== undefined && target.spoken === all))
        ? undefined
        : findFirstPhraseIn(getAllPhraseIndex(ref.source), wanted);
    if (!original) {
      if (ref.kind === "word") return fail("unknown-word", `Source "${name}" has no word w${ref.index}; its words are w0 to w${all.length - 1}.`, `Use a word from w0 to w${all.length - 1}.`);
      const close = guesses++ < MAX_GUESSES ? target.nearestPhrase(ref.text) : undefined;
      return fail("unknown-word", `${label} is never said.`, close === undefined ? "Use words exactly as they are in the transcript, or a word number such as \"@w12\"." : `Use "@'${close}'", which is said.`);
    }
    const [before, after] = target.neighbours(original.source, original.index);
    const near = [before, after].filter((s) => s !== undefined).map(quote).join(" or ");
    return fail("word-cut-out",
      `${label}${ref.kind === "word" ? ` (“${original.word.text}”)` : ""} was cut out of the video: no clip includes ${seconds(original.word.start)} of source "${original.source}".`,
      near ? `Use the nearest word that is still in the video: ${near}.` : `Add a clip that includes ${seconds(original.word.start)} of source "${original.source}", or use another word.`);
  }

  function unreadable(expr: unknown, where: string, scene?: string): Problem {
    return error("bad-time", where, `${show(expr)} is not a time.`, timeHint(expr), scene);
  }

  function clipEdge(expr: number | string, source: string, length: number, where: string): TimeResult {
    const parsed = parseTime(expr);
    if (!parsed) return { problem: unreadable(expr, where) };
    const { ref, offset } = parsed;
    if (ref.kind === "seconds") return { seconds: ref.value + offset };
    if (ref.kind === "video") return { seconds: (ref.edge === "end" ? length : 0) + offset };
    if (ref.source !== undefined && ref.source !== source) {
      return { problem: error("wrong-source", where, `This clip shows source "${source}" but the time is a word of "${ref.source}".`, `Set the clip's source to "${ref.source}", or use a word of "${source}".`) };
    }
    const { uses, problem } = lookUp({ ...ref, source }, getSourceIndex(source), where);
    if (problem) return { problem };
    const use = uses[0]!;
    return { seconds: (ref.edge === "end" ? use.at(-1)!.word.end : use[0]!.word.start) + offset };
  }

  const clips: TimelineClip[] = [];
  let frames = 0;
  project.clips.forEach((clip, index) => {
    const where = `clips.${index}`;
    const name = clip.source ?? "main";
    const source = project.sources[name];
    if (!source) {
      problems.push(error("unknown-source", `${where}.source`, `There is no source called "${name}".`, suggest(name, Object.keys(project.sources))));
      return;
    }
    const probe = probes[source.path];
    if (!probe) {
      problems.push(error("source-unreadable", `sources.${name}.path`, `The file ${source.path} could not be read as a video.`, "Check that the path is right and the file plays."));
      return;
    }
    const from = clipEdge(clip.from, name, probe.duration, `${where}.from`);
    const to = clipEdge(clip.to, name, probe.duration, `${where}.to`);
    for (const { problem } of [from, to]) if (problem) problems.push(problem);
    if (from.seconds === undefined || to.seconds === undefined) return;

    const a = Math.max(0, from.seconds), b = Math.min(to.seconds, probe.duration), speed = clip.speed ?? 1;
    if (a >= probe.duration) {
      problems.push(error("clip-outside-source", `${where}.from`, `The clip starts at ${seconds(a)}, but source "${name}" is only ${seconds(probe.duration)} long.`, `Start it before ${seconds(probe.duration)}.`));
      return;
    }
    if (to.seconds > probe.duration + 0.1) {
      problems.push(warning("clip-outside-source", `${where}.to`, `The clip ends at ${seconds(to.seconds)}, but source "${name}" is only ${seconds(probe.duration)} long, so it stops there.`, `End it at ${seconds(probe.duration)} or earlier.`));
    }
    // A whole number of frames keeps picture and sound together over any number of clips.
    let count = Math.round(((b - a) / speed) * fps);
    if (a + (count / fps) * speed > probe.duration + 1e-6) count--;
    if (count < 1) {
      problems.push(error("clip-empty", where, `The clip runs from ${seconds(from.seconds)} to ${seconds(to.seconds)}, which leaves nothing to show.`, "Make `to` later than `from`."));
      return;
    }
    clips.push({ index, source: name, path: source.path, from: a, to: a + (count / fps) * speed, speed, start: frames / fps, end: (frames + count) / fps });
    frames += count;
  });

  const duration = frames / fps;
  if (duration > maxDuration) {
    // Without clips there are no words to place and no frames to draw.
    problems.push(error("video-too-long", "clips", `The clips add up to ${seconds(duration)}; the limit is ${seconds(maxDuration)}.`, "Use shorter or fewer clips, or raise maxDuration."));
    clips.length = 0;
  }
  const toClipTime = (clip: TimelineClip, t: number): number => clip.start + (t - clip.from) / clip.speed;

  // A word belongs to the clip that has its middle, so a cut through a word never shows it twice.
  const spoken = clips.flatMap((clip) => (sourceWords.get(clip.source) ?? [])
    .filter(({ word }) => { const middle = (word.start + word.end) / 2; return middle >= clip.from && middle < clip.to; })
    .map((s): Spoken => ({
      ...s,
      word: { ...s.word, start: Math.max(clip.start, toClipTime(clip, s.word.start)), end: Math.min(clip.end, toClipTime(clip, s.word.end)) },
    })));
  const sameAsAll = clips.length === 1 && sourceWords.size === 1 && spoken.length === (sourceWords.get(clips[0]!.source)?.length ?? 0);
  const spokenIndex = new SpokenIndex(spoken, { sameAsAll });

  function time(expr: TimeExpr, where: string, options: TimeOptions = {}): TimeResult {
    const parsed = parseTime(expr);
    if (!parsed) return { problem: unreadable(expr, where, options.scene) };
    const { ref, offset } = parsed;
    let at: number;
    if (ref.kind === "seconds") at = ref.value;
    else if (ref.kind === "video") at = ref.edge === "end" ? duration : 0;
    else {
      const { uses, problem } = lookUp(ref, spokenIndex, where, options.scene);
      if (problem) return { problem };
      const times = uses.map((use) => (ref.edge === "end" ? use.at(-1)!.word.end : use[0]!.word.start));
      at = times.find((t) => t >= (options.after ?? 0)) ?? times[0]!;
    }
    at += offset;
    const slack = ref.kind === "seconds" ? 0.05 : 0.5;
    if (at < -slack || at > duration + slack) {
      return { problem: error("time-out-of-range", where, `${show(expr)} is at ${seconds(at)}, but the video runs from 0 to ${seconds(duration)}.`, `Use a time between 0 and ${seconds(duration)}. Times count from the start of the finished video, not of the source.`, options.scene) };
    }
    return { seconds: Math.min(duration, Math.max(0, at)) };
  }

  return {
    fps, frames, duration, clips, problems,
    words: spoken.map((s) => s.word),
    cuts: clips.slice(1).filter((clip, i) => {
      const previous = clips[i]!;
      return clip.source !== previous.source || Math.abs(clip.from - previous.to) > 1.5 / fps;
    }).map((clip) => clip.start),
    time,
    find(expr, where) {
      const parsed = parseTime(expr.startsWith("@") ? expr : `@${expr}`);
      if (!parsed || (parsed.ref.kind !== "word" && parsed.ref.kind !== "phrase")) {
        return { words: [], problem: error("bad-word", where, `${show(expr)} does not name a word.`, `Write a word number ("@w12") or the spoken text ("@'thousand'").`) };
      }
      const { uses, problem } = lookUp(parsed.ref, spokenIndex, where);
      if (problem) return { words: [], problem };
      return { words: (parsed.ref.kind === "word" ? uses.flat() : uses[0]!).map((s) => s.word) };
    },
    toOutput: (source, t) => clips.filter((c) => c.source === source && t >= c.from && t < c.to).map((c) => toClipTime(c, t)),
    toSource(t) {
      const clip = clips.find((c) => t >= c.start && t < c.end) ?? (t === duration ? clips.at(-1) : undefined);
      return clip && { clip, source: clip.source, seconds: clip.from + (t - clip.start) * clip.speed };
    },
    snap: (t) => Math.min(frames, Math.max(0, Math.round(t * fps))) / fps,
  };
}

/** The word to name in a fix: the first one at or after a moment, or the last one at or before it. */
export function wordAt(words: OutputWord[], t: number, side: "after" | "before"): string {
  const word = side === "after" ? words.find((w) => w.start >= t) : words.findLast((w) => w.start <= t);
  return word ? `"${word.ref}" (“${word.text}”, ${seconds(word.start)})` : seconds(t);
}

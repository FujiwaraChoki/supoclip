import type { Problem } from "../errors.ts";
import type { OutputWord, ProbeInfo, Project, TimeExpr } from "../types.ts";
import { nearest, suggest } from "../nearest.ts";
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

/** "Half-a-Million!" and "half a million" are the same phrase; "1.5" and "15" are not the same number. */
const plain = (text: string): string =>
  text.normalize("NFKC").toLowerCase().replace(/(?<!\p{N})[.]|[.](?!\p{N})|[^\p{L}\p{M}\p{N}.]/gu, "");

const refOf = (source: string, index: number): string => (source === "main" ? `@w${index}` : `@${source}:w${index}`);
const quote = ({ word }: Spoken): string => `"${word.ref}" (“${word.text}”)`;

/** Runs of words that together spell the phrase, however the transcript split it. */
function findPhrase(spoken: Spoken[], phrase: string): Spoken[][] {
  const wanted = plain(phrase);
  const found: Spoken[][] = [];
  if (wanted === "") return found;
  for (let i = 0; i < spoken.length; i++) {
    if (spoken[i]!.plain === "") continue;
    let text = "";
    for (let j = i; j < spoken.length && text.length < wanted.length; j++) {
      text += spoken[j]!.plain;
      if (text === wanted) found.push(spoken.slice(i, j + 1));
      if (!wanted.startsWith(text)) break;
    }
  }
  return found;
}

function nearestPhrase(spoken: Spoken[], phrase: string): string | undefined {
  const size = phrase.trim().split(/\s+/).length;
  return nearest(phrase, new Set(spoken.map((_, i) => spoken.slice(i, i + size).map((s) => s.word.text.replace(/^\P{L}+|[^\p{L}\p{N}%]+$/gu, "")).join(" "))));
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

  let guesses = 0;
  /** `spoken` is where to look: one source for clip edges, the finished video for everything else. */
  function lookUp(ref: Extract<TimeRef, { kind: "word" | "phrase" }>, spoken: Spoken[], where: string, scene?: string): { uses: Spoken[][]; problem?: Problem } {
    const fail = (code: string, message: string, fix: string) => ({ uses: [], problem: error(code, where, message, fix, scene) });
    if (ref.source !== undefined && !sourceWords.has(ref.source)) {
      return fail("unknown-source", `There is no source called "${ref.source}".`, suggest(ref.source, [...sourceWords.keys()]));
    }
    const name = ref.source ?? "main";
    const all = ref.kind === "word" ? sourceWords.get(name) ?? [] : [...(ref.source === undefined ? [...sourceWords.values()].flat() : sourceWords.get(name)!)];
    if (all.length === 0) {
      return fail("no-words", `Source "${name}" has no words, so spoken words cannot be used as times.`, `Give sources.${name} its words, or write the time in seconds.`);
    }
    const uses = ref.kind === "word"
      ? spoken.filter((s) => s.source === name && s.index === ref.index).map((s) => [s])
      : findPhrase(ref.source === undefined ? spoken : spoken.filter((s) => s.source === name), ref.text);
    if (uses.length > 0 && (ref.nth ?? 1) >= 1 && uses.length >= (ref.nth ?? 1)) return { uses: ref.nth === undefined ? uses : [uses[ref.nth - 1]!] };

    const label = ref.kind === "word" ? `Word w${ref.index}` : `“${ref.text}”`;
    if (uses.length > 0) return fail("unknown-word", `${label} is in the video ${uses.length === 1 ? "once" : `${uses.length} times`}, not ${ref.nth} times.`, `Use a number from #1 to #${uses.length}.`);

    const original = ref.kind === "word" ? all[ref.index] : findPhrase(all, ref.text)[0]?.[0];
    if (!original) {
      if (ref.kind === "word") return fail("unknown-word", `Source "${name}" has no word w${ref.index}; its words are w0 to w${all.length - 1}.`, `Use a word from w0 to w${all.length - 1}.`);
      const close = guesses++ < MAX_GUESSES ? nearestPhrase(spoken, ref.text) : undefined;
      return fail("unknown-word", `${label} is never said.`, close === undefined ? "Use words exactly as they are in the transcript, or a word number such as \"@w12\"." : `Use "@'${close}'", which is said.`);
    }
    const left = spoken.filter((s) => s.source === original.source);
    const before = left.filter((s) => s.index < original.index).sort((a, b) => b.index - a.index)[0];
    const after = left.filter((s) => s.index > original.index).sort((a, b) => a.index - b.index)[0];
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
    const { uses, problem } = lookUp({ ...ref, source }, sourceWords.get(source)!, where);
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

  function time(expr: TimeExpr, where: string, options: TimeOptions = {}): TimeResult {
    const parsed = parseTime(expr);
    if (!parsed) return { problem: unreadable(expr, where, options.scene) };
    const { ref, offset } = parsed;
    let at: number;
    if (ref.kind === "seconds") at = ref.value;
    else if (ref.kind === "video") at = ref.edge === "end" ? duration : 0;
    else {
      const { uses, problem } = lookUp(ref, spoken, where, options.scene);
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
      const { uses, problem } = lookUp(parsed.ref, spoken, where);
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

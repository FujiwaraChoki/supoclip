import { SPACELESS } from "../text/scripts.ts";
import type { OutputWord, Template } from "../types.ts";

/** `text` is what was said and decides where a line may break; `shown` is what appears. */
export interface CaptionWord { text: string; shown: string; start: number; end: number; speaker?: string; key: boolean; /** Shown behind the word. */ emoji?: string }
export interface CaptionGroup { words: CaptionWord[]; start: number; end: number }

export interface GroupOptions {
  maxWords: number;
  maxChars: number;
  fps: number;
  /** Output times where the footage jumps. No group runs across one. */
  cuts: number[];
  /** Output times where the picture changes, but the speech goes on. A group may run across one while it is being said. */
  shots?: number[];
}

const PAUSE = 0.45;
/** Shorter silences keep the last group on screen until the next one, so captions do not flicker. */
const BRIDGE = 0.8;
const TAIL = 0.35;
/** Nobody says one word for longer, but for a "goooal". A transcript that claims it has missed a silence, or somebody else. */
const LONGEST_WORD = 1.6;
/** Less time than this on screen is a flicker, not a caption. */
const GLANCE = 0.3;

const WIDE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\u3001-\u3003\u3008-\u3011\u301c\u30fb\u30fc\uff01\uff0c\uff1f]/u;
const ABBREVIATION = /^(mr|mrs|ms|dr|st|vs|prof|jr|sr|etc|e\.g|i\.e|\p{L}(\.\p{L})*)\.$/iu;
const SENTENCE_END = /[.!?…。！？]["'”’)\]]*$/u;
const CLAUSE_END = /[,;:،、，；：]["'”’)\]]*$/u;

const graphemes = new Intl.Segmenter("en", { granularity: "grapheme" });
const phrases = new Intl.Segmenter("en", { granularity: "word" });

/** An emoji takes the room of so many letters. */
const EMOJI = 2;

/** Letters as wide as Latin capitals; Chinese, Japanese and Korean ones take half as much again. */
const width = (text: string): number => [...graphemes.segment(text)].reduce((sum, g) => sum + (WIDE.test(g.segment) ? 1.5 : 1), 0);
const lineWidth = (words: CaptionWord[]): number =>
  words.reduce((sum, w, i) => sum + width(w.shown) + (w.emoji ? EMOJI : 0) + (i > 0 && !SPACELESS.test(w.text) ? 1 : 0), 0);

/** The example of a caption template is a group of the size it is made for: two or three loud words, or a whole phrase. */
export function usualGroup(template: Template): { maxWords: number; maxChars: number } {
  const words = (template.example.props.words as { text: string }[]).map(({ text }) => text);
  return { maxWords: words.length, maxChars: width(words.join(" ")) };
}

/** Captions read better without the punctuation that ends a phrase. "U.S.", "Mr.", "Wait..." and "50%" keep theirs. */
const tidy = (text: string): string =>
  ABBREVIATION.test(text) || /(\.\.|…)$/.test(text) ? text : text.replace(/[.,;:،、。，；：]+$/u, "") || text;

/** A whole sentence written without spaces can arrive as one word. It is divided where the language allows it. */
function divide(word: CaptionWord, maxChars: number): CaptionWord[] {
  if (!SPACELESS.test(word.text) || width(word.text) <= maxChars) return [word];
  const parts: string[] = [];
  for (const { segment, isWordLike } of phrases.segment(word.text)) {
    if (!isWordLike && parts.length > 0) parts[parts.length - 1] += segment;
    else parts.push(segment);
  }
  const total = parts.join("").length;
  let done = 0;
  return parts.map((text) => {
    const at = (n: number) => word.start + ((word.end - word.start) * n) / total;
    const piece = { ...word, text, shown: tidy(text), start: at(done), end: at(done + text.length) };
    done += text.length;
    return piece;
  });
}

/** What captions show: corrected spellings in, hidden words out. A corrected spelling is shown exactly as given. */
export function captionWords(words: OutputWord[], options: { key: Set<OutputWord>; replace: Map<OutputWord, string>; emojis?: Map<OutputWord, string>; maxChars: number }): CaptionWord[] {
  const shown = words.flatMap((word) => {
    const corrected = options.replace.get(word)?.trim();
    // The phrase still ends where it was heard to end.
    const text = corrected ? corrected + (/[.,;:!?…]+$/.exec(word.text.trim())?.[0] ?? "") : corrected ?? word.text.trim();
    if (text === "") return [];
    const parts = divide({ text, shown: corrected ?? tidy(text), start: word.start, end: word.end, key: options.key.has(word), ...(word.speaker === undefined ? {} : { speaker: word.speaker }) }, options.maxChars);
    const emoji = options.emojis?.get(word);
    if (emoji) parts[parts.length - 1] = { ...parts.at(-1)!, emoji };
    return parts;
  });
  return wholeWords(shown, options.maxChars);
}

/** "は", "って": they belong to the word before them. */
const PARTICLE = /^\p{Script=Hiragana}{1,3}$/u;

/** Speech without spaces is heard in pieces of a letter or two. A caption that ends in the middle of a word cannot be read,
 * so the pieces are put together again and divided where words end. */
function wholeWords(words: CaptionWord[], maxChars: number): CaptionWord[] {
  const result: CaptionWord[] = [];
  for (let from = 0, to; from < words.length; from = to) {
    to = from + 1;
    if (!SPACELESS.test(words[from]!.text)) { result.push(words[from]!); continue; }
    while (to < words.length && SPACELESS.test(words[to]!.text) && words[to]!.speaker === words[from]!.speaker && !words[to - 1]!.emoji
      && !SENTENCE_END.test(words[to - 1]!.text) && words[to]!.start - words[to - 1]!.end < PAUSE) to++;
    result.push(...together(words.slice(from, to), maxChars));
  }
  return result;
}

function together(pieces: CaptionWord[], maxChars: number): CaptionWord[] {
  const text = pieces.map((p) => p.text).join("");
  // Which piece every letter came with, for its time.
  const heard = pieces.flatMap((p) => Array.from({ length: p.text.length }, (_, i) => ({ piece: p, at: p.start + ((p.end - p.start) * i) / p.text.length })));
  const spans: { from: number; to: number }[] = [];
  for (const { segment, index, isWordLike } of phrases.segment(text)) {
    const last = spans.at(-1), to = index + segment.length;
    const joins = last && (!isWordLike || (PARTICLE.test(segment) && width(text.slice(last.from, to)) <= maxChars * SQUEEZE && !CLAUSE_END.test(text.slice(last.from, last.to))));
    if (joins) last.to = to;
    else spans.push({ from: index, to });
  }
  return spans.map(({ from, to }) => {
    const own = [...new Set(heard.slice(from, to).map((h) => h.piece))], end = to < heard.length ? Math.min(own.at(-1)!.end, heard[to]!.at) : own.at(-1)!.end;
    const emoji = to === text.length ? own.at(-1)!.emoji : undefined;
    return { ...own[0]!, text: text.slice(from, to), shown: tidy(text.slice(from, to)), start: heard[from]!.at, end, key: own.some((p) => p.key), ...(emoji ? { emoji } : {}) };
  });
}

/** Room for one more word where a group would otherwise be gone before it is read. */
const SQUEEZE = 1.25;

const over = (word: CaptionWord): number => Math.min(word.end, word.start + LONGEST_WORD);

function endsPhrase(word: CaptionWord, next: CaptionWord, cuts: number[]): boolean {
  return (SENTENCE_END.test(word.text) && !ABBREVIATION.test(word.text))
    || next.start - over(word) > PAUSE
    || (word.speaker !== next.speaker && next.speaker !== undefined)
    || cuts.some((t) => t > word.start + 1e-6 && t <= next.start + 1e-6);
}

/** Words that belong to what comes after them. "WAS GOING TO" and then "MAKE IT" reads worse than "WAS GOING" and "TO MAKE IT". */
const LEANS = new Set(`a an the my your his her its our their this that these those of to in on at by for from with into onto about than as and or but so because if when while i im ive id ill you youre youve
he hes she shes it we were weve they theyre theyve theres is are was were be been am not no very really just like go goes going get gets every each some any one two three four five six seven eight nine ten`.split(/\s+/));

/** "4,056" and then "mAh" makes the viewer put it together. */
const COUNTS = /\d%?$/;

/** Divides a phrase into the fewest groups that fit, as even as possible, so no single word is left over. */
function balance(words: CaptionWord[], { maxWords, maxChars }: GroupOptions): CaptionWord[][] {
  const best: { cost: number; from: number }[] = [{ cost: 0, from: 0 }];
  for (let to = 1; to <= words.length; to++) {
    let choice = { cost: Infinity, from: to - 1 };
    for (let from = to - 1; from >= 0; from--) {
      const group = words.slice(from, to);
      const chars = lineWidth(group);
      // Scripts without spaces count characters only: their "words" can be a single letter long.
      const count = group.filter((w, i) => i === 0 || !SPACELESS.test(w.text)).length;
      const glance = words[to - 1]!.start - words[from]!.start < GLANCE;
      if (group.length > 1 && (chars > maxChars * (glance ? SQUEEZE : 1) || count > maxWords)) break;
      // One group more is better than "$1,000,000 or" with its comma gone.
      const commas = group.slice(0, -1).filter((w) => CLAUSE_END.test(w.text)).length;
      const cost = best[from]!.cost + 2 + (1 - Math.min(1, chars / maxChars)) ** 2 + 3 * commas
        + (to < words.length && LEANS.has(plain(words[to - 1]!.text).replaceAll(" ", "")) ? 0.8 : 0)
        + (to < words.length && COUNTS.test(words[to - 1]!.text) && !LEANS.has(plain(words[to]!.text).replaceAll(" ", "")) ? 1.5 : 0)
        + ((words[to]?.start ?? words[to - 1]!.end) - words[from]!.start < GLANCE ? 1.5 : 0);
      if (cost < choice.cost) choice = { cost, from };
    }
    best.push(choice);
  }
  const groups: CaptionWord[][] = [];
  for (let to = words.length; to > 0; to = best[to]!.from) groups.unshift(words.slice(best[to]!.from, to));
  return groups;
}

/** "Yeah." said in a tenth of a second joins its neighbour, even if that makes the line a little long. */
function joinGlances(groups: CaptionWord[][], { maxWords, maxChars, cuts, shots = [] }: GroupOptions): CaptionWord[][] {
  const joined: CaptionWord[][] = [];
  const fits = (a: CaptionWord[], b: CaptionWord[]): boolean => {
    const both = [...a, ...b], [last, first] = [a.at(-1)!, b[0]!];
    return both.length <= maxWords + 1 && lineWidth(both) <= maxChars * SQUEEZE && last.speaker === first.speaker
      && first.start - last.end < PAUSE && ![...cuts, ...shots].some((t) => t > last.start && t <= first.start + 1e-6);
  };
  groups.forEach((group, i) => {
    const previous = joined.at(-1);
    const short = (g: CaptionWord[], next: CaptionWord[] | undefined): boolean => (next ? next[0]!.start : Infinity) - g[0]!.start < GLANCE;
    const next = groups[i + 1];
    const alone = short(group, next) && !(next && fits(group, next));
    if (previous && (short(previous, group) || alone) && fits(previous, group)) previous.push(...group);
    else joined.push([...group]);
  });
  return joined;
}

const ARTICLE = new Set(["the", "a", "an"]);
/** "The" and then a silence: nobody reads a lone article, so it is shown with the word it belongs to. */
function withoutLoneArticles(words: CaptionWord[], cuts: number[]): CaptionWord[] {
  return words.map((word, i) => {
    const before = words[i - 1], next = words[i + 1];
    if (!next || !ARTICLE.has(plain(word.text)) || next.start - over(word) <= PAUSE || word.speaker !== next.speaker
      || (before && !endsPhrase(before, word, cuts)) || cuts.some((t) => t > word.start && t <= next.start + 1e-6)) return word;
    return { ...word, start: Math.max(word.start, next.start - 0.1), end: next.start };
  });
}

/** Turns spoken words into captions. Start and end are on frame boundaries, and each group ends by the time the next starts or the picture jumps. */
export function groupWords(spokenWords: CaptionWord[], options: GroupOptions, duration: number): CaptionGroup[] {
  const { fps, cuts, shots = [] } = options, words = withoutLoneArticles(spokenWords, cuts);
  const runs: CaptionWord[][] = [];
  words.forEach((word, i) => {
    const previous = words[i - 1];
    if (!previous || endsPhrase(previous, word, cuts)) runs.push([]);
    runs.at(-1)!.push(word);
  });

  const frame = (t: number): number => Math.floor(t * fps + 1e-6) / fps;
  const groups: CaptionGroup[] = [];
  for (const group of joinGlances(runs.flatMap((run) => balance(run, options)), options)) {
    const start = frame(group[0]!.start), previous = groups.at(-1);
    // Two groups cannot start on the same frame.
    if (previous && start <= previous.start) previous.words.push(...group);
    else groups.push({ words: group, start, end: start });
  }
  groups.forEach((group, i) => {
    const next = groups[i + 1]?.start ?? duration;
    const spoken = over(group.words.at(-1)!);
    const end = groups[i + 1] && next - spoken < BRIDGE ? next : Math.min(next, frame(spoken + TAIL));
    // Words of the last shot have no business on the next one.
    const left = [...cuts, ...shots].filter((t) => t > group.start + 1e-6 && t >= spoken - 1e-6);
    group.end = Math.max(group.start + 1 / fps, Math.min(end, ...left));
  });
  return groups.filter((g) => g.end > g.start);
}

/** Words that lead somewhere and say nothing themselves. Everything of up to two letters counts as one, too. */
const LIGHT = new Set(`the and but for not nor you she him her his its our all any are who why how was were had has have been being will would could should can cant did does dont doesnt didnt got get gets
that this these those they them their there here where when what which while with without from into onto over under about than then because just like very really actually even still also only some more most much many
your yours mine one now yeah yes okay well going gonna wanna want know think said says either neither another im youre hes shes its theyre weve ive id youd theyd whats thats isnt arent wasnt werent wont wouldnt shouldnt couldnt`.split(/\s+/));

/** "And" in yellow makes the viewer look for what it means. */
export function isLight(word: string): boolean {
  const letters = plain(word).replaceAll(" ", "");
  return !/\d/.test(letters) && /^\p{ASCII}*$/u.test(letters) && (letters.length < 3 || LIGHT.has(letters));
}

/** Longer than this, and a large word would not stand in one line. */
const WIDEST = 13;

export interface Setting { part: "plain" | "lead" | "main" | "tail"; cut: "sans" | "serif" }

/**
 * Which word of a group is set large. A number wins, then a word marked as important, then the longest that says
 * something, rather late than early. Nothing is large in a group of small words. "20 minutes" is large as a whole.
 */
export function setType(words: CaptionWord[], nth: number): { from: number; to: number; cut: Setting["cut"] } | undefined {
  if (words.some((w) => SPACELESS.test(w.text))) return undefined;
  const weight = ({ text, key }: CaptionWord, i: number): number => {
    const letters = plain(text).replaceAll(" ", "");
    if (/\d/.test(letters)) return 20;
    if (width(text) > WIDEST) return key ? 1 : 0;
    if (isLight(text)) return 0;
    return (key ? 12 : 0) + Math.min(9, letters.length) + (2 * i) / words.length;
  };
  const weights = words.map(weight), best = weights.indexOf(Math.max(...weights));
  if (weights[best]! < 4) return undefined;
  const unit = words[best + 1];
  const to = /\d/.test(words[best]!.text) && unit && !LIGHT.has(plain(unit.text)) && width(`${words[best]!.shown} ${unit.shown}`) <= WIDEST - 2 ? best + 2 : best + 1;
  // Now and then other letters, so that a long talk does not look like a form. Never for what counts most.
  return { from: best, to, cut: weights[best]! < 12 && nth % 3 === 2 ? "serif" : "sans" };
}

/** This much of what is said meanwhile has to be in the scene before captions leave it to the scene. */
const TOLD = 0.6;
/** A scene may be a little late for the words it shows. */
const LATE = 0.3;

const plain = (text: string): string => text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{M}\p{N}\s]/gu, "").replace(/\s+/g, " ").trim();

/** The groups without those that a scene shows word for word. All of them go up to the last such word, so that captions do not blink in between. */
export function withoutTold(groups: CaptionGroup[], scenes: { start: number; end: number; text: string }[]): CaptionGroup[] {
  const told = new Set<CaptionGroup>();
  for (const { start, end, text } of scenes) {
    const during = groups.filter((g) => g.start >= start - LATE && g.start < end);
    const shown = during.map((g) => ` ${plain(text)} `.includes(` ${plain(g.words.map((w) => w.text).join(" "))} `));
    const span = during.slice(0, shown.lastIndexOf(true) + 1);
    const words = (all: CaptionGroup[]): number => all.reduce((sum, g) => sum + g.words.length, 0);
    if (words(span.filter((_, i) => shown[i])) >= TOLD * words(span)) for (const group of span) told.add(group);
  }
  return groups.filter((g) => !told.has(g));
}

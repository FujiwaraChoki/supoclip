import { SPACELESS } from "../text/scripts.ts";
import type { Library } from "../template/index.ts";
import type { Timeline } from "../project/index.ts";
import type { PropSpec } from "../types.ts";
import type { Planned } from "./draft.ts";
import { plain } from "./names.ts";
import { HOOK } from "./prompt.ts";
import { refTo } from "./spoken.ts";

/** A word is stamped in when it is said, if that is soon. Otherwise after the time it takes to read up to it. */
const SOON = { from: 0.3, to: 1.5 }, USUAL = 0.8;

/** "in a" makes nobody curious. */
const weighs = (word: string): boolean => /\d/.test(word) || (plain(word).length > 2 && !EMPTY.has(plain(word)) && !ADVERB.test(plain(word))) || /[^\p{ASCII}]/u.test(word);
/** Long enough to be marked, but there is nothing in them to see. */
const EMPTY = new Set(`the and but for not nor you she him her his has had was are who why how its our all any can did get got let now off too yet may say see own
really actually literally very just even still only ever also this that these those they them their there here where when what which while whose whom with without from into onto over under about than then because
have having been being were does doing done will would could should might must shall your yours ours mine some something someone somebody anything anyone every everything everyone more most much many such like
dont doesnt didnt isnt arent wasnt werent cant couldnt wont wouldnt shouldnt hasnt havent youre theyre thats whats weve youve theyve gets going gonna`.split(/\s+/));
/** "precisely wrong": the word after it is the one that counts. */
const ADVERB = /^(?!(?:family|supply|reply|assembly|butterfly|belly|jelly|bully|italy|july|ugly|deadly|lonely|silly|billy|kelly|sally|molly|emily|monopoly|anomaly)$)[a-z]{3,}ly$/;
/** "is" alone under the marked word looks like a leftover. */
const leftover = (part: string[]): boolean => part.length === 1 && plain(part[0]!).length <= 3 && /^[\p{ASCII}]*$/u.test(part[0]!) && !/\d/.test(part[0]!);

const byDictionary = new Intl.Segmenter("en", { granularity: "word" });

/** The words of a headline, each with the space in front of it. Japanese, Chinese and Thai have none, so a dictionary finds them. */
function wordsOf(headline: string): string[] {
  const text = headline.trim().replace(/\s+/g, " ");
  if (!SPACELESS.test(text)) return text.split(/(?= )/).filter(Boolean);
  const words: string[] = [];
  let space = "";
  for (const { segment, isWordLike } of byDictionary.segment(text)) {
    // Endings and marks stay with their word: a line that starts with "の" or "。" reads badly.
    const last = words.length - 1;
    if (segment === " ") space = " ";
    else if (last >= 0 && space === "" && (!isWordLike || /^\p{Script=Hiragana}{1,2}$/u.test(segment))) words[last] += segment;
    else { words.push(space + segment); space = ""; }
  }
  return words;
}

/** How long a finished headline stays: a word takes about 0.3 seconds to read. */
export const headlineEnd = (headline: string): number => Math.min(4, Math.max(HOOK, 1 + 0.3 * wordsOf(headline).length));

/** When it can have been read, so that another picture may take its place. */
export const headlineRead = (headline: string): number => Math.max(1.6, 0.25 * wordsOf(headline).length + 0.1);

/** The words that weigh something, of which the first spoken ones have to say most for the headline to be left out. */
const SAID = 0.75;

/**
 * Whether the video says its headline itself in the first seconds, so that it would stand there twice. Nothing else is a
 * reason to leave it out: "And she's like, do you want to go out on a boat?" tells a stranger nothing.
 */
export function saidAtOnce(headline: string, timeline: Timeline): boolean {
  const until = headlineEnd(headline) + 1;
  const said = new Set(wordsOf(timeline.words.filter((w) => w.start < until).map((w) => w.text).join(" ")).map(plain));
  const all = wordsOf(headline).map((word) => word.trim()).filter((word) => plain(word) !== ""), telling = all.filter(weighs);
  const words = telling.length > 0 ? telling : all;
  return words.length > 0 && words.filter((word) => said.has(plain(word))).length >= SAID * words.length;
}

/**
 * A headline somebody else wrote, as the opening scene. Its words stay as they are; `key` only says which of them the
 * viewer has to wait for. The last word is, when it says something, or a number in `key`. Else `key`, unless it is not in there, too long or an empty word such as "really".
 */
export function openWith(headline: string, key: string, timeline: Timeline, library: Library): Planned | undefined {
  const template = library.list("scene").find((t) => t.name === "hook"), first = timeline.words[0];
  if (!template?.props.some((p) => p.name === "key")) return undefined;
  const words = wordsOf(headline);
  if (!first || words.length < 2) return undefined;
  const fits = (name: string, part: string[]): boolean => {
    const spec = template.props.find((p: PropSpec) => p.name === name), text = part.join("").trim();
    return text === "" ? !spec?.required : [...text].length <= (spec?.max ?? Infinity);
  };
  const cut = ([from, to]: [number, number]) => ({ before: words.slice(0, from), key: words.slice(from, to), after: words.slice(to) });
  const possible = (range: [number, number]): boolean => Object.entries(cut(range)).every(([name, part]) => fits(name, part));

  const wanted = wordsOf(key).map(plain).filter(Boolean);
  const asked = words.findIndex((_, i) => wanted.length > 0 && wanted.every((w, n) => plain(words[i + n] ?? "") === w));
  const ranges = [
    ...(asked < 0 ? [] : [[asked, asked + wanted.length] as [number, number]]),
    ...words.flatMap((_, i): [number, number][] => [[words.length - 1 - i, words.length - i], [words.length - 2 - i, words.length - i]]).filter(([from, to]) => from > 0 && words.slice(from, to).some(weighs)),
  ];
  const good = ([from, to]: [number, number]): boolean => words.slice(from, to).some(weighs) && !leftover(words.slice(to));
  const usable = ranges.filter(possible);
  // Headlines are written to end on their punch, and a small model marks the topic instead: "wants his MOM", not "WANTS his mom".
  const number = usable.find((range) => range === ranges[0] && asked >= 0 && /\d/.test(cut(range).key.join("")));
  const punch = usable.find(([from, to]) => to === words.length && to - from === 1 && weighs(words[from]!));
  const range = number ?? punch ?? usable.find(good) ?? usable[0];
  if (!range) return undefined;

  const parts = cut(range);
  const spoken = timeline.words.find((w) => w.start >= SOON.from && w.start <= SOON.to && plain(w.text) === plain(parts.key[0]!));
  return {
    index: -1, template, first, start: 0, end: headlineEnd(headline), landed: spoken?.start ?? USUAL, stays: true, waits: 0,
    item: {
      id: "", template: template.id, start: 0, end: headlineEnd(headline), region: "auto",
      props: Object.fromEntries(Object.entries(parts).flatMap(([name, part]) => (part.length > 0 ? [[name, name === "key" ? part.join("").trim().replace(/(?<=[^.])[.,;:]$/, "") : part.join("").trim()]] : [])).concat(/^\S/.test(words[range[0]]!) && range[0] > 0 && SPACELESS.test(headline) && template.props.some((p) => p.name === "joined") ? [["joined", true as never]] : [])),
      evidence: { kind: "given", text: headline.trim() },
      at: { key: spoken ? refTo(spoken, timeline.words) : `${USUAL}s` },
    },
  };
}

import type { Problem } from "../errors.ts";
import type { OutputWord, Project, PropSpec, SceneItem, Template } from "../types.ts";
import type { Library } from "../template/index.ts";
import { findNumbers, spokenNumbers, type FoundNumber } from "./numbers.ts";
import { looksLikeName, plain } from "./names.ts";
import { timelineOf } from "./spoken.ts";

interface Shown { where: string; value: string | number; /** Position in its list, from 0. */ index?: number }
interface Heard { text: string; values: number[]; scaled: number[]; words: string[]; /** Words and pairs of words without spaces: "gpt4", "b2b". */ joined: Set<string> }

/**
 * Every number in a prop marked `fact` must be said in the video, in any spelling, or be visible on screen and noted as
 * evidence. Names that are never said are only warnings, because transcripts misspell names. Words somebody else wrote
 * ("given") are theirs to answer for: "No two kites are alike" needs nobody to say "two".
 */
export function checkFacts(project: Project, library: Library): Problem[] {
  const scenes = (project.scenes ?? []).filter(({ evidence }) => evidence?.kind !== "given").map((scene) => ({ scene, shown: shownFacts(scene, library) })).filter(({ shown }) => shown.length > 0);
  if (scenes.length === 0) return [];
  const spoken = timelineOf(project).words.map((w) => w.text).concat(Object.values((project.captions || {}).replace ?? {}));
  if (spoken.length === 0) {
    return [{
      code: "facts-unchecked", severity: "warning", where: "scenes", message: "There is no transcript, so the numbers and names shown cannot be checked.",
      fix: "Give the source its words, or check every number against the video yourself.",
    }];
  }
  const heard = listen(spoken);
  const everything = listen(Object.values(project.sources).flatMap((s) => (s.words ?? []).map((w) => w.text)));
  // Number words are only understood in English, and other languages use capitals differently, so there a miss may be ours.
  const english = isEnglish(heard.words);
  return scenes.flatMap(({ scene, shown }) => shown.flatMap((fact) => [
    ...checkNumbers(scene, fact, heard, everything, english ? "error" : "warning"), ...(english ? checkNames(scene, fact, heard) : []),
  ]));
}

function shownFacts(scene: SceneItem, library: Library): Shown[] {
  const out: Shown[] = [];
  const visit = (spec: PropSpec, value: unknown, where: string, inherited: boolean, index?: number) => {
    const fact = spec.fact || inherited;
    if (spec.type === "list" && Array.isArray(value)) {
      value.forEach((entry: unknown, i) => {
        if (typeof entry === "object" && entry !== null) for (const field of spec.fields ?? []) visit(field, (entry as Record<string, unknown>)[field.name], `${where}.${i}.${field.name}`, fact, i);
      });
    } else if (fact && ((spec.type === "text" && typeof value === "string" && value.trim() !== "") || (spec.type === "number" && value !== undefined && value !== "" && Number.isFinite(Number(value))))) {
      out.push({ where, value: spec.type === "number" ? Number(value) : value as string, ...(index === undefined ? {} : { index }) });
    }
  };
  for (const spec of library.get(scene.template)?.props ?? []) visit(spec, scene.props[spec.name], `scenes.${scene.id}.props.${spec.name}`, false);
  return out;
}

function listen(spoken: string[]): Heard {
  const text = spoken.join(" "), words = spoken.map(plain);
  return { text, words, ...spokenNumbers(text), joined: new Set(words.flatMap((w, i) => [w, w + (words[i + 1] ?? "")])) };
}

const NEGATION = /^(not|never|no|nobody|none|nothing|neither|nor|without|unless|except|hardly|barely|cannot|\p{L}+nt|nicht|kein\p{L}*|nie|niemals|pas|jamais|nunca|jamás|não|non|mai|niet|geen)$/u;
/** They end in "nt" without being short for "not". */
const isNegation = (word: string): boolean => NEGATION.test(plain(word)) && (!/nt$/i.test(plain(word)) || /n['’]t\W*$/i.test(word));
const NEW_THOUGHT = /^(i|im|ive|you|youre|he|hes|she|shes|we|they|theyre|and|but|so|because)$/;
/** Words either side of a quote that can still turn its meaning around. */
const REACH = 4;

/**
 * A quote may be a part of a sentence, but not one that says the opposite: "the top of that list" was "the top of that
 * list not to make it". Openings are written, not quoted, so they are left alone.
 */
export function checkQuotes(project: Project, library: Library): Problem[] {
  const quotes = (project.scenes ?? []).flatMap((scene) => {
    const template = library.get(scene.template);
    return template?.verbatim && template.name !== "hook" ? [{ scene, shown: requiredText(scene, template).flatMap((text) => text.split(/\s+/)).map(plain).filter(Boolean) }] : [];
  });
  if (quotes.length === 0) return [];
  const words = timelineOf(project).words.filter((w) => plain(w.text) !== "");
  return quotes.flatMap(({ scene, shown }): Problem[] => {
    // Said twice, once with and once without: the plain one counts.
    const turned = words.flatMap((_, i) => (shown.length > 0 && shown.every((word, k) => plain(words[i + k]?.text ?? "") === word) ? [turnedBy(words, i, i + shown.length)] : []));
    if (turned.length === 0 || turned.some((by) => by === undefined)) return [];
    return [{
      code: "quote-turned", severity: "error", where: `scenes.${scene.id}.props`, scene: scene.id,
      message: `The quote leaves out "${turned[0]}", which is said right next to it and turns its meaning around.`,
      fix: `Quote the part with "${turned[0]}" in it, or remove the scene.`,
    }];
  });
}

/** The negation in the same thought as words[from] to words[to - 1], just outside of it. */
function turnedBy(words: OutputWord[], from: number, to: number): string | undefined {
  const apart = (a: OutputWord, b: OutputWord, stop: RegExp): boolean => stop.test(a.text) || b.start - a.end > 0.7;
  for (let i = to; i < Math.min(words.length, to + REACH); i++) {
    const word = words[i]!;
    if (apart(words[i - 1]!, word, /[.!?…。！？;:]["'”’)]*$/) || NEW_THOUGHT.test(plain(word.text))) break;
    if (isNegation(word.text)) return word.text;
  }
  // "No, that is great" does not deny anything, so a comma ends the thought here.
  for (let i = from - 1; i >= Math.max(0, from - REACH); i--) {
    const word = words[i]!;
    if (apart(word, words[i + 1]!, /[.!?…。！？;:,]["'”’)]*$/)) break;
    if (isNegation(word.text)) return word.text;
  }
  return undefined;
}

const POINTER = /^(this|that|these|those|it|its|itself|they|them|themselves|theyre|he|him|himself|hes|she|her|herself|shes|we|us|ourselves|i|im|ive|me|my|myself|you|youre|your|yourself|here|there)$/;
const FILLER = /^(all|both|some|one|ones|much|many|of|like|just|so|the|a|an|and|or|to|for|with|in|on|at|is|are)$/;

/** "Them", "you" or "that much" tells nothing to somebody who only sees the graphic. */
export function checkLabels(project: Project, library: Library): Problem[] {
  return (project.scenes ?? []).flatMap((scene): Problem[] => {
    const template = library.get(scene.template);
    if (!template || template.verbatim) return [];
    const vague = requiredText(scene, template).find((text) => {
      const words = text.split(/\s+/).map(plain).filter(Boolean);
      return words.some((w) => POINTER.test(w)) && words.every((w) => POINTER.test(w) || FILLER.test(w));
    });
    return vague === undefined ? [] : [{
      code: "label-vague", severity: "error", where: `scenes.${scene.id}.props`, scene: scene.id, message: `"${vague}" means nothing to somebody who only sees the graphic.`,
      fix: "Name the person or the thing in the speaker's words, or remove the scene.",
    }];
  });
}

const COUNTED = 3;
/** Bars of one and two, twice the same number, two adjectives, or amounts named after themselves: true, and nobody needs a graphic for it. */
export function checkWorth(project: Project, library: Library): Problem[] {
  return (project.scenes ?? []).flatMap((scene): Problem[] => {
    const name = library.get(scene.template)?.name, { left_value: left, right_value: right, items } = scene.props;
    const bars = name === "chart" && Array.isArray(items) ? (items as { label?: string; value?: number; shown?: string }[]) : [];
    const values = bars.map((bar) => Number(bar.value));
    const words = [left, right].filter((side): side is string => typeof side === "string" && side.trim() !== "");
    const why = name === "versus" && words.length > 0 && !(words.length === 2 && words.every((side) => /\p{N}/u.test(side))) ? "There are no two amounts to compare"
      : name === "versus" && typeof left === "string" && left.trim() !== "" && typeof right === "string" && plain(left) === plain(right) ? `Both sides say "${left}"`
      : values.length < 2 ? undefined
      : values.every((value) => same(value, values[0]!)) ? "All bars are equally long"
      : values.every((value) => Number.isInteger(value) && Math.abs(value) <= COUNTED) && bars.every((bar) => /^\d*$/.test(bar.shown ?? "")) ? "Numbers this small need no bars"
      : bars.every((bar) => bar.label && bar.shown && plain(bar.label) === plain(bar.shown)) ? "The labels repeat the numbers and do not say whose they are"
      : undefined;
    return why === undefined ? [] : [{
      code: "scene-pointless", severity: "error", where: `scenes.${scene.id}.props`, scene: scene.id, message: `${why}: the graphic shows nothing.`,
      fix: "Compare things that differ, or remove the scene.",
    }];
  });
}

/** What the scene cannot do without, in the order it is shown. */
function requiredText(scene: SceneItem, template: Template): string[] {
  const text = (spec: PropSpec, value: unknown): string[] => {
    if (!spec.required) return [];
    if (spec.type === "text") return typeof value === "string" ? [value] : [];
    if (spec.type !== "list" || !Array.isArray(value)) return [];
    return value.flatMap((entry: unknown) => (typeof entry === "object" && entry !== null ? (spec.fields ?? []).flatMap((f) => text(f, (entry as Record<string, unknown>)[f.name])) : []));
  };
  return template.props.flatMap((spec) => text(spec, scene.props[spec.name]));
}

const isEnglish = (words: string[]): boolean =>
  words.length < 12 || words.filter((w) => /^(the|a|an|and|of|to|is|it|i|you|we|this|that|in|for|was|so|my|are)$/.test(w)).length / words.length > 0.08;

const same = (a: number, b: number): boolean => Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
const has = (numbers: number[], wanted: number[]): boolean => wanted.some((w) => numbers.some((n) => same(n, w)));

function checkNumbers(scene: SceneItem, fact: Shown, heard: Heard, everything: Heard, severity: Problem["severity"]): Problem[] {
  // "1.5" and "million" may be two props of one scene, but "$1.5" alone is not what was said.
  const namesScale = /thousand|million|billion|trillion/i.test(JSON.stringify(scene.props));
  const said = (n: FoundNumber, by: Heard): boolean => has(by.values, n.values) || (namesScale && has(by.scaled, n.values));
  const listSizes = Object.values(scene.props).filter(Array.isArray).map((entries) => entries.length);
  const obvious = (n: FoundNumber): boolean => n.casual || has(listSizes, n.values) || isPosition(fact, n);

  const numbers: FoundNumber[] = typeof fact.value === "number"
    ? [{ raw: String(fact.value), values: fact.value > 0 && fact.value <= 1 ? [fact.value, fact.value * 100] : [fact.value], parts: [], scaled: [], casual: false }]
    : findNumbers(fact.value.split(/\s+/).filter((part) => !(/\d/.test(part) && /\p{L}/u.test(part) && heard.joined.has(plain(part)))).join(" "));

  return numbers.filter((n) => !obvious(n) && !said(n, heard)).flatMap((n): Problem[] => {
    const base = { where: fact.where, scene: scene.id };
    if (scene.evidence?.kind === "screen") {
      if (has(spokenNumbers(scene.evidence.text).values, n.values)) return [];
      return [{ ...base, code: "fact-evidence", severity: "warning", message: `"${n.raw}" is never said, and the screen evidence does not mention it.`, fix: `Write in evidence.text exactly where "${n.raw}" can be read on screen.` }];
    }
    if (said(n, everything)) {
      return [{ ...base, code: "fact-elsewhere", severity: "warning", message: `"${n.raw}" is said in the source, but not in the part this video shows.`, fix: "Check that it belongs to this moment, or use a number that is said in the clips." }];
    }
    const close = nearestNumber(n.values[0] ?? 0, heard.values);
    return [{
      ...base, code: "fact-not-said", severity, message: `The number "${n.raw}" is never said in this video.`,
      fix: `${close === undefined ? "Remove the number" : `Use ${close.toLocaleString("en-US")}, which is said`}, or, if it can be read on screen, set evidence to { "kind": "screen", "text": "where it is visible" }.`,
    }];
  });
}

/** "2. Send" or "Step 2" as the second entry of a list. */
function isPosition(fact: Shown, n: FoundNumber): boolean {
  if (fact.index === undefined || typeof fact.value !== "string" || !has([fact.index + 1], n.values)) return false;
  return /^\s*(step|part|no\.?|#)?\s*\d+\s*([.):]|$)/i.test(fact.value) || /^\s*(step|part)\s*\d+/i.test(fact.value);
}

/** The said number that was most likely meant: at most three times bigger or smaller. */
function nearestNumber(wanted: number, said: number[]): number | undefined {
  const distance = (n: number) => Math.abs(Math.log(n / wanted));
  return said.filter((n) => n > 1 && wanted > 0 && distance(n) < Math.log(3)).sort((a, b) => distance(a) - distance(b))[0];
}

function checkNames(scene: SceneItem, fact: Shown, heard: Heard): Problem[] {
  if (typeof fact.value !== "string") return [];
  const visible = scene.evidence?.kind === "screen" ? listen(scene.evidence.text.split(/\s+/)).words : [];
  const names = looksLikeName(fact.value).filter((name) => !wasSaid(plain(name), [...heard.words, ...visible]) && !heard.joined.has(plain(name)));
  if (names.length === 0) return [];
  const text = names.join(" ");
  return [{
    code: "name-not-said", severity: "warning", where: fact.where, scene: scene.id, message: `"${text}" is never said in this video.`,
    fix: `Check the spelling against the transcript, or remove "${text}" if nobody mentions it.`,
  }];
}

/** Forgives endings ("Kite" for "kites") and one wrong letter in longer words. */
function wasSaid(name: string, words: string[]): boolean {
  return words.some((word) => word === name || (name.length >= 4 && word.length >= 4 && (word.startsWith(name) || name.startsWith(word))) || (name.length >= 5 && oneLetterApart(word, name)));
}

function oneLetterApart(a: string, b: string): boolean {
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && a[i] === b[i]) i++;
  const [x, y] = [a.slice(i), b.slice(i)];
  return x.slice(1) === y.slice(1) || x.slice(1) === y || x === y.slice(1);
}

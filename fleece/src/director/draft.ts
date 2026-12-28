import type { OutputWord, PropSpec, Project, SceneItem, Template } from "../types.ts";
import type { Timeline } from "../project/index.ts";
import type { Library } from "../template/index.ts";
import { CUES, type DraftExtras, type Extras, ROOM } from "./extras.ts";
import type { Look } from "./looks.ts";
import { plain } from "./names.ts";
import { HOOK } from "./prompt.ts";
import { findNumbers } from "./numbers.ts";
import { pictureCuts, refTo } from "./spoken.ts";

/**
 * What the model writes: one flat scene shape for every template, with props as name and value pairs.
 * Providers reject schemas with a branch per template or many optional fields.
 */
export interface DraftScene {
  template: string;
  start_word: number;
  end_word: number;
  props: { name: string; value: string; word: number }[];
  items: { word: number; props: { name: string; value: string }[] }[];
  seen_on: string;
  evidence: string;
}
export interface Draft { subjects: Look[]; headline_key: string; scenes: DraftScene[]; spelling: { word: number; text: string }[]; key_words: number[]; punches: number[]; extras: DraftExtras }

const string = { type: "string" }, integer = { type: "integer" };
const array = (items: object) => ({ type: "array", items });
const object = (properties: Record<string, object>) => ({ type: "object", properties, required: Object.keys(properties), additionalProperties: false });

/** What is asked besides the scenes. A small model answers better when nothing is asked in vain. */
export interface Questions { /** What the crop has to show in every numbered picture. */ subjects: boolean; /** The key word of a headline that is already written. */ headline: boolean; extras?: Extras }

export function draftSchema(templates: Template[], ask: Questions): Record<string, unknown> {
  return object({
    ...(ask.subjects ? { subjects: array(object({ picture: integer, left: integer, top: integer, right: integer, bottom: integer })) } : {}),
    ...(ask.headline ? { headline_key: string } : {}),
    moments: array(string),
    scenes: array(object({
      template: { type: "string", enum: templates.map((t) => t.id) },
      start_word: integer, end_word: integer,
      props: array(object({ name: string, value: string, word: integer })),
      items: array(object({ word: integer, props: array(object({ name: string, value: string })) })),
      seen_on: { type: "string", enum: ["speech", "screen"] },
      evidence: string,
    })),
    spelling: array(object({ word: integer, text: string })),
    key_words: array(integer),
    punches: array(integer),
    ...(ask.extras?.pictures ? { in_view: string, told: string, footage: { type: "string", enum: Object.keys(ROOM).filter((kind) => kind !== "still" && (kind !== "beside" || ask.extras?.recording)) }, pictures: array(object({ start_word: integer, end_word: integer, names_word: integer, shows: string, named: { type: "boolean" }, search: array(string), articles: array(string), ...(ask.extras.recording ? { moments: array(integer) } : {}) })) } : {}),
    ...(ask.extras?.emojis ? { emojis: array(object({ word: integer, emoji: string })) } : {}),
    ...(ask.extras?.sounds ? { sounds: array(object({ word: integer, sound: { type: "string", enum: Object.keys(CUES) } })) } : {}),
  });
}

/** Not every model keeps to the schema, so nothing about the answer is taken for granted. No more than `most` scenes are read. */
export function readDraft(json: unknown, most: number): Draft {
  const record = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null ? v as Record<string, unknown> : {});
  const entries = (v: unknown): Record<string, unknown>[] => (Array.isArray(v) ? v.map(record) : []);
  const whole = (v: unknown): number => (Number.isInteger(Number(v)) && v !== null && v !== "" ? Number(v) : -1);
  const text = (v: unknown): string => (typeof v === "string" || typeof v === "number" || typeof v === "boolean" ? String(v).trim() : "");
  const pair = (v: Record<string, unknown>) => ({ name: text(v.name), value: text(v.value) });
  const root = record(json);
  return {
    subjects: entries(root.subjects).map((s) => ({ picture: whole(s.picture), left: whole(s.left), top: whole(s.top), right: whole(s.right), bottom: whole(s.bottom) })),
    headline_key: text(root.headline_key),
    spelling: entries(root.spelling).map((s) => ({ word: whole(s.word), text: text(s.text) })),
    scenes: entries(root.scenes).slice(0, most).map((s) => ({
      template: text(s.template), start_word: whole(s.start_word), end_word: whole(s.end_word),
      props: entries(s.props).map((p) => ({ ...pair(p), word: whole(p.word) })),
      items: entries(s.items).map((i) => ({ word: whole(i.word), props: entries(i.props).map(pair) })),
      seen_on: text(s.seen_on), evidence: text(s.evidence),
    })),
    key_words: Array.isArray(root.key_words) ? root.key_words.map(whole) : [],
    punches: Array.isArray(root.punches) ? root.punches.map(whole) : [],
    extras: {
      footage: text(root.footage),
      pictures: entries(root.pictures).slice(0, 60).map((p) => ({
        start_word: whole(p.start_word), end_word: whole(p.end_word), ...(p.names_word === undefined ? {} : { names_word: whole(p.names_word) }), shows: text(p.shows).slice(0, 200), named: text(p.named) === "true",
        search: (Array.isArray(p.search) ? p.search : [p.search]).map(text).filter(Boolean).map((s) => s.slice(0, 80)),
        articles: (Array.isArray(p.articles) ? p.articles : [p.articles]).map(text).filter(Boolean).map((s) => s.slice(0, 120)),
        moments: Array.isArray(p.moments) ? p.moments.map(whole).filter((n) => n > 0) : [],
      })),
      emojis: entries(root.emojis).map((e) => ({ word: whole(e.word), emoji: text(e.emoji) })),
      sounds: entries(root.sounds).map((s) => ({ word: whole(s.word), sound: text(s.sound) })),
    },
  };
}

/** A scene from the draft with its times worked out. Seconds are on the finished video. */
export interface Planned { item: SceneItem; template: Template; first: OutputWord; start: number; end: number; /** Last moment something lands. */ landed: number; /** It is read, not heard, so it stays until its own end. */ stays?: true; /** Seconds between its first two required parts. Until then it is half empty. */ waits: number; /** Position in the model's list. */ index: number }

const LEAD = 0.1, TAIL = 0.35;
/** Time to read what landed last. */
const READ = 0.9;
export const GAP = 0.8;

/** Turns a draft scene into a project scene, or says why that is impossible. */
export function toScene(draft: DraftScene, index: number, timeline: Timeline, library: Library): Planned | string {
  const { words } = timeline;
  const template = library.get(draft.template);
  if (!template) return `there is no template "${draft.template}"`;
  const first = words[draft.start_word], last = words[draft.end_word];
  if (!first || !last) return `start_word and end_word must be word numbers from 0 to ${words.length - 1}`;
  if (draft.end_word < draft.start_word) return `end_word ${draft.end_word} comes before start_word ${draft.start_word}`;

  const props: Record<string, unknown> = {}, at: Record<string, string> = {}, lands: OutputWord[] = [], needed: number[] = [];
  const land = (name: string, value: string, asked: number, required: boolean): void => {
    const word = words[saidAt(value, draft, words) ?? asked];
    if (!word) return;
    at[name] = refTo(word, words);
    lands.push(word);
    if (required) needed.push(word.start);
  };
  for (const { name, value, word } of draft.props) {
    if (value === "") continue; // the model's way of leaving a prop out
    const spec = template.props.find((p) => p.name === name);
    props[name] = typed(spec, value);
    if (spec?.lands) land(name, value, word, spec.required);
  }
  const listProp = template.props.find((p) => p.type === "list");
  if (listProp && draft.items.length > 0) {
    props[listProp.name] = draft.items.map((entry) => Object.fromEntries(entry.props.filter((p) => p.value !== "").map((p) => [p.name, typed(listProp.fields?.find((f) => f.name === p.name), p.value)])));
    if (listProp.lands) draft.items.forEach((entry, i) => land(`${listProp.name}.${i}`, entry.props.map((p) => p.value).join(" "), entry.word, listProp.required));
  }

  // A scene is there by the time its first part lands, even if that is before start_word.
  needed.sort((a, b) => a - b);
  const opener = [first, ...lands].reduce((a, b) => (b.start < a.start ? b : a));
  return {
    index, template, first: opener, start: Math.max(0, opener.start - LEAD), end: last.end + TAIL, landed: Math.max(first.start, ...lands.map((word) => word.start)),
    waits: needed.length < 2 ? 0 : needed[1]! - needed[0]!,
    item: {
      id: "", template: template.id, start: "", end: "", region: "auto", props, at,
      ...(draft.evidence === "" ? {} : { evidence: { kind: draft.seen_on === "screen" ? "screen" as const : "speech" as const, text: draft.evidence } }),
    },
  };
}

function typed(spec: PropSpec | undefined, value: string): unknown {
  if (spec?.type === "number" && value !== "" && Number.isFinite(Number(value))) return Number(value);
  if (spec?.type === "boolean" && /^(true|false)$/i.test(value)) return value.toLowerCase() === "true";
  return value;
}

/** When the scene's words contain the value itself, that word is where it lands, whatever the model counted. */
function saidAt(value: string, { start_word, end_word }: DraftScene, words: OutputWord[]): number | undefined {
  const numbers = findNumbers(value).filter((n) => !n.casual).flatMap((n) => n.values);
  for (let i = start_word; i <= end_word; i++) {
    const text = words[i]?.text ?? "";
    if (plain(text) !== "" && plain(text) === plain(value)) return i;
    if (numbers.length > 0 && findNumbers(text).some((n) => n.values.some((v) => numbers.includes(v)))) return i;
  }
  return undefined;
}

/**
 * Gives every scene the time it needs: long enough to read, inside the template's limits, clear of the next scene,
 * and not hanging over a cut for a moment. Sorted by time, with ids.
 */
export function settle(planned: Planned[], timeline: Timeline, project: Project): Planned[] {
  const cuts = pictureCuts(timeline, project), { words, duration } = timeline;
  const sorted = [...planned].sort((a, b) => a.start - b.start);
  const counts = new Map<string, number>();
  return sorted.map((scene, i) => {
    const { template, start, landed } = scene;
    const shortest = start + template.min, rest = Math.max(READ, template.hold), readable = Math.max(shortest, landed + rest);
    // Words that are shown as they are said are old news a moment later, and an opening line has had its time.
    let end = Math.min(Math.max(template.verbatim && !scene.stays ? HOOK : scene.end, readable), start + template.max);
    const next = sorted[i + 1];
    if (next && next.start - GAP < end && next.start - GAP >= shortest && next.start - GAP > landed + (template.hold > READ ? rest : READ / 2)) end = next.start - GAP;
    end = cuts.find((cut) => cut > end - 0.6 && cut < end && cut >= readable) ?? end;
    end = Math.min(end, duration);

    const count = (counts.get(template.name) ?? 0) + 1;
    counts.set(template.name, count);
    return { ...scene, end, item: { ...scene.item, id: `${template.name}${count}`, start: from(scene.first, start, words), end: end >= duration - 0.02 ? "@end" : from(nearest(end, words), end, words) } };
  });
}

/** A moment as an offset from a spoken word, so that the scene still fits when the clips are trimmed later. */
function from(word: OutputWord, seconds: number, words: OutputWord[]): string {
  const ref = refTo(word, words), offset = Math.round((seconds - word.start) * 100) / 100;
  if (!ref.startsWith("@")) return `${seconds.toFixed(2)}s`;
  return offset === 0 ? ref : `${ref} ${offset < 0 ? "-" : "+"}${Math.abs(offset)}s`;
}

const nearest = (seconds: number, words: OutputWord[]): OutputWord =>
  words.reduce((best, w) => (Math.abs(w.start - seconds) < Math.abs(best.start - seconds) ? w : best));

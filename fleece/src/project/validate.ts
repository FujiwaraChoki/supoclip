import { hasErrors, type Problem } from "../errors.ts";
import { suggest } from "../nearest.ts";
import { LIMITS } from "../template/limits.ts";
import { oneEmoji } from "../template/props.ts";
import type { Project, SoundName } from "../types.ts";
import { boolean, check, inside, isObject, list, matching, number, object, oneOf, record, report, show, text, tooDeep, type Check, type Schema, type Spot } from "./checks.ts";
import { parseTime, timeHint } from "./time-expr.ts";

const SOUNDS = Object.keys({
  pop: 1, tick: 1, whoosh: 1, swoosh: 1, impact: 1, riser: 1, ding: 1, type: 1, cash: 1, buzz: 1, sparkle: 1, thud: 1,
} satisfies Record<SoundName, 1>);
const REGIONS = ["top", "center", "bottom", "full"];

const name = text(100, { filled: true });
const path = text(4096, { filled: true });
const label = text(100);

export const isSoundFile = (sound: string): boolean => /[./\\]/.test(sound);

const time = check({
  type: ["number", "string"],
  description: `Seconds on the finished video (1.5 or "1.5s"), "@start", "@end", a word by number ("@w12", "@w12.end", "@guest:w12") or by its text ("@'thousand'", "@'thousand'#2"), each with an optional offset ("@w12 +0.3s"). Clip times are source seconds or words.`,
}, (v, spot) => {
  if ((typeof v !== "number" && typeof v !== "string") || !parseTime(v)) report(spot, "bad-time", `${show(v)} is not a time.`, timeHint(v));
});
const word = check({ type: "string", description: `A spoken word: "@w12" or "@'thousand'".` }, (v, spot) => {
  const kind = typeof v === "string" ? parseTime(v.startsWith("@") ? v : `@${v}`)?.ref.kind : undefined;
  if (kind !== "word" && kind !== "phrase") report(spot, "bad-word", `${show(v)} does not name a word.`, `Write a word number ("@w12") or the spoken text ("@'thousand'").`);
});
const color = matching(/^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/, "a color", 'Write a hex color like "#FF7A00".');
const templateId = matching(/^[\w-]+@\d+$/, "a template with its version", 'Write the name and the version, like "chart@1".');
const fraction = number(0, 1);
const volume = number(0, 4);
const seconds = number(0, 86400);

const colors = { accent: color, accent2: color, text: color, ink: color, surface: color, good: color, bad: color };
const THEME_KEYS = {
  name, look: name, fonts: object({ display: name, body: name }, ["display", "body"]), colors: object(colors, Object.keys(colors)),
  radius: number(0, 200), stroke: number(0, 40), uppercase: boolean, motion: number(0.25, 4),
};
const ownTheme = object(THEME_KEYS, Object.keys(THEME_KEYS).filter((key) => key !== "look"));
/** `one` for text, `other` for anything else. */
const textOr = (one: Check, other: Check): Check => check({ anyOf: [one.schema, other.schema] }, (v, spot) => (typeof v === "string" ? one : other)(v, spot));
const theme = textOr(name, ownTheme);
/** Also takes one fixed value, such as false for "off". */
const orJust = (value: unknown, other: Check): Check => check({ anyOf: [{ const: value }, other.schema] }, (v, spot) => (v === value ? undefined : other(v, spot)));

const wordFields = object({ text: text(200), start: seconds, end: seconds, speaker: label }, ["text", "start", "end"]);
const spokenWord = check(wordFields.schema, (v, spot) => {
  wordFields(v, spot);
  if (isObject(v) && (v.end as number) < (v.start as number)) report(spot, "bad-value", "The word ends before it starts.", "Make `end` later than `start`.");
});
const face = object({ x: number(-1, 2), y: number(-1, 2), w: number(0, 2), h: number(0, 2), score: number(-1e9, 1e9), id: label }, ["x", "y", "w", "h"]);

/** A project straight from a file may still name a JSON file where the finished project has the list. */
const analysis = (contents: Check, files: boolean): Check => textOr(files ? path : check({ not: {} }, (_, spot) =>
  report(spot, "bad-value", "This names a file instead of having its contents.", "Open the project with loadProject, which reads the file.")), contents);

const source = (files: boolean): Check => object({
  path,
  words: analysis(list(200_000, spokenWord), files),
  shots: analysis(list(50_000, object({ start: seconds, end: seconds }, ["start", "end"])), files),
  faces: analysis(list(200_000, object({ t: seconds, faces: list(50, face), light: object({ low: fraction, mid: fraction, high: fraction }, ["low", "mid", "high"]) }, ["t", "faces"])), files),
  subjects: analysis(list(50_000, object({ t: seconds, x: fraction, y: fraction, w: number(0.001, 1), h: number(0.001, 1) }, ["t", "x", "y", "w", "h"])), files),
}, ["path"]);

const focusKeys = list(5000, object({ t: seconds, x: fraction, y: fraction, zoom: number(1, 8), ease: oneOf(["cut", "smooth"]) }, ["t", "x", "y"]), { min: 1 });
const framing = object({
  energy: oneOf(["calm", "bold", "max"]), jumps: list(1000, seconds),
  panels: list(200, object({ start: seconds, end: seconds, face: object({ x: fraction, y: fraction, w: number(0.05, 1), h: number(0.05, 1) }, ["x", "y", "w", "h"]), still: boolean, read: boolean }, ["start", "end"])),
  fitted: list(2000, object({ start: seconds, end: seconds, picture: object({ x: fraction, y: fraction, w: number(0.05, 1), h: number(0.05, 1) }, ["x", "y", "w", "h"]) }, ["start", "end", "picture"])),
  writing: list(5000, object({ start: seconds, end: seconds, box: object({ x: fraction, y: fraction, w: number(0.001, 1), h: number(0.001, 1) }, ["x", "y", "w", "h"]) }, ["start", "end", "box"])),
  busy: list(2000, object({ start: seconds, end: seconds, strips: list(48, fraction, { min: 1 }) }, ["start", "end", "strips"])),
});
const clip = object({
  source: label, from: time, to: time, speed: number(0.25, 4), layout: oneOf(["fill", "fit", "split"]),
  focus: orJust("auto", focusKeys), focus2: focusKeys, push: number(0, 0.5), framing, grade: oneOf(["auto"]), volume,
}, ["from", "to"]);

const id = matching(/^(?!caption-\d+$)[\w-]+$/, "an id", 'Use letters, digits, "-" and "_"; "caption-1" and the like are taken.');
const scene = object({
  id, template: templateId, start: time, end: time, region: oneOf([...REGIONS, "auto"]), props: record(100, check({}, () => undefined)), at: record(200, time),
  evidence: object({ kind: oneOf(["speech", "screen", "given"]), text: text(2000) }, ["kind", "text"]), colors: object(colors),
}, ["id", "template", "start", "end", "props"]);
const media = object({
  id, path, start: time, end: time, region: oneOf(REGIONS), from: seconds, fit: oneOf(["cover", "contain", "auto"]), push: number(0, 0.5),
  subject: object({ x: fraction, y: fraction, w: number(0.01, 1), h: number(0.01, 1) }, ["x", "y", "w", "h"]), enter: oneOf(["cut", "slide", "zoom"]), credit: text(120),
}, ["id", "path", "start", "end"]);

/** Scenes and b-roll: problems carry the id, because one bad entry can be left out without losing the video. */
const droppable = (max: number, one: Check): Check => list(max, check(one.schema, (entry, at) => {
  const path = at.where.split("."), name = isObject(entry) && typeof entry.id === "string" && entry.id !== "" ? entry.id : path.at(-1)!;
  one(entry, { ...at, where: [...path.slice(0, -1), name].join("."), scene: name });
}), { most: Infinity });

const emoji = check({ type: "string", maxLength: 16 }, (v, spot) => {
  if (typeof v !== "string" || oneEmoji(v) === undefined) report(spot, "bad-emoji", `${show(v)} is not a single emoji.`, "Pass exactly one emoji, with no other text.");
});
/** Checks that every key of a record names a word. */
const byWord = (values: Check): Check => check(values.schema, (v, spot) => {
  values(v, spot);
  if (isObject(v)) for (const key of Object.keys(v)) word(key, inside(spot, key));
});
const captions = object({
  template: templateId, position: textOr(oneOf(["auto", "top", "center", "bottom"]), fraction), maxWords: number(1, 20, { whole: true }), maxChars: number(4, 120, { whole: true }),
  highlight: list(500, word),
  replace: byWord(record(500, text(200))),
  emojis: byWord(record(500, emoji)),
});
const sound = check({ type: "string", description: `A built-in sound (${SOUNDS.join(", ")}) or the path of a file.` }, (v, spot) => {
  path(v, spot);
  if (typeof v === "string" && !isSoundFile(v) && !SOUNDS.includes(v)) report(spot, "unknown-sound", `There is no built-in sound called "${v}".`, `${suggest(v, SOUNDS)} A file needs its path.`);
});
const audio = object({
  voice: volume, sfx: orJust(false, volume), loudness: number(-40, -5), truePeak: number(-12, 0),
  music: object({ path, volume, from: seconds, duck: boolean, fadeIn: seconds, fadeOut: seconds }, ["path"]),
  sounds: list(500, object({ sound, at: time, volume }, ["sound", "at"])),
});

const pixels = number(128, 4320, { whole: true });
const even = check({ ...pixels.schema, multipleOf: 2 }, (v, spot) => {
  pixels(v, spot);
  if (typeof v === "number" && v % 2 === 1) report(spot, "bad-value", `${v} is odd, and video sizes must be even.`, `Use ${v + 1}.`);
});

const project = (files: boolean): Check => object({
  fleece: check({ const: 1 }, (v, spot) => { if (v !== 1) report(spot, "bad-value", `${show(v)} is not a format version this engine knows.`, 'Write "fleece": 1.'); }),
  size: object({ width: even, height: even }, ["width", "height"]),
  fps: number(10, 60),
  theme,
  sources: check({ ...record(20, source(files)).schema, minProperties: 1 }, (v, spot) => {
    record(20, source(files))(v, spot);
    if (!isObject(v)) return;
    if (Object.keys(v).length === 0) report(spot, "bad-value", "There is no footage.", 'Add a source: {"main": {"path": "talk.mp4"}}.');
    for (const name of Object.keys(v)) {
      if (!/^[\p{L}_][\p{L}\p{N}_-]*$/u.test(name)) report(inside(spot, name), "bad-value", `"${name}" cannot be used as a source name.`, "Start with a letter and use only letters, digits, - and _.");
    }
  }),
  clips: list(500, clip, { min: 1 }),
  scenes: droppable(300, scene),
  media: droppable(100, media),
  captions: orJust(false, captions),
  punches: list(500, object({ at: time, amount: number(0, 1), hold: number(0, 10) }, ["at"])),
  wave: object({ levels: matching(/^\d{0,20000}$/, "a row of digits", 'Write how loud each tenth of a second is, from 0 to 9: "0379942".'), color: colors.accent, y: fraction }, ["levels"]),
  audio,
  templates: record(100, text(LIMITS.sourceBytes)),
}, ["fleece", "sources", "clips"]);

/** JSON Schema of a project file, for editors and for models that write one. */
export const projectSchema = (): Schema => ({ $schema: "https://json-schema.org/draft/2020-12/schema", title: "Fleece project", ...project(true).schema });

function checkIds(input: Record<string, unknown>, problems: Problem[]): void {
  const seen = new Set<string>();
  for (const key of ["scenes", "media"]) {
    for (const item of Array.isArray(input[key]) ? input[key] : []) {
      if (!isObject(item) || typeof item.id !== "string") continue;
      if (seen.has(item.id)) report({ where: `${key}.${item.id}.id`, problems }, "duplicate-id", `Two scenes or pictures are called "${item.id}".`, "Give each one its own id.");
      seen.add(item.id);
    }
  }
}

export function validate(input: unknown, options: { files: boolean }): { project?: Project; problems: Problem[] } {
  const spot: Spot = { where: "", problems: [] };
  if (tooDeep(input, 20)) {
    report(spot, "too-deep", "Something in it is nested more than 20 levels deep.", "Write lists and objects the way the format describes them.");
    return { problems: spot.problems };
  }
  project(options.files)(input, spot);
  if (isObject(input)) checkIds(input, spot.problems);
  const usable = !hasErrors(spot.problems.filter((p) => p.scene === undefined));
  return { ...(usable ? { project: input as unknown as Project } : {}), problems: spot.problems };
}

/**
 * Checks the shape of a project. When only single scenes or b-roll items are wrong, the project is still returned,
 * with them in it: resolveProject runs this check again, leaves them out and lists them.
 */
export function validateProject(input: unknown): { project?: Project; problems: Problem[] } {
  return validate(input, { files: false });
}

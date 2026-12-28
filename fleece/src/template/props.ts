/** Checking and tidying the values people and models pass for a template's props. */
import type { Problem } from "../errors.ts";
import type { PropSpec, Template } from "../types.ts";
import * as csstree from "css-tree";
import { LIMITS } from "./limits.ts";
import { THEME_VARS } from "./presets.ts";
import { suggest } from "../nearest.ts";
import { Report } from "./report.ts";
import type { Values } from "./scope.ts";

/** `where` is the scene's own place ("scenes.chart1"); problems point at `<where>.props.<name>`. */
export function validateProps(t: Template, props: Record<string, unknown>, where: string, scene?: string): Problem[] {
  const out = new Report(scene);
  readProps(t.props, props, `${where}.props`, out);
  return out.problems;
}

/**
 * Checks props and returns them tidied: typed, trimmed, defaults filled in, on an object without a prototype.
 * Strings are accepted for numbers and booleans, because attributes in video.html are always strings.
 */
export function readProps(specs: PropSpec[], input: unknown, where: string, out: Report): Values {
  const values: Values = Object.create(null) as Values;
  if (!isRecord(input)) {
    out.error("bad-props", where, `Expected an object with props, got ${describe(input)}.`, `Pass an object with: ${specs.map((s) => s.name).join(", ")}.`);
    return values;
  }
  const names = specs.map((s) => s.name);
  for (const name of Object.keys(input)) {
    if (names.includes(name)) continue;
    const shown = name.slice(0, 60);
    out.error("unknown-prop", `${where}.${shown}`, `This template has no prop "${shown}".`, suggest(name, names));
  }
  for (const spec of specs) {
    const place = `${where}.${spec.name}`;
    const given = Object.hasOwn(input, spec.name) ? input[spec.name] : undefined;
    const missing = given === undefined || given === null || (typeof given === "string" && given.trim() === "" && spec.type !== "boolean");
    if (missing) {
      if (spec.default !== undefined) values[spec.name] = spec.default;
      else if (spec.required) out.error("missing-prop", place, `"${spec.name}" is required.`, `Set ${spec.name}: ${spec.description || spec.type}`);
      continue;
    }
    const value = readValue(spec, given, place, out);
    if (value !== undefined) values[spec.name] = value;
  }
  return values;
}

function readValue(spec: PropSpec, given: unknown, where: string, out: Report): unknown {
  switch (spec.type) {
    case "text": return readText(spec, given, where, out);
    case "number": return readNumber(spec, given, where, out);
    case "boolean": return readBoolean(given, where, out);
    case "choice": return readChoice(spec, given, where, out);
    case "color": return readColor(given, where, out);
    case "emoji": return readEmoji(given, where, out);
    case "image": return readImage(given, where, out);
    case "list": return readList(spec, given, where, out);
  }
}

function readText(spec: PropSpec, given: unknown, where: string, out: Report): string | undefined {
  if (typeof given !== "string" && !(typeof given === "number" && Number.isFinite(given))) {
    out.error("prop-type", where, `Expected text, got ${describe(given)}.`, "Pass a string.");
    return undefined;
  }
  const text = cleanText(String(given)).trim();
  const max = spec.max ?? LIMITS.defaultText;
  const length = countCharacters(text, max);
  // A single "character" can carry thousands of combining marks, so the raw length is limited as well.
  if (length > max || text.length > max * 16) {
    out.error("text-too-long", where, `${length > max ? `${text.length > 2000 ? "The text" : `"${text.slice(0, 40)}"`} is longer than the limit of ${max} characters` : "The text has too many combining marks"}.`, `Shorten it to at most ${max} characters.`);
    return undefined;
  }
  if (spec.min !== undefined && length < spec.min) {
    out.error("text-too-short", where, `The text needs at least ${spec.min} characters.`, `Write ${spec.min} to ${max} characters.`);
    return undefined;
  }
  return text;
}

function readNumber(spec: PropSpec, given: unknown, where: string, out: Report): number | undefined {
  const value = typeof given === "string" && /^\s*[+-]?(\d+(\.\d+)?|\.\d+)\s*$/.test(given) ? Number(given) : given;
  if (typeof value !== "number" || !Number.isFinite(value)) {
    out.error("prop-type", where, `Expected a number, got ${describe(given)}.`, "Pass a plain number such as 0.75, without units or separators.");
    return undefined;
  }
  const { min = -1e12, max = 1e12 } = spec;
  if (value < min || value > max) {
    const range = spec.min === undefined ? `at most ${max}` : spec.max === undefined ? `at least ${min}` : `from ${min} to ${max}`;
    out.error("number-out-of-range", where, `${value} is out of range.`, `Use a number ${range}.`);
    return undefined;
  }
  return value;
}

function readBoolean(given: unknown, where: string, out: Report): boolean | undefined {
  if (typeof given === "boolean") return given;
  if (given === "true" || given === "") return true; // <scene winner> has the value ""
  if (given === "false") return false;
  out.error("prop-type", where, `Expected true or false, got ${describe(given)}.`, "Pass true or false.");
  return undefined;
}

function readChoice(spec: PropSpec, given: unknown, where: string, out: Report): string | undefined {
  const choices = spec.choices ?? [];
  const value = typeof given === "number" || typeof given === "boolean" ? String(given) : given;
  if (typeof value === "string" && choices.includes(value.trim())) return value.trim();
  out.error("bad-choice", where, `${describe(given)} is not one of the choices.`, typeof value === "string" ? suggest(value, choices) : `Use one of: ${choices.join(", ")}.`);
  return undefined;
}

function readColor(given: unknown, where: string, out: Report): string | undefined {
  if (typeof given === "string" && isColor(given.trim())) return given.trim();
  out.error("bad-color", where, `${describe(given)} is not a colour.`, `Use a hex colour such as "#FF7A00", or a theme colour such as "var(--accent)".`);
  return undefined;
}

/** Hex, a named colour, a colour function with plain numbers, or a theme variable. Nothing that could end a declaration. */
export function isColor(text: string): boolean {
  if (text.length > 80) return false;
  const variable = /^var\((--[a-z0-9-]+)\)$/.exec(text)?.[1];
  if (variable) return (THEME_VARS as readonly string[]).includes(variable) && !/font|radius|stroke/.test(variable);
  if (!/^(#[0-9a-f]+|[a-z]+|(rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch)\([-0-9a-z.,%/\s]+\))$/i.test(text)) return false;
  return csstree.lexer.match("<color>", text).error === null;
}

const EMOJI = new RegExp("^\\p{RGI_Emoji}$", "v");

/** The one emoji a text consists of, or undefined. */
export function oneEmoji(given: string): string | undefined {
  const text = given.trim();
  // "❤" without its variation selector would be drawn as a black text symbol.
  return EMOJI.test(text) ? text : EMOJI.test(`${text}\uFE0F`) ? `${text}\uFE0F` : undefined;
}

function readEmoji(given: unknown, where: string, out: Report): string | undefined {
  const emoji = typeof given === "string" ? oneEmoji(given) : undefined;
  if (emoji) return emoji;
  out.error("bad-emoji", where, `${describe(given)} is not a single emoji.`, "Pass exactly one emoji, with no other text.");
  return undefined;
}

function readImage(given: unknown, where: string, out: Report): string | undefined {
  // Drive letters ("C:\\a.png") look like a URL scheme, so only longer schemes count.
  if (typeof given === "string" && !given.includes("\0") && !/^\s*([/\\]{2}|[a-z][a-z0-9+.-]+:)/i.test(given)) return given;
  out.error("bad-image", where, `${describe(given)} is not a file path.`, "Download the picture and pass the path of the local file.");
  return undefined;
}

function readList(spec: PropSpec, given: unknown, where: string, out: Report): Values[] | undefined {
  if (!Array.isArray(given)) {
    out.error("prop-type", where, `Expected a list, got ${describe(given)}.`, `Pass an array of objects with: ${fieldNames(spec)}.`);
    return undefined;
  }
  const { min = 0, max = LIMITS.defaultList } = spec;
  if (given.length < min || given.length > max) {
    const over = given.length > max;
    out.error(over ? "list-too-long" : "list-too-short", where, `The list has ${given.length} entries; the template takes ${min} to ${max}.`, over ? `Keep the ${max} most important entries.` : `Give at least ${min} entries, or use another template.`);
    return undefined;
  }
  return given.map((entry: unknown, i) => readProps(spec.fields ?? [], entry, `${where}.${i}`, out));
}

const fieldNames = (spec: PropSpec): string => (spec.fields ?? []).map((f) => f.name).join(", ");

/** Drops control characters (keeping line breaks as spaces) and repairs half emoji, which would not survive UTF-8. */
export function cleanText(text: string): string {
  return text.toWellFormed().replace(/[\t\n\r\u2028\u2029]+/g, " ").replace(/[\u0000-\u001F\u007F-\u009F]/g, "");
}

const segmenter = new Intl.Segmenter("en", { granularity: "grapheme" });

/** Characters as a reader counts them: an emoji family or a letter with accents is one. Stops just past `limit`. */
export function countCharacters(text: string, limit = Infinity): number {
  let count = 0;
  for (const _ of segmenter.segment(text)) if (++count > limit) break;
  return count;
}

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

function describe(value: unknown): string {
  if (typeof value === "string") return `"${cleanText(value.slice(0, 40))}"`;
  if (Array.isArray(value)) return "a list";
  if (value === null) return "null";
  return typeof value === "object" ? "an object" : String(value).slice(0, 40);
}


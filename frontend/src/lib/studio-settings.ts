import { isClipLength, type ClipLength } from "@/lib/clip-duration";
import { parseCreateSettings, type CreateSettings } from "@/lib/create-settings";
import type { CaptionStyle, TextTransform } from "@/lib/editor/document";

export type Correction = { find: string; replace: string };
export type SavedStyle = { name: string; captions: CaptionStyle; placement: TextTransform };
export type CreatorPreset = {
  name: string;
  settings: CreateSettings;
  clipLength: ClipLength;
  fontFamily: string | null;
  fontSize: number | null;
  fontColor: string | null;
};
export type StudioSettings = {
  revision: number;
  styles: SavedStyle[];
  corrections: Correction[];
  presets: CreatorPreset[];
  defaultPreset: string | null;
};
export type StudioChange = Partial<Omit<StudioSettings, "revision">>;
export const LIBRARY_LIMIT = 24;
export const CORRECTION_LIMIT = 100;
const fontStem = /^[A-Za-z0-9_-]{1,180}$/;
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const label = (v: unknown, length = 48): v is string =>
  typeof v === "string" && !!v.trim() && v.length <= length && !/\p{Cc}/u.test(v);
const range = (v: unknown, min: number, max: number): v is number => typeof v === "number" && v >= min && v <= max;
const color = (v: unknown): v is string => typeof v === "string" && /^#[0-9a-fA-F]{6}$/.test(v);

export function parseCaptionStyle(v: unknown): CaptionStyle | null {
  if (!record(v) || typeof v.enabled !== "boolean" || typeof v.font !== "string" || !fontStem.test(v.font)
    || !range(v.size, 20, 132) || !Number.isInteger(v.size) || !color(v.color) || !color(v.accent)
    || !range(v.y, .1, .9) || typeof v.background !== "boolean"
    || !range(v.wordsPerLine, 1, 8) || !Number.isInteger(v.wordsPerLine)
    || (v.template !== undefined && !label(v.template, 50))) return null;
  return {
    enabled: v.enabled, font: v.font as CaptionStyle["font"], size: v.size,
    color: v.color, accent: v.accent, y: v.y, background: v.background, wordsPerLine: v.wordsPerLine,
    karaoke: v.karaoke === true, uppercase: v.uppercase === true,
    template: typeof v.template === "string" ? v.template : "default",
  };
}

function style(v: unknown): SavedStyle | null {
  if (!record(v) || !label(v.name) || !record(v.placement)) return null;
  const captions = parseCaptionStyle(v.captions);
  const { x, y, scale } = v.placement;
  if (!captions || !range(x, -1, 1) || !range(y, -1, 1) || !range(scale, .25, 4)) return null;
  return { name: v.name.trim(), captions, placement: { x, y, scale } };
}

function correction(v: unknown): Correction | null {
  if (!record(v) || !label(v.find, 120) || !label(v.replace, 120)) return null;
  const find = v.find.trim().replace(/\s+/g, " ");
  const replace = v.replace.trim().replace(/\s+/g, " ");
  return find === replace ? null : { find, replace };
}

function preset(v: unknown): CreatorPreset | null {
  if (!record(v) || !label(v.name) || !record(v.settings) || !isClipLength(v.clipLength)
    || !(v.fontFamily === null || (label(v.fontFamily, 100) && fontStem.test(v.fontFamily)))
    || !(v.fontSize === null || (range(v.fontSize, 12, 48) && Number.isInteger(v.fontSize)))
    || !(v.fontColor === null || color(v.fontColor))
    || (v.settings.captionPosition !== undefined && !range(v.settings.captionPosition, .1, .9))) return null;
  return {
    name: v.name.trim(), settings: parseCreateSettings(v.settings), clipLength: v.clipLength,
    fontFamily: v.fontFamily, fontSize: v.fontSize, fontColor: v.fontColor,
  };
}

function list<T extends SavedStyle | Correction | CreatorPreset>(input: unknown, item: (v: unknown) => T | null, limit: number) {
  const result: T[] = [];
  const names = new Set<string>();
  if (!Array.isArray(input)) return result;
  for (const raw of input.slice(0, limit)) {
    const entry = item(raw);
    if (!entry) continue;
    const key = ("find" in entry ? entry.find : entry.name).normalize().toLowerCase();
    if (names.has(key)) continue;
    names.add(key);
    result.push(entry);
  }
  return result;
}

export function parseStudioSettings(value: unknown): StudioSettings {
  const v = record(value) ? value : {};
  const presets = list(v.presets, preset, LIBRARY_LIMIT);
  return {
    revision: range(v.revision, 0, Number.MAX_SAFE_INTEGER) && Number.isInteger(v.revision) ? v.revision : 0,
    styles: list(v.styles, style, LIBRARY_LIMIT),
    corrections: list(v.corrections, correction, CORRECTION_LIMIT),
    presets,
    defaultPreset: presets.find(entry => entry.name === v.defaultPreset)?.name ?? null,
  };
}

/** Reject writes that would silently drop a duplicate, invalid or excess entry. */
export function changeStudioSettings(current: StudioSettings, change: unknown): StudioSettings | null {
  if (!record(change) || !Object.keys(change).length ||
    Object.keys(change).some(k => !["presets", "defaultPreset", "styles", "corrections"].includes(k))) return null;
  const next = parseStudioSettings({ ...current, ...change });
  for (const key of ["presets", "styles", "corrections"] as const) {
    if (key in change && (!Array.isArray(change[key]) || change[key].length !== next[key].length)) return null;
  }
  if ("defaultPreset" in change && change.defaultPreset !== next.defaultPreset) return null;
  return { ...next, revision: current.revision + 1 };
}

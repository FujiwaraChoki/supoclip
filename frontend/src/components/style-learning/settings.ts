/** What a preset's settings mean, for the results and the edit dialog: words, choices and small changes. No React, no DOM. */
import { lookFromPreset, sameLook, type ClipPreset } from "@/lib/clip-presets";
import { DEFAULT_OWN_LOOK, OWN_FONTS, parseOwnLook, type OwnCaptions, type OwnLook, type OwnTitle, type Pace } from "@/lib/own-look";

export type Settings = ClipPreset["settings"];

const record = (value: unknown): Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {};

/** The learned captions and title in a preset. Undefined for a preset without them. */
export const lookOf = (settings: Settings): OwnLook | undefined => parseOwnLook(record(settings.edit_style).look);

/** Would both make the same clips? A field that is left out counts as its default. */
export const sameSettings = (a: Settings, b: Settings) =>
  sameLook(lookFromPreset({ settings: a, logo: null }), lookFromPreset({ settings: b, logo: null }));

/**
 * The settings with part of the look changed. The font next to the look stands in for it where Fleece can't draw,
 * so the size and colour there follow. Everything else stays as it is.
 */
export function changeLook(settings: Settings, change: { captions?: Partial<OwnCaptions>; title?: Partial<OwnTitle>; pace?: Pace }): Settings {
  const look = lookOf(settings);
  if (!look) return settings;
  const next: OwnLook = {
    ...look, pace: change.pace ?? look.pace, captions: { ...look.captions, ...change.captions }, title: { ...look.title, ...change.title },
  };
  // Whoever changes the learned captions wants to see them, not the caption style picked instead.
  if (change.captions) delete next.template_captions;
  const changed: Settings = { ...settings, edit_style: { ...record(settings.edit_style), look: next } };
  if (settings.font_options !== undefined) {
    const font = { ...record(settings.font_options) };
    if (font.font_color !== undefined && change.captions?.color) font.font_color = change.captions.color;
    if (typeof font.font_size === "number" && change.captions?.size) {
      font.font_size = Math.max(12, Math.min(72, Math.round((font.font_size * change.captions.size) / look.captions.size)));
    }
    changed.font_options = font;
  }
  return changed;
}

// ------------------------------------------------------------------------------------------------ choices

export type Size = "small" | "medium" | "large";
export type Place = "auto" | "top" | "middle" | "bottom";
export type Pauses = "keep" | "cut" | "tight";

const CAPTION_SIZES: Record<Size, number> = { small: 48, medium: 66, large: 90 };
const TITLE_SIZES: Record<Size, number> = { small: 52, medium: 68, large: 90 };
const PLACES: Record<Exclude<Place, "auto">, number> = { top: 0.28, middle: 0.5, bottom: 0.76 };
const PAUSES: Record<Exclude<Pauses, "keep">, number> = { cut: 1200, tight: 500 };

const nearest = <K extends string>(steps: Record<K, number>, value: number): K =>
  (Object.keys(steps) as K[]).reduce((best, key) => (Math.abs(steps[key] - value) < Math.abs(steps[best] - value) ? key : best));

export const captionSize = (look: OwnLook): Size => nearest(CAPTION_SIZES, look.captions.size);
export const titleSize = (look: OwnLook): Size => nearest(TITLE_SIZES, look.title.size);
export const placeOf = (position: OwnCaptions["position"]): Place => (position === "auto" ? "auto" : nearest(PLACES, position));
export const pausesOf = (settings: Settings): Pauses =>
  settings.cut_long_pauses === false ? "keep" : typeof settings.pause_threshold_ms === "number" && settings.pause_threshold_ms < 750 ? "tight" : "cut";

/**
 * What each choice in the dialog sets. A learned value is rarely exactly one of the steps: choosing the step the preset
 * started on (`original`) gives its own value back, so going there and back changes nothing.
 */
export const choose = {
  captionSize(settings: Settings, original: Settings, size: Size) {
    const was = lookOf(original);
    return changeLook(settings, { captions: { size: was && captionSize(was) === size ? was.captions.size : CAPTION_SIZES[size] } });
  },
  titleSize(settings: Settings, original: Settings, size: Size) {
    const was = lookOf(original);
    return changeLook(settings, { title: { size: was && titleSize(was) === size ? was.title.size : TITLE_SIZES[size] } });
  },
  place(settings: Settings, original: Settings, place: Place) {
    const was = lookOf(original);
    return changeLook(settings, { captions: { position: was && placeOf(was.captions.position) === place ? was.captions.position : place === "auto" ? "auto" : PLACES[place] } });
  },
  capitals(settings: Settings, original: Settings, on: boolean) {
    const was = lookOf(original)?.captions.case;
    return changeLook(settings, { captions: { case: on ? "upper" : was && was !== "upper" ? was : "as_spoken" } });
  },
  pauses(settings: Settings, original: Settings, pauses: Pauses): Settings {
    const { cut_long_pauses: cut, pause_threshold_ms: threshold } = pausesOf(original) === pauses
      ? original : { cut_long_pauses: pauses !== "keep", pause_threshold_ms: pauses === "keep" ? settings.pause_threshold_ms : PAUSES[pauses] };
    const next = { ...settings, cut_long_pauses: cut, pause_threshold_ms: threshold };
    if (cut === undefined) delete next.cut_long_pauses;
    if (threshold === undefined) delete next.pause_threshold_ms;
    return next;
  },
};

// ------------------------------------------------------------------------------------------------ words

export const COLOR_NAMES = ["white", "black", "gray", "red", "orange", "yellow", "green", "turquoise", "blue", "purple", "pink"] as const;
export type ColorName = (typeof COLOR_NAMES)[number];

/** The everyday name of a colour. */
export function colorName(hex: string): ColorName {
  const [r, g, b] = [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16) / 255);
  const max = Math.max(r, g, b), min = Math.min(r, g, b), chroma = max - min, light = (max + min) / 2;
  if (chroma < 0.12) return light > 0.88 ? "white" : light < 0.18 ? "black" : "gray";
  if (max < 0.16) return "black";
  const hue = 60 * (max === r ? ((g - b) / chroma + 6) % 6 : max === g ? (b - r) / chroma + 2 : (r - g) / chroma + 4);
  if (hue < 14 || hue >= 345) return light > 0.72 ? "pink" : "red";
  if (hue < 42) return "orange";
  if (hue < 68) return "yellow";
  if (hue < 160) return "green";
  if (hue < 195) return "turquoise";
  if (hue < 250) return "blue";
  return hue < 290 ? "purple" : "pink";
}

/** One part of a sentence: a message under `styles.describe`, what goes in it, and the colour it shows. */
export type Phrase = { message: string; values?: Record<string, string | number>; color?: string };
export const ROWS = ["captions", "title", "framing", "pace", "length"] as const;
export type Row = (typeof ROWS)[number];

const inColor = (message: string, color: string): Phrase => ({ message, values: { color: colorName(color) }, color });
const where = (position: number): Phrase => ({ message: `place.${position < 0.35 ? "top" : position < 0.62 ? "middle" : "bottom"}` });

function captionWords(settings: Settings, look: OwnLook | undefined): Phrase[] {
  if (settings.add_subtitles === false) return [{ message: "noCaptions" }];
  if (!look || look.template_captions) return [{ message: "standardCaptions" }];
  const line = look.captions;
  return [
    { message: "letters", values: { size: captionSize(look), letters: line.case, font: line.font } },
    inColor("text", line.color),
    ...(line.outline ? [inColor("outline", line.outline_color)] : []),
    ...(line.background ? [inColor("box", line.background)] : []),
    ...(line.highlight === "none" ? [] : [inColor(`${line.highlight}.${line.highlight_style}`, line.highlight_color)]),
    { message: "words", values: { count: line.max_words } },
    ...(line.position === "auto" ? [] : [where(line.position)]),
  ];
}

function titleWords(look: OwnLook | undefined): Phrase[] {
  if (!look) return [{ message: "standardTitle" }];
  const title = look.title;
  if (!title.show) return [{ message: "noTitle" }];
  return [
    { message: "letters", values: { size: titleSize(look), letters: title.case, font: title.font } },
    inColor("text", title.color),
    ...(title.style === "card" ? [inColor("card", title.background)] : title.style === "outline" ? [inColor("outline", "#000000")] : []),
    ...(title.accent ? [inColor("key.color", title.accent)] : []),
    where(title.position),
    { message: title.stay ? "stays" : "starts" },
  ];
}

/** A preset in words, row by row. Equal rows compare equal as JSON, which is how a correction finds what it changed. */
export function describe(settings: Settings): Record<Row, Phrase[]> {
  const look = lookOf(settings);
  const form = lookFromPreset({ settings, logo: null });
  return {
    captions: captionWords(settings, look),
    title: titleWords(look),
    framing: [{ message: `framing.${form.outputFormat}` }],
    pace: [...(look ? [{ message: `pace.${look.pace}` }] : []), { message: `pauses.${pausesOf(settings)}` }],
    length: [{ message: `length.${form.clipLength}` }],
  };
}

/** Which rows read differently now. */
export function changedRows(before: Settings, after: Settings): Row[] {
  const a = describe(before), b = describe(after);
  return ROWS.filter((row) => JSON.stringify(a[row]) !== JSON.stringify(b[row]));
}

/** Things somebody might want to say about this style: keys under `styles.ideas`, sent as they read. */
export function ideasFor(settings: Settings): { message: string; color?: ColorName; other?: ColorName }[] {
  const look = lookOf(settings);
  const fits = settings.output_format === "vertical_fit";
  if (!look) return [{ message: fits ? "fill" : "whole" }, { message: "shorter" }];
  const color = colorName(look.captions.highlight_color);
  return [
    ...(settings.add_subtitles === false ? [{ message: "addCaptions" }] : [
      look.captions.highlight === "none" ? { message: "highlight" } : { message: "recolor", color: color === "blue" ? "green" as const : "blue" as const, other: color },
      { message: captionSize(look) === "small" ? "bigger" : "smaller" },
    ]),
    look.title.show ? { message: "noTitle" } : { message: "addTitle" },
    ...(fits ? [{ message: "fill" }] : look.pace === "fast" ? [] : [{ message: "faster" }]),
  ];
}

// ------------------------------------------------------------------------------------------------ preview

export type CaptionTemplateInfo = { id: string; font_family?: string; font_size?: number; font_color?: string; highlight_color?: string };

/** What to draw for a preset. Without learned captions: its caption style, near enough for a small preview. */
export function previewLook(settings: Settings, templates: readonly CaptionTemplateInfo[] = []): OwnLook {
  const look = lookOf(settings);
  if (look && !look.template_captions) return look;
  const form = lookFromPreset({ settings, logo: null });
  const template = templates.find((item) => item.id === form.captionTemplate);
  const family = (form.fontFamily ?? template?.font_family ?? "").toLowerCase();
  const loud = form.captionTemplate === "hormozi" || form.captionTemplate === "mrbeast" || family === "theboldfont";
  return {
    ...(look ?? { ...DEFAULT_OWN_LOOK, title: { ...DEFAULT_OWN_LOOK.title, style: "outline", color: "#FFFFFF", size: 64 } }),
    template_captions: undefined,
    captions: {
      ...DEFAULT_OWN_LOOK.captions,
      // The preview draws with the learned fonts only: the same one if it is among them, else one of the same weight.
      font: OWN_FONTS.find((font) => family.startsWith(font.toLowerCase().replaceAll(" ", ""))) ?? (loud ? "Anton" : "Inter"),
      // These sizes are for a frame 560 pixels wide.
      size: Math.round(((form.fontSize ?? template?.font_size ?? 32) / 560) * 1080),
      color: form.fontColor ?? template?.font_color ?? "#FFFFFF",
      highlight: "spoken", highlight_color: template?.highlight_color ?? "#FFE000",
      outline: 4, case: loud ? "upper" : "as_spoken", position: 0.8,
    },
  };
}

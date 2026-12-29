/**
 * A creator's own captions and title, learned from clips they made (docs/learn-from-clips.md). Mirror of
 * `backend/src/edit_fx/own_look.py`: keep names, limits and defaults identical. Sizes are pixels on a 1080 x 1920
 * frame, positions are fractions of its height. Pure: no DOM, no React.
 */
export const OWN_FONTS = ["Anton", "Archivo Black", "Poppins", "Inter", "Montserrat", "Instrument Serif", "Rubik"] as const;
export type OwnFont = (typeof OWN_FONTS)[number];
export type Letters = "as_spoken" | "upper" | "lower";
export type Pace = "slow" | "normal" | "fast";

export type OwnCaptions = {
  font: OwnFont; case: Letters; size: number; color: string;
  highlight: "none" | "spoken" | "key"; highlight_style: "color" | "box"; highlight_color: string;
  background: string | null; background_opacity: number;
  outline: number; outline_color: string; shadow: boolean;
  position: "auto" | number; max_words: number;
};
export type OwnTitle = {
  show: boolean; style: "plain" | "outline" | "card"; font: OwnFont; case: Letters; size: number;
  color: string; background: string; accent: string | null; position: number; stay: boolean;
};
// Types, not interfaces: a look is stored as JSON.
export type OwnLook = {
  captions: OwnCaptions; title: OwnTitle; pace: Pace; notes: string;
  /** Another caption style was picked by hand afterwards: the captions are that template's, the title and pace stay. */
  template_captions?: true;
};

export const DEFAULT_OWN_LOOK: OwnLook = {
  captions: {
    font: "Inter", case: "as_spoken", size: 66, color: "#FFFFFF", highlight: "none", highlight_style: "color",
    highlight_color: "#FFD60A", background: null, background_opacity: 1, outline: 0, outline_color: "#000000",
    shadow: true, position: "auto", max_words: 4,
  },
  title: {
    show: true, style: "card", font: "Inter", case: "as_spoken", size: 72, color: "#0B0B10", background: "#FFFFFF",
    accent: null, position: 0.16, stay: false,
  },
  pace: "normal",
  notes: "",
};

type Check = (value: unknown) => boolean;
const oneOf = (...values: readonly unknown[]): Check => (value) => values.includes(value);
const number = (min: number, max: number, whole = false): Check => (value) =>
  typeof value === "number" && Number.isFinite(value) && value >= min && value <= max && (!whole || Number.isInteger(value));
const hex: Check = (value) => typeof value === "string" && /^#[0-9A-Fa-f]{6}$/.test(value);
const bool: Check = (value) => typeof value === "boolean";
const orNull = (check: Check): Check => (value) => value === null || check(value);

const LETTERS = oneOf("as_spoken", "upper", "lower");
const CAPTIONS: Record<keyof OwnCaptions, Check> = {
  font: oneOf(...OWN_FONTS), case: LETTERS, size: number(30, 160, true), color: hex,
  highlight: oneOf("none", "spoken", "key"), highlight_style: oneOf("color", "box"), highlight_color: hex,
  background: orNull(hex), background_opacity: number(0.1, 1), outline: number(0, 16, true), outline_color: hex,
  shadow: bool, position: (value) => value === "auto" || number(0.08, 0.92)(value), max_words: number(1, 10, true),
};
const TITLE: Record<keyof OwnTitle, Check> = {
  show: bool, style: oneOf("plain", "outline", "card"), font: oneOf(...OWN_FONTS), case: LETTERS,
  size: number(36, 160, true), color: hex, background: hex, accent: orNull(hex), position: number(0.06, 0.9), stay: bool,
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** `defaults` with every well-formed field of `value`. Unknown keys are dropped. */
function fields<T extends object>(value: unknown, defaults: T, checks: Record<keyof T, Check>): T {
  if (!isRecord(value)) return defaults;
  const out = { ...defaults } as Record<string, unknown>;
  for (const [key, check] of Object.entries(checks) as [string, Check][]) if (check(value[key])) out[key] = value[key];
  return out as T;
}

/** A stored look, complete. Anything that isn't an object is no look at all. */
export function parseOwnLook(value: unknown): OwnLook | undefined {
  if (!isRecord(value)) return undefined;
  return {
    captions: fields(value.captions, DEFAULT_OWN_LOOK.captions, CAPTIONS),
    title: fields(value.title, DEFAULT_OWN_LOOK.title, TITLE),
    pace: oneOf("slow", "normal", "fast")(value.pace) ? (value.pace as Pace) : "normal",
    notes: typeof value.notes === "string" ? value.notes.slice(0, 300) : "",
    ...(value.template_captions === true ? { template_captions: true as const } : {}),
  };
}

/** The same look, key order aside. Both sides are complete, because `parseOwnLook` made them. */
export const sameOwnLook = (a: OwnLook | undefined, b: OwnLook | undefined): boolean =>
  JSON.stringify(parseOwnLook(a) ?? null) === JSON.stringify(parseOwnLook(b) ?? null);

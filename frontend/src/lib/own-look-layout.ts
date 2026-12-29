/**
 * How a learned look is laid out on a 1080 x 1920 frame. Mirror of `backend/src/media/own_templates.py`, which writes the
 * templates clips are drawn with: change both. `own-look-layout.test.ts` holds them together. Pure: no DOM, no React.
 */
import type { OwnCaptions, OwnFont, OwnLook, OwnTitle } from "./own-look";

const HEIGHT = 1920;
/** The engine's box for captions, and where they stand when the look leaves it to the engine and no face is in the way. */
const CAPTION_ROOM = 200, CAPTION_WIDTH = 820, CAPTION_HOME = 0.7;
const REGIONS = { top: 200, center: 590, bottom: 980 } as const;
const REGION_HEIGHT = 540;
export const EDGE = 40;
const INK = "#0B0B10", WHITE = "#FFFFFF";

/** Width of a small and a capital letter, and the height a line of the font fills, in em. */
const LETTERS: Record<OwnFont, [small: number, capital: number, filled: number]> = {
  Anton: [0.445, 0.454, 1.505], "Archivo Black": [0.599, 0.751, 1.088], Poppins: [0.588, 0.662, 1.4], Inter: [0.528, 0.665, 1.21],
  Montserrat: [0.595, 0.721, 1.219], "Instrument Serif": [0.397, 0.477, 1.3], Rubik: [0.579, 0.68, 1.185],
};

/** Files of the seven fonts, as `/api/fonts` names them. */
export const OWN_FONT_FILES: Record<OwnFont, string> = {
  Anton: "Anton-Regular", "Archivo Black": "ArchivoBlack-Regular", Poppins: "Poppins-ExtraBold", Inter: "Inter",
  Montserrat: "Montserrat-Variable-wght", "Instrument Serif": "InstrumentSerif-Italic", Rubik: "Rubik",
};

export const SHADOW = "drop-shadow(0 0.03em 0.05em rgb(0 0 0 / 0.6)) drop-shadow(0 0 0.24em rgb(0 0 0 / 0.4))";
/** Strips of a card lie over each other by this much of their padding, so that no hairline shows between them. */
const OVERLAP = 0.06;
/** Of the box behind the line, in em: above and below, left and right. */
export const BOX_PAD = [0.16, 0.42] as const;

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as [number, number, number];
const luma = (hex: string) => { const [r, g, b] = rgb(hex); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const luminance = (hex: string) => {
  const [r, g, b] = rgb(hex).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
function contrast(a: string, b: string): number {
  const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y) as [number, number];
  return (high + 0.05) / (low + 0.05);
}

const READABLE = 1.8;
/** The colour of text on `box`: its own, or black or white where that would disappear. */
export const onBox = (color: string, box: string): string =>
  contrast(color, box) >= READABLE ? color : contrast(INK, box) >= contrast(WHITE, box) ? INK : WHITE;

export const lineHeight = (line: OwnCaptions): number => (line.highlight !== "none" && line.highlight_style === "box" ? 1.24 : 1.18);

/** Two, when two fit into the room captions have. */
export const captionLines = (line: OwnCaptions): 1 | 2 =>
  (2 * lineHeight(line) + (line.background ? 2 * BOX_PAD[0] : 0)) * line.size <= CAPTION_ROOM ? 2 : 1;

/** Letters that fit at the look's size, so that a caption is divided rather than shrunk. */
export function maxChars(line: OwnCaptions): number {
  const [small, capital] = LETTERS[line.font];
  const letter = 0.85 * (line.case === "upper" ? capital : small) + 0.04;
  const room = (CAPTION_WIDTH - (line.background ? 2 * BOX_PAD[1] * line.size : 0)) / (letter * line.size);
  return Math.trunc(Math.max(6, Math.min(120, 0.92 * room * captionLines(line), Math.max(10, 8 * line.max_words))));
}

/** The box captions are drawn in. Low in the picture it is narrower, clear of the apps' buttons. */
export function captionBox(line: OwnCaptions): { x: number; y: number; w: number; h: number } {
  const at = line.position === "auto" ? CAPTION_HOME : line.position;
  const y = Math.max(0, Math.min(HEIGHT - CAPTION_ROOM, Math.round(at * HEIGHT - CAPTION_ROOM / 2)));
  const x = y + CAPTION_ROOM > 888 ? 130 : 48;     // where the first app's buttons begin (fleece/src/layout/safe-areas.ts)
  return { x, y, w: 1080 - 2 * x, h: CAPTION_ROOM };
}

/** The words on screen together with the one being said. */
export function captionGroup<T extends { text: string }>(line: OwnCaptions, words: readonly T[], spoken = 0): { from: number; words: T[] } {
  const most = maxChars(line);
  let from = 0, chars = 0;
  for (let i = 0; i < words.length; i++) {
    const more = words[i]!.text.length + (i > from ? 1 : 0);
    if (i > from && (i - from >= line.max_words || chars + more > most)) {
      if (i > spoken) return { from, words: words.slice(from, i) };
      from = i;
      chars = 0;
    }
    chars += i > from ? more : words[i]!.text.length;
  }
  return { from, words: words.slice(from) };
}

export type TitleLayout = {
  region: keyof typeof REGIONS;
  /** Its middle, in pixels from the top, and how wide it may get. */
  middle: number; width: number;
  lineHeight: number;
  /** Above and below the words of a card's line, in em. */
  pad: number;
  edge: string | null;
  /** The key word: its colour, and a colour behind it where its own could not be read on the card. */
  key: string | null; marker: string | null;
};

export function titleLayout(title: OwnTitle): TitleLayout {
  const middle = Math.round(title.position * HEIGHT), filled = LETTERS[title.font][2];
  const region = (Object.keys(REGIONS) as (keyof typeof REGIONS)[]).reduce((a, b) =>
    Math.abs(REGIONS[b] + REGION_HEIGHT / 2 - title.position * HEIGHT) < Math.abs(REGIONS[a] + REGION_HEIGHT / 2 - title.position * HEIGHT) ? b : a);
  const card = title.style === "card", tall = Math.max(1.4, filled + 0.12);
  const marker = card && title.accent !== null && contrast(title.accent, title.background) < READABLE ? title.accent : null;
  return {
    region, middle, width: region === "top" ? 900 : CAPTION_WIDTH,
    lineHeight: card ? tall - OVERLAP : 1.12, pad: (tall - filled) / 2,
    edge: title.style === "outline" ? (luma(title.color) < 0.45 ? WHITE : "#000000") : null,
    key: marker ? onBox(title.color, marker) : title.accent, marker,
  };
}

/** Everything the template decides, in one value: what the test compares with the backend. */
export const lookLayout = ({ captions, title }: OwnLook) => {
  const { region, marker } = titleLayout(title);
  return { max_words: captions.max_words, max_chars: maxChars(captions), lines: captionLines(captions), region, marker };
};

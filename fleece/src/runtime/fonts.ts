/** The fonts in fonts/, by family name. */
export const FONT_FILES: Record<string, string> = {
  Anton: "Anton-Regular.ttf",
  "Archivo Black": "ArchivoBlack-Regular.ttf",
  Poppins: "Poppins-ExtraBold.ttf",
  Inter: "Inter.ttf",
  Montserrat: "Montserrat-Variable-wght.ttf",
  "Instrument Serif": "InstrumentSerif-Italic.ttf",
  Rubik: "Rubik-Variable-wght.ttf",
};

/** Fonts of the system for scripts the ones above lack. Emoji last: that font also has digits. */
const FALLBACKS = ["Noto Sans Arabic", "Noto Sans Devanagari", "Noto Sans CJK JP", "Noto Color Emoji"];

/** "Anton, Inter" as a CSS font-family list that covers every script. */
export function fontStack(families: string): string {
  const own = families.split(",").map((f) => f.trim());
  return [...own, ...FALLBACKS].map((f) => `"${f}"`).join(", ") + ", sans-serif";
}

/**
 * Every file claims all weights. Otherwise Chrome would smear a fake bold over fonts that only
 * come in one weight, and we could not ask for the heavy cut of the fallback fonts.
 */
export const fontFaces = (base: string): string =>
  Object.entries(FONT_FILES)
    .map(([family, file]) => `@font-face{font-family:"${family}";src:url("${base}${file}");font-weight:100 900;font-display:block}`)
    .join("\n");

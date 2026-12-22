// The picker draws animated captions on a plain card using the same renderer as the editor.
import { fnv1a32 } from "./core/rng";
import type {
  AccentCue, AccentVariant, DoodleKind, FaceTrack, FxCaptionStyle, FxCaptionTemplate, FxCue, FxScene, FxWord,
} from "./core/types";
import { isListedFxTemplate } from "./core/types";

/** The 4:3 preview uses a full 1080 px layout width so the font metrics match the renderer. */
export const DEMO_WIDTH = 1080;
export const DEMO_HEIGHT = 810;
/** One loop of a tile. */
export const DEMO_DURATION = 3.96;
/** The frame shown with `prefers-reduced-motion` (§15): every style has its accent on screen here. */
export const DEMO_STATIC_T = 1.2;

/** Keep the wording and timing in sync with scripts/render_caption_previews.py. */
export const DEMO_LINE = "The quick brown fox jumps over the lazy dog.";
const COUNTER_LINE = "Our revenue grew 300% in just one year";
export const DEMO_STICKER = "No way!";

/** Invisible anchor for the legacy face-doodle template. */
export const DEMO_FACE = { x: 384, y: 215, w: 312, h: 392 } as const;

/**
 * Each animated template's caption look: a mirror of `FX_CAPTION_TEMPLATES_DICT` in `backend/src/caption_templates.py`
 * (font, base size, colours, stroke, box, position, words per line, case). A test pins it against the backend.
 */
export const DEMO_TEMPLATE_LOOKS: Readonly<Record<FxCaptionTemplate, {
  font: string; size: number; color: string; accent: string; stroke: string | null; strokeWidth: number;
  shadow: boolean; background: string | null; y: number; wordsPerLine: number; uppercase: boolean;
}>> = {
  marker_circle: { font: "TikTokSans-Bold", size: 30, color: "#FFFFFF", accent: "#FF3B30", stroke: "#000000", strokeWidth: 3, shadow: true, background: null, y: 0.78, wordsPerLine: 3, uppercase: false },
  emoji_drop: { font: "Poppins-ExtraBold", size: 30, color: "#FFFFFF", accent: "#FFD23F", stroke: "#000000", strokeWidth: 3, shadow: true, background: null, y: 0.55, wordsPerLine: 3, uppercase: false },
  slam: { font: "THEBOLDFONT", size: 34, color: "#FFFFFF", accent: "#FFE000", stroke: "#000000", strokeWidth: 4, shadow: true, background: null, y: 0.74, wordsPerLine: 3, uppercase: true },
  behind_head: { font: "TikTokSans-Bold", size: 28, color: "#FFFFFF", accent: "#FFD54A", stroke: null, strokeWidth: 0, shadow: true, background: null, y: 0.55, wordsPerLine: 4, uppercase: false },
  stat_counter: { font: "Poppins-ExtraBold", size: 30, color: "#FFFFFF", accent: "#00E676", stroke: null, strokeWidth: 0, shadow: true, background: null, y: 0.78, wordsPerLine: 4, uppercase: false },
  kinetic_stack: { font: "THEBOLDFONT", size: 32, color: "#FFFFFF", accent: "#FFE000", stroke: "#000000", strokeWidth: 4, shadow: true, background: null, y: 0.74, wordsPerLine: 3, uppercase: true },
  decode_glitch: { font: "TikTokSans-Bold", size: 28, color: "#FFFFFF", accent: "#00F0FF", stroke: "#000000", strokeWidth: 2, shadow: true, background: null, y: 0.78, wordsPerLine: 3, uppercase: true },
  highlighter_swipe: { font: "Poppins-ExtraBold", size: 30, color: "#FFFFFF", accent: "#34FD87", stroke: null, strokeWidth: 0, shadow: false, background: "#170904D9", y: 0.55, wordsPerLine: 3, uppercase: false },
  face_doodles: { font: "TikTokSans-Bold", size: 30, color: "#FFFFFF", accent: "#FFD23F", stroke: "#000000", strokeWidth: 3, shadow: true, background: null, y: 0.78, wordsPerLine: 3, uppercase: false },
};

/** Every font a demo scene draws with, for the host to load before the first real frame. */
export const DEMO_FONTS: readonly string[] = [...new Set([...Object.values(DEMO_TEMPLATE_LOOKS).map((look) => look.font), "ArchivoBlack-Regular"])];

/**
 * `edit_fx.caption_style.fx_caption_style` at the demo size: the size scales like `get_scaled_font_size`. `scale`
 * enlarges the captions for thumbnails (a 100 px tile can't show real-size captions legibly); 1 is the real look.
 */
export function demoCaptionStyle(template: FxCaptionTemplate, width = DEMO_WIDTH, scale = 1): FxCaptionStyle {
  const look = DEMO_TEMPLATE_LOOKS[template];
  if (isListedFxTemplate(template)) {
    // == edit_fx.caption_style.look_caption_style(template, "bold"): the listed styles demo their Bold look.
    return {
      template, font: "Poppins-ExtraBold", size_px: Math.round(Math.round((72 * width) / 1080) * scale), color: "#FFFFFF",
      accent: template === "highlighter_swipe" ? "#34FD87" : "#FFE00B", stroke_color: null, stroke_px: 0, shadow: true,
      background: template === "highlighter_swipe" ? "#170904D9" : null, y: look.y, words_per_line: 3, uppercase: false,
      enabled: true, placements: [], look: "bold",
    };
  }
  const sizePx = Math.round(Math.max(26, Math.min(132, Math.round(look.size * (width / 560)))) * scale);
  const strokePx = look.stroke && look.strokeWidth > 0
    ? Math.min(40, Math.max(look.strokeWidth, Math.round((sizePx * look.strokeWidth) / 26)))
    : 0;
  return {
    template, font: look.font, size_px: sizePx, color: look.color, accent: look.accent,
    stroke_color: look.stroke, stroke_px: strokePx, shadow: look.shadow, background: look.background, y: look.y,
    words_per_line: look.wordsPerLine, uppercase: look.uppercase, enabled: true, placements: [],
  };
}

/** Only the legacy counter needs a spoken number. */
export function demoWords(counterLine?: string): FxWord[] {
  const tokens = counterLine?.trim().split(/\s+/);
  const words = !tokens ? DEMO_LINE.split(" ")
    : tokens.length >= 6 && tokens.length <= 12 && tokens.some((token) => /\d/.test(token))
      ? tokens : COUNTER_LINE.split(" ");
  const step = DEMO_DURATION / words.length;
  return words.map((text, i) => ({
    id: `w${i}`, start: round3(i * step), end: round3((i + 1) * step), text,
    highlight: tokens ? /\d/.test(text) : i % 3 === 1, run: "demo",
  }));
}

/** "$2.5M" → prefix "$", value 2.5, suffix "M"; "300%" → 300 and "%". */
export function parseSpokenNumber(text: string): { value: number; prefix: string; suffix: string } | null {
  const match = /^(\D*?)(\d[\d,.]*\d|\d)(\D*)$/.exec(text.trim());
  if (!match) return null;
  const value = Number(match[2].replace(/,/g, ""));
  return Number.isFinite(value) ? { value, prefix: match[1], suffix: match[3] } : null;
}

function cue(template: FxCaptionTemplate, n: number, variant: AccentVariant, start: number, end: number, extra: Partial<AccentCue> = {}): AccentCue {
  const id = `demo${n}.accent`;
  return {
    id, kind: "accent", variant, start: round3(start), end: round3(Math.min(end, DEMO_DURATION)),
    seed: fnv1a32(`demo:${template}:${id}`), beat: `demo${n}`, origin: "auto",
    text: "", emoji: "", doodle: "sparkles", value: null, prefix: "", suffix: "", ...extra,
  };
}

function doodle(template: FxCaptionTemplate, n: number, kind: DoodleKind, start: number, end: number, text: string): AccentCue {
  return cue(template, n, "doodle", start, end, { doodle: kind, text });
}

/** The accents (and the odd picture cue) that show what each template does, timed to the demo words. */
export function demoCues(template: FxCaptionTemplate, words: readonly FxWord[], sticker = DEMO_STICKER): FxCue[] {
  const key = words[1];
  const number = words.find((word) => /\d/.test(word.text)) ?? words[4];
  const verb = words[2];
  const last = words[words.length - 1];
  const spoken = parseSpokenNumber(number.text) ?? { value: 300, prefix: "", suffix: "%" };
  switch (template) {
    case "marker_circle": return [
      cue(template, 1, "circle", key.start, key.start + 1.44, { text: key.text }),
      cue(template, 2, "arrow", number.start, number.start + 1.4, { text: number.text }),
      cue(template, 3, "underline", last.start, last.start + 0.9, { text: last.text }),
    ];
    case "emoji_drop": return [
      cue(template, 1, "emoji", key.start - 2 / 30, key.start + 1.14, { text: key.text, emoji: "⚡" }),
      cue(template, 2, "highlight", number.start, number.start + 0.9, { text: number.text }),
      cue(template, 3, "emoji", last.start - 2 / 30, last.start + 0.9, { text: last.text, emoji: "😴" }),
    ];
    case "slam": return [
      cue(template, 1, "slam", key.start, key.start + 0.8, { text: key.text }),
      { id: "demo1.shake", kind: "shake", start: key.start, end: round3(key.start + 0.25), seed: fnv1a32("demo:slam:shake1"), beat: "demo1", origin: "auto", amp: 12, freq: 18 },
      cue(template, 2, "slam", number.start, number.start + 0.9, { text: number.text }),
      { id: "demo2.shake", kind: "shake", start: number.start, end: round3(number.start + 0.25), seed: fnv1a32("demo:slam:shake2"), beat: "demo2", origin: "auto", amp: 16, freq: 18 },
    ];
    case "behind_head": return [
      cue(template, 1, "behind", key.start + 1 / 30, key.start + 1.5, { text: key.text }),
      cue(template, 2, "highlight", number.start, number.start + 0.9, { text: number.text }),
    ];
    case "stat_counter": return [cue(template, 1, "counter", 0.25, 2.7, { text: number.text, ...spoken })];
    case "kinetic_stack": return [cue(template, 1, "kinetic", words[0].start, last.end + 0.3, { text: words.map((word) => word.text).join(" ") })];
    case "decode_glitch": return [
      cue(template, 1, "decode", verb.start, verb.start + 0.8, { text: verb.text }),
      cue(template, 2, "decode", last.start, last.start + 0.7, { text: last.text }),
    ];
    case "highlighter_swipe": return [
      cue(template, 1, "highlight", key.start, key.start + 1.5, { text: key.text }),
      cue(template, 2, "highlight", number.start, number.start + 1.2, { text: number.text }),
    ];
    case "face_doodles": return [
      doodle(template, 1, "sparkles", 0.3, 2.0, sticker),
      doodle(template, 2, "arrows", 2.15, 3.5, sticker),
    ];
  }
}

/** The legacy doodle drawer expects a stationary 6 fps track with landmarks. */
export function demoFaceTrack(width = DEMO_WIDTH, height = DEMO_HEIGHT): FaceTrack {
  const { x, y, w, h } = DEMO_FACE;
  // Landmarks in output px (person's right eye first), normalised like the analysis output.
  const marks = [x + w * 0.31, y + h * 0.42, x + w * 0.69, y + h * 0.42, x + w * 0.5, y + h * 0.6, x + w * 0.35, y + h * 0.78, x + w * 0.65, y + h * 0.78];
  const row = [x / width, y / height, w / width, h / height, 0.98, ...marks.map((v, i) => (i % 2 === 0 ? v / width : v / height))];
  const samples: [number, number[][]][] = [];
  for (let i = 0; i <= Math.ceil(DEMO_DURATION * 6); i++) samples.push([round3(i / 6), [row.map(round4)]]);
  return { version: 1, space: "output", fps: 6, samples };
}

/** Caption enlargement the create-screen tiles use (see `demoCaptionStyle`). */
export const TILE_CAPTION_SCALE = 1.7;

/** The counter keeps its localised numeric example. Other styles all use the same pangram. */
export function demoScene(template: FxCaptionTemplate, options: { line?: string; sticker?: string; captionScale?: number } = {}): FxScene {
  const words = demoWords(template === "stat_counter" ? options.line || COUNTER_LINE : undefined);
  const cues = demoCues(template, words, options.sticker || DEMO_STICKER);
  const caption = demoCaptionStyle(template, DEMO_WIDTH, options.captionScale ?? 1);
  caption.y = template === "behind_head" ? 0.66 : 0.5;
  return {
    version: 1, width: DEMO_WIDTH, height: DEMO_HEIGHT, edit_duration: DEMO_DURATION, out_duration: DEMO_DURATION, warp: [],
    template, cues, words, caption, grade: "none", grain: 0, progress_bar: false,
    progress_color: "#FF7A1A", loop_ending: "none", hook_window: null, hook_title_suppressed: false,
    face_track: template === "face_doodles" ? demoFaceTrack() : null, broll_windows: [], matte_windows: [],
    seed: fnv1a32(`demo:${template}`),
  };
}

function round3(value: number): number { return Math.round(value * 1000) / 1000; }
function round4(value: number): number { return Math.round(value * 10000) / 10000; }

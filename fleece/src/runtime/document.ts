import type { ResolvedLayer, ResolvedVideo, Theme, ThemeColors } from "../types.ts";
import { FleeceError } from "../errors.ts";
import { COUNT_MS, IN_MS, KEYFRAMES_IN_MS, LAYER_FADE_MS, LOOP_MS, OUT_MS, STAGGER_MS, TWEEN_MS } from "../template/presets.ts";
import { packageFile } from "../package.ts";
import { readOwn, readTheme } from "./files.ts";
import { FONT_FILES, fontFaces, fontStack } from "./fonts.ts";
import { footageHtml } from "./footage.ts";
import { checkColors } from "./theme.ts";

export interface DocumentOptions {
  /** URL of the folder the fonts are served from. Default "/fonts/". */
  fontBase?: string;
  /** Also place the footage and B-roll behind the layers, for previews in a normal browser. */
  footage?: boolean;
}

/**
 * The page that Chrome draws: one box per layer, each with its own declarative shadow root.
 * Every layer is display:none until the runtime reaches its time, so the others cost nothing.
 * `assets` says which file answers each URL the page asks for.
 */
export function buildDocument(video: ResolvedVideo, options: DocumentOptions = {}): { html: string; assets: Record<string, string> } {
  const fontBase = options.fontBase ?? "/fonts/";
  const assets: Record<string, string> = {};
  for (const file of Object.values(FONT_FILES)) assets[fontBase + file] = packageFile("fonts", file);

  const { theme } = video;
  const footage = options.footage ? footageHtml(video, assets) : "";
  const sharedCss = readOwn("base.css") + readTheme(`${theme.look ?? "bold"}.css`);
  const layers = video.layers.map((layer) => layerHtml(layer, theme, sharedCss, assets));
  const lang = capitalsOf(video.layers.map((layer) => layer.expanded.html).join(" "));

  const html = `<!doctype html>
<html${lang ? ` lang="${lang}"` : ""}><head><meta charset="utf-8"><style>
${fontFaces(fontBase)}
html,body{margin:0;width:1080px;height:${video.height / video.scale}px;overflow:hidden;background:transparent}
body{position:relative;${themeVariables(theme)}}
fleece-layer{position:absolute;display:none;container-type:size}
.footage{position:absolute;display:none;overflow:hidden}
.footage>*{position:absolute;display:block;max-width:none}
</style></head><body data-motion="${theme.motion}">
${footage}${layers.join("\n")}
</body></html>`;
  return { html, assets };
}

/** The language whose own rules turn small letters into capitals: a Turkish i keeps its dot, and Greek capitals carry no accent. */
export const capitalsOf = (text: string): string => (/[əƏ]/.test(text) ? "az" : /[ığİĞ]/.test(text) ? "tr" : /\p{Script=Greek}{3}/u.test(text) ? "el" : "");

function layerHtml(layer: ResolvedLayer, theme: Theme, sharedCss: string, assets: Record<string, string>): string {
  const problems = checkColors(layer.colors, `scenes.${layer.id}.colors`);
  if (problems.length) throw new FleeceError(problems.map((p) => ({ ...p, scene: layer.id })));

  Object.assign(assets, layer.expanded.assets);
  const { x, y, w, h } = layer.box;
  const colors = Object.keys(layer.colors).length ? colorVariables({ ...theme.colors, ...layer.colors }) : "";
  // "</style" can only be meant literally inside a CSS string, where the escaped form is the same text.
  const css = layer.expanded.css.replace(/<\/(?=style)/gi, "<\\/");
  return `<fleece-layer data-id="${escape(layer.id)}" data-kind="${layer.kind}" data-start="${ms(layer.start)}" data-end="${ms(layer.end)}" style="left:${x}px;top:${y}px;width:${w}px;height:${h}px;${colors}"><template shadowrootmode="open"><style>${sharedCss}</style><style>${css}</style>${layer.expanded.html}</template></fleece-layer>`;
}

const themeVariables = (theme: Theme): string =>
  colorVariables(theme.colors) +
  `--radius:${theme.radius}px;--stroke:${theme.stroke}px;--case:${theme.uppercase ? "uppercase" : "none"};` +
  `--font-display:${fontStack(theme.fonts.display)};--font-body:${fontStack(theme.fonts.body)};`;

/** Each color, the color of text that is readable on it, and a shade of it that is readable on the surface. */
function colorVariables(colors: ThemeColors): string {
  const on = (background: string): string => (contrast(background, colors.ink) >= contrast(background, colors.text) ? colors.ink : colors.text);
  const list = Object.entries(colors).map(([name, value]) => `--${name}:${value};`);
  list.push(`--on-surface:${on(colors.surface)};`);
  for (const name of ["accent", "accent2", "good", "bad"] as const)
    list.push(`--on-${name}:${on(colors[name])};--${name}-on-surface:${readable(colors[name], colors.surface, on(colors.surface))};`);
  return list.join("");
}

/**
 * A shade of `color` that large text on `background` can use. Bending the curve keeps the color vivid (peach turns to
 * orange); mixing with ink, which turns it to mud, is only for colors where that is not enough.
 */
function readable(color: string, background: string, extreme: string): string {
  const passes = (rgb: number[]): boolean => contrast(toHex(rgb), background) >= 3;
  const darker = luminance(background) > luminance(extreme);
  let from = channels(color);
  for (let power = 1; power <= 4 && !passes(from); power += 0.25)
    from = channels(color).map((c) => 255 * (c / 255) ** (darker ? power : 1 / power));
  const to = channels(extreme);
  for (let share = 0; share < 1; share += 0.05) {
    const mixed = from.map((c, i) => c + (to[i]! - c) * share);
    if (passes(mixed)) return toHex(mixed);
  }
  return extreme;
}

/** WCAG contrast ratio of two hex colors. */
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

function luminance(hex: string): number {
  const [r, g, b] = channels(hex).map((c) => (c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4)) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Red, green and blue, 0 to 255. */
function channels(hex: string): number[] {
  const digits = hex.length === 4 ? [...hex.slice(1)].map((d) => d + d).join("") : hex.slice(1);
  return [0, 2, 4].map((i) => parseInt(digits.slice(i, i + 2), 16));
}

const toHex = (rgb: number[]): string => `#${rgb.map((c) => Math.round(c).toString(16).padStart(2, "0")).join("")}`;

/** Rounded like the time that seek() gets. Whole milliseconds would show a layer that starts on frame 32 one frame late. */
const ms = (seconds: number): number => Math.round(seconds * 1e6) / 1e3;
const escape = (text: string): string => text.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

/** Browser script that defines globalThis.__fleece. Inject it after the document has loaded. */
export function runtimeSource(): string {
  const lengths = { in: IN_MS, out: OUT_MS, loop: LOOP_MS, stagger: STAGGER_MS, keyframes: KEYFRAMES_IN_MS, count: COUNT_MS, tween: TWEEN_MS, layerFade: LAYER_FADE_MS };
  return `${readOwn("runtime.js").trimEnd()}(${JSON.stringify(lengths)});`;
}

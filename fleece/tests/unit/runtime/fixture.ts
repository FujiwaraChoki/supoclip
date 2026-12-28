import type { ResolvedLayer, ResolvedVideo, Theme } from "../../../src/types.ts";
import { loadTheme } from "../../../src/runtime/index.ts";

export interface LayerInput extends Partial<Omit<ResolvedLayer, "template" | "expanded">> {
  html: string;
  css?: string;
  assets?: Record<string, string>;
}

/** A resolved video with the given layers, as the project module would hand it over. */
export function fakeVideo(layers: LayerInput[], options: { theme?: string | Theme; height?: number; scale?: number } = {}): ResolvedVideo {
  const { height = 1920, scale = 1 } = options;
  const resolved = layers.map(({ html, css = "", assets = {}, ...rest }, i): ResolvedLayer => ({
    id: `layer${i}`, kind: "scene", start: 0, end: 4, region: "full", box: { x: 0, y: 0, w: 1080, h: height },
    colors: {}, props: {}, anchors: {}, template: undefined as never,
    expanded: { html, css, assets, cues: [], settled: 1 }, ...rest,
  }));
  const duration = Math.max(1, ...resolved.map((l) => l.end));
  return {
    width: 1080 * scale, height: height * scale, scale, fps: 30, frames: duration * 30, duration, theme: loadTheme(options.theme),
    clips: [], media: [], punches: [], layers: resolved, words: [], cues: [], audio: { voice: 1, loudness: -14, truePeak: -1 },
  };
}

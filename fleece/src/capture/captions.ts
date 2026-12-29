import shipped from "../../templates.lock.json" with { type: "json" };
import { IN_MS, LAYER_FADE_MS, OUT_MS } from "../template/presets.ts";
import type { ResolvedLayer, ResolvedVideo, Theme } from "../types.ts";

/** A shorter Chrome window at the same resolution. Coordinates are in output pixels. */
export interface Strip { top: number; height: number }

export interface CapturePlan {
  /** Frames that match the previous frame and can skip Chrome. */
  repeat: Uint8Array;
  /** Frames that need only the narrow strip. */
  narrow: Uint8Array;
  strip?: Strip;
}

// Shipped templates that paint near their boxes, with vertical design-pixel margins for shadows, strokes,
// descenders and entrance overshoot. Any custom template must match the exact shipped SHA-256.
const STRIP_MARGIN: Record<string, number> = {
  "caption-short@1": 48,
  "caption-clean@1": 48,
  "caption-pop@1": 64,
  "caption-type@1": 84,
  "caption-box@1": 84,
  "caption-game@1": 84,
  "hook@1": 96,
  "credit@1": 32,
};

// Shifting the page vertically changes Skia's affine float32 rasterization of caption-box@1's skewed word box.
// Keep top = 0 (crop only the bottom) so Y coordinates stay identical to a full viewport.
const UNSHIFTED = new Set(["caption-box@1"]);

/** Caption entrances starting before this (ms) begin one frame early in the runtime (HEAD = 34). */
const HEAD_MS = 34;
/** Switching between full and strip pages adds a page open plus dual-track decode overhead (~6 full frames). */
const SWITCH_COST = 6;

const verified = (layer: ResolvedLayer): boolean =>
  shipped[layer.template.id as keyof typeof shipped] === layer.template.sha256;

const clamp = (value: number, max: number): number => Math.min(Math.max(value, 0), max);

function anchorMs(anchors: Record<string, number>, key: string, durationMs: number): number | undefined {
  const seconds = anchors[key];
  return typeof seconds === "number" && Number.isFinite(seconds) ? clamp(Math.round(seconds * 1000), durationMs) : undefined;
}

/**
 * Marks every moving window `[fromMs, toMs]` (relative to `layer.start`) for a verified shipped template.
 * Returns false if the template or its anchors cannot be proven static outside those windows.
 */
function markMoving(
  layer: ResolvedLayer,
  theme: Theme,
  durationMs: number,
  lifeMs: number,
  moving: (fromMs: number, toMs: number) => void,
): boolean {
  const { template, anchors, props } = layer;
  const words = Array.isArray(props.words) ? (props.words as { part?: string; emoji?: string }[]) : [];
  const hasEmoji = words.some((word) => word?.emoji);
  const motion = theme.motion || 1;
  const fadeStart = (hasOutFade: boolean): number =>
    Math.min(hasOutFade ? Math.max(0, durationMs - OUT_MS.fade * motion) : Infinity, Math.max(0, lifeMs - LAYER_FADE_MS));

  switch (template.id) {
    case "caption-short@1":
      return true;
    case "caption-pop@1":
    case "caption-game@1":
      moving(0, 130 - HEAD_MS);
      if (hasEmoji) moving(0, 240);
      return true;
    case "caption-clean@1": {
      const times = words.map((_, i) => anchorMs(anchors, `words.${i}`, durationMs));
      if (times.some((t) => t === undefined)) return false;
      for (const at of times) moving(at!, at! + 140);
      if (hasEmoji) moving(0, 240);
      return true;
    }
    case "caption-type@1": {
      const times = words.map((_, i) => anchorMs(anchors, `words.${i}`, durationMs));
      if (times.some((t) => t === undefined)) return false;
      words.forEach((word, i) => moving(times[i]!, times[i]! + (word?.part === "main" ? 170 : 130)));
      if (hasEmoji) moving(0, 240);
      return true;
    }
    case "caption-box@1": {
      const times = words.map((_, i) => anchorMs(anchors, `words.${i}`, durationMs));
      if (times.some((t) => t === undefined)) return false;
      moving(0, 140 - HEAD_MS);
      for (const at of times) moving(at!, at! + 160);
      if (hasEmoji) moving(0, 240);
      return true;
    }
    case "hook@1": {
      // themes/short.css disables the key strike animation on the white-strip headline.
      if (theme.look !== "short") {
        const keyAt = anchorMs(anchors, "key", durationMs) ?? Math.min(250, Math.round(durationMs / 4));
        moving(keyAt, keyAt + 200);
      }
      moving(fadeStart(true), lifeMs);
      return true;
    }
    case "credit@1":
      moving(fadeStart(false), lifeMs);
      return true;
    case "steps@1": {
      const items = Array.isArray(props.items) ? props.items : [];
      const times = items.map((_, i) => anchorMs(anchors, `items.${i}`, durationMs));
      if (times.some((t) => t === undefined)) return false;
      moving(0, 120);
      for (const at of times) moving(at!, at! + 200);
      moving(fadeStart(true), lifeMs);
      return true;
    }
    case "versus@1": {
      const keys = ["left", "left_value", "right", "right_value"];
      const times = keys.map((k) => anchorMs(anchors, k, durationMs));
      const winner = props.winner ? anchorMs(anchors, "winner", durationMs) : undefined;
      if (times.some((t) => t === undefined) || (props.winner && winner === undefined)) return false;
      moving(0, 120);
      for (const at of times) moving(at!, at! + 200);
      if (winner !== undefined) moving(winner, winner);
      moving(fadeStart(true), lifeMs);
      return true;
    }
    case "chart@1": {
      const items = Array.isArray(props.items) ? (props.items as { key?: boolean }[]) : [];
      const times = items.map((_, i) => anchorMs(anchors, `items.${i}`, durationMs));
      if (times.some((t) => t === undefined)) return false;
      if (props.title) moving(0, IN_MS.fade * motion);
      moving(0, IN_MS.rise * motion);
      const line = props.style === "line";
      const popDur = IN_MS.pop * motion;
      items.forEach((item, i) => {
        const at = times[i]!;
        const grow = clamp(at - 100, durationMs);
        moving(grow, grow + 700);
        if (line) {
          const drawAt = clamp(at - 250, durationMs);
          moving(drawAt, drawAt + 300);
        }
        moving(at, at + popDur);
        if (line && item?.key) {
          const tagAt = clamp(at + 50, durationMs);
          moving(tagAt, tagAt + popDur);
        }
      });
      moving(fadeStart(true), lifeMs);
      return true;
    }
    default:
      return false;
  }
}

export function captionPlan({ height, scale, fps, frames, layers, theme }: ResolvedVideo): CapturePlan | undefined {
  if (!layers.length) return;

  // Exactly the same clock as the document and seek(), including at fractional frame rates.
  const firstUs = (us: number): number => {
    const f = Math.max(0, Math.floor(us * fps / 1e6));
    return Math.min(frames, Math.round(f / fps * 1e6) < us ? f + 1 : f);
  };
  const first = (seconds: number): number => firstUs(Math.round(seconds * 1e6));

  const active = new Uint8Array(frames);
  for (const { start, end } of layers) {
    const from = first(start), to = first(end);
    if (to > from) active.fill(1, from, to);
  }
  const repeat = new Uint8Array(active);
  if (frames > 0) repeat[0] = 0;

  for (const layer of layers) {
    const startUs = Math.round(layer.start * 1e6), endUs = Math.round(layer.end * 1e6);
    const from = firstUs(startUs), to = firstUs(endUs);
    if (from < frames) repeat[from] = 0;
    if (to < frames) repeat[to] = 0;
    const durationMs = Math.round((layer.end - layer.start) * 1000);
    const lifeMs = (endUs - startUs) / 1000;
    const moving = (fromMs: number, toMs: number): void => {
      const a = Math.max(from, firstUs(startUs + Math.round(fromMs * 1000)));
      // Add 1 us to cover floating-point subtraction in runtime.js (time - layer.start can land ~1e-12 ms short).
      const b = Math.min(to, firstUs(startUs + Math.round(toMs * 1000) + 1) + 1);
      if (b > a) repeat.fill(0, a, b);
    };
    if (!verified(layer) || !markMoving(layer, theme, durationMs, lifeMs, moving)) {
      repeat.fill(0, from, Math.min(frames, to + 1));
    }
  }

  // Shift by whole pixels in both design and output space, aligned to both 6*scale and 2 (even chroma rows).
  const step = 6 * scale;
  const align = Number.isInteger(step) ? (step % 2 === 0 ? step : step * 2) : 0;
  const makeStrip = (group: ResolvedLayer[]): Strip | undefined => {
    if (!align || !group.length) return;
    const unshifted = group.some((layer) => UNSHIFTED.has(layer.template.id));
    let top = unshifted ? 0 : height, bottom = 0;
    for (const layer of group) {
      const margin = STRIP_MARGIN[layer.template.id];
      if (margin === undefined || !verified(layer)) return;
      if (!unshifted) top = Math.min(top, (layer.box.y - margin) * scale);
      bottom = Math.max(bottom, (layer.box.y + layer.box.h + margin) * scale);
    }
    top = Math.max(0, Math.floor(top / align) * align);
    bottom = Math.min(height, Math.ceil(bottom / align) * align);
    const maxShare = unshifted ? 0.85 : 0.65;
    if (top % align !== 0 || bottom % align !== 0 || bottom <= top || bottom - top > height * maxShare) return;
    return { top, height: bottom - top };
  };

  interface Candidate { strip: Strip; narrow: Uint8Array; cost: number }
  const evaluate = (included: ResolvedLayer[], excluded: ResolvedLayer[]): Candidate | undefined => {
    if (!included.length || excluded.length > 32) return;
    const strip = makeStrip(included);
    if (!strip) return;
    const narrow = new Uint8Array(frames).fill(1);
    for (const { start, end } of excluded) narrow.fill(0, first(start), first(end));
    if (!narrow.includes(1)) return;
    let narrowDrawn = 0, fullDrawn = 0;
    for (let f = 0; f < frames; f++) {
      if (!active[f] || repeat[f]) continue;
      if (narrow[f]) narrowDrawn++;
      else fullDrawn++;
    }
    if (!narrowDrawn) return;
    const cost = narrowDrawn * strip.height + fullDrawn * height + (fullDrawn > 0 ? SWITCH_COST * height : 0);
    return cost < (narrowDrawn + fullDrawn) * height ? { strip, narrow, cost } : undefined;
  };

  const safe = layers.filter((l) => verified(l) && l.template.id in STRIP_MARGIN);
  const unsafe = layers.filter((l) => !(verified(l) && l.template.id in STRIP_MARGIN));
  const captions = layers.filter((l) => l.kind === "caption");
  const scenes = layers.filter((l) => l.kind !== "caption");

  const candidates = [
    evaluate(safe, unsafe),
    captions.length && captions.length !== safe.length ? evaluate(captions, scenes) : undefined,
  ].filter((c): c is Candidate => c !== undefined);

  const best = candidates.sort((a, b) => a.cost - b.cost)[0];
  if (best) return { repeat, narrow: best.narrow, strip: best.strip };
  return repeat.includes(1) ? { repeat, narrow: new Uint8Array(frames) } : undefined;
}

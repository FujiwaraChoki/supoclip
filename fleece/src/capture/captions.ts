import shipped from "../../templates.lock.json" with { type: "json" };
import type { ResolvedVideo } from "../types.ts";

/** A shorter Chrome window at the same resolution. Coordinates are in output pixels. */
export interface Strip { top: number; height: number }

export interface CapturePlan {
  /** Repeats of a static caption with nothing else on screen. */
  repeat: Uint8Array;
  /** Frames that need only the caption strip. */
  narrow: Uint8Array;
  strip?: Strip;
}

// These templates paint near their boxes. Other effects (e.g. the moving box) can rasterize differently in a
// smaller viewport. A template supplied with a custom library must also match the exact shipped version.
const BOUNDED = new Set(["caption-short@1", "caption-clean@1", "caption-type@1", "caption-pop@1"]);
const MARGIN = 128; // design pixels for shadows, strokes and entrance overshoot

export function captionPlan({ height, scale, fps, frames, layers }: ResolvedVideo): CapturePlan | undefined {
  const captions = layers.filter((l) => l.kind === "caption");
  if (!captions.length || !captions.every(({ template }) =>
    BOUNDED.has(template.id) && shipped[template.id as keyof typeof shipped] === template.sha256)) return;

  const repeat = new Uint8Array(frames), narrow = new Uint8Array(frames).fill(1);
  // Exactly the same clock as the document and seek(), including at fractional frame rates.
  const first = (seconds: number): number => {
    const us = Math.round(seconds * 1e6);
    const f = Math.max(0, Math.floor(us * fps / 1e6));
    return Math.min(frames, Math.round(f / fps * 1e6) < us ? f + 1 : f);
  };
  let top = height, bottom = 0;
  for (const { template, box, start, end, anchors, props } of captions) {
    const to = first(end);
    repeat.fill(1, first(start) + 1, to);
    // Short cuts straight in. Pop moves the whole line for 130 ms. Clean and Type animate each
    // word for at most 170 ms from its landing (rounded to milliseconds in the document).
    // Keep the first still frame after each animation as the picture for the rest of the hold.
    if (template.id !== "caption-short@1") {
      const moving = (at: number, duration: number) => repeat.fill(0, first(at), Math.min(to, first(at + duration) + 1));
      if (template.id === "caption-pop@1") moving(start, 0.13);
      else for (const seconds of Object.values(anchors)) moving(start + Math.max(0, Math.round(seconds * 1000)) / 1000, 0.17);
      if (Array.isArray(props.words) && props.words.some((word) => word.emoji)) moving(start, 0.24);
    }
    top = Math.min(top, (box.y - MARGIN) * scale);
    bottom = Math.max(bottom, (box.y + box.h + MARGIN) * scale);
  }
  const scenes = layers.filter((l) => l.kind !== "caption");
  for (const { start, end } of scenes) {
    const from = first(start), to = first(end);
    narrow.fill(0, from, to);
    // The first frame after a scene must erase it, even in the middle of the same caption.
    repeat.fill(0, from, to + 1);
  }
  // Shift by whole pixels in both design and output space. Limit track switches and only open a shorter page
  // when it saves a substantial part of each screenshot.
  const designStep = 6 * scale;
  if (!Number.isInteger(designStep) || scenes.length > 32 || !narrow.includes(1)) return { repeat, narrow };
  // Both edges must land on whole CSS pixels for Chrome and even rows for the YUV compositor.
  const step = designStep % 2 ? 2 * designStep : designStep;
  top = Math.max(0, Math.floor(top / step) * step);
  bottom = Math.ceil(bottom / step) * step;
  if (bottom > height || bottom - top > height * 0.65) return { repeat, narrow };
  return { repeat, narrow, strip: { top, height: bottom - top } };
}

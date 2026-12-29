import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import { captureFrames, type CaptureOptions } from "../capture/index.ts";
import { withScratch } from "../cleanup.ts";
import { contactSheet, footageFrame } from "../media/index.ts";
import { planningFrames } from "../media/render.ts";
import type { ResolvedVideo } from "../types.ts";

export interface Moment { time: number; label: string }

/** Frames per contact sheet: more would be too small to read. */
const PER_SHEET = 24;
/** FFmpeg runs at the same time. Each one draws a single frame with two threads. */
const PARALLEL = 4;

/**
 * Moments worth looking at: the first frame, which is also the thumbnail, every scene when all of it has arrived, and
 * the rest spread evenly so that no part of the video goes unseen.
 */
export function pickMoments(video: ResolvedVideo, count = Math.min(PER_SHEET, Math.max(8, Math.ceil(video.duration)))): Moment[] {
  const scenes = video.layers.filter((layer) => layer.kind === "scene").map(({ id, start, end, expanded }): Moment => ({ time: Math.min(start + expanded.settled, (start + end) / 2 + (end - start) * 0.4), label: id }));
  const every = Math.ceil(scenes.length / (count - 1));
  const moments = [{ time: 0, label: "" }, ...scenes.filter((_, i) => i % every === 0)];
  while (moments.length < count) {
    // Into the middle of the widest gap.
    const times = [0, ...moments.map((m) => m.time), video.duration].sort((a, b) => a - b);
    const gaps = times.slice(1).map((t, i) => ({ from: times[i]!, size: t - times[i]! }));
    const { from, size } = gaps.reduce((a, b) => (b.size > a.size ? b : a));
    if (size < 2 / video.fps) break;
    moments.push({ time: from + size / 2, label: "" });
  }
  return moments.sort((a, b) => a.time - b.time);
}

const frameNumbers = (video: ResolvedVideo, seconds: number[]) => seconds.map((s) => Math.min(video.frames - 1, Math.max(0, Math.round(s * video.fps))));

/** Finished frames, footage and scenes together, exactly as the render has them. One JPEG per entry of `seconds`. */
export async function drawFrames(video: ResolvedVideo, seconds: number[], dir: string, options: CaptureOptions): Promise<string[]> {
  await mkdir(dir, { recursive: true });
  const numbers = frameNumbers(video, seconds);
  if (video.layers.length === 0) {
    const batched = await planningFrames(video, numbers, dir, options.signal);
    if (batched) return batched;
  }
  return withScratch("frames", async (scratch) => {
    const overlays = video.layers.length > 0 ? await captureFrames(video, numbers.map((n) => n / video.fps), scratch, options) : [];
    if (video.layers.length > 0) {
      const batched = await planningFrames(video, numbers, dir, options.signal, new Map(numbers.map((n, i) => [n, overlays[i]!])));
      if (batched) return batched;
    }
    const path = (n: number): string => join(dir, `frame-${String(n).padStart(6, "0")}.jpg`);
    const left = [...new Map(numbers.map((n, i) => [n, overlays[i]]))];
    const done = await Promise.allSettled(Array.from({ length: PARALLEL }, async () => {
      for (let next = left.shift(); next; next = left.shift()) {
        const [n, overlay] = next;
        await footageFrame(video, n / video.fps, path(n), { overlay, signal: options.signal }).catch((error: unknown) => {
          left.length = 0; // the others finish the frame they are on, and then the scratch folder can go
          throw error;
        });
      }
    }));
    const failed = done.find((d) => d.status === "rejected");
    if (failed) throw failed.reason;
    return numbers.map(path);
  });
}

/** Contact sheets of these moments in `dir`, with the time and the scene under each frame. */
export async function drawSheets(video: ResolvedVideo, moments: Moment[], dir: string, options: CaptureOptions): Promise<string[]> {
  const seconds = moments.map((m) => m.time), folder = join(dir, "frames");
  const frames = await drawFrames(video, seconds, folder, options);
  const cells = moments.map(({ time, label }, i) => ({ path: frames[i]!, label: `${time.toFixed(1)}s ${label}`.trim() }));
  const sheets: string[] = [];
  for (let from = 0; from < cells.length; from += PER_SHEET) {
    const sheet = join(dir, `sheet-${sheets.length + 1}.jpg`);
    await contactSheet(cells.slice(from, from + PER_SHEET), sheet, video);
    sheets.push(sheet);
  }
  return sheets;
}

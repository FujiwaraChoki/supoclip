import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import { captureFrames, type CaptureOptions } from "../capture/index.ts";
import { cutPieces } from "../capture/overlay.ts";
import { withScratch } from "../cleanup.ts";
import { contactSheet, footageFrame } from "../media/index.ts";
import { probeDetails, type MediaDetails } from "../media/probe.ts";
import { planningFrames } from "../media/render.ts";
import type { ResolvedVideo } from "../types.ts";

export interface Moment { time: number; label: string }
export interface DrawFramesOptions extends CaptureOptions {
  details?: Record<string, MediaDetails>;
}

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
export async function drawFrames(video: ResolvedVideo, seconds: number[], dir: string, options: DrawFramesOptions): Promise<string[]> {
  await mkdir(dir, { recursive: true });
  return withScratch("frames", async (scratch) => {
    const numbers = frameNumbers(video, seconds);
    const pieces = video.layers.length > 0 ? cutPieces(video) : [];
    const hasLayer = (frame: number): boolean => pieces.some(({ from, to }) => frame >= from && frame < to);
    const overlays = video.layers.length > 0 ? await captureFrames(video, numbers.map((n) => n / video.fps), scratch, options) : [];
    const details = await sharedDetails(video, numbers, options.details);
    const fullBand = [{ from: 0, to: 1, top: 0, bottom: video.height }];
    const path = (n: number): string => join(dir, `frame-${String(n).padStart(6, "0")}.jpg`);
    const left = [...new Map(numbers.map((n, i) => [n, hasLayer(n) ? overlays[i] : undefined]))];
    const done = await Promise.allSettled(Array.from({ length: PARALLEL }, async () => {
      for (let next = left.shift(); next; next = left.shift()) {
        const [n, overlay] = next;
        await footageFrame(video, n / video.fps, path(n), {
          overlay, details, ...(overlay ? { overlayBands: fullBand } : {}), signal: options.signal,
        }).catch((error: unknown) => {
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

/** Probes each media file touched by `frames` once, reusing any details already known from prepare(). */
async function sharedDetails(video: ResolvedVideo, frames: number[], known?: Record<string, MediaDetails>): Promise<Record<string, MediaDetails>> {
  const details: Record<string, MediaDetails> = { ...known };
  const needed = new Set<string>();
  for (const item of [...video.clips, ...video.media]) {
    if (details[item.path]) continue;
    const start = Math.round(item.start * video.fps);
    const end = Math.round(item.end * video.fps);
    if (frames.some((n) => n >= start && n < end)) needed.add(item.path);
  }
  await Promise.all([...needed].map(async (path) => { details[path] = await probeDetails(path); }));
  return details;
}

/** Contact sheets of these moments in `dir`, with the time and the scene under each frame. */
export async function drawSheets(video: ResolvedVideo, moments: Moment[], dir: string, options: DrawFramesOptions): Promise<string[]> {
  const seconds = moments.map((m) => m.time), folder = join(dir, "frames");
  const frames = await planningFrames(video, frameNumbers(video, seconds), folder, options.signal, options.details)
    ?? await drawFrames(video, seconds, folder, options);
  const cells = moments.map(({ time, label }, i) => ({ path: frames[i]!, label: `${time.toFixed(1)}s ${label}`.trim() }));
  const sheets: string[] = [];
  for (let from = 0; from < cells.length; from += PER_SHEET) {
    const sheet = join(dir, `sheet-${sheets.length + 1}.jpg`);
    await contactSheet(cells.slice(from, from + PER_SHEET), sheet, video);
    sheets.push(sheet);
  }
  return sheets;
}

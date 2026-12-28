import { randomUUID } from "node:crypto";
import { rmSync } from "node:fs";
import { mkdir, rename } from "node:fs/promises";
import { availableParallelism } from "node:os";
import { dirname, extname } from "node:path";
import { onProcessEnd } from "../cleanup.ts";
import type { ResolvedVideo } from "../types.ts";
import { fileUrl, runFfmpeg } from "./ffmpeg.ts";
import { buildGraph } from "./graph.ts";

export const PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"] as const;
export type Preset = (typeof PRESETS)[number];

export interface RenderOptions {
  /**
   * x264 preset. The default is "superfast" with the bit distribution of "veryfast": the same picture as "veryfast" (VMAF
   * 98.7, PSNR 47.5 dB) for 60% of the CPU and about 10% more bytes. Slower presets save bytes, nothing you can see.
   */
  preset?: Preset;
  /** x264 quality, default 17. Platforms encode again, so the upload should be better than what viewers get. */
  crf?: number;
  /** Threads for each stage of FFmpeg, default 4 or as many as there are. More hardly finish sooner and cost up to 30% more CPU. */
  threads?: number;
  signal?: AbortSignal;
  timeoutMs?: number;
  onFrames?: (frames: number) => void;
}

/** Footage, B-roll, overlay and soundtrack to the finished MP4, in one FFmpeg run. */
export async function renderVideo(video: ResolvedVideo, overlay: string | undefined, soundtrack: string, out: string, options: RenderOptions = {}): Promise<void> {
  const { preset, crf = 17, threads = Math.min(4, availableParallelism()), signal, timeoutMs, onFrames } = options;
  const graph = await buildGraph(video, overlay, { first: 0, frames: video.frames }, threads);
  const seconds = String(video.frames / video.fps);
  // A stopped render must not leave half a video under the final name.
  const draft = `${out}.${randomUUID().slice(0, 8)}.part`;
  const removeDraft = (): void => rmSync(draft, { force: true });
  await mkdir(dirname(out), { recursive: true });
  const forget = onProcessEnd(removeDraft);
  try {
    await runFfmpeg([
      "-filter_complex_threads", String(threads),
      ...graph.inputs, "-i", fileUrl(soundtrack),
      "-filter_complex", [...graph.chains, `[${graph.count}:a:0]aresample=48000,apad,atrim=end=${seconds}[sound]`].join(";"),
      "-map", "[picture]", "-map", "[sound]", "-map_metadata", "-1",
      "-frames:v", String(video.frames), "-r", String(video.fps), "-fps_mode", "cfr",
      "-c:v", "libx264", ...(preset ? ["-preset", preset] : ["-preset", "superfast", "-mbtree", "1", "-rc-lookahead", "10"]), "-crf", String(crf), "-profile:v", "high", "-pix_fmt", "yuv420p", "-threads", String(threads),
      // What YouTube asks for: closed GOPs of half a second to two, two B-frames. aq-mode 3 keeps dark skin and gradients from banding.
      "-g", String(Math.round(video.fps * 2)), "-bf", "2", "-flags", "+cgop", "-aq-mode", "3",
      "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
      "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
      "-movflags", "+faststart", "-f", "mp4", fileUrl(draft),
    ], { signal, timeoutMs, onFrames });
    await rename(draft, out);
  } finally {
    removeDraft();
    forget();
  }
}

export interface FrameOptions {
  /** A transparent picture of the scenes at that moment, laid on top. */
  overlay?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}

/** One frame of the video without encoding the rest: the same graph, cut down to that frame. JPEG or PNG, by the name of `out`. */
export async function footageFrame(video: ResolvedVideo, seconds: number, out: string, options: FrameOptions = {}): Promise<void> {
  const frame = Math.min(video.frames - 1, Math.max(0, Math.floor(seconds * video.fps + 0.05)));
  const graph = await buildGraph(video, options.overlay, { first: frame, frames: 1 }, 2);
  const jpeg = /^\.jpe?g$/i.test(extname(out));
  const encode = jpeg
    ? ["scale=in_color_matrix=bt709:in_range=tv:out_color_matrix=bt601:out_range=pc:flags=accurate_rnd,format=yuvj420p", "-c:v", "mjpeg", "-q:v", "2"]
    : ["scale=in_color_matrix=bt709:in_range=tv:flags=accurate_rnd+full_chroma_int,format=rgb24", "-c:v", "png"];
  await mkdir(dirname(out), { recursive: true });
  await runFfmpeg([
    ...graph.inputs,
    "-filter_complex", [...graph.chains, `[picture]${encode[0]}[still]`].join(";"),
    "-map", "[still]", "-frames:v", "1", ...encode.slice(1), "-f", "image2", "-update", "1", fileUrl(out),
  ], { signal: options.signal, timeoutMs: options.timeoutMs ?? 60_000 });
}

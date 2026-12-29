import { randomUUID } from "node:crypto";
import { rmSync } from "node:fs";
import { mkdir, rename } from "node:fs/promises";
import { availableParallelism } from "node:os";
import { dirname, extname, join } from "node:path";
import type { Band } from "../capture/bands.ts";
import { onProcessEnd } from "../cleanup.ts";
import type { ResolvedVideo } from "../types.ts";
import { FleeceError } from "../errors.ts";
import { fileUrl, MAX_PIXELS, runFfmpeg } from "./ffmpeg.ts";
import { buildGraph } from "./graph.ts";
import { probe, type MediaDetails } from "./probe.ts";

export const PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"] as const;
export type Preset = (typeof PRESETS)[number];

/** A final-size, straight-alpha PNG on top of the finished picture. Times are whole seconds. */
export interface OutputLogo {
  path: string;
  x: number;
  y: number;
  cycle?: { show: number; hide: number };
}

export interface RenderOptions {
  logo?: OutputLogo;
  /** x264 preset. The default trades a larger upload for less CPU. An explicit preset keeps its own compression settings. */
  preset?: Preset;
  /** x264 quality, default 17. Platforms encode again, so the upload should be better than what viewers get. */
  crf?: number;
  /** FFmpeg thread budget, shared up to 1080p with the default preset. Defaults to 4 or as many as there are. */
  threads?: number;
  details?: Record<string, MediaDetails>;
  signal?: AbortSignal;
  timeoutMs?: number;
  onFrames?: (frames: number) => void;
}

/** Overlay repeats the one decoded PNG on the output clock, after all cuts, effects and captions. */
async function logoFilters(logo: OutputLogo, input: number, video: ResolvedVideo): Promise<string[]> {
  const { path, x, y, cycle } = logo;
  const image = await probe(path);
  const seconds = (n: number) => Number.isInteger(n) && n >= 1 && n <= 600;
  if (!image.still || !image.hasVideo || !Number.isInteger(x) || !Number.isInteger(y) ||
      x < 0 || y < 0 || x + image.width > video.width || y + image.height > video.height ||
      (cycle && (!seconds(cycle.show) || !seconds(cycle.hide)))) {
    throw new FleeceError({ code: "invalid-logo", severity: "error", where: "logo", message: "The logo or its timing is invalid.",
      fix: "Use a PNG inside the frame and a cycle of 1 to 600 whole seconds each for show and hide." });
  }
  const gate = cycle ? `:enable='lt(mod(t+0.000001,${cycle.show + cycle.hide}),${cycle.show})'` : "";
  return [
    `[${input}:v:0]format=rgba,scale=out_color_matrix=bt709:out_range=tv,format=yuva420p[logo]`,
    `[picture][logo]overlay=${x}:${y}:format=yuv420${gate}[branded]`,
  ];
}

// Most of the work of a finer motion search goes into saving bytes. Keep the lookahead,
// macroblock tree, adaptive quantization and deblocking, which protect detail and gradients.
// Keep scene-cut detection and CABAC to avoid carrying a poor prediction through a cut or bloating the upload.
const DEFAULT_ENCODING = [
  "-preset", "superfast", "-mbtree", "1", "-rc-lookahead", "10",
  "-x264-params", "subme=0:b-adapt=0:weightp=0:weightb=0",
];

/** At up to 1080p the decoder, filters and encoder can share the budget, since all three run at once. */
export function encodingFor(pixels: number, { preset, threads = Math.min(4, availableParallelism()) }: RenderOptions) {
  const share = !preset && pixels <= 1920 * 1080;
  return {
    decoder: share ? Math.ceil(threads / 2) : threads,
    filters: share ? Math.ceil(threads / 4) : threads,
    encoder: share ? Math.ceil(threads / 4) : threads,
    args: preset ? ["-preset", preset] : DEFAULT_ENCODING,
  };
}

/** Footage, B-roll, overlay and soundtrack to the finished MP4, in one FFmpeg run. */
export async function renderVideo(video: ResolvedVideo, overlay: string | undefined, soundtrack: string, out: string, options: RenderOptions = {}): Promise<void> {
  const { crf = 17, details, signal, timeoutMs, onFrames } = options;
  const encoding = encodingFor(video.width * video.height, options);
  const graph = await buildGraph(video, overlay, { first: 0, frames: video.frames }, encoding.decoder, { details });
  const { logo } = options;
  if (logo) {
    graph.chains.push(...await logoFilters(logo, graph.count, video));
    graph.inputs.push("-threads", "1", ...MAX_PIXELS, "-f", "png_pipe", "-i", fileUrl(logo.path));
    graph.count++;
  }
  const seconds = String(video.frames / video.fps);
  // A stopped render must not leave half a video under the final name.
  const draft = `${out}.${randomUUID().slice(0, 8)}.part`;
  const removeDraft = (): void => rmSync(draft, { force: true });
  await mkdir(dirname(out), { recursive: true });
  const forget = onProcessEnd(removeDraft);
  try {
    await runFfmpeg([
      ...(logo ? ["-xerror"] : []),
      "-filter_complex_threads", String(encoding.filters),
      ...graph.inputs, "-i", fileUrl(soundtrack),
      "-filter_complex", [...graph.chains, `[${graph.count}:a:0]aresample=48000,apad,atrim=end=${seconds}[sound]`].join(";"),
      "-map", logo ? "[branded]" : "[picture]", "-map", "[sound]", "-map_metadata", "-1",
      "-frames:v", String(video.frames), "-r", String(video.fps), "-fps_mode", "cfr",
      "-c:v", "libx264", ...encoding.args, "-crf", String(crf),
      "-profile:v", "high", "-pix_fmt", "yuv420p", "-threads", String(encoding.encoder),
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
  details?: Record<string, MediaDetails>;
  overlayBands?: Band[];
  signal?: AbortSignal;
  timeoutMs?: number;
}

const JPEG = ["scale=in_color_matrix=bt709:in_range=tv:out_color_matrix=bt601:out_range=pc:flags=accurate_rnd,format=yuvj420p", "-c:v", "mjpeg", "-q:v", "2"];

/** One frame of the video without encoding the rest: the same graph, cut down to that frame. JPEG or PNG, by the name of `out`. */
export async function footageFrame(video: ResolvedVideo, seconds: number, out: string, options: FrameOptions = {}): Promise<void> {
  const frame = Math.min(video.frames - 1, Math.max(0, Math.floor(seconds * video.fps + 0.05)));
  const graph = await buildGraph(video, options.overlay, { first: frame, frames: 1 }, 2, { details: options.details, overlayBands: options.overlayBands });
  const jpeg = /^\.jpe?g$/i.test(extname(out));
  const encode = jpeg
    ? JPEG
    : ["scale=in_color_matrix=bt709:in_range=tv:flags=accurate_rnd+full_chroma_int,format=rgb24", "-c:v", "png"];
  await mkdir(dirname(out), { recursive: true });
  await runFfmpeg([
    ...graph.inputs,
    "-filter_complex", [...graph.chains, `[picture]${encode[0]}[still]`].join(";"),
    "-map", "[still]", "-frames:v", "1", ...encode.slice(1), "-f", "image2", "-update", "1", fileUrl(out),
  ], { signal: options.signal, timeoutMs: options.timeoutMs ?? 60_000 });
}

/**
 * The planner looks at a bare clip about once a second. Seek once and keep just those frames before resizing.
 * Sparse moments are cheaper to seek separately, and a moving camera or an effect needs its original clock.
 */
export async function planningFrames(video: ResolvedVideo, samples: number[], dir: string, signal?: AbortSignal, details?: Record<string, MediaDetails>): Promise<string[] | undefined> {
  const [clip] = video.clips;
  if (!clip || video.clips.length !== 1 || clip.layout !== "fit" || clip.speed !== 1 || clip.focus.length !== 1 ||
    clip.grade?.length || video.punches.length || video.media.length || video.layers.length) return;
  if (samples.length < 2) return;
  let longest = 0;
  for (let i = 1; i < samples.length; i++) {
    const gap = samples[i]! - samples[i - 1]!;
    if (gap <= 0 || gap > 2.5 * video.fps) return;
    longest = Math.max(longest, gap);
  }
  const first = samples[0]!, frames = samples.at(-1)! - first + 1;
  const graph = await buildGraph(video, undefined, { first, frames, samples }, 2, { details });
  // Planning cuts have a keyframe every 30 source frames. At 4K or 60 fps decoding long gaps
  // costs more than starting separate decoders. Count the frames in the input, not the output.
  const source = graph.sources.get(clip.path)!;
  const maxFrames = source.frameWidth * source.frameHeight > 1920 * 1080 ? 45 : 90;
  if (longest * (source.fps || video.fps) > maxFrames * video.fps) return;
  await mkdir(dir, { recursive: true });
  await runFfmpeg([
    "-filter_complex_threads", "2", ...graph.inputs,
    "-filter_complex", [...graph.chains, `[picture]${JPEG[0]}[still]`].join(";"),
    "-map", "[still]", "-frames:v", String(samples.length), "-fps_mode", "passthrough", ...JPEG.slice(1),
    "-f", "image2", "-start_number", "0", fileUrl(join(dir.replaceAll("%", "%%"), "moment-%d.jpg")),
  ], { signal, timeoutMs: 60_000 * Math.ceil(samples.length / 4) });
  return samples.map((_, i) => join(dir, `moment-${i}.jpg`));
}

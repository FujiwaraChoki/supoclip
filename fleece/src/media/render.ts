import { randomUUID } from "node:crypto";
import { rmSync } from "node:fs";
import { mkdir, rename } from "node:fs/promises";
import { availableParallelism } from "node:os";
import { dirname, extname, join } from "node:path";
import type { Band } from "../capture/bands.ts";
import { onProcessEnd } from "../cleanup.ts";
import type { ResolvedVideo } from "../types.ts";
import { FleeceError } from "../errors.ts";
import { fileUrl, MAX_PIXELS, runFfmpeg, runFfprobe } from "./ffmpeg.ts";
import { buildGraph } from "./graph.ts";
import { probe, probeDetails, type MediaDetails } from "./probe.ts";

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

const DEFAULT_CRF = 17;

function compression({ preset, crf = DEFAULT_CRF }: RenderOptions): string[] {
  if (preset) return ["-preset", preset, "-bf", "2"];
  // At upload quality we can predict from earlier frames only. Simple weighted prediction
  // protects fades and a lower qcomp limits file growth on talking heads. Under heavier
  // compression, keep the two B-frames and full adaptive quantization for dark gradients.
  const forward = crf <= 21;
  return [
    "-preset", "superfast", "-bf", forward ? "0" : "2", "-mbtree", "1", "-rc-lookahead", "10",
    "-x264-params", forward ? "subme=0:weightp=1:qcomp=0.45:aq-strength=0.75" : "subme=0:b-adapt=0:weightp=0:weightb=0",
  ];
}

/** At up to 1080p the decoder, filters and encoder can share the budget, since all three run at once. */
export function encodingFor(pixels: number, options: RenderOptions) {
  const { preset, threads = Math.min(4, availableParallelism()) } = options;
  const share = !preset && pixels <= 1920 * 1080;
  return {
    decoder: share ? Math.ceil(threads / 2) : threads,
    filters: share ? Math.ceil(threads / 4) : threads,
    encoder: share ? Math.ceil(threads / 4) : threads,
    args: compression(options),
  };
}

/** Footage, B-roll, overlay and soundtrack to the finished MP4, in one FFmpeg run. */
export async function renderVideo(video: ResolvedVideo, overlay: string | undefined, soundtrack: string, out: string, options: RenderOptions = {}): Promise<void> {
  const { crf = DEFAULT_CRF, details, signal, timeoutMs, onFrames } = options;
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
      // Closed GOPs of up to two seconds. AQ mode 3 protects dark skin and gradients from banding.
      "-g", String(Math.round(video.fps * 2)), "-flags", "+cgop", "-aq-mode", "3",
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

/** Max gap (seconds) to play through instead of seeking on unindexed streams that require a 10 s seek lead. */
const NO_INDEX_MAX_GAP = 3;

/** Opening another -i input in the same FFmpeg process costs roughly ~36 MP of decode (~17 frames at 1080p, ~4 at 4K). */
function seekBreakEvenFrames(details: Pick<MediaDetails, "frameWidth" | "frameHeight">): number {
  const megapixels = Math.max(0.25, (details.frameWidth * details.frameHeight) / 1_000_000);
  return Math.min(45, Math.max(4, 36 / megapixels));
}

/**
 * Groups sorted output frame numbers of a single clip into decoder takes using known keyframe timestamps.
 * Frames inside the same GOP always share one decoder; across a keyframe, seeking wins once the skipped tail
 * exceeds the input-open break-even.
 */
export function groupPlanningSamples(
  samples: number[],
  clipFrom: number,
  details: Pick<MediaDetails, "frameWidth" | "frameHeight" | "fps" | "noIndex" | "still">,
  videoFps: number,
  keyframes?: number[],
  lastPacket?: number,
): number[][] {
  if (samples.length === 0) return [];
  const srcFps = details.fps > 0 ? details.fps : videoFps;
  const breakEven = seekBreakEvenFrames(details);
  const groups: number[][] = [[samples[0]!]];
  for (let i = 1; i < samples.length; i++) {
    const curr = samples[i]!;
    const prev = groups.at(-1)!.at(-1)!;
    const prevTime = clipFrom + prev / videoFps;
    const currTime = clipFrom + curr / videoFps;
    const dt = currTime - prevTime;
    let shouldContinue: boolean;
    if (lastPacket !== undefined && currTime >= lastPacket - 0.002) {
      // Seeking at or past the final video packet decodes nothing for tpad to hold; stay on the previous decoder.
      shouldContinue = true;
    } else if (details.noIndex) {
      shouldContinue = dt <= NO_INDEX_MAX_GAP;
    } else if (keyframes && keyframes.length > 0) {
      const kf = lastAtOrBefore(keyframes, currTime + 0.002);
      if (kf === undefined || kf <= prevTime) {
        shouldContinue = true;
      } else {
        shouldContinue = (kf - prevTime) * srcFps <= breakEven;
      }
    } else {
      shouldContinue = dt * srcFps <= breakEven;
    }
    if (shouldContinue) groups.at(-1)!.push(curr);
    else groups.push([curr]);
  }
  return groups;
}

function lastAtOrBefore(sorted: number[], target: number): number | undefined {
  let lo = 0, hi = sorted.length - 1, found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    if (sorted[mid]! <= target) {
      found = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return found >= 0 ? sorted[found] : undefined;
}

function parsePacketLine(
  line: string,
  keyframes: number[],
  onPacket: (pts: number) => void,
  onStart: (startTime: number) => void,
): void {
  const trimmed = line.trim();
  if (trimmed.startsWith("packet,")) {
    const first = trimmed.indexOf(",");
    const second = trimmed.indexOf(",", first + 1);
    if (second === -1) return;
    const pts = Number.parseFloat(trimmed.slice(first + 1, second));
    if (!Number.isFinite(pts)) return;
    onPacket(pts);
    if (trimmed.slice(second + 1).includes("K")) keyframes.push(pts);
  } else if (trimmed.startsWith("format,")) {
    const st = Number.parseFloat(trimmed.slice(7));
    if (Number.isFinite(st)) onStart(st);
  }
}

async function probeKeyframes(
  path: string,
  details: MediaDetails,
  minTime: number,
  maxTime: number,
  videoFps: number,
  signal?: AbortSignal,
): Promise<{ keyframes: number[]; lastPacket?: number } | undefined> {
  if (details.still || details.noIndex) return undefined;
  const srcFps = details.fps > 0 ? details.fps : videoFps;
  if ((maxTime - minTime) * srcFps <= seekBreakEvenFrames(details)) return undefined;
  signal?.throwIfAborted();
  const useInterval = details.duration > 180 && maxTime - minTime < details.duration * 0.6;
  const scan = async (interval?: string): Promise<{ startTime: number; keyframes: number[]; lastPts: number }> => {
    let startTime = 0, lastPts = -Infinity, rest = "";
    const keyframes: number[] = [];
    const args = [
      "-select_streams", String(details.videoStream),
      ...(interval ? ["-read_intervals", interval] : []),
      "-show_entries", "format=start_time:packet=pts_time,flags",
      "-of", "csv=p=1",
    ];
    const onPacket = (pts: number): void => { if (pts > lastPts) lastPts = pts; };
    await runFfprobe(path, args, (text) => {
      const lines = (rest + text).split("\n");
      rest = lines.pop()!;
      for (const line of lines) parsePacketLine(line, keyframes, onPacket, (st) => { startTime = st; });
    }, signal);
    if (rest) parsePacketLine(rest, keyframes, onPacket, (st) => { startTime = st; });
    return { startTime, keyframes, lastPts };
  };
  try {
    const lo = Math.max(0, minTime - 15), hi = maxTime + 1;
    let res = await scan(useInterval ? `${lo.toFixed(3)}%${hi.toFixed(3)}` : undefined);
    if (useInterval && res.startTime > 0.5) {
      signal?.throwIfAborted();
      res = await scan(`${(res.startTime + lo).toFixed(3)}%${(res.startTime + hi).toFixed(3)}`);
    }
    const base = Number.isFinite(res.startTime) ? res.startTime : 0;
    const adjusted = res.keyframes.map((t) => t - base).sort((a, b) => a - b);
    const lastPacket = Number.isFinite(res.lastPts) ? res.lastPts - base : undefined;
    return adjusted.length > 0 ? { keyframes: adjusted, lastPacket } : undefined;
  } catch (error) {
    if (signal?.aborted) throw error;
    return undefined;
  }
}

/**
 * The planner looks at a bare single-source `fit` clip. Read keyframe positions once, keep same-GOP samples
 * on one decoder while seeking across distant keyframes, and execute through `buildGraph` in bounded chunks.
 */
export async function planningFrames(
  video: ResolvedVideo,
  samples: number[],
  dir: string,
  signal?: AbortSignal,
  details?: Record<string, MediaDetails>,
): Promise<string[] | undefined> {
  const [clip] = video.clips;
  if (!clip || video.clips.length !== 1 || clip.layout !== "fit" || clip.speed !== 1 || clip.focus.length !== 1 ||
    clip.grade?.length || video.punches.length || video.media.length || video.layers.length) return;
  if (samples.length < 2 || samples[0]! < 0 || samples.at(-1)! >= video.frames) return;
  for (let i = 1; i < samples.length; i++) {
    if (samples[i]! <= samples[i - 1]!) return;
  }

  signal?.throwIfAborted();
  const source = details?.[clip.path] ?? await probeDetails(clip.path);
  signal?.throwIfAborted();
  if (!source.hasVideo || source.still) return;

  const minTime = clip.from + samples[0]! / video.fps;
  const maxTime = clip.from + samples.at(-1)! / video.fps;
  const index = await probeKeyframes(clip.path, source, minTime, maxTime, video.fps, signal);
  signal?.throwIfAborted();
  if (index?.lastPacket !== undefined && minTime >= index.lastPacket - 0.002) return;

  const groups = groupPlanningSamples(samples, clip.from, source, video.fps, index?.keyframes, index?.lastPacket);
  const megapixels = (source.frameWidth * source.frameHeight) / 1_000_000;
  const maxInputsPerRun = megapixels > 3 ? 4 : 8;
  const chunks: number[][][] = [];
  for (let i = 0; i < groups.length; i += maxInputsPerRun) {
    chunks.push(groups.slice(i, i + maxInputsPerRun));
  }

  const detailsMap = { ...details, [clip.path]: source };
  await mkdir(dir, { recursive: true });
  const escapedDir = dir.replaceAll("%", "%%");
  const runId = randomUUID().slice(0, 8);
  const outPath = (i: number): string => join(dir, `moment-${i}.jpg`);
  // zscale ordered dithering on HDR depends on filter slice count; omit -filter_complex_threads so HDR matches footageFrame.
  const filterThreads = source.hdr ? [] : ["-filter_complex_threads", "1"];

  const tasks: { chunk: number[][]; offset: number; chunkIndex: number }[] = [];
  let offset = 0;
  chunks.forEach((chunk, chunkIndex) => {
    tasks.push({ chunk, offset, chunkIndex });
    offset += chunk.reduce((sum, g) => sum + g.length, 0);
  });

  const runChunk = async ({ chunk, offset: startIndex, chunkIndex }: typeof tasks[number]): Promise<void> => {
    const count = chunk.reduce((sum, g) => sum + g.length, 0);
    const first = chunk[0]![0]!, last = chunk.at(-1)!.at(-1)!;
    const graph = await buildGraph(video, undefined, { first, frames: last - first + 1, groups: chunk }, 1, { details: detailsMap });
    const prefix = `plan-${runId}-${chunkIndex}-`;
    const tempPath = (i: number): string => join(dir, `${prefix}${i}.jpg`);
    const removeTemps = (): void => {
      for (let i = 0; i < count; i++) rmSync(tempPath(i), { force: true });
    };
    const forget = onProcessEnd(removeTemps);
    let renamed = false;
    try {
      await runFfmpeg([
        ...filterThreads, ...graph.inputs,
        "-filter_complex", [...graph.chains, `[picture]${JPEG[0]}[still]`].join(";"),
        "-map", "[still]", "-frames:v", String(count), "-fps_mode", "passthrough", ...JPEG.slice(1),
        "-f", "image2", "-start_number", "0", fileUrl(join(escapedDir, `${prefix}%d.jpg`)),
      ], { signal, timeoutMs: 60_000 * Math.ceil(count / 4) });
      await Promise.all(Array.from({ length: count }, (_, i) => rename(tempPath(i), outPath(startIndex + i))));
      renamed = true;
    } finally {
      if (!renamed) removeTemps();
      forget();
    }
  };

  for (const task of tasks) {
    await runChunk(task);
  }
  return samples.map((_, i) => outPath(i));
}

import { randomUUID } from "node:crypto";
import { rmSync } from "node:fs";
import { mkdir, rename } from "node:fs/promises";
import { availableParallelism } from "node:os";
import { dirname, extname, join } from "node:path";
import { onProcessEnd } from "../cleanup.ts";
import { FleeceError } from "../errors.ts";
import type { Box, FocusKey, ResolvedClip, ResolvedVideo } from "../types.ts";
import { fileUrl, MAX_PIXELS, runFfmpeg, runFfprobe } from "./ffmpeg.ts";
import { buildGraph } from "./graph.ts";
import { constant, focusTrack, isStepped, sample } from "./motion.ts";
import { probeDetails, type MediaDetails } from "./probe.ts";
import { BT709, even, toBt709, viewFilters, type Camera } from "./view.ts";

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

const JPEG = ["scale=in_color_matrix=bt709:in_range=tv:out_color_matrix=bt601:out_range=pc:flags=accurate_rnd,format=yuvj420p", "-c:v", "mjpeg", "-q:v", "2"];

/** One frame of the video without encoding the rest: the same graph, cut down to that frame. JPEG or PNG, by the name of `out`. */
export async function footageFrame(video: ResolvedVideo, seconds: number, out: string, options: FrameOptions = {}): Promise<void> {
  const frame = Math.min(video.frames - 1, Math.max(0, Math.floor(seconds * video.fps + 0.05)));
  const graph = await buildGraph(video, options.overlay, { first: frame, frames: 1 }, 2);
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

interface PlannedSample {
  frame: number;
  clipIndex: number;
  clip: ResolvedClip;
  clipFrame: number;
  clipTotal: number;
  sourceTime: number;
  viewKey: string;
  camera: Camera;
  camera2?: Camera;
  overlay?: string;
}

export interface DecodeTake<T extends { sourceTime: number }> {
  samples: T[];
}

/** Max gap (seconds) to play through instead of seeking on unindexed streams that require a 10 s seek lead. */
const NO_INDEX_MAX_GAP = 3;

/** Opening another -i input in the same FFmpeg process costs roughly ~36 MP of H.264 decode (~17 frames at 1080p, ~4 at 4K). */
function seekBreakEvenFrames(details: Pick<MediaDetails, "frameWidth" | "frameHeight">): number {
  const megapixels = Math.max(0.25, (details.frameWidth * details.frameHeight) / 1_000_000);
  return Math.min(45, Math.max(4, 36 / megapixels));
}

/**
 * Groups samples from one source (already sorted by `sourceTime`) into decoder takes using known keyframe
 * timestamps. Samples inside the same GOP always share one decoder; across a keyframe, seeking wins once
 * the skipped tail costs more than opening another input in the same FFmpeg process.
 */
export function groupSamplesByKeyframes<T extends { sourceTime: number }>(
  samples: T[],
  details: Pick<MediaDetails, "frameWidth" | "frameHeight" | "fps" | "noIndex" | "still">,
  videoFps: number,
  keyframes?: number[],
): DecodeTake<T>[] {
  if (samples.length === 0) return [];
  const srcFps = details.fps > 0 ? details.fps : videoFps;
  const breakEven = seekBreakEvenFrames(details);
  const takes: DecodeTake<T>[] = [{ samples: [samples[0]!] }];
  for (let i = 1; i < samples.length; i++) {
    const curr = samples[i]!;
    const prev = takes.at(-1)!.samples.at(-1)!;
    const dt = curr.sourceTime - prev.sourceTime;
    let shouldContinue: boolean;
    if (details.noIndex) {
      shouldContinue = dt <= NO_INDEX_MAX_GAP;
    } else if (keyframes && keyframes.length > 0) {
      const kf = lastAtOrBefore(keyframes, curr.sourceTime + 0.002);
      if (kf === undefined || kf <= prev.sourceTime) {
        shouldContinue = true;
      } else {
        shouldContinue = (kf - prev.sourceTime) * srcFps <= breakEven;
      }
    } else {
      shouldContinue = dt * srcFps <= breakEven;
    }
    if (shouldContinue) takes.at(-1)!.samples.push(curr);
    else takes.push({ samples: [curr] });
  }
  return takes;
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

function parseKeyframeLine(line: string, keyframes: number[], onStart: (startTime: number) => void): void {
  const trimmed = line.trim();
  if (trimmed.startsWith("packet,")) {
    const first = trimmed.indexOf(",");
    const second = trimmed.indexOf(",", first + 1);
    if (second === -1 || !trimmed.slice(second + 1).includes("K")) return;
    const pts = Number.parseFloat(trimmed.slice(first + 1, second));
    if (Number.isFinite(pts)) keyframes.push(pts);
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
): Promise<number[] | undefined> {
  if (details.still || details.noIndex) return undefined;
  const srcFps = details.fps > 0 ? details.fps : videoFps;
  // When the whole span is within the seek break-even, all samples always stay in one take without probing.
  if ((maxTime - minTime) * srcFps <= seekBreakEvenFrames(details)) return undefined;
  signal?.throwIfAborted();
  const useInterval = details.duration > 180 && maxTime - minTime < details.duration * 0.6;
  const scan = async (interval?: string): Promise<{ startTime: number; keyframes: number[] }> => {
    let startTime = 0, rest = "";
    const keyframes: number[] = [];
    const args = [
      "-select_streams", String(details.videoStream),
      ...(interval ? ["-read_intervals", interval] : []),
      "-show_entries", "format=start_time:packet=pts_time,flags",
      "-of", "csv=p=1",
    ];
    await runFfprobe(path, args, (text) => {
      const lines = (rest + text).split("\n");
      rest = lines.pop()!;
      for (const line of lines) parseKeyframeLine(line, keyframes, (st) => { startTime = st; });
    });
    if (rest) parseKeyframeLine(rest, keyframes, (st) => { startTime = st; });
    return { startTime, keyframes };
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
    return adjusted.length > 0 ? adjusted : undefined;
  } catch (error) {
    if (signal?.aborted) throw error;
    return undefined;
  }
}

function staticCameraAt(keys: FocusKey[], clipStart: number, fps: number, clipFrame: number): { camera: Camera; key: string } | undefined {
  const x = focusTrack(keys, clipStart, fps, (k) => k.x);
  const y = focusTrack(keys, clipStart, fps, (k) => k.y);
  const z = focusTrack(keys, clipStart, fps, (k) => Math.max(1, k.zoom ?? 1));
  if (!isStepped(x) || !isStepped(y) || !isStepped(z) || !z.every((p) => p.c[0] === z[0]!.c[0])) return undefined;
  const cx = sample(x, clipFrame), cy = sample(y, clipFrame), cz = z[0]!.c[0];
  return {
    camera: { x: constant(cx), y: constant(cy), zoom: constant(cz), punch: constant(1) },
    key: `${cx},${cy},${cz}`,
  };
}

const onFrames = (fps: number): string => `settb=1/${fps},setpts=N`;
const steady = (fps: number, speed: number, frames: number, lead: number): string =>
  `settb=1/1000000,setpts=(PTS+${200 - Math.round(lead * 1e6)})/${speed},fps=${fps}:start_time=0,tpad=stop=-1:stop_mode=clone,trim=end_frame=${frames},${onFrames(fps)}`;
const number2 = (value: number): string => String(+value.toFixed(2));

function contain(source: MediaDetails, box: Box): Box {
  const k = Math.min(box.w / source.width, box.h / source.height);
  const [w, h] = [Math.min(box.w, even(source.width * k)), Math.min(box.h, even(source.height * k))];
  return { x: box.x + even((box.w - w) / 2), y: box.y + even((box.h - h) / 2), w, h };
}

function backdrop(source: MediaDetails, W: number, H: number): string {
  const [w, h] = [even(W / 6), even(H / 6)];
  const cover = Math.max(w / source.width, h / source.height);
  return [
    ...toBt709(source, `${Math.max(w, even(source.width * cover))}:${Math.max(h, even(source.height * cover))}`),
    `crop=${w}:${h}`,
    `gblur=sigma=${number2(W / 120)}`,
    "lutyuv=y=16+(val-16)*0.45:u=128+(val-128)*0.6:v=128+(val-128)*0.6",
    `scale=${W}:${H}:flags=bicubic+accurate_rnd`,
    "setsar=1",
  ].join(",");
}

function staticClipChains(
  video: ResolvedVideo,
  sampleItem: PlannedSample,
  source: MediaDetails,
  input: string,
  label: string,
): string[] {
  const { width: W, height: H, fps } = video;
  const { clip, clipTotal, camera, camera2 } = sampleItem;
  const look = (cam: Camera, w: number, h: number) => viewFilters(source, cam, w, h, clipTotal, 0, fps);

  if (clip.layout === "split") {
    const half = even(H / 2);
    return [
      `${input},split[${label}s][${label}t]`,
      `[${label}s]${look(camera, W, half)}[${label}u]`,
      `[${label}t]${look(camera2 ?? camera, W, H - half)}[${label}v]`,
      `[${label}u][${label}v]vstack[${label}]`,
    ];
  }
  const front = contain(source, { x: 0, y: 0, w: W, h: H });
  if (clip.layout === "fit" && (front.w < W || front.h < H)) {
    return [
      `${input},split[${label}s][${label}t]`,
      `[${label}s]${backdrop(source, W, H)}[${label}u]`,
      `[${label}t]${look(camera, front.w, front.h)}[${label}v]`,
      `[${label}u][${label}v]overlay=${front.x}:${front.y}[${label}]`,
    ];
  }
  return [`${input},${look(camera, W, H)}[${label}]`];
}

/**
 * Extracts multiple static-view frames efficiently across sparse samples, previews, and multi-take clips.
 * Reads keyframe positions once per source so samples in the same GOP share one decoder while distant
 * GOPs seek cleanly, packed into bounded single-threaded FFmpeg runs. Returns `undefined` when time-dependent
 * effects (moving camera, punches, grades, B-roll, or missing overlays) require individual frame graphs.
 */
export async function planningFrames(
  video: ResolvedVideo,
  samples: number[],
  dir: string,
  signal?: AbortSignal,
  overlays?: ReadonlyMap<number, string>,
): Promise<string[] | undefined> {
  if (!video.clips.length || video.punches.length || video.media.length) return;
  if (video.layers.length > 0 && !overlays) return;
  if (samples.length === 0) return [];
  const uniqueFrames = [...new Set(samples)];
  if (uniqueFrames.length < 2) return;

  const clipBounds = video.clips.map((clip) => {
    const start = Math.round(clip.start * video.fps);
    const end = Math.round(clip.end * video.fps);
    return { clip, start, end, total: end - start };
  });

  const planned: PlannedSample[] = [];
  for (const frame of uniqueFrames) {
    const idx = clipBounds.findIndex((b) => frame >= b.start && frame < b.end);
    if (idx === -1) return;
    const { clip, start, total } = clipBounds[idx]!;
    if (clip.grade?.length) return;
    const clipFrame = frame - start;
    const cam1 = staticCameraAt(clip.focus, clip.start, video.fps, clipFrame);
    if (!cam1) return;
    let cam2: { camera: Camera; key: string } | undefined;
    if (clip.layout === "split") {
      cam2 = staticCameraAt(clip.focus2.length ? clip.focus2 : clip.focus, clip.start, video.fps, clipFrame);
      if (!cam2) return;
    }
    const overlay = overlays?.get(frame);
    if (video.layers.length > 0 && !overlay) return;
    planned.push({
      frame,
      clipIndex: idx,
      clip,
      clipFrame,
      clipTotal: total,
      sourceTime: clip.from + (clipFrame / video.fps) * clip.speed,
      viewKey: `${clip.layout}:${cam1.key}:${cam2?.key ?? ""}`,
      camera: cam1.camera,
      camera2: cam2?.camera,
      overlay,
    });
  }

  signal?.throwIfAborted();
  const paths = [...new Set(planned.map((s) => s.clip.path))];
  const details = new Map(await Promise.all(paths.map(async (path) => [path, await probeDetails(path)] as const)));
  signal?.throwIfAborted();
  for (const [path, info] of details) {
    if (!info.hasVideo) {
      throw new FleeceError({ code: "media-no-picture", severity: "error", where: path, message: "The file has sound but no picture.", fix: "Use a video or an image here; put sound files under music or sounds." });
    }
    if (info.still) return;
  }

  // Group samples by source path, sorted by sourceTime so even out-of-order takes share GOP decodes.
  const byPath = new Map<string, PlannedSample[]>();
  for (const item of planned) {
    const list = byPath.get(item.clip.path);
    if (list) list.push(item);
    else byPath.set(item.clip.path, [item]);
  }
  for (const list of byPath.values()) list.sort((a, b) => a.sourceTime - b.sourceTime || a.frame - b.frame);

  const keyframeMap = new Map<string, number[] | undefined>();
  for (const [path, list] of byPath) {
    const info = details.get(path)!;
    const kfs = list.length >= 2
      ? await probeKeyframes(path, info, list[0]!.sourceTime, list.at(-1)!.sourceTime, video.fps, signal)
      : undefined;
    signal?.throwIfAborted();
    keyframeMap.set(path, kfs);
  }

  interface SourceTake { path: string; samples: PlannedSample[] }
  const takes: SourceTake[] = [];
  let maxMegapixels = 0;
  for (const [path, list] of byPath) {
    const info = details.get(path)!;
    maxMegapixels = Math.max(maxMegapixels, (info.frameWidth * info.frameHeight) / 1_000_000);
    for (const take of groupSamplesByKeyframes(list, info, video.fps, keyframeMap.get(path))) {
      takes.push({ path, samples: take.samples });
    }
  }

  const maxInputsPerRun = overlays?.size ? 4 : maxMegapixels > 3 ? 4 : 8;
  const chunks: SourceTake[][] = [];
  for (let i = 0; i < takes.length; i += maxInputsPerRun) {
    chunks.push(takes.slice(i, i + maxInputsPerRun));
  }

  await mkdir(dir, { recursive: true });
  const runId = randomUUID().slice(0, 8);
  const framePath = (n: number): string => join(dir, `frame-${String(n).padStart(6, "0")}.jpg`);
  const escapedDir = dir.replaceAll("%", "%%");

  const runChunk = async (chunk: SourceTake[], chunkIndex: number): Promise<void> => {
    const inputs: string[] = [];
    const chains: string[] = [];
    const outputLabels: string[] = [];
    const chunkSamples: PlannedSample[] = [];
    let inputCount = 0;

    const addInput = (args: string[], path: string): number => {
      inputs.push("-threads", "1", ...MAX_PIXELS, ...args, "-i", fileUrl(path));
      return inputCount++;
    };

    chunk.forEach((take, ti) => {
      const source = details.get(take.path)!;
      const takeFrom = take.samples[0]!.sourceTime;
      const lead = source.noIndex ? Math.min(takeFrom, 10) : 0;
      const inIdx = addInput(["-noaccurate_seek", "-ss", (takeFrom - lead).toFixed(6)], take.path);

      // Split into contiguous runs sharing the same clip and static camera view.
      const runs: PlannedSample[][] = [];
      for (const s of take.samples) {
        const lastRun = runs.at(-1);
        const prev = lastRun?.at(-1);
        if (prev && prev.clipIndex === s.clipIndex && prev.viewKey === s.viewKey && s.clipFrame > prev.clipFrame) {
          lastRun!.push(s);
        } else {
          runs.push([s]);
        }
      }

      if (runs.length > 1) {
        chains.push(`[${inIdx}:${source.videoStream}]split=${runs.length}${runs.map((_, ri) => `[t${ti}_${ri}i]`).join("")}`);
      }

      runs.forEach((run, ri) => {
        const first = run[0]!.clipFrame;
        const last = run.at(-1)!.clipFrame;
        const frames = last - first + 1;
        const at = run[0]!.sourceTime;
        const srcLabel = runs.length > 1 ? `[t${ti}_${ri}i]` : `[${inIdx}:${source.videoStream}]`;
        const shown = `${srcLabel}${steady(video.fps, run[0]!.clip.speed, frames, lead + at - takeFrom)}`;
        const selected = run.length > 1
          ? `${shown},select='${run.map((s) => `eq(n,${s.clipFrame - first})`).join("+")}',setpts=N`
          : shown;
        const viewLabel = `v${ti}_${ri}`;
        chains.push(...staticClipChains(video, run[0]!, source, selected, viewLabel));

        if (!run.some((s) => s.overlay)) {
          outputLabels.push(`[${viewLabel}]`);
          chunkSamples.push(...run);
          return;
        }

        if (run.length > 1) {
          chains.push(`[${viewLabel}]split=${run.length}${run.map((_, si) => `[${viewLabel}_${si}]`).join("")}`);
        }
        run.forEach((s, si) => {
          const base = run.length > 1 ? `[${viewLabel}_${si}]select='eq(n,${si})',setpts=N,` : `[${viewLabel}]`;
          if (!s.overlay) {
            const passLabel = `${viewLabel}_p${si}`;
            chains.push(`${base}format=yuv420p,setparams=${BT709}[${passLabel}]`);
            outputLabels.push(`[${passLabel}]`);
          } else {
            const ovIdx = addInput([], s.overlay);
            const below = `${viewLabel}_b${si}`, above = `${viewLabel}_a${si}`, done = `${viewLabel}_d${si}`;
            chains.push(
              `${base}format=yuv420p,scale=in_color_matrix=bt709:in_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,format=gbrp[${below}]`,
              `[${ovIdx}:v:0]${onFrames(video.fps)},format=gbrap[${above}]`,
              `[${below}][${above}]overlay=format=gbrp:alpha=straight:eof_action=pass,scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,format=yuv420p,setparams=${BT709}[${done}]`,
            );
            outputLabels.push(`[${done}]`);
          }
          chunkSamples.push(s);
        });
      });
    });

    let picture = outputLabels[0]!;
    if (outputLabels.length > 1) {
      picture = "[footage]";
      chains.push(`${outputLabels.join("")}concat=n=${outputLabels.length}:v=1:a=0,${onFrames(video.fps)}${picture}`);
    }
    chains.push(`${picture}format=yuv420p,setparams=${BT709},${JPEG[0]}[still]`);

    const prefix = `plan-${runId}-${chunkIndex}-`;
    const tempPath = (i: number): string => join(dir, `${prefix}${i}.jpg`);
    const removeTemps = (): void => {
      for (let i = 0; i < chunkSamples.length; i++) rmSync(tempPath(i), { force: true });
    };
    const forget = onProcessEnd(removeTemps);
    let renamed = false;
    try {
      await runFfmpeg([
        "-filter_complex_threads", "1",
        ...inputs,
        "-filter_complex", chains.join(";"),
        "-map", "[still]",
        "-frames:v", String(chunkSamples.length),
        "-fps_mode", "passthrough",
        ...JPEG.slice(1),
        "-f", "image2", "-start_number", "0",
        fileUrl(join(escapedDir, `${prefix}%d.jpg`)),
      ], { signal, timeoutMs: 60_000 * Math.ceil(chunkSamples.length / 4) });
      await Promise.all(chunkSamples.map((s, i) => rename(tempPath(i), framePath(s.frame))));
      renamed = true;
    } finally {
      if (!renamed) removeTemps();
      forget();
    }
  };

  for (let i = 0; i < chunks.length; i++) {
    await runChunk(chunks[i]!, i);
  }
  return samples.map(framePath);
}

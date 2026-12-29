import type { Band } from "../capture/bands.ts";
import { FleeceError } from "../errors.ts";
import type { Box, FocusKey, Grade, ResolvedClip, ResolvedMedia, ResolvedVideo } from "../types.ts";
import { ffmpegVersion, fileUrl, MAX_PIXELS } from "./ffmpeg.ts";
import { arrival, constant, focusTrack, number, punchTrack, ramp } from "./motion.ts";
import { overlayBands, probeDetails } from "./probe.ts";
import type { MediaDetails } from "./probe.ts";
import { BT709, even, toBt709, viewFilters } from "./view.ts";
import type { Camera } from "./view.ts";

export interface Graph {
  /** Probed once per source, including the native frame rate before any resampling. */
  sources: Map<string, MediaDetails>;
  /** FFmpeg input arguments, ending with the overlay when there is one. */
  inputs: string[];
  /** The next free input index. */
  count: number;
  /** Filter chains; the picture comes out as [picture], BT.709 yuv420p. */
  chains: string[];
}

/** Frames of the output to build, so a preview is one frame of exactly the graph that renders the video. */
export interface Window {
  first: number;
  frames: number;
  /** For a single static view only: output frame numbers to keep before scaling. */
  samples?: number[];
  /** For a single static clip only: independent groups of output frame numbers, one decoder input per group. */
  groups?: number[][];
}

export interface GraphOptions {
  /** Already-probed media details, avoiding redundant ffprobe spawns. */
  details?: Record<string, MediaDetails>;
  /** Non-blank bands of `overlay`, avoiding ffprobe on the overlay file. */
  overlayBands?: Band[];
}

export async function buildGraph(video: ResolvedVideo, overlay: string | undefined, window: Window, threads: number, options: GraphOptions = {}): Promise<Graph> {
  const paths = new Set(
    [...video.clips, ...video.media]
      .filter((item) => span(item, video.fps, window).frames > 0)
      .map((item) => item.path),
  );
  const details = new Map(await Promise.all([...paths].map(async (path) => [path, options.details?.[path] ?? await probeDetails(path)] as const)));
  for (const path of paths) {
    if (!details.get(path)!.hasVideo) {
      throw new FleeceError({ code: "media-no-picture", severity: "error", where: path, message: "The file has sound but no picture.", fix: "Use a video or an image here; put sound files under music or sounds." });
    }
  }

  const takes = window.groups ? groupTakes(video, window.groups) : joinTakes(video, details, window);
  const graph: Graph = { sources: details, inputs: [], count: 0, chains: [] };
  // One source is decoded at a time, but every open decoder keeps its threads' frames in memory.
  const decoderThreads = Math.min(threads, takes.length > 8 ? 2 : 4);
  const open = (args: string[], path: string, count = decoderThreads): number => {
    graph.inputs.push("-threads", String(count), ...MAX_PIXELS, ...args, "-i", fileUrl(path));
    return graph.count++;
  };

  const labels: string[] = [];
  for (const { path, from, clips } of takes) {
    const source = details.get(path)!;
    const { args, lead } = seek(source, from);
    const input = open(args, path);
    const label = (i: number): string => `c${input}_${i}`;
    graph.chains.push(`[${input}:${source.videoStream}]split=${clips.length}${clips.map((_, i) => `[${label(i)}i]`).join("")}`);
    clips.forEach(({ clip, at, span: { total, first, frames }, samples: clipSamples }, i) => {
      const shown = `[${label(i)}i]${steady(video.fps, clip.speed, frames, lead + at - from)}`;
      // Sample on the output clock, so a held frame in variable-rate footage appears at every requested moment.
      const pick = clipSamples ?? window.samples;
      const select = pick && (pick.length > 1 || frames > 1) ? `,select='${pick.map((n) => `eq(n,${n - first})`).join("+")}',setpts=N` : "";
      graph.chains.push(...clipChains(video, clip, source, shown + select, label(i), total, first));
      const graded = gradeFilters(clip.grade ?? [], clip.start + first / video.fps);
      if (graded) graph.chains.push(`[${label(i)}]${graded}[${label(i)}g]`);
      labels.push(graded ? `[${label(i)}g]` : `[${label(i)}]`);
    });
  }
  let picture = labels[0]!;
  if (labels.length > 1) {
    picture = "[footage]";
    graph.chains.push(`${labels.join("")}concat=n=${labels.length}:v=1:a=0,${onFrames(video.fps)}${picture}`);
  }

  for (const item of video.media) {
    const { start, total, first, frames } = span(item, video.fps, window);
    if (frames <= 0) continue;
    const source = details.get(item.path)!;
    const { args, lead } = source.still ? { args: [], lead: 0 } : seek(source, item.from + first / video.fps);
    const input = open(args, item.path);
    const box = scaleBox(item.box, video.scale);
    const target = item.fit === "contain" ? contain(source, box) : item.front ? scaleBox(item.front, video.scale) : box;
    const frameSource = source.still ? `loop=loop=-1:size=1,${onFrames(video.fps)},trim=end_frame=${frames}` : steady(video.fps, 1, frames, lead);
    // A picture that does not move is resized once and then repeated.
    const view = viewFilters(source, mediaCamera(item, total, video.fps), target.w, target.h, total, first, video.fps);
    const chain = source.still && !item.push && item.enter !== "zoom" ? `${view},${frameSource}` : `${frameSource},${view}`;
    const begin = Math.max(0, start - window.first), place = item.front ? box : target;
    // Smeared sideways while it is fast, like a camera would see it.
    const smear = item.enter === "slide" && first < SLIDE ? `,gblur=sigma=${number2(place.w / 30)}:sigmaV=0.01:enable='lt(n,${SLIDE - 2 - first})'` : "";
    const placed = `${smear},${onFrames(video.fps, begin)}[m${input}]`;
    if (item.front) {
      graph.chains.push(
        `[${input}:${source.videoStream}]${source.still ? "" : `${frameSource},`}split[m${input}s][m${input}t]`,
        `[m${input}s]${backdrop(source, box.w, box.h)}${source.still ? `,${frameSource}` : ""}[m${input}u]`,
        `[m${input}t]${source.still ? chain : view}[m${input}v]`,
        `[m${input}u][m${input}v]overlay=${target.x - box.x}:${target.y - box.y}${placed}`,
      );
    } else graph.chains.push(`[${input}:${source.videoStream}]${chain}${placed}`);
    const x = item.enter === "slide" && first < SLIDE ? `'${place.x}+${place.w}*pow(max(0,1-(n+${first - begin + 1})/${SLIDE}),3)'` : place.x;
    graph.chains.push(`${picture}[m${input}]overlay=${x}:${place.y}:eof_action=repeat:enable='between(t,${(begin - 0.5) / video.fps},${(begin + frames - 0.5) / video.fps})'[b${input}]`);
    picture = `[b${input}]`;
  }

  if (overlay) {
    // A threaded PNG decoder reads several variable-duration samples ahead of the other track.
    const bands = options.overlayBands ?? await overlayBands(overlay) ?? [{ from: 0, to: window.frames, top: 0, bottom: video.height }];
    const dual = bands.some((b) => b.strip) && bands.some((b) => !b.strip);
    const input = open([], overlay, dual ? 1 : decoderThreads);
    graph.chains.push(...overlayChains(video, picture, input, bands, window.frames, await ffmpegVersion()));
  } else graph.chains.push(`${picture}format=yuv420p,setparams=${BT709}[picture]`);
  return graph;
}

/**
 * Lays the scenes over the footage. Normal bands convert each unique overlay picture once before `fps` into
 * alpha-weighted `yuva420p` (via SIMD `zscale` for BT.709 matrix and exact 2x2 box-averaged premultiplied chroma)
 * and blend directly onto the `yuv420p` footage, preserving coloured text edges and keeping untouched footage
 * lossless without per-frame YUV<->RGB conversions. Bands with continuous per-frame animations (such as `wave@1`
 * or `data-loop`) have no frame reuse, so they keep the original `scale` `gbrp` path instead.
 */
export function overlayChains({ width, height, fps, layers }: ResolvedVideo, footage: string, input: number, bands: Band[], frames: number, version = "unknown"): string[] {
  const parts: { from: number; to: number; band?: Band; index?: number }[] = [];
  let done = 0;
  bands.forEach((band, index) => {
    if (band.from > done) parts.push({ from: done, to: band.from });
    parts.push({ from: band.from, to: band.to, band, index });
    done = band.to;
  });
  if (done < frames) parts.push({ from: done, to: frames });

  const labels = (name: string, count: number): string => Array.from({ length: count }, (_, i) => `[${name}${i}]`).join("");
  const rects = bands.map((band) => bandRect(band, height));
  const dual = bands.some((b) => b.strip) && bands.some((b) => !b.strip);
  const chains = [
    parts.length > 1
      ? `${footage}format=yuv420p,split=${parts.length}${labels("part", parts.length)}`
      : `${footage}format=yuv420p[part0]`,
  ];

  // Split each raw overlay track per active band before time-trimming, cropping and converting, so distant bands
  // never convert their bounding union or pictures outside their time range.
  const rawInput = new Map<number, string>();
  let track = 0;
  for (const narrow of [false, true]) {
    const entries = bands.flatMap((band, index) => !!band.strip === narrow ? [{ index, rect: rects[index]! }] : []);
    if (!entries.length) continue;
    const active = entries.filter(({ rect }) => rect.bottom > rect.top);
    if (active.length === 1) {
      rawInput.set(active[0]!.index, `[${input}:v:${track}]`);
    } else if (active.length > 1) {
      chains.push(`[${input}:v:${track}]split=${active.length}${active.map(({ index }) => `[raw${index}]`).join("")}`);
      for (const { index } of active) rawInput.set(index, `[raw${index}]`);
    }
    track++;
  }

  parts.forEach(({ from, to, band, index }, i) => {
    const cut = `trim=start_frame=${from}:end_frame=${to},${onFrames(fps)}`;
    if (!band || index === undefined) return void chains.push(`[part${i}]${cut}[done${i}]`);
    const rect = rects[index]!;
    const bandHeight = rect.bottom - rect.top;
    if (bandHeight <= 0) return void chains.push(`[part${i}]${cut}[done${i}]`);

    const raw = rawInput.get(index)!;
    // Dual-track movies cap held runs at 15 frames (mov.ts); keep 15 frames of lead when a band can start mid-hold.
    const startFrame = dual ? Math.max(0, from - 15) : from;
    const trimBounds = [
      ...(startFrame > 0 ? [`start=${((startFrame - 0.5) / fps).toFixed(6)}`] : []),
      ...(to < frames ? [`end=${((to + 0.5) / fps).toFixed(6)}`] : []),
    ];
    const preTrim = trimBounds.length ? `trim=${trimBounds.join(":")},` : "";
    const padTop = Math.max(0, rect.srcTop - rect.top);
    const padBottom = Math.max(0, rect.bottom - rect.srcBottom);
    const cropY = Math.max(0, rect.top - rect.srcTop);
    const srcHeight = rect.srcBottom - rect.srcTop;
    const prep = padTop > 0 || padBottom > 0
      ? `pad=${width}:${srcHeight + padTop + padBottom}:0:${padTop}:color=black@0,crop=${width}:${bandHeight}:0:${cropY},`
      : cropY > 0 || bandHeight < srcHeight
        ? `crop=${width}:${bandHeight}:0:${cropY},`
        : "";

    if (hasContinuousLayer(layers ?? [], from / fps, to / fps)) {
      const above = `${raw}${preTrim}${prep}format=gbrap,fps=${fps}:start_time=0,${cut}[above${i}]`;
      const toRgb = "scale=in_color_matrix=bt709:in_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,format=gbrp";
      const toYuv = "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,format=yuv420p";
      if (rect.top === 0 && rect.bottom === height) {
        chains.push(
          `[part${i}]${cut},${toRgb}[below${i}]`,
          above,
          `[below${i}][above${i}]overlay=format=gbrp:alpha=straight:eof_action=pass,${toYuv}[done${i}]`,
        );
      } else {
        chains.push(
          `[part${i}]${cut},split[under${i}][rows${i}]`,
          `[rows${i}]crop=${width}:${bandHeight}:0:${rect.top},${toRgb}[below${i}]`,
          above,
          `[below${i}][above${i}]overlay=format=gbrp:alpha=straight:eof_action=pass,${toYuv}[blended${i}]`,
          `[under${i}][blended${i}]overlay=0:${rect.top}[done${i}]`,
        );
      }
      return;
    }

    // On 7.1+ hold references to the merged picture instead of copying its planes on every
    // frame. On 6.1 mergeplanes loses the last sample duration, so time each branch first.
    // Use the conservative order for unrecognised versions and unverified 7.0 builds.
    const afterMerge = Number.parseFloat(version) >= 7.1;
    const clock = `fps=${fps}:start_time=0,${cut}`;
    const before = afterMerge ? "" : `${clock},`;
    const after = afterMerge ? `,${clock}` : "";
    chains.push(
      `${raw}${preTrim}${prep}format=gbrap,split=3[b${index}a][b${index}b][b${index}c]`,
      `[b${index}a]${before}extractplanes=a[b${index}al]`,
      `[b${index}b]format=gbrp,zscale=matrix=709:range=limited,format=yuv444p,${before}extractplanes=y[b${index}y]`,
      `[b${index}c]premultiply=inplace=1,scale=iw/2:ih/2:flags=area,unpremultiply=inplace=1,format=gbrp,zscale=matrix=709:range=limited,format=yuv444p,${before}extractplanes=u+v[b${index}u][b${index}v]`,
      `[b${index}y][b${index}u][b${index}v][b${index}al]mergeplanes=map0s=0:map0p=0:map1s=1:map1p=0:map2s=2:map2p=0:map3s=3:map3p=0:format=yuva420p${after}[above${i}]`,
      `[part${i}]${cut}[below${i}]`,
      `[below${i}][above${i}]overlay=0:${rect.top}:format=yuv420:alpha=straight:eof_action=pass[done${i}]`,
    );
  });
  const join = parts.length > 1 ? `concat=n=${parts.length}:v=1:a=0,` : "";
  return [...chains, `${labels("done", parts.length)}${join}${onFrames(fps)},setparams=${BT709}[picture]`];
}

/** Layers that animate continuously every frame (`wave@1` or `data-loop`), yielding no frame reuse for pre-`fps` conversion. */
function hasContinuousLayer(layers: ResolvedVideo["layers"], fromSec: number, toSec: number): boolean {
  return layers.some((layer) =>
    layer.start < toSec && layer.end > fromSec &&
    (layer.template.id.startsWith("wave@") || layer.expanded.html.includes("data-loop="))
  );
}

/**
 * Even-aligned output row bounds for a band intersected with its source track (strip or full frame).
 * Keeping both edges even aligns 2x2 chroma downsampling with the yuv420p chroma grid even when a strip starts on an odd row.
 */
function bandRect(band: Band, height: number): { top: number; bottom: number; srcTop: number; srcBottom: number } {
  const srcTop = band.strip ? band.strip.top : 0;
  const srcBottom = band.strip ? band.strip.top + band.strip.height : height;
  const rawTop = Math.max(band.top, srcTop);
  const rawBottom = Math.min(band.bottom, srcBottom);
  if (rawBottom <= rawTop) return { top: 0, bottom: 0, srcTop, srcBottom };
  const top = Math.max(0, rawTop - (rawTop % 2));
  const bottom = Math.min(height - (height % 2), rawBottom + (rawBottom % 2));
  return { top, bottom: bottom > top ? bottom : 0, srcTop, srcBottom };
}

/** Where an item is on the output: its first frame, its length, and the part of it inside the window. */
function span(item: { start: number; end: number }, fps: number, window: Window) {
  const start = Math.round(item.start * fps);
  const total = Math.round(item.end * fps) - start;
  const first = Math.max(0, window.first - start);
  return { start, total, first, frames: Math.min(total, window.first + window.frames - start) - first };
}

/** Clips that one decoder can serve in passing. `from` and `at` are seconds in the source. */
interface Take { path: string; from: number; to: number; clips: { clip: ResolvedClip; at: number; span: ReturnType<typeof span>; samples?: number[] }[] }

function groupTakes(video: ResolvedVideo, groups: number[][]): Take[] {
  const clip = video.clips[0]!;
  return groups.map((group) => {
    const first = group[0]!, frames = group.at(-1)! - first + 1;
    const part = span(clip, video.fps, { first, frames });
    const at = clip.from + (part.first / video.fps) * clip.speed;
    return { path: clip.path, from: at, to: at + (part.frames / video.fps) * clip.speed, clips: [{ clip, at, span: part, samples: group }] };
  });
}

/** Seeking decodes from the keyframe before, which is about this many seconds away. Smaller gaps are cheaper to play through. */
const WORTH_A_SEEK = 3;

/**
 * An open 4K decoder holds about 100 MB, and talks are cut into dozens of clips. So clips that follow each other closely
 * in the source share one. They must not overlap: the second would have to be kept in memory while the first plays.
 */
function joinTakes(video: ResolvedVideo, details: Map<string, MediaDetails>, window: Window): Take[] {
  const takes: Take[] = [];
  for (const clip of video.clips) {
    const part = span(clip, video.fps, window);
    if (part.frames <= 0) continue;
    const at = clip.from + (part.first / video.fps) * clip.speed;
    const to = at + (part.frames / video.fps) * clip.speed;
    const last = takes.at(-1);
    const gap = last ? at - last.to : 0;
    if (last?.path === clip.path && !details.get(clip.path)!.still && gap > -0.1 && gap < WORTH_A_SEEK) {
      last.clips.push({ clip, at, span: part });
      last.to = to;
    } else takes.push({ path: clip.path, from: at, to, clips: [{ clip, at, span: part }] });
  }
  return takes;
}

/**
 * Seeks to the keyframe before the moment and keeps every frame from there, so `steady` can show the frame that was on
 * screen then even when a variable frame rate source held it for seconds. `lead` is how much earlier than asked it starts.
 */
function seek(source: MediaDetails, seconds: number): { args: string[]; lead: number } {
  const lead = source.noIndex ? Math.min(seconds, 10) : 0;
  return { args: ["-noaccurate_seek", "-ss", (seconds - lead).toFixed(6)], lead };
}

/**
 * Counts time in frames. In a finer unit, like the microseconds that concat gives, each stream rounds differently, and
 * overlay then shows a frame together with the one before its partner.
 */
const onFrames = (fps: number, first = 0): string => `settb=1/${fps},setpts=N${first > 0 ? `+${first}` : ""}`;

/** Constant frame rate from time 0, exactly `frames` long. The 0.2 ms makes 60 fps footage round the same way everywhere. */
const steady = (fps: number, speed: number, frames: number, lead: number): string =>
  `settb=1/1000000,setpts=(PTS+${200 - Math.round(lead * 1e6)})/${speed},fps=${fps}:start_time=0,tpad=stop=-1:stop_mode=clone,trim=end_frame=${frames},${onFrames(fps)}`;

function clipChains(video: ResolvedVideo, clip: ResolvedClip, source: MediaDetails, input: string, label: string, total: number, first: number): string[] {
  const { width: W, height: H, fps } = video;
  const punch = punchTrack(video.punches, clip.start, total, fps);
  const look = (keys: FocusKey[], w: number, h: number) => viewFilters(source, focusCamera(keys, clip.start, fps, punch), w, h, total, first, fps);

  if (clip.layout === "split") {
    const half = even(H / 2);
    return [
      `${input},split[${label}s][${label}t]`,
      `[${label}s]${look(clip.focus, W, half)}[${label}u]`,
      `[${label}t]${look(clip.focus2.length ? clip.focus2 : clip.focus, W, H - half)}[${label}v]`,
      `[${label}u][${label}v]vstack[${label}]`,
    ];
  }
  const front = contain(source, { x: 0, y: 0, w: W, h: H });
  if (clip.layout === "fit" && (front.w < W || front.h < H)) {
    return [
      `${input},split[${label}s][${label}t]`,
      `[${label}s]${backdrop(source, W, H)}[${label}u]`,
      `[${label}t]${look(clip.focus, front.w, front.h)}[${label}v]`,
      `[${label}u][${label}v]overlay=${front.x}:${front.y}[${label}]`,
    ];
  }
  return [`${input},${look(clip.focus, W, H)}[${label}]`];
}

/** Looked up per value, so it costs next to nothing. Stretches with the same correction share one filter. `start` is the output second of the first frame. */
function gradeFilters(grades: Grade[], start: number): string {
  const same = new Map<string, Grade[]>();
  for (const grade of grades) {
    const key = [grade.black, grade.stretch, grade.gamma, grade.colour].map(number2).join();
    same.set(key, [...(same.get(key) ?? []), grade]);
  }
  return [...same.values()].map((all) => {
    const { black, stretch, gamma, colour } = all[0]!;
    const light = `pow(clip(((val-16)/219-${number2(black)})*${number2(stretch)},0,1),${number(1 / gamma)})`;
    const paint = `clip(128+(val-128)*${number2(colour)},16,240)`;
    // A soft S: what is dark gets a little darker, what is light a little lighter.
    const curve = `st(0,${light})*0+ld(0)-0.055*sin(2*PI*ld(0))`;
    const when = all.map((g) => `between(t,${number(g.start - start - 0.004)},${number(g.end - start - 0.004)})`).join("+");
    return `lutyuv=y='16+219*(${curve})':u='${paint}':v='${paint}':enable='${when}'`;
  }).join(",");
}

/** The footage itself, filling the frame, blurred and at 45% brightness. Done small: nobody can tell and it costs next to nothing. */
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

const number2 = (value: number): string => String(+value.toFixed(2));

const focusCamera = (keys: FocusKey[], start: number, fps: number, punch: Camera["punch"]): Camera => ({
  x: focusTrack(keys, start, fps, (k) => k.x),
  y: focusTrack(keys, start, fps, (k) => k.y),
  zoom: focusTrack(keys, start, fps, (k) => Math.max(1, k.zoom ?? 1)),
  punch,
});

/** Frames until a picture that slides in is in its place. */
const SLIDE = 6;

const mediaCamera = ({ push, at, enter }: ResolvedMedia, frames: number, fps: number): Camera => ({
  x: constant(at.x), y: constant(at.y),
  zoom: push ? ramp(frames, 1, 1 + push) : constant(1),
  punch: enter === "zoom" ? arrival(fps) : constant(1),
});

const scaleBox = (box: Box, scale: number): Box => ({ x: even(box.x * scale), y: even(box.y * scale), w: even(box.w * scale), h: even(box.h * scale) });

/** The largest box with the source's shape inside `box`, centred. */
function contain(source: MediaDetails, box: Box): Box {
  const k = Math.min(box.w / source.width, box.h / source.height);
  const [w, h] = [Math.min(box.w, even(source.width * k)), Math.min(box.h, even(source.height * k))];
  return { x: box.x + even((box.w - w) / 2), y: box.y + even((box.h - h) / 2), w, h };
}

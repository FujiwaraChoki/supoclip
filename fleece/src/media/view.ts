import { constant, expression, held, isStepped, sample } from "./motion.ts";
import type { Track } from "./motion.ts";
import type { MediaDetails } from "./probe.ts";

/** A virtual camera on a source: centre as fractions of its frame, and zoom where 1 is the widest crop. */
export interface Camera { x: Track; y: Track; zoom: Track; punch: Track }

export const still: Camera = { x: constant(0.5), y: constant(0.5), zoom: constant(1), punch: constant(1) };

export const even = (value: number): number => 2 * Math.round(value / 2);

/** Straight to the BT.709 the output uses. accurate_rnd: without it every conversion darkens the picture by about one level. */
const SCALE_FLAGS = "flags=bicubic+accurate_rnd+full_chroma_int";
export const BT709 = "colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv";

/**
 * Filters that turn one frame of `source` into `outW` x `outH` pixels as seen by the camera. `total` is the length of
 * the whole shot; `first` is where this render starts in it, so a single preview frame gets the geometry of the video.
 */
export function viewFilters(source: MediaDetails, camera: Camera, outW: number, outH: number, total: number, first: number, fps: number): string {
  const { frameWidth: srcW, frameHeight: srcH } = source;
  const sourceAspect = source.width / source.height;
  const outAspect = outW / outH;
  // Widest crop with the output's shape, as fractions of the frame.
  const wide = Math.min(1, outAspect / sourceAspect);
  const tall = Math.min(1, sourceAspect / outAspect);

  if (isStepped(camera.x) && isStepped(camera.y) && isFixed(camera.zoom) && isFixed(camera.punch)) {
    const zoom = sample(camera.zoom, 0) * sample(camera.punch, 0);
    return steppedCrop(source, camera, wide / zoom, tall / zoom, outW, outH, first);
  }

  const zoom = Array.from({ length: total }, (_, f) => sample(camera.zoom, f) * sample(camera.punch, f));
  // Tone mapping is slow, so a picture that is much too big is shrunk along the way.
  const shrink = source.hdr ? Math.max(1, Math.floor(Math.min(wide * srcW / outW, tall * srcH / outH) / highest(zoom))) : 1;
  const plan = (track: Track, widest: number, size: number, out: number) => glide(zoom.map((z, f) => {
    const part = widest / z;
    return { near: (clamp(sample(track, f), part / 2) - part / 2) * size, span: part * size };
  }), size, out, first, fps);
  const x = plan(camera.x, wide, srcW / shrink, outW);
  const y = plan(camera.y, tall, srcH / shrink, outH);
  // The worker already rendered this size, colour space and pixel format. The small second
  // resize can use a four-tap cubic kernel with slightly stronger edges to match Lanczos.
  const native = source.pixelFormat === "yuv420p" && !source.hdr && !source.still && !source.alpha &&
    source.matrix === "bt709" && source.range === "tv" && source.width === outW && source.height === outH &&
    srcW === outW && srcH === outH;
  // The crops follow their scale at once: FFmpeg 6 does not tell filters further on that the size has changed.
  const [resize, ...tags] = toBt709(source.hdr ? { ...source, hdr: false, matrix: "bt709", range: "tv" } : source,
    `w='${x.size[0]}':h='${y.size[0]}':${EACH_FRAME}`, native ? "flags=bicubic" : SCALE_FLAGS);
  const borders = [x.before, x.after, y.before, y.after];
  return [
    `crop=${x.length * shrink}:${y.length * shrink}:${x.from * shrink}:${y.from * shrink}`,
    ...(source.hdr ? toBt709(source, `${x.length}:${y.length}`) : []),
    ...(borders.some((width) => width > 0) ? [
      `pad=${x.before + x.length + x.after}:${y.before + y.length + y.after}:${x.before}:${y.before}`,
      `fillborders=${borders.join(":")}:mode=smear`,
    ] : []),
    `crop=${x.window}:${y.window}:x='${x.at[0]}':y='${y.at[0]}'`,
    resize,
    `crop=${x.canvas}:${y.canvas}:x='${x.at[1]}':y='${y.at[1]}'`,
    ...tags,
    `scale=w='${x.size[1]}':h='${y.size[1]}':${EACH_FRAME}:flags=${native ? "bicubic:param0=0:param1=0.7" : "lanczos+accurate_rnd"}`,
    `crop=${outW}:${outH}:x='${x.at[2]}':y='${y.at[2]}'`,
    "setsar=1",
  ].join(",");
}

/** One thread: setting up the scaler for a new size costs more than scaling, and every thread would do it again. */
const EACH_FRAME = "eval=frame:threads=1";

/** What the output shows of one axis of the source, in source pixels. */
export interface View { near: number; span: number }

/** Room to choose in: output pixels that the second scaling may add, and source pixels that the first crop may move. */
const SPARE = 160;
const SHIFT = 8;

/**
 * One axis of a moving camera. FFmpeg's perspective filter can place a picture between pixels, but works out every pixel
 * on its own, which cost a quarter of the whole render. Scaling is ten times cheaper and knows only whole sizes and
 * positions, with halved chroma only even ones. So the picture is cropped and scaled twice, and of the thousands of
 * combinations of two sizes and three positions each frame takes the one that lands closest: 99 of 100 are less than 0.04 pixels off.
 */
function glide(views: View[], size: number, out: number, first: number, fps: number) {
  const { window, canvas, steps } = chooseSteps(views, out);

  // The window may reach beyond the source. There the edge is repeated, so that it never mixes with black.
  const [low, high] = [-highest(steps.map((s) => -s.at[0])), highest(steps.map((s) => s.at[0])) + window];
  const [from, to] = [evenDown(low, size), evenUp(high, size)];
  // By time, because FFmpeg versions disagree on whether scale counts frames from 0 or 1.
  const perFrame = (value: (step: Step) => number): string => `0*st(0,t*${fps}+0.5)+${expression(held(steps.slice(first).map(value)), "ld(0)")}`;
  return {
    from, length: to - from, before: from - low, after: high - to, window, canvas,
    at: [perFrame((s) => s.at[0] - low), perFrame((s) => s.at[1]), perFrame((s) => s.at[2])],
    size: [perFrame((s) => s.size[0]), perFrame((s) => s.size[1])],
  };
}

export function chooseSteps(views: View[], out: number): { window: number; canvas: number; steps: Step[] } {
  const widest = highest(views.map((view) => view.span));
  const window = 2 * Math.ceil((widest * (1 + SPARE / out)) / 2 + SHIFT + 12);
  const canvas = out + 100;
  return { window, canvas, steps: views.map((view) => closest(view, window, canvas, out)) };
}

interface Step { /** Left edges of the three crops. */ at: [number, number, number]; /** After the first and the second scaling. */ size: [number, number]; error: number }

/** The combination whose edges are closest to where the view's edges belong. */
function closest({ near, span }: View, window: number, canvas: number, out: number): Step {
  const middle = even(near + span / 2 - window / 2);
  let best: Step = { at: [0, 0, 0], size: [0, 0], error: Infinity };
  for (let second = out + 8; second <= out + SPARE; second += 2) {
    // FFmpeg rounds the distance between two samples to 1/65536 of a pixel, which adds up to 0.01 over a picture.
    const s2 = 65536 / Math.round((65536 * canvas) / second);
    const first = even(((out / span) * window) / s2);
    const s1 = 65536 / Math.round((65536 * window) / first);
    const growth = span * s1 * s2 - out;
    if (Math.abs(growth) >= 2 * best.error) continue;
    for (let a = middle - SHIFT; a <= middle + SHIFT; a += 2) {
      for (let c = 4; c <= second - out - 4; c += 2) {
        const b = even((near - a) * s1 - c / s2);
        if (b < 0 || b + canvas > first) continue;
        const off = ((near - a) * s1 - b) * s2 - c;
        const error = Math.max(Math.abs(off), Math.abs(off + growth));
        if (error < best.error) best = { at: [a, b, c], size: [first, second], error };
      }
    }
  }
  return best;
}

/** The camera only jumps, or does not move at all: one crop and one scaling are sharper and cheaper. */
function steppedCrop(source: MediaDetails, camera: Camera, spanX: number, spanY: number, outW: number, outH: number, first: number): string {
  const frame = `(n+${first})`;
  const axis = (track: Track, span: number, size: number) => {
    const length = Math.min(size - (size % 2), Math.max(2, even(span * size)));
    const at = track.map((p) => ({ ...p, c: [Math.min(size - length, Math.max(0, even(clamp(p.c[0], span / 2) * size - length / 2))), 0, 0, 0] as const }));
    return [length, expression(at, frame)] as const;
  };
  const [w, x] = axis(camera.x, spanX, source.frameWidth);
  const [h, y] = axis(camera.y, spanY, source.frameHeight);
  return [`crop=${w}:${h}:x='${x}':y='${y}'`, ...toBt709(source, `${outW}:${outH}`), "setsar=1"].join(",");
}

/** Resizes and converts any source to 8-bit BT.709, tone mapping HDR. */
export function toBt709(source: MediaDetails, size: string, flags = SCALE_FLAGS): string[] {
  if (source.hdr) {
    // Linear light with 1.0 at the 203 nits HDR gives to paper white, squeezed into SDR, then back to a display curve.
    return [
      `zscale=${size}:filter=bicubic:transfer=linear:npl=203`,
      "format=gbrpf32le",
      "zscale=primaries=bt709",
      "tonemap=mobius:param=0.6:desat=0",
      "zscale=transfer=bt709:matrix=bt709:range=tv:dither=ordered",
      "format=yuv420p",
      `setparams=${BT709}`,
    ];
  }
  const input = source.still ? "" : `:in_color_matrix=${source.matrix}:in_range=${source.range}`;
  return [
    `scale=${size}:${flags}${input}:out_color_matrix=bt709:out_range=tv`,
    source.alpha ? "format=yuva420p" : "format=yuv420p",
    `setparams=${BT709}`,
  ];
}

/** Math.max takes only so many arguments, and a shot can have more frames than that. */
const highest = (values: number[]): number => values.reduce((a, b) => Math.max(a, b), -Infinity);
const isFixed = (track: Track): boolean => isStepped(track) && track.every((p) => p.c[0] === track[0]!.c[0]);
const clamp = (centre: number, half: number): number => Math.min(Math.max(centre, half), Math.max(half, 1 - half));
const evenDown = (value: number, size: number): number => Math.min(size - 2, Math.max(0, 2 * Math.floor(value / 2)));
const evenUp = (value: number, size: number): number => Math.min(size - (size % 2), 2 * Math.ceil(value / 2));

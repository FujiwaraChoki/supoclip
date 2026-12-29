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
  const dynamicWindow = x.windowVaries || y.windowVaries;
  const allSingle = x.allSingle && y.allSingle;
  const cropId = dynamicWindow ? `crop@v${++cropCounter}` : "";
  const windowCmds = dynamicWindow ? cropCommands(cropId, x, y, fps) : "";
  const staticFirst = !dynamicWindow && !x.firstVaries && !y.firstVaries;
  const firstSize = staticFirst ? `${x.first}:${y.first}` : `w='${x.size[0]}':h='${y.size[0]}':${EACH_FRAME}`;
  // The crops follow their scale at once: FFmpeg 6 does not tell filters further on that the size has changed.
  const [resize, ...tags] = toBt709(source.hdr ? { ...source, hdr: false, matrix: "bt709", range: "tv" } : source,
    firstSize, native ? "flags=bicubic" : SCALE_FLAGS);
  const borders = [x.before, x.after, y.before, y.after];
  return [
    `crop=${x.length * shrink}:${y.length * shrink}:${x.from * shrink}:${y.from * shrink}`,
    ...(source.hdr ? toBt709(source, `${x.length}:${y.length}`) : []),
    ...(borders.some((width) => width > 0) ? [
      `pad=${x.before + x.length + x.after}:${y.before + y.length + y.after}:${x.before}:${y.before}`,
      `fillborders=${borders.join(":")}:mode=smear`,
    ] : []),
    ...(dynamicWindow ? [
      `sendcmd=c='${windowCmds}'`,
      `${cropId}=w=${x.window}:h=${y.window}:x=${x.initAt0}:y=${y.initAt0}`,
    ] : [
      `crop=${x.window}:${y.window}:x='${x.at[0]}':y='${y.at[0]}'`,
    ]),
    resize,
    `crop=${x.canvas}:${y.canvas}:x='${x.at[1]}':y='${y.at[1]}'`,
    ...tags,
    ...(allSingle ? [] : [
      `scale=w='${x.size[1]}':h='${y.size[1]}':${EACH_FRAME}:flags=${native ? "bicubic:param0=0:param1=0.7" : "lanczos+accurate_rnd"}`,
      `crop=${outW}:${outH}:x='${x.at[2]}':y='${y.at[2]}'`,
    ]),
    "setsar=1",
  ].join(",");
}

let cropCounter = 0;

/** One thread: setting up the scaler for a new size costs more than scaling, and every thread would do it again. */
const EACH_FRAME = "eval=frame:threads=1";

/** What the output shows of one axis of the source, in source pixels. */
export interface View { near: number; span: number }

/** Room to choose in: output pixels that a second scaling may add, canvas slack, and source pixels a crop may move. */
const SPARE = 160;
const CANVAS_EXTRA = 48;
const SHIFT = 8;
const SINGLE_EXTRA = 220;
const SINGLE_ACCEPT = 0.06;
const SINGLE_GOOD = 0.03;

/**
 * One axis of a moving camera. FFmpeg's perspective filter can place a picture between pixels, but works out every pixel
 * on its own, which cost a quarter of the whole render. Scaling is ten times cheaper and knows only whole sizes and
 * positions, with halved chroma only even ones. Most frames can land within 0.06 pixels in a single resize by sizing the
 * source crop per frame via sendcmd (bypassing the second scale, or dropping it altogether when every frame fits). When
 * the ratio is too close to a small fraction for one resize to hit the subpixel phase, a tight second resize finishes it.
 */
function glide(views: View[], size: number, out: number, first: number, fps: number) {
  const { canvas, allSingle, steps } = chooseSteps(views, out);

  // The window may reach beyond the source. There the edge is repeated, so that it never mixes with black.
  const [low, high] = [-highest(steps.map((s) => -s.at[0])), highest(steps.map((s) => s.at[0] + s.window))];
  const [from, to] = [evenDown(low, size), evenUp(high, size)];
  const active = steps.slice(Math.min(first, steps.length - 1));
  const head = active[0]!;
  // By time, because FFmpeg versions disagree on whether scale counts frames from 0 or 1.
  // Keeping `t` in the scale expression also ensures FFmpeg 7.1 reconfigures swscale when crop changes input size.
  const perFrame = (value: (step: Step) => number): string => `0*st(0,t*${fps}+0.5)+${expression(held(active.map(value)), "ld(0)")}`;
  return {
    from, length: to - from, before: from - low, after: high - to, low, canvas, allSingle,
    window: head.window, first: head.size[0], initAt0: head.at[0] - low,
    windowVaries: active.some((s) => s.window !== head.window),
    firstVaries: active.some((s) => s.size[0] !== head.size[0]),
    active,
    at: [perFrame((s) => s.at[0] - low), perFrame((s) => s.at[1]), perFrame((s) => s.at[2])],
    size: [perFrame((s) => s.size[0]), perFrame((s) => s.size[1])],
  };
}

function cropCommands(id: string, x: ReturnType<typeof glide>, y: ReturnType<typeof glide>, fps: number): string {
  const cmds: string[] = [];
  let [pw, ph, px, py] = [x.window, y.window, x.initAt0, y.initAt0];
  for (let f = 1; f < x.active.length; f++) {
    const sx = x.active[f]!, sy = y.active[f]!;
    const [w, h, ax, ay] = [sx.window, sy.window, sx.at[0] - x.low, sy.at[0] - y.low];
    const ops: string[] = [];
    if (w !== pw) { ops.push(`[enter] ${id} w ${w}`); pw = w; }
    if (h !== ph) { ops.push(`[enter] ${id} h ${h}`); ph = h; }
    if (ax !== px) { ops.push(`[enter] ${id} x ${ax}`); px = ax; }
    if (ay !== py) { ops.push(`[enter] ${id} y ${ay}`); py = ay; }
    if (ops.length) cmds.push(`${((f - 0.5) / fps).toFixed(6)} ${ops.join(", ")}`);
  }
  return cmds.join("; ");
}

export function chooseSteps(views: View[], out: number): { canvas: number; allSingle: boolean; steps: Step[] } {
  const canvas = out + CANVAS_EXTRA;
  let prevSingle: Step | undefined;
  const steps = views.map((view) => {
    const single = closestSingle(view, canvas, out, prevSingle);
    if (single) return (prevSingle = single);
    return closestPair(view, canvas, out);
  });
  const allSingle = steps.every((s) => s.single);
  if (allSingle) {
    for (const s of steps) { s.at = [s.at[0], s.at[1] + s.at[2], 0]; s.size = [s.size[0], out]; }
  }
  return { canvas: allSingle ? out : canvas, allSingle, steps };
}

export interface Step {
  /** Source crop width before the first scaling. */
  window: number;
  /** Left edges of the three crops (the third is 0 when single-scale). */
  at: [number, number, number];
  /** After the first and the second scaling (second === canvas bypasses the second scale). */
  size: [number, number];
  error: number;
  single: boolean;
}

/** One crop-scale-crop step with exact (w, first) if it lands within `limit` pixels of both edges. */
function trySingle({ near, span }: View, canvas: number, out: number, w: number, first: number, limit: number): Step | undefined {
  if (first < Math.max(canvas, out + 8) || w < 4) return undefined;
  const s = 65536 / Math.round((65536 * w) / first);
  const growth = span * s - out;
  if (Math.abs(growth) >= 2 * limit) return undefined;
  const aMin = 2 * Math.ceil((near - (first - 4 - out) / s) / 2);
  const aMax = 2 * Math.floor((near - 4 / s) / 2);
  let best: Step | undefined;
  for (let a = aMin; a <= aMax; a += 2) {
    const pos = (near - a) * s;
    const total = even(pos);
    if (total < 4 || total + out > first - 4) continue;
    const off = pos - total;
    const error = Math.max(Math.abs(off), Math.abs(off + growth));
    if (error < (best?.error ?? limit)) {
      const b = Math.min(first - canvas, Math.max(0, even(total - (canvas - out) / 2)));
      best = { window: w, at: [a, b, total - b], size: [first, canvas], error, single: true };
    }
  }
  return best;
}

/** Smallest single-resize step within SINGLE_ACCEPT, preferring 1:1 identity or reusing the previous frame's scale. */
function closestSingle(view: View, canvas: number, out: number, prev?: Step): Step | undefined {
  const { near, span } = view;
  const margin = (canvas - out) / 2;
  if (Math.abs(span - out) < SINGLE_ACCEPT) {
    const a = even(near - margin);
    const off = near - a - margin;
    const error = Math.max(Math.abs(off), Math.abs(off + span - out));
    if (error < SINGLE_ACCEPT) return { window: canvas, at: [a, 0, margin], size: [canvas, canvas], error, single: true };
  }
  if (prev) {
    const reused = trySingle(view, canvas, out, prev.window, prev.size[0], SINGLE_ACCEPT);
    if (reused) return reused;
  }
  const sApprox = out / span;
  const minW = Math.max(4, 2 * Math.ceil(Math.max(canvas, out + 8) / sApprox / 2));
  const maxExtra = Math.min(SINGLE_EXTRA, Math.max(64, Math.round(span * 0.25)));
  const maxW = Math.max(minW + 24, even(span + maxExtra));
  let best: Step | undefined;
  for (let w = minW; w <= maxW; w += 2) {
    const exact = w * sApprox;
    const lo = 2 * Math.floor(exact / 2);
    const firsts = lo === exact ? [lo] : even(exact) === lo ? [lo, lo + 2] : [lo + 2, lo];
    for (const first of firsts) {
      const cand = trySingle(view, canvas, out, w, first, best?.error ?? SINGLE_ACCEPT);
      if (cand) best = cand;
    }
    if (best && best.error < SINGLE_GOOD) break;
  }
  return best;
}

/** Two-resize fallback for frames whose ratio is too close to a small fraction for one resize to hit the subpixel phase. */
function closestPair({ near, span }: View, canvas: number, out: number): Step {
  const window = Math.max(4, 2 * Math.ceil((span * (1 + (SPARE * 1.45) / out)) / 2 + SHIFT + 12));
  const middle = even(near + span / 2 - window / 2);
  let best: Step = { window, at: [0, 0, 0], size: [0, 0], error: Infinity, single: false };
  for (let second = out + 8; second <= out + SPARE; second += 2) {
    // FFmpeg rounds the distance between two samples to 1/65536 of a pixel, which adds up to 0.01 over a picture.
    const s2 = 65536 / Math.round((65536 * canvas) / second);
    const first = even(((out / span) * window) / s2);
    if (first < canvas) continue;
    const s1 = 65536 / Math.round((65536 * window) / first);
    const growth = span * s1 * s2 - out;
    if (Math.abs(growth) >= 2 * best.error) continue;
    for (let a = middle - SHIFT; a <= middle + SHIFT; a += 2) {
      for (let c = 4; c <= second - out - 4; c += 2) {
        const b = even((near - a) * s1 - c / s2);
        if (b < 0 || b + canvas > first) continue;
        const off = ((near - a) * s1 - b) * s2 - c;
        const error = Math.max(Math.abs(off), Math.abs(off + growth));
        if (error < best.error) best = { window, at: [a, b, c], size: [first, second], error, single: false };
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

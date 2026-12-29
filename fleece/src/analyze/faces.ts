import { FleeceError } from "../errors.ts";
import { packageFile } from "../package.ts";
import type { FaceSample, Rect, Shot } from "../types.ts";
import { readFrames, readViews, type Frame, type Span, type View } from "./frames.ts";
import { linkFaces } from "./link.ts";
import { SHOT_VIEW, shotsIn } from "./shots.ts";
import { decodeFaces, type Outputs } from "./yunet.ts";

/** YuNet from OpenCV's model zoo, MIT licence. This export only takes one input size. */
const SIDE = 640;
const PLANE = SIDE * SIDE;
const STRIDES = [8, 16, 32] as const;
const MIN_SCORE = 0.7;
const MOST_FACES = 40;
// Static ultrafast H.264 spans often alternate across 2-3 exact reconstructed frames inside a GOP.
const RECENT_FRAMES = 3;

export interface FaceOptions {
  /** Source seconds. */
  from?: number;
  to?: number;
  /** Samples per second, default 5. */
  rate?: number;
  /** From detectShots. A face keeps its id inside a shot and never across a cut. */
  shots?: Shot[];
  signal?: AbortSignal;
}

/** Finds faces a few times per second. Needs the optional package onnxruntime-node; the model comes with Fleece. */
export async function detectFaces(path: string, options: FaceOptions = {}): Promise<FaceSample[]> {
  const { rate = 5, from, to, signal } = options;
  const model = await openModel();
  try {
    return linkFaces(await facesIn(readFrames(path, { ...faceView(rate), from, to, signal }), model), options.shots);
  } finally {
    await model.close();
  }
}

/** Shots and faces of a file that is read once for both. */
export async function detectShotsAndFaces(path: string, span: Span = {}): Promise<{ shots: Shot[]; faces: FaceSample[] }> {
  const model = await openModel();
  try {
    const [small, large] = readViews(path, [SHOT_VIEW, faceView(5)], span);
    const reading = [shotsIn(small!), facesIn(large!, model)] as const;
    // When one of them fails, the other still uses the model until its frames end.
    await Promise.allSettled(reading);
    const [shots, samples] = await Promise.all(reading);
    return { shots, faces: linkFaces(samples, shots) };
  } finally {
    await model.close();
  }
}

/** Slightly less than the full step, so that 5 per second from 30 fps is every 6th frame. */
const faceView = (rate: number): View => ({
  width: SIDE, height: SIDE, letterbox: true,
  select: `select='isnan(prev_selected_t)+gte(t-prev_selected_t,${(1 / rate - 0.005).toFixed(4)})'`,
});

interface CachedFrame {
  pixels: Buffer;
  width: number;
  height: number;
  faces: FaceSample["faces"];
  light: NonNullable<FaceSample["light"]>;
}

/** Runs face detection over a stream of letterboxed frames. Exported for unit tests. */
export async function facesIn(frames: AsyncIterable<Frame>, model: Model): Promise<FaceSample[]> {
  const samples: FaceSample[] = [];
  const counts = new Uint32Array(256);
  const recent: CachedFrame[] = [];
  let filledWidth = 0, filledHeight = 0;
  for await (const { t, pixels, picture } of frames) {
    let hit: CachedFrame | undefined;
    for (let i = 0; i < recent.length; i++) {
      const entry = recent[i]!;
      // Guard against callers that reuse and mutate one backing buffer across yields.
      if (entry.pixels.buffer === pixels.buffer) { recent.length = 0; break; }
      if (entry.width === picture.width && entry.height === picture.height && pixels.equals(entry.pixels)) {
        if (i > 0) { recent.splice(i, 1); recent.unshift(entry); }
        hit = entry;
        break;
      }
    }
    if (hit) {
      samples.push({ t, faces: hit.faces.map((f) => ({ ...f })), light: { ...hit.light } });
      continue;
    }
    if (picture.width < filledWidth || picture.height < filledHeight) {
      model.input.fill(0);
      filledWidth = 0;
      filledHeight = 0;
    }
    planes(pixels, model.input, picture);
    if (picture.width > filledWidth) filledWidth = picture.width;
    if (picture.height > filledHeight) filledHeight = picture.height;
    const faces = nearest(decodeFaces(await model.run(), SIDE, MIN_SCORE)
      .map((f) => ({ ...inside(f, picture), score: f.score })));
    const light = lightOf(pixels, picture, counts);
    samples.push({ t, faces, light });
    recent.unshift({ pixels, width: picture.width, height: picture.height, faces, light });
    if (recent.length > RECENT_FRAMES) recent.pop();
  }
  return samples;
}

/** Of a crowd in the stands only the largest matter, and a project takes 50 at one moment. */
export function nearest<F extends { w: number; h: number }>(faces: F[]): F[] {
  if (faces.length > MOST_FACES) faces.sort((a, b) => b.w * b.h - a.w * a.h).length = MOST_FACES;
  return faces;
}

/** Every fourth pixel both ways is plenty. Letterbox bars are not part of the picture. */
function lightOf(pixels: Frame["pixels"], picture: Frame["picture"], counts: Uint32Array): NonNullable<FaceSample["light"]> {
  counts.fill(0);
  let total = 0;
  for (let y = 0; y < picture.height; y += 4) {
    for (let x = 0; x < picture.width; x += 4) {
      const i = (y * SIDE + x) * 3;
      const light = Math.round(0.2126 * (pixels[i] ?? 0) + 0.7152 * (pixels[i + 1] ?? 0) + 0.0722 * (pixels[i + 2] ?? 0));
      counts[light]!++;
      total++;
    }
  }
  const at = (share: number): number => {
    let seen = 0, value = 0;
    while (value < 255 && (seen += counts[value]!) < share * total) value++;
    return Math.round((value / 255) * 1000) / 1000;
  };
  return { low: at(0.01), mid: at(0.5), high: at(0.99) };
}

/** Pixels to fractions of the picture, cut off at its edges. */
function inside(face: Rect, picture: Frame["picture"]): Rect {
  const clamp = (n: number) => Math.min(1, Math.max(0, n));
  const x = clamp(face.x / picture.width), y = clamp(face.y / picture.height);
  return { x, y, w: clamp((face.x + face.w) / picture.width) - x, h: clamp((face.y + face.h) / picture.height) - y };
}

/** RGB pixels to the model's layout: all blue values, then green, then red, 0 to 255. Letterbox bars stay zero. */
function planes(pixels: Frame["pixels"], out: Float32Array, picture: Frame["picture"]): void {
  const pw = Math.min(SIDE, Math.max(0, picture.width));
  const ph = Math.min(SIDE, Math.max(0, picture.height));
  if (pw === 0 || ph === 0) return;
  const gOff = PLANE, rOff = PLANE * 2;
  const full = ((ph - 1) * SIDE + pw) * 3 <= pixels.length;
  for (let y = 0; y < ph; y++) {
    let dst = y * SIDE, src = dst * 3;
    const end = dst + pw;
    if (full) {
      for (; dst < end; dst++, src += 3) {
        out[dst] = pixels[src + 2]!;
        out[gOff + dst] = pixels[src + 1]!;
        out[rOff + dst] = pixels[src]!;
      }
    } else {
      for (; dst < end; dst++, src += 3) {
        out[dst] = pixels[src + 2] ?? 0;
        out[gOff + dst] = pixels[src + 1] ?? 0;
        out[rOff + dst] = pixels[src] ?? 0;
      }
    }
  }
}

export interface Model { input: Float32Array; run(): Promise<Outputs>; close(): Promise<void> }

async function openModel(): Promise<Model> {
  let ort: typeof import("onnxruntime-node");
  try {
    ort = await import("onnxruntime-node");
  } catch (error) {
    throw new FleeceError({
      code: "faces-unavailable", severity: "error", where: "detectFaces",
      message: `Finding faces needs the optional package onnxruntime-node, which could not be loaded: ${error instanceof Error ? error.message.split("\n")[0] : String(error)}`,
      fix: "Run `pnpm add onnxruntime-node`, or leave out the faces and set `focus` keys on the clips instead.",
    });
  }
  // One inference thread per clip keeps CPU time down while FFmpeg decodes the next samples.
  const session = await ort.InferenceSession.create(packageFile("models", "yunet.onnx"), {
    intraOpNumThreads: 1, interOpNumThreads: 1, executionMode: "sequential", executionProviders: ["cpu"],
  });
  // Inference finishes before we read the next sample, so one input and 9 score/box outputs serve the whole clip (skipping unused kps_*).
  const input = new Float32Array(PLANE * 3);
  const feeds = { input: new ort.Tensor("float32", input, [1, 3, SIDE, SIDE]) };
  const fetches: Record<string, InstanceType<typeof ort.Tensor>> = {};
  const outputs: Outputs = {};
  for (const stride of STRIDES) {
    const cells = (SIDE / stride) ** 2;
    for (const [prefix, width] of [["cls", 1], ["obj", 1], ["bbox", 4]] as const) {
      const name = `${prefix}_${stride}`;
      const data = new Float32Array(cells * width);
      fetches[name] = new ort.Tensor("float32", data, [1, cells, width]);
      outputs[name] = data;
    }
  }
  return {
    input,
    run: async () => {
      await session.run(feeds, fetches);
      return outputs;
    },
    close: () => session.release(),
  };
}

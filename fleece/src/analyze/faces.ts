import { FleeceError } from "../errors.ts";
import { packageFile } from "../package.ts";
import type { FaceSample, Rect, Shot } from "../types.ts";
import { readFrames, readViews, type Frame, type Span, type View } from "./frames.ts";
import { linkFaces } from "./link.ts";
import { SHOT_VIEW, shotsIn } from "./shots.ts";
import { decodeFaces, type Outputs } from "./yunet.ts";

/** YuNet from OpenCV's model zoo, MIT licence. This export only takes one input size. */
const SIDE = 640;
const MIN_SCORE = 0.7;
const MOST_FACES = 40;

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

async function facesIn(frames: AsyncIterable<Frame>, model: Model): Promise<FaceSample[]> {
  const samples: FaceSample[] = [];
  // Inference finishes before we read the next sample, so one 4.7 MiB input serves the whole clip.
  const input = new Float32Array(SIDE * SIDE * 3);
  for await (const { t, pixels, picture } of frames) {
    planes(pixels, input);
    const faces = nearest(decodeFaces(await model.run(input), SIDE, MIN_SCORE)
      .map((f) => ({ ...inside(f, picture), score: f.score })));
    samples.push({ t, faces, light: lightOf(pixels, picture) });
  }
  return samples;
}

/** Of a crowd in the stands only the largest matter, and a project takes 50 at one moment. */
export function nearest<F extends { w: number; h: number }>(faces: F[]): F[] {
  if (faces.length > MOST_FACES) faces.sort((a, b) => b.w * b.h - a.w * a.h).length = MOST_FACES;
  return faces;
}

/** Every fourth pixel both ways is plenty. Letterbox bars are not part of the picture. */
function lightOf(pixels: Frame["pixels"], picture: Frame["picture"]): NonNullable<FaceSample["light"]> {
  const counts = new Uint32Array(256);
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

/** RGB pixels to the model's layout: all blue values, then green, then red, 0 to 255. */
function planes(pixels: Frame["pixels"], out: Float32Array): void {
  const count = SIDE * SIDE;
  for (let i = 0; i < count; i++) {
    out[i] = pixels[i * 3 + 2] ?? 0;
    out[count + i] = pixels[i * 3 + 1] ?? 0;
    out[count * 2 + i] = pixels[i * 3] ?? 0;
  }
}

interface Model { run(input: Float32Array): Promise<Outputs>; close(): Promise<void> }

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
  const session = await ort.InferenceSession.create(packageFile("models", "yunet.onnx"), { intraOpNumThreads: 1, executionProviders: ["cpu"] });
  return {
    run: async (input) => {
      const results = await session.run({ input: new ort.Tensor("float32", input, [1, 3, SIDE, SIDE]) });
      return Object.fromEntries(Object.entries(results).map(([name, tensor]) => [name, tensor.data as Float32Array]));
    },
    close: () => session.release(),
  };
}

import { readFile } from "node:fs/promises";
import { FleeceError } from "../errors.ts";
import { packageFile } from "../package.ts";
import type { FaceSample, Rect, Shot } from "../types.ts";
import { readFrames, readViews, type Frame, type Span, type View } from "./frames.ts";
import { linkFaces } from "./link.ts";
import { SHOT_VIEW, shotsIn } from "./shots.ts";
import { decodeFaces, prepareYunetModel, type Face, type Outputs } from "./yunet.ts";

/** YuNet from OpenCV's model zoo, MIT licence. Patched in memory for dynamic multiple-of-32 input sizes. */
const SIDE = 640;
const MIN_SCORE = 0.7;
const MOST_FACES = 40;
const FETCHES = ["cls_8", "cls_16", "cls_32", "obj_8", "obj_16", "obj_32", "bbox_8", "bbox_16", "bbox_32"];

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

const ceil32 = (n: number): number => Math.max(32, (n + 31) & ~31);

async function facesIn(frames: AsyncIterable<Frame>, model: Model): Promise<FaceSample[]> {
  const samples: FaceSample[] = [];
  // Inference finishes before we read the next sample, so one 4.7 MiB input buffer serves the whole clip.
  const input = new Float32Array(SIDE * SIDE * 3);
  const counts = new Uint32Array(256);
  let lastPw = 0, lastPh = 0;

  for await (const { t, pixels, picture } of frames) {
    const pw = Math.min(SIDE, picture.width);
    const ph = Math.min(SIDE, picture.height);
    const inW = model.dynamic ? ceil32(pw) : SIDE;
    const inH = model.dynamic ? ceil32(ph) : SIDE;
    // Zero the small right/bottom pad strips only when picture dimensions change; planes() leaves them untouched.
    if (pw !== lastPw || ph !== lastPh) {
      input.fill(0, 0, inW * inH * 3);
      lastPw = pw;
      lastPh = ph;
    }
    planes(pixels, pw, ph, inW, inH, input);
    const faces = nearest((await model.detect(input, inW, inH))
      .map((f) => ({ ...inside(f, picture), score: f.score })));
    samples.push({ t, faces, light: lightOf(pixels, pw, ph, counts) });
  }
  return samples;
}

/** Of a crowd in the stands only the largest matter, and a project takes 50 at one moment. */
export function nearest<F extends { w: number; h: number }>(faces: F[]): F[] {
  if (faces.length > MOST_FACES) faces.sort((a, b) => b.w * b.h - a.w * a.h).length = MOST_FACES;
  return faces;
}

/** Every fourth pixel both ways is plenty. Letterbox bars are not part of the picture. */
function lightOf(pixels: Frame["pixels"], pw: number, ph: number, counts: Uint32Array): NonNullable<FaceSample["light"]> {
  counts.fill(0);
  let total = 0;
  const rowBytes = SIDE * 3;
  for (let y = 0; y < ph; y += 4) {
    const rowBase = y * rowBytes;
    for (let x = 0; x < pw; x += 4) {
      const i = rowBase + x * 3;
      const light = Math.round(0.2126 * pixels[i]! + 0.7152 * pixels[i + 1]! + 0.0722 * pixels[i + 2]!);
      counts[light]!++;
      total++;
    }
  }
  const at = (share: number): number => {
    let seen = 0, value = 0;
    const target = share * total;
    while (value < 255 && (seen += counts[value]!) < target) value++;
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

/** RGB picture pixels (excluding letterbox) to YuNet's planar BGR layout, 0 to 255. */
function planes(pixels: Frame["pixels"], picW: number, picH: number, inW: number, inH: number, out: Float32Array): void {
  const count = inW * inH;
  const count2 = count * 2;
  const rowBytes = SIDE * 3;
  for (let y = 0; y < picH; y++) {
    let src = y * rowBytes;
    let dst = y * inW;
    const end = dst + picW;
    for (; dst < end; dst++, src += 3) {
      out[dst] = pixels[src + 2]!;
      out[count + dst] = pixels[src + 1]!;
      out[count2 + dst] = pixels[src]!;
    }
  }
}

interface Model {
  dynamic: boolean;
  detect(input: Float32Array, width: number, height: number): Promise<Face[]>;
  close(): Promise<void>;
}

type OrtModule = typeof import("onnxruntime-node");
interface PreparedModel { bytes: Uint8Array; dynamic: boolean }
let preparedModelPromise: Promise<PreparedModel> | undefined;
const idleSessions: { session: import("onnxruntime-node").InferenceSession; dynamic: boolean }[] = [];
const MAX_IDLE_SESSIONS = 1;

function loadPreparedModel(): Promise<PreparedModel> {
  return (preparedModelPromise ??= readFile(packageFile("models", "yunet.onnx")).then((buf) => {
    const patched = prepareYunetModel(buf);
    return { bytes: patched, dynamic: patched !== buf };
  }, (error: unknown) => {
    preparedModelPromise = undefined;
    throw error;
  }));
}

async function openModel(): Promise<Model> {
  let ort: OrtModule;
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
  let entry = idleSessions.pop();
  if (!entry) {
    const prepared = await loadPreparedModel();
    const session = await ort.InferenceSession.create(prepared.bytes, { intraOpNumThreads: 1, executionProviders: ["cpu"] });
    entry = { session, dynamic: prepared.dynamic };
  }
  const { session, dynamic } = entry;
  let broken = false;
  let tensor: import("onnxruntime-node").Tensor | undefined;
  let tensorBuf: Float32Array | undefined;
  let tensorW = 0, tensorH = 0;

  return {
    dynamic,
    detect: async (input, width, height) => {
      try {
        if (!tensor || tensorBuf !== input || width !== tensorW || height !== tensorH) {
          tensorBuf = input;
          tensorW = width;
          tensorH = height;
          tensor = new ort.Tensor("float32", input.subarray(0, width * height * 3), [1, 3, height, width]);
        }
        const results = await (dynamic ? session.run({ input: tensor }) : session.run({ input: tensor }, FETCHES));
        try {
          const outputs: Outputs = {
            cls_8: results.cls_8!.data as Float32Array,
            cls_16: results.cls_16!.data as Float32Array,
            cls_32: results.cls_32!.data as Float32Array,
            obj_8: results.obj_8!.data as Float32Array,
            obj_16: results.obj_16!.data as Float32Array,
            obj_32: results.obj_32!.data as Float32Array,
            bbox_8: results.bbox_8!.data as Float32Array,
            bbox_16: results.bbox_16!.data as Float32Array,
            bbox_32: results.bbox_32!.data as Float32Array,
          };
          return decodeFaces(outputs, width, MIN_SCORE);
        } finally {
          for (const out of Object.values(results)) out.dispose();
        }
      } catch (error) {
        broken = true;
        throw error;
      }
    },
    close: async () => {
      if (!broken && idleSessions.length < MAX_IDLE_SESSIONS) {
        idleSessions.push({ session, dynamic });
        return;
      }
      await session.release();
    },
  };
}

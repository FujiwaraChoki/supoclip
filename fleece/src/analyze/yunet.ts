import type { Rect } from "../types.ts";

/** Raw outputs of YuNet by name: cls_8, obj_8, bbox_8 and the same for strides 16 and 32. */
export type Outputs = Record<string, Float32Array>;
export interface Face extends Rect { score: number }

const STRIDES = [8, 16, 32];
const MAX_OVERLAP = 0.3;

/**
 * Every grid cell of every stride proposes one box around itself.
 * `width` is the model input's pixel width (the side length for a square input).
 * Returns pixel boxes in the model input's coordinate space.
 */
export function decodeFaces(outputs: Outputs, width: number, minScore: number): Face[] {
  const faces: Face[] = [];
  const minSq = minScore > 0 ? minScore * minScore : 0;
  for (const stride of STRIDES) {
    const cls = outputs[`cls_${stride}`], obj = outputs[`obj_${stride}`], box = outputs[`bbox_${stride}`];
    if (!cls || !obj || !box) throw new Error(`YuNet output for stride ${stride} is missing`);
    const columns = width / stride;
    for (let i = 0; i < cls.length; i++) {
      const c = cls[i] ?? 0;
      if (minSq > 0 && c < minSq) continue;
      const o = obj[i] ?? 0;
      if (minSq > 0 && o < minSq) continue;
      const scoreSq = unit(c) * unit(o);
      if (scoreSq < minSq) continue;
      const score = Math.sqrt(scoreSq);
      if (score < minScore) continue;
      const b = i * 4;
      const w = Math.exp(box[b + 2] ?? 0) * stride, h = Math.exp(box[b + 3] ?? 0) * stride;
      const col = i % columns, row = (i - col) / columns;
      faces.push({ x: (col + (box[b] ?? 0)) * stride - w / 2, y: (row + (box[b + 1] ?? 0)) * stride - h / 2, w, h, score });
    }
  }
  return keepBest(faces);
}

const unit = (n = 0) => (n <= 0 ? 0 : n >= 1 ? 1 : n);

/** Many cells find the same face; keep the most certain one. */
function keepBest(faces: Face[]): Face[] {
  const kept: Face[] = [];
  for (const face of faces.sort((a, b) => b.score - a.score)) {
    if (kept.every((other) => overlap(face, other) < MAX_OVERLAP)) kept.push(face);
  }
  return kept;
}

/** Shared area as a fraction of the area both cover together. */
export function overlap(a: Rect, b: Rect): number {
  const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x), h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  if (w <= 0 || h <= 0) return 0;
  return (w * h) / (a.w * a.h + b.w * b.h - w * h);
}

/**
 * Patches YuNet's ONNX protobuf in memory so ONNX Runtime accepts any multiple-of-32 input height
 * and width and prunes the unused landmark (`kps_*`) outputs. YuNet is fully convolutional with 2x
 * scale-factor Resize and `[1, -1, C]` Reshape nodes, so only the declared input/output shapes and
 * cached `value_info` entries tie it to 640 x 640.
 */
export function prepareYunetModel(modelBytes: Uint8Array): Uint8Array {
  try {
    const enc = new TextEncoder(), dec = new TextDecoder();
    let sawInput = false, keptOutputs = 0;
    const patched = mapProto(modelBytes, (fn, wt, raw, payload) => {
      if (fn !== 7 || wt !== 2) return raw; // ModelProto.graph
      return bytesField(7, mapProto(payload, (gfn, gwt, graw, gpay) => {
        if (gfn === 13 && gwt === 2) return undefined; // drop static value_info
        if (gfn === 11 && gwt === 2) {
          sawInput = true;
          return bytesField(11, patchShape(gpay, [1, 3, "h", "w"], enc));
        }
        if (gfn === 12 && gwt === 2) {
          let name = "";
          mapProto(gpay, (vfn, vwt, vraw, vpay) => { if (vfn === 1 && vwt === 2) name = dec.decode(vpay); return vraw; });
          if (name.startsWith("kps_")) return undefined;
          keptOutputs++;
          return bytesField(12, patchShape(gpay, [1, `n_${name}`, name.startsWith("bbox_") ? 4 : 1], enc));
        }
        return graw;
      }));
    });
    return sawInput && keptOutputs === 9 ? patched : modelBytes;
  } catch {
    return modelBytes;
  }
}

const varint = (v: number): number[] => {
  const out: number[] = [];
  let n = v >>> 0;
  for (; n >= 0x80; n >>>= 7) out.push((n & 0x7f) | 0x80);
  out.push(n);
  return out;
};

function readVarint32(buf: Uint8Array, i: number): [number, number] {
  let val = 0, shift = 0;
  for (; shift <= 35; shift += 7) {
    if (i >= buf.length) throw new Error("Truncated varint");
    const b = buf[i++]!;
    val |= (b & 0x7f) << shift;
    if ((b & 0x80) === 0) return [val >>> 0, i];
  }
  throw new Error("Varint overflow");
}

function bytesField(fn: number, payload: Uint8Array): Uint8Array {
  const tag = varint((fn << 3) | 2), len = varint(payload.length);
  const out = new Uint8Array(tag.length + len.length + payload.length);
  out.set(tag, 0); out.set(len, tag.length); out.set(payload, tag.length + len.length);
  return out;
}

function concatBytes(parts: Uint8Array[]): Uint8Array {
  const out = new Uint8Array(parts.reduce((sum, p) => sum + p.length, 0));
  let off = 0;
  for (const p of parts) { out.set(p, off); off += p.length; }
  return out;
}

function mapProto(buf: Uint8Array, visit: (fn: number, wt: number, raw: Uint8Array, payload: Uint8Array) => Uint8Array | undefined): Uint8Array {
  const parts: Uint8Array[] = [];
  for (let i = 0; i < buf.length;) {
    const start = i;
    const [tag, afterTag] = readVarint32(buf, i);
    const fn = tag >>> 3, wt = tag & 7;
    let payloadStart = afterTag;
    if (wt === 0) {
      i = afterTag;
      for (let n = 0; n < 10; n++) { if (i >= buf.length) throw new Error("Truncated varint"); if ((buf[i++]! & 0x80) === 0) break; }
    } else if (wt === 1) {
      i = afterTag + 8;
    } else if (wt === 2) {
      const [len, afterLen] = readVarint32(buf, afterTag);
      payloadStart = afterLen;
      i = afterLen + len;
    } else if (wt === 5) {
      i = afterTag + 4;
    } else {
      throw new Error(`Unsupported wire type ${wt}`);
    }
    if (i > buf.length) throw new Error("Truncated protobuf field");
    const kept = visit(fn, wt, buf.subarray(start, i), buf.subarray(payloadStart, i));
    if (kept) parts.push(kept);
  }
  return concatBytes(parts);
}

/** Replaces ValueInfoProto.type(2).tensor_type(1).shape(2) with the given static or symbolic dims. */
function patchShape(vi: Uint8Array, dims: (number | string)[], enc: TextEncoder): Uint8Array {
  const shape = concatBytes(dims.map((d) => bytesField(1, typeof d === "number" ? new Uint8Array([8, ...varint(d)]) : bytesField(2, enc.encode(d)))));
  return mapProto(vi, (f, w, r, p) => (f === 2 && w === 2
    ? bytesField(2, mapProto(p, (tf, tw, tr, tp) => (tf === 1 && tw === 2
      ? bytesField(1, mapProto(tp, (sf, sw, sr) => (sf === 2 && sw === 2 ? bytesField(2, shape) : sr))) : tr))) : r));
}

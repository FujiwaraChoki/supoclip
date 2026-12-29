import type { Rect } from "../types.ts";

/** Raw outputs of YuNet by name: cls_8, obj_8, bbox_8 and the same for strides 16 and 32. */
export type Outputs = Record<string, Float32Array>;
export interface Face extends Rect { score: number }

const STRIDES = [8, 16, 32];
const MAX_OVERLAP = 0.3;

/** Every grid cell of every stride proposes one box around itself. Returns pixels of the model's square input. */
export function decodeFaces(outputs: Outputs, side: number, minScore: number): Face[] {
  const faces: Face[] = [];
  // Slightly below minScore^2 so IEEE 754 rounding never rejects a cell whose exact sqrt meets minScore.
  const minProd = minScore > 0 ? minScore * minScore * (1 - 1e-12) : 0;
  for (const stride of STRIDES) {
    const cls = outputs[`cls_${stride}`], obj = outputs[`obj_${stride}`], box = outputs[`bbox_${stride}`];
    if (!cls || !obj || !box) throw new Error(`YuNet output for stride ${stride} is missing`);
    const columns = side / stride;
    const len = cls.length;
    for (let i = 0; i < len; i++) {
      const c = cls[i] ?? 0;
      if (minScore > 0 && !(c >= minProd)) continue;
      const o = obj[i] ?? 0;
      if (minScore > 0 && !(o >= minProd)) continue;
      const prod = (c > 1 ? 1 : c < 0 ? 0 : c) * (o > 1 ? 1 : o < 0 ? 0 : o);
      if (minScore > 0 && prod < minProd) continue;
      const score = Math.sqrt(prod);
      if (score < minScore) continue;
      const b = i * 4;
      const dx = box[b] ?? 0, dy = box[b + 1] ?? 0, lw = box[b + 2] ?? 0, lh = box[b + 3] ?? 0;
      const w = Math.exp(lw) * stride, h = Math.exp(lh) * stride;
      faces.push({ x: ((i % columns) + dx) * stride - w / 2, y: (Math.floor(i / columns) + dy) * stride - h / 2, w, h, score });
    }
  }
  return faces.length <= 1 ? faces : keepBest(faces);
}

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

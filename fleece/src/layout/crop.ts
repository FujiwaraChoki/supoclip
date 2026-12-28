import type { Box, ClipLayout, FocusKey, Rect } from "../types.ts";

export interface Size { w: number; h: number }

/** The widest crop of a source that has the pane's shape, as fractions of the source. */
export function widestCrop(source: Size, pane: Size): Size {
  const wide = pane.w / pane.h / (source.w / source.h);
  return { w: Math.min(1, wide), h: Math.min(1, 1 / wide) };
}

const clamp = (centre: number, size: number): number => Math.min(1 - size / 2, Math.max(size / 2, centre));

/** Moves a key so that its crop stays inside the source. */
export function clampKey<K extends FocusKey>(key: K, crop: Size): K {
  const zoom = key.zoom ?? 1;
  return { ...key, x: clamp(key.x, crop.w / zoom), y: clamp(key.y, crop.h / zoom) };
}

/** Slope at a key in the middle of a run of smooth keys, so the camera does not stop there (monotone cubic). */
function slope(keys: FocusKey[], i: number, value: (key: FocusKey) => number): number {
  const [a, b, c] = [keys[i - 1], keys[i], keys[i + 1]];
  if (!a || !b || !c || b.ease === "cut" || c.ease === "cut") return 0;
  const [h0, h1] = [b.t - a.t, c.t - b.t];
  const [d0, d1] = [(value(b) - value(a)) / h0, (value(c) - value(b)) / h1];
  if (!(h0 > 0 && h1 > 0 && d0 * d1 > 0)) return 0;
  const [w0, w1] = [2 * h1 + h0, h1 + 2 * h0];
  return (w0 + w1) / (w0 / d0 + w1 / d1);
}

/** Where the crop looks at a moment, moving the way the renderer moves it. */
export function focusAt(keys: FocusKey[], t: number): Required<FocusKey> {
  const last = keys.findLastIndex((key) => key.t <= t + 1e-9);
  const i = Math.max(0, last);
  const [from, to] = [keys[i]!, keys[i + 1]];
  if (last < 0 || !to || to.ease === "cut") return { zoom: 1, ...from, t, ease: "smooth" };
  const length = to.t - from.t, u = (t - from.t) / length;
  const at = (value: (key: FocusKey) => number): number => {
    const [a, b, m0, m1] = [value(from), value(to), slope(keys, i, value) * length, slope(keys, i + 1, value) * length];
    return a + u * (m0 + u * (3 * (b - a) - 2 * m0 - m1 + u * (m0 + m1 - 2 * (b - a))));
  };
  return { t, x: at((k) => k.x), y: at((k) => k.y), zoom: at((k) => k.zoom ?? 1), ease: "smooth" };
}

/** The panes a clip fills: the whole frame, or two halves for "split". */
export const panes = (layout: ClipLayout, frame: Box): Box[] =>
  layout === "split" ? [0, 1].map((i) => ({ ...frame, y: frame.y + (i * frame.h) / 2, h: frame.h / 2 })) : [frame];

/** Where a part of the source ends up on the finished frame. Empty when the crop leaves it out; two boxes when both halves show it. */
export function toFrame(rect: Rect, shot: { layout: ClipLayout; focus: FocusKey[]; focus2: FocusKey[] }, source: Size, frame: Box, t: number): Box[] {
  return panes(shot.layout, frame).flatMap((pane, i): Box[] => {
    let left = 0, top = 0, scale: Size, origin = pane;
    if (shot.layout === "fit") {
      const fit = Math.min(pane.w / source.w, pane.h / source.h);
      scale = { w: source.w * fit, h: source.h * fit };
      origin = { ...pane, x: pane.x + (pane.w - scale.w) / 2, y: pane.y + (pane.h - scale.h) / 2 };
    } else {
      const crop = widestCrop(source, pane);
      const { x, y, zoom } = clampKey(focusAt(i === 0 ? shot.focus : shot.focus2, t), crop);
      [left, top] = [x - crop.w / zoom / 2, y - crop.h / zoom / 2];
      scale = { w: (pane.w * zoom) / crop.w, h: (pane.h * zoom) / crop.h };
    }
    const x0 = Math.max(pane.x, origin.x + (rect.x - left) * scale.w), x1 = Math.min(pane.x + pane.w, origin.x + (rect.x + rect.w - left) * scale.w);
    const y0 = Math.max(pane.y, origin.y + (rect.y - top) * scale.h), y1 = Math.min(pane.y + pane.h, origin.y + (rect.y + rect.h - top) * scale.h);
    return x1 > x0 && y1 > y0 ? [{ x: x0, y: y0, w: x1 - x0, h: y1 - y0 }] : [];
  });
}

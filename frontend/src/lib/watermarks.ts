/** Shared types and geometry for the Watermarks editor. */

export const WATERMARK_MAX_BYTES = 3 * 1024 * 1024;
export const WATERMARK_MIN_WIDTH = 2;
export const WATERMARK_MAX_WIDTH = 100;
export const WATERMARK_MIN_OPACITY = 0.1;
export const WATERMARK_MAX_ROTATION = 180;

export type Watermark = {
  id: string;
  name: string;
  file?: string;
  position: string;
  x_percent: number;
  y_percent: number;
  width_percent: number;
  opacity: number;
  rotation: number;
  data_url?: string;
};

export type WatermarkSettings = {
  style_id: string;
  cam_percent: number;
  headline_band_percent: number;
  game_fit: "fill" | "fit_blur";
  overlays: Watermark[];
};

export type AppearanceDocument = {
  settings: WatermarkSettings;
};

export type RectLike = {
  left: number;
  top: number;
  width: number;
  height: number;
};

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function round(value: number, digits = 1): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

/** Keep every watermark inside the values the API accepts. */
export function clampWatermark(overlay: Watermark): Watermark {
  const finite = (value: number, fallback: number) =>
    Number.isFinite(Number(value)) ? Number(value) : fallback;
  return {
    ...overlay,
    x_percent: round(clamp(finite(overlay.x_percent, 50), 0, 100), 2),
    y_percent: round(clamp(finite(overlay.y_percent, 50), 0, 100), 2),
    width_percent: round(
      clamp(finite(overlay.width_percent, 20), WATERMARK_MIN_WIDTH, WATERMARK_MAX_WIDTH),
      1,
    ),
    opacity: round(
      clamp(finite(overlay.opacity, 1), WATERMARK_MIN_OPACITY, 1),
      2,
    ),
    rotation: round(
      clamp(finite(overlay.rotation, 0), -WATERMARK_MAX_ROTATION, WATERMARK_MAX_ROTATION),
      1,
    ),
  };
}

/** Pointer position as a percentage of the preview frame. */
export function pointerPercent(
  point: { clientX: number; clientY: number },
  rect: RectLike,
): { x: number; y: number } {
  return {
    x: clamp(((point.clientX - rect.left) / Math.max(1, rect.width)) * 100, 0, 100),
    y: clamp(((point.clientY - rect.top) / Math.max(1, rect.height)) * 100, 0, 100),
  };
}

/**
 * New position for a dragged watermark. The grab offset keeps the image from
 * jumping so its centre lands under the pointer.
 */
export function draggedPosition(
  point: { clientX: number; clientY: number },
  rect: RectLike,
  grabOffset: { x: number; y: number },
): { x: number; y: number } {
  const pointer = pointerPercent(point, rect);
  return {
    x: round(clamp(pointer.x - grabOffset.x, 0, 100), 1),
    y: round(clamp(pointer.y - grabOffset.y, 0, 100), 1),
  };
}

export const WATERMARK_POSITIONS = [
  "top-left",
  "top-center",
  "top-right",
  "bottom-left",
  "bottom-center",
  "bottom-right",
] as const;

export type WatermarkPosition = (typeof WATERMARK_POSITIONS)[number];

export interface Campaign {
  id: string;
  name: string;
  position: WatermarkPosition;
  opacity: number;
  scale_pct: number;
  margin_x: number;
  margin_y: number;
  logo_url: string;
  created_at?: string | null;
  updated_at?: string | null;
}

export const DEFAULT_CAMPAIGN_VALUES = {
  position: "top-right" as WatermarkPosition,
  opacity: 0.85,
  scale_pct: 0.16,
  margin_x: 48,
  margin_y: 64,
};

/** Compute CSS positioning styles for a watermark preview inside a 1080x1920-proportioned container. */
export function watermarkPreviewStyle(
  position: WatermarkPosition,
  opacity: number,
  scalePct: number,
  marginX: number,
  marginY: number,
): React.CSSProperties {
  const xPct = (marginX / 1080) * 100;
  const yPct = (marginY / 1920) * 100;
  const widthPct = scalePct * 100;

  const base: React.CSSProperties = {
    position: "absolute",
    width: `${widthPct}%`,
    opacity,
    pointerEvents: "none",
  };

  if (position.startsWith("top-")) {
    base.top = `${yPct}%`;
  } else {
    base.bottom = `${yPct}%`;
  }

  if (position.endsWith("-left")) {
    base.left = `${xPct}%`;
  } else if (position.endsWith("-right")) {
    base.right = `${xPct}%`;
  } else {
    base.left = "50%";
    base.transform = "translateX(-50%)";
  }

  return base;
}

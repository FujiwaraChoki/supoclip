import { ApiRequestError, parseApiError } from "@/lib/api-error";

export type LogoTiming = { show_seconds: number; hide_seconds: number };
export const DEFAULT_LOGO_TIMING: LogoTiming = { show_seconds: 3, hide_seconds: 7 };
export const MAX_LOGO_SECONDS = 600;

/**
 * A show's logo on a clip, as `backend/src/brand_logo.py` stores and draws it. `size` is the logo's longest
 * side as a share of the frame's short side; `x` and `y` run from 0 (touching the left/top edge) to 1
 * (touching the right/bottom edge), so a logo never leaves the frame at any size or format.
 */
export type LogoPlacement = { id: string; x: number; y: number; size: number; opacity: number; enabled: boolean; timing?: LogoTiming };

export const LOGO_SIZE = { min: 0.05, max: 1 } as const;
export const LOGO_OPACITY = { min: 0.1, max: 1 } as const;
/** What the size slider offers; the API allows the whole range. */
export const LOGO_SLIDER_MAX = 0.6;
/** Where a new logo goes: the top right corner, clear of captions. */
export const DEFAULT_LOGO = { x: 0.94, y: 0.06, size: 0.2, opacity: 1, enabled: true } as const;
/** The nine places offered as buttons, in reading order. The margins match the default. */
export const LOGO_SPOTS = [0.06, 0.5, 0.94].flatMap((y) => [0.06, 0.5, 0.94].map((x) => ({ x, y })));
export const LOGO_ACCEPT = "image/png,image/jpeg,image/webp";
export const LOGO_MAX_BYTES = 5 * 1024 * 1024;

const LOGO_ID = /^[0-9a-fA-F-]{1,36}$/;
const inRange = (value: unknown, min: number, max: number): value is number =>
  typeof value === "number" && Number.isFinite(value) && value >= min && value <= max;

/** Keeps a stored placement only when it is well formed. */
export function parseLogo(value: unknown): LogoPlacement | null {
  if (typeof value !== "object" || value === null) return null;
  const { id, x, y, size, opacity, enabled, timing } = value as Record<string, unknown>;
  if (typeof id !== "string" || !LOGO_ID.test(id) || typeof enabled !== "boolean") return null;
  if (!inRange(x, 0, 1) || !inRange(y, 0, 1) || !inRange(size, LOGO_SIZE.min, LOGO_SIZE.max)) return null;
  if (!inRange(opacity, LOGO_OPACITY.min, LOGO_OPACITY.max)) return null;
  const placement = { id, x, y, size, opacity, enabled };
  if (timing == null) return placement;
  if (typeof timing !== "object") return null;
  const { show_seconds, hide_seconds } = timing as Record<string, unknown>;
  const seconds = (n: unknown): n is number => inRange(n, 1, MAX_LOGO_SECONDS) && Number.isInteger(n);
  if (!seconds(show_seconds) || !seconds(hide_seconds)) return null;
  return { ...placement, timing: { show_seconds, hide_seconds } };
}

/** Same boundary tolerance as the FFmpeg overlay, using final clip time in seconds. */
export function logoVisibleAt({ enabled, timing }: LogoPlacement, at: number): boolean {
  if (!enabled || !timing) return enabled;
  return (at + 1e-6) % (timing.show_seconds + timing.hide_seconds) < timing.show_seconds;
}

/** Where the logo sits in a frame of this size, in pixels: the same maths as the server's render (`logo_box`). */
export function logoBox(logo: { width: number; height: number }, placement: Pick<LogoPlacement, "x" | "y" | "size">, frame: { width: number; height: number }) {
  const scale = (placement.size * Math.min(frame.width, frame.height)) / Math.max(logo.width, logo.height, 1);
  const width = Math.min(frame.width, Math.max(2, Math.round(logo.width * scale)));
  const height = Math.min(frame.height, Math.max(2, Math.round(logo.height * scale)));
  const at = (room: number, share: number) => Math.min(Math.floor((room * share) / 2 + 0.5) * 2, room);
  return { x: at(frame.width - width, placement.x), y: at(frame.height - height, placement.y), width, height };
}

/** `taskId` reads the logo from that project's workspace, which need not be the active one. */
export function logoUrl(id: string, taskId?: string) {
  return `/api/logos/${encodeURIComponent(id)}${taskId ? `?task_id=${encodeURIComponent(taskId)}` : ""}`;
}

export async function uploadLogo(file: File, taskId?: string): Promise<{ id: string; width: number; height: number }> {
  const body = new FormData();
  body.set("logo", file);
  const response = await fetch(`/api/logos${taskId ? `?task_id=${encodeURIComponent(taskId)}` : ""}`, { method: "POST", body });
  if (!response.ok) throw new ApiRequestError(await parseApiError(response, `Upload failed (${response.status})`));
  return ((await response.json()) as { logo: { id: string; width: number; height: number } }).logo;
}

/** The logo's pixels for the browser export. Throws when it can't be loaded: a clip without its logo isn't the edit. */
export async function loadLogoImage(id: string, taskId: string | undefined, signal: AbortSignal): Promise<ImageBitmap> {
  const response = await fetch(logoUrl(id, taskId), { signal });
  if (!response.ok) throw new Error("Could not load the logo. Use background export.");
  return createImageBitmap(await response.blob());
}

/** Draws the logo over a finished frame, on top of everything. */
export function drawLogo(ctx: CanvasRenderingContext2D, image: ImageBitmap, placement: LogoPlacement, at: number) {
  if (!logoVisibleAt(placement, at)) return;
  const box = logoBox(image, placement, ctx.canvas);
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalAlpha = placement.opacity;
  ctx.globalCompositeOperation = "source-over";
  ctx.filter = "none";
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(image, box.x, box.y, box.width, box.height);
  ctx.restore();
}

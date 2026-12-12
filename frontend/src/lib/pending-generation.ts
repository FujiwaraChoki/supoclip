/**
 * The video someone was about to clip when an over-the-limit video sent them to
 * checkout. Kept in this browser so coming back from Stripe puts the link back
 * in the form instead of leaving them on Settings with an empty box.
 *
 * Only the link (or an upload's file name) is kept: the form's other settings
 * are already saved to the account as they change.
 */

import type { BillingPlanId } from "@/lib/billing-plans";

export const PENDING_GENERATION_KEY = "supoclip:pending-generation";
/** Where checkout and the plan-change confirmation send people back to. */
export const RESUME_RETURN_PATH = "/?resume=generation";
/** Checkout can take a while (a bank app, a declined card); after this the draft is stale. */
export const PENDING_GENERATION_MAX_AGE_MS = 2 * 60 * 60 * 1000;

export type PendingGeneration = {
  /** A video link; uploads are not kept (the file has to be added again). */
  url: string | null;
  /** The upload's file name, to say which file to add again. */
  fileName: string | null;
  durationSeconds: number | null;
  /** A live stream: once the plan is in effect the live panel unlocks instead of a whole video. */
  live: boolean;
  /** The plan the user went to buy. */
  plan: BillingPlanId;
  savedAt: number;
};

export type CheckoutOutcome = "success" | "upgraded" | "cancelled";

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function savePendingGeneration(pending: Omit<PendingGeneration, "savedAt">, now = Date.now()): void {
  try {
    storage()?.setItem(PENDING_GENERATION_KEY, JSON.stringify({ ...pending, savedAt: now }));
  } catch {
    // Storage full or blocked: checkout still works, the link just isn't put back.
  }
}

export function clearPendingGeneration(): void {
  try {
    storage()?.removeItem(PENDING_GENERATION_KEY);
  } catch {
    // Nothing to clear.
  }
}

export function readPendingGeneration(now = Date.now()): PendingGeneration | null {
  let raw: string | null = null;
  try {
    raw = storage()?.getItem(PENDING_GENERATION_KEY) ?? null;
  } catch {
    return null;
  }
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Partial<PendingGeneration>;
    const url = typeof value.url === "string" && /^https?:\/\//i.test(value.url) ? value.url : null;
    const fileName = typeof value.fileName === "string" && value.fileName ? value.fileName.slice(0, 500) : null;
    const fresh = typeof value.savedAt === "number" && now - value.savedAt >= 0 && now - value.savedAt <= PENDING_GENERATION_MAX_AGE_MS;
    if (!fresh || (!url && !fileName) || (value.plan !== "pro" && value.plan !== "scale")) {
      clearPendingGeneration();
      return null;
    }
    const duration = Number(value.durationSeconds);
    return {
      url,
      fileName,
      durationSeconds: Number.isFinite(duration) && duration > 0 ? duration : null,
      live: value.live === true,
      plan: value.plan,
      savedAt: value.savedAt as number,
    };
  } catch {
    clearPendingGeneration();
    return null;
  }
}

/** `?billing=` as checkout and the plan-change confirmation append it. */
export function checkoutOutcome(params: Pick<URLSearchParams, "get">): CheckoutOutcome | null {
  const value = params.get("billing");
  return value === "success" || value === "upgraded" || value === "cancelled" ? value : null;
}

/** The plan bought is in effect: the summary names it, or its per-video cap already covers the video. */
export function planCoversPending(
  pending: Pick<PendingGeneration, "durationSeconds" | "plan">,
  summary: { plan?: string | null; max_youtube_duration_seconds?: number | null } | null | undefined,
): boolean {
  if (!summary) return false;
  return summary.plan === pending.plan || coversWholeVideo(pending, summary);
}

/** The per-video cap takes the whole video (no cap counts); unknown lengths don't. */
export function coversWholeVideo(
  pending: Pick<PendingGeneration, "durationSeconds">,
  summary: { max_youtube_duration_seconds?: number | null } | null | undefined,
): boolean {
  if (!summary || pending.durationSeconds === null) return false;
  const cap = summary.max_youtube_duration_seconds;
  return cap === null || cap === undefined || pending.durationSeconds <= cap;
}

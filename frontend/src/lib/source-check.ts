/**
 * The length check a pasted link gets before Generate (`POST /tasks/source-check`):
 * a video over the plan's per-video limit offers a part to clip, or the plan that
 * takes it whole, a video that fits can be clipped whole or in part, and a livestream
 * says so, before the rest of the form is set up.
 * Nothing is charged; creating the task checks again.
 */

import { parseApiError, type ApiErrorInfo } from "@/lib/api-error";
import { DEFAULT_MIN_RANGE_SECONDS, fittingSourceLimits } from "@/lib/source-range";
import { validateVideoSourceUrl } from "@/lib/video-upload";

export type SourceCheck = {
  source_type: "youtube" | "twitch" | "kick" | "upload";
  title: string | null;
  duration_seconds: number;
  max_duration_seconds: number | null;
  fits: boolean;
  min_range_seconds: number;
  /** Only when the whole video can be clipped in parts (Creator; `allowed` false on other plans). */
  parts_offer?: { parts: number; part_seconds: number; minutes: number; allowed: boolean };
};

/** Clipping the whole video as a row of parts instead of picking one (Creator, `source.parts = "all"`). */
export type PartsOffer = { parts: number; partSeconds: number; minutes: number; allowed: boolean };

/** Why a video can't be clipped as it is, when picking a part of it wouldn't help. */
export type LengthProblem =
  | { kind: "durationUnavailable" }
  | { kind: "tooLongNoRange"; minutes: number }
  | { kind: "live"; platform: string; upcoming: boolean; videosUrl: string | null }
  | { kind: "processing"; platform: string };

/** How long typing has to pause before a link is checked. */
export const SOURCE_CHECK_DELAY_MS = 600;

const CHANNEL_VIDEOS = /^https:\/\/(?:www\.twitch\.tv|kick\.com)\/[A-Za-z0-9_-]+\/videos$/;

/**
 * A link the server can measure: a recognised YouTube, Twitch or Kick video. A link that can
 * only be live (a Twitch/Kick channel, a YouTube channel's /live page) is checked too when
 * live clipping is on, so the live panel or its Creator offer shows on paste.
 */
export function checkableLink(url: string, { live = false }: { live?: boolean } = {}): boolean {
  const value = url.trim();
  if (!value || /\s/.test(value)) return false;
  const validation = validateVideoSourceUrl(value);
  if (validation.error || !validation.source) return false;
  return live || !validation.live;
}

/** A link that can only be a live stream (channel page, YouTube /live page), without asking the server. */
export function isLiveOnlyLink(url: string): boolean {
  const value = url.trim();
  return Boolean(value) && !/\s/.test(value) && validateVideoSourceUrl(value).live === true;
}

/** A bare Twitch or Kick channel page plays the live stream; its past broadcasts are under /videos. */
export function liveChannelVideosUrl(url: string): string | null {
  let parsed: URL;
  try {
    parsed = new URL(url.trim());
  } catch {
    return null;
  }
  if (!["http:", "https:"].includes(parsed.protocol)) return null;
  const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
  const path = parsed.pathname.replace(/\/$/, "");
  if (!isLiveOnlyLink(url)) return null;
  const channel = path.slice(1);
  if (["twitch.tv", "m.twitch.tv", "go.twitch.tv"].includes(host) && /^[A-Za-z0-9_]+$/.test(channel)) {
    return `https://www.twitch.tv/${channel}/videos`;
  }
  if (host === "kick.com" && /^[A-Za-z0-9_-]+$/.test(channel)) {
    return `https://kick.com/${channel}/videos`;
  }
  return null;
}

/** The refusals a part of the video can't fix, from a create or source-check error. */
export function lengthProblemForError(info: Pick<ApiErrorInfo, "code" | "detail">): LengthProblem | null {
  const detail = (info.detail ?? {}) as Record<string, unknown>;
  const platform = typeof detail.platform === "string" && detail.platform ? detail.platform : "";
  if (info.code === "VIDEO_DURATION_UNAVAILABLE") return { kind: "durationUnavailable" };
  if (info.code === "SOURCE_PROCESSING") return { kind: "processing", platform };
  if (info.code === "SOURCE_IS_LIVE") {
    const videosUrl = typeof detail.videos_url === "string" && CHANNEL_VIDEOS.test(detail.videos_url) ? detail.videos_url : null;
    return { kind: "live", platform, upcoming: detail.live_status === "is_upcoming", videosUrl };
  }
  return null;
}

/** A checked video over the plan's limit, as the range picker takes it. */
export function rangeOfferForCheck(check: SourceCheck): { durationSeconds: number; maxSeconds: number; minSeconds: number; partsOffer?: PartsOffer } | null {
  const max = check.max_duration_seconds;
  if (check.fits || !max || max <= 0 || !(check.duration_seconds > max)) return null;
  const minSeconds = check.min_range_seconds > 0 ? check.min_range_seconds : DEFAULT_MIN_RANGE_SECONDS;
  const partsOffer = partsOfferForCheck(check);
  return { durationSeconds: check.duration_seconds, maxSeconds: max, minSeconds, ...(partsOffer ? { partsOffer } : {}) };
}

/** A checked video the plan takes whole, when a part of it can be picked instead. */
export function partLimitsForCheck(check: SourceCheck) {
  return check.fits
    ? fittingSourceLimits(check.duration_seconds, check.max_duration_seconds, check.min_range_seconds > 0 ? check.min_range_seconds : undefined)
    : null;
}

function partsOfferForCheck(check: SourceCheck): PartsOffer | null {
  const offer = check.parts_offer;
  if (!offer || !(offer.parts > 1) || !(offer.minutes > 0) || !(offer.part_seconds > 0)) return null;
  return { parts: offer.parts, partSeconds: offer.part_seconds, minutes: offer.minutes, allowed: offer.allowed === true };
}

export type SourceCheckResult =
  | { ok: true; check: SourceCheck }
  | { ok: false; info: ApiErrorInfo };

/** Checks a link. Null when the check itself failed (network, rate limit): Generate checks again anyway. */
export function fetchSourceCheck(url: string, signal?: AbortSignal): Promise<SourceCheckResult | null> {
  return postSourceCheck({ url: url.trim() }, signal);
}

/** The same answer for a file, by the length the browser read, so it comes before the upload. */
export function fetchUploadCheck(durationSeconds: number, signal?: AbortSignal): Promise<SourceCheckResult | null> {
  return postSourceCheck({ duration_seconds: durationSeconds }, signal);
}

async function postSourceCheck(body: { url: string } | { duration_seconds: number }, signal?: AbortSignal): Promise<SourceCheckResult | null> {
  try {
    const response = await fetch("/api/tasks/source-check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
    if (response.ok) {
      const check = (await response.json()) as SourceCheck;
      return Number.isFinite(check?.duration_seconds) ? { ok: true, check } : null;
    }
    if (response.status !== 422) return null;
    return { ok: false, info: await parseApiError(response, "") };
  } catch {
    return null;
  }
}

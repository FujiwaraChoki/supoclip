"use client";

import posthog from "posthog-js";

import type { UpgradeReason } from "@/components/billing/upgrade-prompt";
import type { ClipExportSurface } from "@/lib/clip-export-tracking";
import type { DesktopSystem } from "@/lib/desktop-app";
import { isPostHogEnabled } from "@/lib/posthog-config";
import type { SupportedVideoSource } from "@/lib/video-upload";
import type { LandingVariant } from "@/lib/landing-experiment";
import type { Workflow } from "@/lib/workflows";

/**
 * Browser product funnel events for PostHog. The catalog is in
 * docs/observability.md; billing events are sent by the server (`server/analytics.ts`)
 * and processing events by the backend (`backend/src/analytics.py`).
 *
 * Names and properties are a typed union so they stay small and stable.
 * Never put emails, names, URLs, instructions or file names in properties.
 */

export type SourceKind = SupportedVideoSource | "upload";

export type ProductEvents = {
  /** A download button on /downloads (docs/observability.md). */
  desktop_download_clicked: { system: DesktopSystem; app_version: string };
  /** A signed-out visitor saw the landing page while its A/B test runs (docs/landing-experiment.md). */
  landing_viewed: { variant: LandingVariant; "$feature/landing-page-2": LandingVariant };
  /** The sign-up dialog on the `footage` landing page; `with_link`: a video was pasted first. */
  landing_signup_opened: { with_link: boolean };
  first_clip_can_play: { workflow: Workflow; seconds_since_creation: number; seconds_since_visible: number };
  signup_completed: { method: "email" };
  /** A recognised link in the create composer, or a picked video file. */
  source_entered: { source_kind: SourceKind };
  generate_clicked: {
    workflow: Workflow;
    /** "unknown" when the link is not one we support; the click is still counted. */
    source_kind: SourceKind | "unknown";
    has_instructions: boolean;
    blocked_by_upgrade: boolean;
  };
  upgrade_dialog_shown: { reason: UpgradeReason["kind"]; plan: string; source: string };
  /** A video was refused for its length; the user was offered a part of it and/or a bigger plan. */
  video_too_long_shown: { source_kind: SourceKind | "unknown"; plan: string; duration_minutes: number; max_minutes: number; range_offered: boolean; upgrade_offered: boolean; detected_on: "paste" | "generate" };
  /** A link that isn't a finished recording yet (a livestream, a channel page, a recording still processing). */
  source_not_recording_shown: { source_kind: SourceKind | "unknown"; state: "live" | "upcoming" | "processing" | "channel"; detected_on: "paste" | "generate" };
  /** Back on Home from checkout with the link that sent them there put back in the form. */
  pending_generation_restored: { outcome: "success" | "upgraded" | "cancelled" | "returned"; has_link: boolean; live: boolean };
  /** "Upgrade to Creator to clip … live" in the live panel, before checkout opens. */
  live_upgrade_clicked: { platform: "youtube" | "twitch" | "kick"; plan: string; price_shown: boolean };
  /** A task was created for a picked part of a video; `over_limit`: the plan wouldn't take it whole. */
  source_range_chosen: { source_kind: SourceKind | "unknown"; plan: string; range_minutes: number; start_minutes: number; duration_minutes: number; over_limit: boolean };
  whole_video_parts_chosen: { source_kind: SourceKind | "unknown"; plan: string; parts: number; duration_minutes: number };
  /** The pasted link was a stream that is live right now (the live panel opened). */
  live_stream_detected: { platform: "youtube" | "twitch" | "kick"; can_clip_live: boolean; plan: string };
  /** A live part (or continuous live clipping) was started from the live panel. */
  live_clip_started: { platform: "youtube" | "twitch" | "kick"; window_minutes: number; follow: boolean; elapsed_minutes: number; plan: string };
  /** "Upgrade to Creator" in the too-long prompt, before checkout opens. */
  video_too_long_upgrade_clicked: { plan: string; target_plan: string; duration_minutes: number; covers_whole_video: boolean; price_shown: boolean };
  editor_opened: { clip_count: number };
  ai_edit_submitted: { outcome: "accepted" | "limit_reached" };
  clip_downloaded: { surface: ClipExportSurface; format: string };
  clips_zip_downloaded: { surface: ClipExportSurface };
  /** Agent's guided onboarding (docs/onboarding.md). */
  onboarding_step: { step: "intro" | "link" | "making" | "ready" | "paid" | "choose" | "done" };
  onboarding_makes_chosen: { makes: string };
  onboarding_examples_opened: { makes: string };
  onboarding_link_checked: { eligible: boolean; fits: boolean; duration_minutes: number; estimated_clips: number };
  preview_started: { duration_minutes: number };
  preview_ready: { found: number };
  onboarding_plans_shown: { suggested: string; where: "ready" | "link" | "refused" };
  onboarding_checkout_clicked: { plan: string; interval: string; suggested: boolean };
  preview_unlocked: { plan: string };
  onboarding_completed: { skipped: boolean; stage: string };
  pebble_hint_shown: { page: string };
  chat_moved_shown: Record<string, never>;
  chat_moved_closed: { how: "got_it" | "opened" | "working" };
};

export type ProductEventName = keyof ProductEvents;

/** Sends one product event. A no-op without a PostHog key; never throws. */
export function trackEvent<E extends ProductEventName>(event: E, properties: ProductEvents[E]): void {
  if (!isPostHogEnabled || typeof window === "undefined") return;
  try {
    posthog.capture(event, properties);
  } catch {
    // Analytics must never interrupt the product.
  }
}


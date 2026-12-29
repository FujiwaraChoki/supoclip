import { isPebbleHintId } from "@/lib/pebble-hints";
import type { Workflow } from "@/lib/workflows";

/**
 * Short tours on the real page: a welcome for new accounts, and new features for people
 * who already use SupoClip. Adding one: write an entry here and its text in messages/<locale>/tours.json,
 * and put `data-tour="<target>"` on what each step points at. See docs/feature-tours.md.
 */
export type TourStep = {
  /**
   * The `data-tour` value of what this step points at; the first visible match is used, so the sidebar
   * and the mobile tab bar can share one. Steps whose target isn't on the page or is disabled are skipped.
   */
  target: string;
  /** Key under `tours.<tour id>` holding `title` and `body`. */
  message: string;
  /** On narrow screens `left`/`right` become `top`: the targets there sit in the bottom tab bar. */
  side?: "top" | "bottom" | "left" | "right";
  /**
   * The page this step is on. The tour goes there first, so one tour can walk through several pages.
   * Without it, the step is on whatever page the tour started on.
   */
  path?: string;
  /**
   * A `data-tour` target that must be somewhere in the document (shown or not), checked before going to `path`:
   * a page that isn't open to this account (no Social link, no plan card) is passed over without a visit.
   */
  requires?: string;
  /** Select this workflow while the step shows, and draw what it makes on the card. */
  workflow?: Workflow;
  /** The opening step: offers "Show me" or "Not now" so nobody is walked through anything they didn't ask for. */
  intro?: boolean;
  /**
   * The target lives in a closed settings menu: the host asks the page to open this section first
   * (`FeatureTourHost.onSettingsSection`), e.g. the create screen's `edits` or `captions`.
   */
  settingsSection?: string;
  /** The target lives in an inspector tab (the clip studio): the host asks the page to open it first (`onInspectorTab`). */
  inspectorTab?: string;
};

/** Feature flags a tour can wait for (`GET /api/feature-flags`). */
export type TourFlag = "dynamic_edits" | "live_clipping" | "fleece" | "learn_from_clips";

export type FeatureTour = {
  id: string;
  /**
   * `existing` (default): a new feature, for accounts older than `releasedAt`; someone newer
   * never knew it any other way. `new`: onboarding, for accounts created on or after `releasedAt`.
   * `granted`: something an admin gives to chosen accounts (`requiresFlag` says who). Its account's age doesn't
   * matter, and it opens on the first visit after that, on any page, without waiting for the day between two tours.
   */
  audience?: "existing" | "new" | "granted";
  /**
   * When the tour reached users. For a feature, the day it opens to them (a gated one included);
   * for onboarding, the day it shipped, so accounts from before it don't get a welcome.
   */
  releasedAt: string;
  /** Looping 2:1 video for the opening announcement, from `public/`: render it, don't screenshot it. */
  media?: {
    poster: string;
    videos: readonly { src: string; type: string }[];
    /** While choosing: candidate renders to compare in a preview (`?tour=<id>`), a JSON list of `{ slug, name }` beside `<slug>.webm|mp4|webp`. Remove once one is picked. */
    variants?: string;
  };
  /** Drawn live over the opening announcement instead of a video (`components/tours/`). */
  stage?: "learning";
  /** The opening is a dialog of its own instead of a title and two lines (`components/tours/`). */
  showcase?: "fleece" | "redesign";
  /** Other tours this one already explains, so nobody gets them again. */
  covers?: readonly string[];
  /** Only for accounts with this feature flag on; the host checks `/api/feature-flags` once. */
  requiresFlag?: TourFlag;
  steps: readonly TourStep[];
};

/** Long enough to explain a real feature, short enough to finish. A test holds every tour to it. */
export const MAX_TOUR_STEPS = 8;
/** Onboarding walks through every page, a step or two each, so it gets more room. */
export const MAX_ONBOARDING_STEPS = 12;

export function maxSteps(tour: FeatureTour): number {
  return tour.audience === "new" ? MAX_ONBOARDING_STEPS : MAX_TOUR_STEPS;
}

/** Whether the tour visits other pages than the one it starts on. */
export function crossesPages(tour: FeatureTour): boolean {
  return tour.steps.some((step) => step.path !== undefined);
}
/** Never two tours close together, however many features ship. */
export const TOUR_COOLDOWN_MS = 24 * 60 * 60 * 1000;
export const TOUR_LAST_SHOWN_KEY = "supoclip.featureTour.lastShown";

// The first production traffic switch that included the redesigned web app.
export const REDESIGN_RELEASED_AT = "2026-12-28T23:33:39Z";

/** First match wins, so put what matters most first. */
export const FEATURE_TOURS: readonly FeatureTour[] = [
  {
    // First visit: how to make a first clip, then a walk through every page, ending back where they start.
    id: "welcome",
    audience: "new",
    releasedAt: "2026-11-17T00:00:00Z",
    media: {
      poster: "/tours/welcome.webp",
      videos: [
        { src: "/tours/welcome.webm", type: "video/webm" },
        { src: "/tours/welcome.mp4", type: "video/mp4" },
      ],
    },
    covers: ["composer-settings"],
    steps: [
      { path: "/", target: "composer", message: "intro", side: "bottom", intro: true },
      { path: "/", target: "composer-source", message: "source", side: "bottom" },
      { path: "/", target: "workflow-picker", message: "workflows", side: "bottom" },
      { path: "/", target: "composer-settings", message: "settings", side: "top" },
      { path: "/list", target: "library-header", message: "library", side: "bottom" },
      { path: "/list", target: "library-content", message: "libraryClips", side: "top" },
      { path: "/settings/social", requires: "nav-social", target: "social-connect", message: "social", side: "bottom" },
      { path: "/analytics", requires: "nav-analytics", target: "analytics-header", message: "analytics", side: "bottom" },
      { path: "/settings/api-keys", target: "assistant-connect", message: "agents", side: "bottom" },
      { path: "/settings", target: "settings-captions", message: "captions", side: "bottom" },
      { path: "/settings", requires: "usage", target: "settings-plan", message: "plan", side: "top" },
      { path: "/", target: "composer-source", message: "finish", side: "bottom" },
    ],
  },
  {
    id: "redesign",
    releasedAt: REDESIGN_RELEASED_AT,
    showcase: "redesign",
    steps: [{ target: "app", message: "intro", intro: true }],
  },
  {
    // Live clipping for Creator plans. The hint it points at renders only for accounts that can
    // clip live (Creator/Team, flag on), so nobody else is toured into an upsell.
    // Released the day the live_clipping flag opened on web.
    id: "live-clipping",
    releasedAt: "2026-12-01T00:00:00Z",
    requiresFlag: "live_clipping",
    steps: [
      { target: "live-hint", message: "intro", side: "bottom", intro: true },
      { target: "live-hint", message: "follow", side: "bottom" },
    ],
  },
  {
    // The agent, in the Chat tab. Its targets exist only there, so it waits until someone opens Chat for the
    // first time; people with chats already know it and skip it (app-shell). The calendar step needs social publishing.
    id: "creator-agent",
    releasedAt: "2026-11-24T00:00:00Z",
    steps: [
      { target: "agent-composer", message: "intro", side: "bottom", intro: true },
      { target: "agent-composer", message: "talk", side: "bottom" },
      { target: "agent-suggestions", message: "suggestions", side: "bottom" },
      { target: "agent-calendar-link", message: "calendar", side: "left" },
    ],
  },
  {
    id: "workflows",
    // Update to the day workflows open to everyone: accounts created until then should see this too.
    releasedAt: "2026-11-06T00:00:00Z",
    media: {
      poster: "/tours/workflows.webp",
      videos: [
        { src: "/tours/workflows.webm", type: "video/webm" },
        { src: "/tours/workflows.mp4", type: "video/mp4" },
      ],
    },
    covers: ["composer-settings"],
    steps: [
      { target: "workflow-picker", message: "intro", side: "bottom", intro: true },
      { target: "workflow-highlights", message: "highlights", side: "bottom", workflow: "highlights" },
      { target: "workflow-series", message: "series", side: "bottom", workflow: "series" },
      { target: "workflow-topic", message: "topic", side: "bottom", workflow: "topic" },
      { target: "workflow-recap", message: "recap", side: "bottom", workflow: "recap" },
      { target: "workflow-trailer", message: "trailer", side: "bottom", workflow: "trailer" },
      { target: "instructions", message: "instructions", side: "top" },
      { target: "composer-settings", message: "settings", side: "top" },
    ],
  },
  {
    id: "dynamic-edits",
    // Placeholder: set to the day the dynamic_edits flag opens on web (docs/dynamic-edits.md, "Rollout").
    releasedAt: "2026-11-21T00:00:00Z",
    requiresFlag: "dynamic_edits",
    // Rendered by backend/scripts/fx/render_tour_media.py through the real FX chain.
    media: {
      poster: "/tours/dynamic-edits.webp",
      videos: [
        { src: "/tours/dynamic-edits.webm", type: "video/webm" },
        { src: "/tours/dynamic-edits.mp4", type: "video/mp4" },
      ],
    },
    covers: ["composer-settings"],
    steps: [
      { target: "composer-settings", message: "intro", side: "top", intro: true },
      { target: "edit-intensity", message: "intensity", side: "right", settingsSection: "edits" },
      { target: "edit-options", message: "sound", side: "right", settingsSection: "edits" },
      { target: "caption-styles", message: "captions", side: "left", settingsSection: "captions" },
    ],
  },
  {
    // The three things people fix most on a generated clip, on the studio's own controls. Its targets exist
    // only in the studio, so it waits until someone opens a clip there.
    // Placeholder: set to the day this reaches users.
    id: "studio-editing",
    releasedAt: "2026-12-18T00:00:00Z",
    steps: [
      { target: "studio-framing-tab", message: "intro", side: "left", intro: true, inspectorTab: "framing" },
      { target: "studio-framing-tab", message: "framing", side: "left", inspectorTab: "framing" },
      { target: "studio-cuts", message: "cuts", side: "top" },
      { target: "studio-save-clip", message: "save", side: "bottom" },
    ],
  },
  {
    id: "dynamic-edits-studio",
    releasedAt: "2026-11-21T00:00:00Z",
    requiresFlag: "dynamic_edits",
    steps: [
      { target: "studio-edits-tab", message: "intro", side: "left", intro: true, inspectorTab: "edits" },
      { target: "studio-edits-tab", message: "panel", side: "left", inspectorTab: "edits" },
      { target: "studio-fx-lane", message: "lane", side: "top" },
    ],
  },
  {
    // "The Best Clipping Engine on the Market": for the accounts an admin gives Fleece to. It opens on any page
    // (the shell is its target there), then goes to the create screen. There is nothing to switch on: the engine follows the account.
    id: "fleece",
    audience: "granted",
    releasedAt: "2026-12-29T00:00:00Z",
    requiresFlag: "fleece",
    showcase: "fleece",
    steps: [
      { target: "app", message: "intro", intro: true },
      { path: "/", target: "composer-source", message: "try", side: "bottom" },
    ],
  },
  {
    // Presets learned from clips somebody already made, for the accounts that have it. The mark it opens on is only on
    // the presets button while `useLearning` says so: the flag alone isn't enough (Fleece on the account, a model key).
    id: "learn-from-clips",
    audience: "granted",
    releasedAt: "2026-12-29T00:00:00Z",
    requiresFlag: "learn_from_clips",
    stage: "learning",
    steps: [
      { target: "learn-presets", message: "intro", side: "bottom", intro: true },
      { target: "learn-from-clips", message: "add", side: "right", settingsSection: "presets" },
      { target: "learn-presets", message: "use", side: "top" },
    ],
  },
  {
    // Saved looks for a show, and its logo on every clip.
    // Placeholder: set to the day this reaches users.
    id: "clip-presets",
    releasedAt: "2026-12-29T00:00:00Z",
    steps: [
      { target: "composer-presets", message: "intro", side: "top", intro: true },
      { target: "composer-logo", message: "logo", side: "right", settingsSection: "logo" },
      { target: "composer-presets", message: "save", side: "top" },
    ],
  },
  {
    id: "composer-settings",
    releasedAt: "2026-11-06T00:00:00Z",
    steps: [{ target: "composer-settings", message: "settings", side: "top" }],
  },
];

export function isFeatureTourId(value: unknown): value is string {
  return FEATURE_TOURS.some((tour) => tour.id === value) || isPebbleHintId(value);
}

/** Whether a tour is meant for an account created at `created` (ms). */
function forAccount(tour: FeatureTour, created: number): boolean {
  if (tour.audience === "granted") return true;
  const released = Date.parse(tour.releasedAt);
  return tour.audience === "new" ? created >= released : created < released;
}

/** The tours this account should still see, most important first. */
export function dueTours(createdAt: string | null | undefined, seen: readonly string[]): FeatureTour[] {
  const created = createdAt ? Date.parse(createdAt) : NaN;
  if (Number.isNaN(created)) return [];
  const covered = new Set(FEATURE_TOURS.filter((tour) => seen.includes(tour.id)).flatMap((tour) => tour.covers ?? []));
  return FEATURE_TOURS.filter((tour) => forAccount(tour, created) && !seen.includes(tour.id) && !covered.has(tour.id));
}

/**
 * The landing page A/B test. Which version a visitor sees is decided on the server (no flash of
 * another page) and kept in a cookie; PostHog only measures it. How to run it: docs/landing-experiment.md.
 */
export const LANDING_VARIANTS = ["control", "combined", "footage"] as const;
export type LandingVariant = (typeof LANDING_VARIANTS)[number];

/** Also the experiment's feature flag key in PostHog. A new test gets a new key and cookie, so everyone is drawn again. */
export const LANDING_EXPERIMENT_KEY = "landing-page-2";
export const LANDING_COOKIE = "supoclip_landing_2";
const COOKIE_DAYS = 90;

export type LandingAssignment = {
  variant: LandingVariant;
  /** Part of the test: keep the version and count the visit. False for previews and while no test runs. */
  counted: boolean;
};

export const isLandingVariant = (value: unknown): value is LandingVariant => LANDING_VARIANTS.includes(value as LandingVariant);

/** "combined:50,footage:50" as weights. Empty, or anything malformed, means no test. */
export function parseLandingSplit(value: string | undefined): [LandingVariant, number][] {
  const parts = (value ?? "").split(",").map((part) => part.trim()).filter(Boolean);
  const split: [LandingVariant, number][] = [];
  for (const part of parts) {
    const [variant, weight, ...rest] = part.split(":").map((text) => text.trim());
    const share = Number(weight);
    if (rest.length || !weight || !isLandingVariant(variant) || !Number.isFinite(share) || share < 0 || split.some(([known]) => known === variant)) return [];
    if (share > 0) split.push([variant, share]);
  }
  return split;
}

/**
 * The version for one visit. A preview (`?landing=combined`) shows a version without counting it. A
 * returning visitor keeps theirs while it is still in the split; everyone else is drawn by weight.
 */
export function assignLanding({ split, cookie, preview, random = Math.random }: {
  split: string | undefined;
  cookie?: string;
  preview?: string | string[];
  random?: () => number;
}): LandingAssignment {
  if (isLandingVariant(preview)) return { variant: preview, counted: false };
  const weights = parseLandingSplit(split);
  if (weights.length === 0) return { variant: "control", counted: false };
  const kept = weights.find(([variant]) => variant === cookie);
  if (kept) return { variant: kept[0], counted: true };
  let left = random() * weights.reduce((sum, [, weight]) => sum + weight, 0);
  const drawn = weights.find(([, weight]) => (left -= weight) < 0) ?? weights[weights.length - 1];
  return { variant: drawn[0], counted: true };
}

export function landingCookie(variant: LandingVariant) {
  return `${LANDING_COOKIE}=${variant}; path=/; max-age=${COOKIE_DAYS * 24 * 60 * 60}; samesite=lax`;
}

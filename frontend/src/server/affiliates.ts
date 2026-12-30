import { isPayoutCountry } from "@/lib/creator-commission";
import { getStripeClient } from "@/lib/stripe";
import {
  BillingAccountHoldError,
  checkoutStripeAccountId,
  runWithStripeAccount,
  sourceStripeAccountId,
  stripeAccountsEnabled,
  stripePriceEnvPrefix,
  verifiedStripeClient,
} from "@/lib/stripe-accounts";
import { fetchBackend } from "@/server/backend-api";
import type { getPrismaClient } from "@/server/prisma";

type PrismaClient = ReturnType<typeof getPrismaClient>;

/**
 * Creator (affiliate) program.
 *
 * A signed-in user applies with a slug (`maya`). An admin approves it, which
 * creates the Stripe promotion code `MAYA` on the shared creator coupon (20%
 * off for 3 months) and gives the creator Pro for free. Their audience gets
 * the discount through `?ref=maya` or by typing the code at checkout.
 */

export const AFFILIATE_PLATFORMS = ["tiktok", "youtube", "instagram", "x", "other"] as const;
export const AUDIENCE_SIZES = ["under-1k", "1k-10k", "10k-100k", "100k-plus"] as const;
export const REAPPLY_AFTER_DAYS = 30;
/** Country of a creator who lives outside PAYOUT_COUNTRIES (ISO 3166 user-assigned code). */
export const OTHER_COUNTRY = "ZZ";

/** Cash commission is only earned where Stripe Connect can pay it out. */
export function earnsCommission(country: string | null | undefined): boolean {
  return isPayoutCountry(country);
}
/** Entitlement owner for Pro granted by the program (see the Stripe/Apple webhooks' provider filters). */
export const AFFILIATE_PROVIDER = "affiliate";
/** Error `code` checkout returns when a creator code can't be applied; the client then drops it. */
export const INVALID_CREATOR_CODE = "invalid_creator_code";

const RESERVED_SLUGS = new Set([
  "admin", "affiliate", "affiliates", "api", "billing", "creator", "creators", "free", "help",
  "official", "pro", "scale", "settings", "staff", "support", "supoclip", "team", "test",
]);
const SLUG_PATTERN = /^[a-z0-9](?:[a-z0-9-]{1,18})[a-z0-9]$/;

export function creatorCouponId() {
  const prefix = stripePriceEnvPrefix();
  const configured = process.env[`${prefix}CREATOR_COUPON_ID`];
  if (prefix !== "STRIPE_" && !configured) throw new BillingAccountHoldError();
  return configured || "creator-20-3mo";
}

/** Existing affiliate administration owns source codes; destination copies are mapped explicitly. */
export async function affiliateAdminStripeClient() {
  return stripeAccountsEnabled() ? verifiedStripeClient(sourceStripeAccountId()) : getStripeClient();
}

/** A source promotion ID must never be passed to a destination Checkout. */
function promotionCodeForAccount(sourceId: string): string {
  if (stripePriceEnvPrefix() === "STRIPE_") return sourceId;
  const value: unknown = JSON.parse(process.env.STRIPE_DESTINATION_PROMOTION_CODE_MAP || "{}");
  if (!value || typeof value !== "object" || !(sourceId in value)) throw new BillingAccountHoldError();
  const mapped = (value as Record<string, unknown>)[sourceId];
  if (typeof mapped !== "string" || !/^promo_[A-Za-z0-9]+$/.test(mapped)) throw new BillingAccountHoldError();
  return mapped;
}

export type SlugCheck = { ok: true; slug: string } | { ok: false; error: string };

export function validateSlug(raw: unknown): SlugCheck {
  const slug = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (slug.length < 3 || slug.length > 20) {
    return { ok: false, error: "Use 3 to 20 characters." };
  }
  if (!SLUG_PATTERN.test(slug) || slug.includes("--")) {
    return { ok: false, error: "Use letters, numbers and single hyphens, starting and ending with a letter or number." };
  }
  if (RESERVED_SLUGS.has(slug) || slug.startsWith("supoclip")) {
    return { ok: false, error: "That code is reserved." };
  }
  return { ok: true, slug };
}

/** A slug is free unless another user's pending, approved or revoked application holds it. */
export async function isSlugAvailable(prisma: PrismaClient, slug: string, userId: string) {
  const holder = await prisma.affiliate.findUnique({ where: { slug }, select: { user_id: true } });
  return !holder || holder.user_id === userId;
}

export type AffiliateApplication = {
  slug: string;
  platform: (typeof AFFILIATE_PLATFORMS)[number];
  profile_url: string;
  audience_size: (typeof AUDIENCE_SIZES)[number];
  video_url: string | null;
  promotion_plan: string | null;
  /** A PAYOUT_COUNTRIES code, or OTHER_COUNTRY. */
  country: string;
  business_country: string | null;
};

function parseUrl(raw: unknown, label: string, required: boolean): { value: string | null } | { error: string } {
  const value = typeof raw === "string" ? raw.trim() : "";
  if (!value) return required ? { error: `${label} is required.` } : { value: null };
  try {
    const url = new URL(value);
    if ((url.protocol !== "https:" && url.protocol !== "http:") || value.length > 500) throw new Error();
  } catch {
    return { error: `${label} must be a full link starting with https://` };
  }
  return { value };
}

export function parseApplication(body: unknown): { ok: true; application: AffiliateApplication } | { ok: false; error: string } {
  const input = (body && typeof body === "object" ? body : {}) as Record<string, unknown>;

  const slug = validateSlug(input.slug);
  if (!slug.ok) return slug;

  const platform = AFFILIATE_PLATFORMS.find((value) => value === input.platform);
  if (!platform) return { ok: false, error: "Pick the platform you post on." };

  const audience = AUDIENCE_SIZES.find((value) => value === input.audience_size);
  if (!audience) return { ok: false, error: "Pick your audience size." };

  const country = isPayoutCountry(input.country) || input.country === OTHER_COUNTRY ? (input.country as string) : null;
  if (!country) return { ok: false, error: "Pick where you live." };

  const businessCountry = input.business_country ?? null;
  if (businessCountry !== null && !isPayoutCountry(businessCountry) && businessCountry !== OTHER_COUNTRY) {
    return { ok: false, error: "Pick the country of registration." };
  }

  const profile = parseUrl(input.profile_url, "Profile link", true);
  if ("error" in profile) return { ok: false, error: profile.error };
  const video = parseUrl(input.video_url, "Video link", false);
  if ("error" in video) return { ok: false, error: video.error };

  const plan = typeof input.promotion_plan === "string" ? input.promotion_plan.trim() : "";
  if (plan.length > 1000) return { ok: false, error: "Keep your plan under 1000 characters." };

  if (input.accept_terms !== true) {
    return { ok: false, error: "Please accept the program terms." };
  }

  return {
    ok: true,
    application: {
      slug: slug.slug,
      platform,
      profile_url: profile.value as string,
      audience_size: audience,
      video_url: video.value,
      promotion_plan: plan || null,
      country,
      business_country: businessCountry,
    },
  };
}

type ExistingApplication = { status: string; reviewed_at: Date | null } | null;

/** When the user may (re)apply, or null if they can't right now. */
export function applyAvailableAt(existing: ExistingApplication, now = new Date()): Date | null {
  if (!existing) return now;
  if (existing.status !== "declined") return null;
  const reviewedAt = existing.reviewed_at ?? now;
  return new Date(Math.max(now.getTime(), reviewedAt.getTime() + REAPPLY_AFTER_DAYS * 24 * 60 * 60 * 1000));
}

/** Use one server timestamp for both the form and the submission check. */
export function applicationEligibility(existing: ExistingApplication, now = new Date()) {
  const availableAt = applyAvailableAt(existing, now);
  return {
    can_apply: availableAt !== null && availableAt <= now,
    can_apply_at: availableAt?.toISOString() ?? null,
  };
}

export type CreatorOffer = {
  /** Null for a house code, which no creator owns. */
  affiliateUserId: string | null;
  code: string;
  promotionCodeId: string;
};

/** The approved affiliate (or house code) behind a ref/code, or null. */
export async function findCreatorOffer(prisma: PrismaClient, rawCode: string): Promise<CreatorOffer | null> {
  const slug = validateSlug(rawCode);
  if (!slug.ok) return null;
  const affiliate = await prisma.affiliate.findUnique({
    where: { slug: slug.slug },
    select: { user_id: true, status: true, stripe_promotion_code_id: true },
  });
  if (!affiliate) return findHouseOffer(slug.slug);
  if (affiliate.status !== "approved" || !affiliate.stripe_promotion_code_id) return null;
  return {
    affiliateUserId: affiliate.user_id,
    code: slug.slug.toUpperCase(),
    promotionCodeId: promotionCodeForAccount(affiliate.stripe_promotion_code_id),
  };
}

/**
 * The offer for a visitor with no billing account yet, as a new checkout would see it.
 * Public lookups have no user to route, so they use the account new checkouts open in;
 * malformed codes return before any Stripe work.
 */
export async function findCheckoutCreatorOffer(prisma: PrismaClient, rawCode: string): Promise<CreatorOffer | null> {
  if (!stripeAccountsEnabled() || !validateSlug(rawCode).ok) return findCreatorOffer(prisma, rawCode);
  const accountId = checkoutStripeAccountId();
  const client = await verifiedStripeClient(accountId);
  return runWithStripeAccount({ accountId, client }, () => findCreatorOffer(prisma, rawCode));
}

/**
 * A house code: an active Stripe promotion code on the creator coupon that no
 * creator owns, e.g. `PRODUCTHUNT` for a launch. It's created by hand in Stripe,
 * which also enforces its expiry and redemption limits.
 */
async function findHouseOffer(slug: string): Promise<CreatorOffer | null> {
  const code = slug.toUpperCase();
  const { data } = await getStripeClient().promotionCodes.list({ code, active: true, limit: 1 });
  const promotionCode = data[0];
  const coupon = promotionCode?.promotion.coupon;
  const couponId = typeof coupon === "string" ? coupon : coupon?.id;
  if (!promotionCode || couponId !== creatorCouponId()) return null;
  if (promotionCode.expires_at && promotionCode.expires_at * 1000 <= Date.now()) return null;
  return { affiliateUserId: null, code, promotionCodeId: promotionCode.id };
}

/** Gives Pro to a creator who isn't already paying; never touches a paid Stripe or App Store plan. */
export async function grantAffiliatePro(prisma: Pick<PrismaClient, "user">, userId: string) {
  await prisma.user.updateMany({
    where: {
      id: userId,
      OR: [
        { subscription_provider: AFFILIATE_PROVIDER },
        { subscription_status: { notIn: ["active", "trialing"] } },
      ],
    },
    data: { plan: "pro", subscription_status: "active", subscription_provider: AFFILIATE_PROVIDER },
  });
}

/**
 * When a paid Stripe or App Store plan ends, an approved creator falls back to
 * their free Pro instead of Free. Returns whether it was restored.
 */
export async function restoreAffiliateProIfApproved(prisma: Pick<PrismaClient, "user" | "affiliate">, userId: string) {
  const affiliate = await prisma.affiliate.findUnique({ where: { user_id: userId }, select: { status: true } });
  if (affiliate?.status !== "approved") return false;
  await grantAffiliatePro(prisma, userId);
  return true;
}

/** Best effort: an inactive code is never applied by our checkout anyway, this just frees it in Stripe. */
export async function deactivatePromotionCode(promotionCodeId: string) {
  try {
    await (await affiliateAdminStripeClient()).promotionCodes.update(promotionCodeId, { active: false });
  } catch (error) {
    console.error(`Failed to deactivate Stripe promotion code ${promotionCodeId}`, error);
  }
}

export async function revokeAffiliatePro(prisma: PrismaClient, userId: string) {
  await prisma.user.updateMany({
    where: { id: userId, subscription_provider: AFFILIATE_PROVIDER },
    data: { plan: "free", subscription_status: "inactive", subscription_provider: null },
  });
}

type AffiliateEmail =
  | { event: "applied"; slug: string; platform: string; profile_url: string; audience_size: string; video_url: string | null; promotion_plan: string | null; country: string }
  | { event: "approved"; slug: string; commission: boolean }
  | { event: "declined"; slug: string; decline_reason: string | null };

/** Fire-and-forget: a failed email must never fail the application or review. */
export function sendAffiliateEmail(userId: string, email: AffiliateEmail) {
  void fetchBackend("/account/affiliate-email", {
    method: "POST",
    userId,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(email),
    cache: "no-store",
  })
    .then(async (response) => {
      if (!response.ok) {
        console.error(`Affiliate ${email.event} email failed with ${response.status}: ${await response.text()}`);
      }
    })
    .catch((error) => console.error(`Affiliate ${email.event} email failed`, error));
}

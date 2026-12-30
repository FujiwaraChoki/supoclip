import { randomInt } from "node:crypto";
import type Stripe from "stripe";
import type { CustomPlan } from "@/generated/prisma";
import type { BillingPlanId } from "@/lib/billing-plans";
import {
  accountPortalConfiguration,
  stripeAccountContext,
  verifiedStripeClient,
} from "@/lib/stripe-accounts";
import { getPlanIdForStripePrice, getServerBillingPlan } from "@/server/billing-plans";
import { getPrismaClient } from "@/server/prisma";
import { getServerStripeClient } from "@/server/stripe";

/**
 * Custom plans: an admin offers one account Creator's features at its own monthly price and
 * minutes, and the person redeems the offer's code in Settings (docs/custom-plans.md).
 *
 * To the rest of the app a custom plan is Creator (`scale`). Only the allowance differs, in
 * `users.custom_minute_limit`, which the Stripe sync writes together with `plan`.
 */
export const CUSTOM_PLAN_ID = "scale" satisfies BillingPlanId;
export const INVALID_CUSTOM_PLAN_CODE = "invalid_custom_plan_code";

const MIN_PRICE_CENTS = 100;
const MAX_PRICE_CENTS = 10_000_00;
const MAX_MINUTES = 1_000_000;

/** What a subscription price pays for. `minutes` is null for the plan's standard allowance. */
export type Entitlement = { plan: BillingPlanId; minutes: number | null; customPlanId?: string };

/** What each price grants: the configured plans first, then the custom ones. Unknown prices are left out. */
export async function entitlementsForPrices(
  priceIds: Array<string | null | undefined>,
): Promise<Map<string, Entitlement>> {
  const found = new Map<string, Entitlement>();
  const unknown: string[] = [];
  for (const id of new Set(priceIds)) {
    if (!id) continue;
    const plan = getPlanIdForStripePrice(id);
    if (plan) found.set(id, { plan, minutes: null });
    else unknown.push(id);
  }
  if (unknown.length === 0) return found;
  // Revoked offers count too: whoever paid for one gets what they paid for.
  const custom = await getPrismaClient().customPlan.findMany({
    where: { stripe_price_id: { in: unknown } },
    select: { id: true, stripe_price_id: true, minute_limit: true },
  });
  for (const row of custom) {
    found.set(row.stripe_price_id!, { plan: CUSTOM_PLAN_ID, minutes: row.minute_limit, customPlanId: row.id });
  }
  return found;
}

export function parseCustomPlan(value: unknown): { priceCents: number; minutes: number } | null {
  const { priceCents, minutes } = (value ?? {}) as Record<string, unknown>;
  if (typeof priceCents !== "number" || !Number.isInteger(priceCents)) return null;
  if (typeof minutes !== "number" || !Number.isInteger(minutes)) return null;
  if (priceCents < MIN_PRICE_CENTS || priceCents > MAX_PRICE_CENTS) return null;
  if (minutes < 1 || minutes > MAX_MINUTES) return null;
  return { priceCents, minutes };
}

// No 0/O or 1/I/L: people type these from an email.
const CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ";

export function newCustomPlanCode(): string {
  const part = () => Array.from({ length: 4 }, () => CODE_ALPHABET[randomInt(CODE_ALPHABET.length)]).join("");
  return `SUPO-${part()}-${part()}`;
}

/** The open offer behind a typed code, only for the account it was made for. */
export async function findOpenCustomPlan(userId: string, code: string): Promise<CustomPlan | null> {
  return getPrismaClient().customPlan.findFirst({
    where: { user_id: userId, code: code.trim().toUpperCase(), redeemed_at: null, revoked_at: null },
  });
}

/** The offer's Stripe price in the current account, made on first use with Creator's tax settings. */
export async function customPlanPrice(stripe: Stripe, plan: CustomPlan): Promise<string> {
  const accountId = stripeAccountContext()?.accountId ?? null;
  if (plan.stripe_price_id && plan.stripe_account_id === accountId) return plan.stripe_price_id;

  const creatorPriceId = getServerBillingPlan(CUSTOM_PLAN_ID)?.priceIds.month;
  if (!creatorPriceId) throw new Error("Custom plans need the monthly Creator price to be configured");
  const creator = await stripe.prices.retrieve(creatorPriceId, { expand: ["product"] });
  const product = typeof creator.product === "string" || creator.product.deleted ? null : creator.product;
  const taxCode = typeof product?.tax_code === "string" ? product.tax_code : product?.tax_code?.id;

  const price = await stripe.prices.create(
    {
      currency: "usd",
      unit_amount: plan.price_cents,
      recurring: { interval: "month" },
      ...(creator.tax_behavior ? { tax_behavior: creator.tax_behavior } : {}),
      // Its own product: the name is what Checkout and invoices show, and the billing portal
      // refuses two monthly prices of one product.
      product_data: {
        name: `SupoClip Custom (${plan.minute_limit.toLocaleString("en-US")} minutes a month)`,
        ...(taxCode ? { tax_code: taxCode } : {}),
        metadata: { app: "supoclip" },
      },
      metadata: { app: "supoclip", custom_plan_id: plan.id, minute_limit: String(plan.minute_limit) },
    },
    { idempotencyKey: `custom-plan:${plan.id}:price` },
  );
  // Saved before anyone can pay, so the webhook always finds the plan behind the price.
  await getPrismaClient().customPlan.update({
    where: { id: plan.id },
    data: { stripe_price_id: price.id, stripe_account_id: accountId, stripe_portal_configuration_id: null },
  });
  return price.id;
}

/**
 * A billing portal configuration that can only confirm the move to this price; the shared one lists
 * the public plans. The period restarts today, so a full price buys a full month of minutes.
 */
export async function customPlanPortal(
  stripe: Stripe,
  plan: CustomPlan,
  priceId: string,
): Promise<{ configuration: string }> {
  const saved = await getPrismaClient().customPlan.findUniqueOrThrow({
    where: { id: plan.id },
    select: { stripe_portal_configuration_id: true },
  });
  if (saved.stripe_portal_configuration_id) return { configuration: saved.stripe_portal_configuration_id };

  const { product } = await stripe.prices.retrieve(priceId);
  const shared = accountPortalConfiguration().configuration;
  const profile = shared ? (await stripe.billingPortal.configurations.retrieve(shared)).business_profile : null;
  const configuration = await stripe.billingPortal.configurations.create(
    {
      business_profile: {
        ...(profile?.headline ? { headline: profile.headline } : {}),
        ...(profile?.privacy_policy_url ? { privacy_policy_url: profile.privacy_policy_url } : {}),
        ...(profile?.terms_of_service_url ? { terms_of_service_url: profile.terms_of_service_url } : {}),
      },
      features: {
        payment_method_update: { enabled: true },
        subscription_update: {
          enabled: true,
          default_allowed_updates: ["price"],
          proration_behavior: "always_invoice",
          billing_cycle_anchor: "now",
          products: [{ product: typeof product === "string" ? product : product.id, prices: [priceId] }],
        },
      },
      metadata: { app: "supoclip", custom_plan_id: plan.id },
    },
    { idempotencyKey: `custom-plan:${plan.id}:portal:${priceId}` },
  );
  await getPrismaClient().customPlan.update({
    where: { id: plan.id },
    data: { stripe_portal_configuration_id: configuration.id },
  });
  return { configuration: configuration.id };
}

/**
 * Make this Checkout the offer's only one. False when the offer was revoked, paid or opened in
 * another tab meanwhile; the new session is closed then. The one it replaces is closed too, so a
 * code can't be paid twice.
 */
export async function claimCustomPlanCheckout(
  stripe: Stripe,
  plan: CustomPlan,
  sessionId: string,
): Promise<boolean> {
  const { count } = await getPrismaClient().customPlan.updateMany({
    where: {
      id: plan.id,
      redeemed_at: null,
      revoked_at: null,
      stripe_checkout_session_id: plan.stripe_checkout_session_id,
    },
    data: { stripe_checkout_session_id: sessionId },
  });
  const previous = plan.stripe_checkout_session_id;
  if (count > 0 && (!previous || (await closeCheckout(stripe, previous)))) return true;
  await closeCheckout(stripe, sessionId);
  return false;
}

/** False when the checkout was already completed, so there is nothing left to close. */
async function closeCheckout(stripe: Stripe, sessionId: string): Promise<boolean> {
  let session: Stripe.Checkout.Session;
  try {
    session = await stripe.checkout.sessions.retrieve(sessionId);
  } catch (error) {
    // From before the customer moved to another Stripe account; the move closes the old account's checkouts.
    if ((error as { code?: string }).code === "resource_missing") return true;
    throw error;
  }
  if (session.status === "open") await stripe.checkout.sessions.expire(sessionId);
  return session.status !== "complete";
}

/** Marks the offer paid. Runs when its subscription is written to the account. */
export async function markCustomPlanRedeemed(customPlanId: string): Promise<void> {
  await getPrismaClient().customPlan.updateMany({
    where: { id: customPlanId, redeemed_at: null },
    data: { redeemed_at: new Date() },
  });
}

/** Withdraw an unpaid offer. False when there is no such open offer. Its Stripe checkout closes with it. */
export async function revokeCustomPlan(userId: string, id: string): Promise<boolean> {
  const db = getPrismaClient();
  const { count } = await db.customPlan.updateMany({
    where: { id, user_id: userId, redeemed_at: null, revoked_at: null },
    data: { revoked_at: new Date() },
  });
  if (count === 0) return false;
  // Read after the write: a checkout opened just before it is on the row, a later one is refused.
  const plan = await db.customPlan.findUniqueOrThrow({ where: { id } });
  if (!plan.stripe_price_id) return true;
  try {
    const stripe = plan.stripe_account_id
      ? await verifiedStripeClient(plan.stripe_account_id)
      : getServerStripeClient();
    if (plan.stripe_checkout_session_id) await closeCheckout(stripe, plan.stripe_checkout_session_id);
    await stripe.prices.update(plan.stripe_price_id, { active: false });
  } catch (error) {
    // The code is dead already; an open checkout runs out within the hour.
    console.error("Could not close a revoked custom plan in Stripe", error);
  }
  return true;
}

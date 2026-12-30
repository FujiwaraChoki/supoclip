"use client";

import type { BillingInterval, BillingPlanId } from "@/lib/billing-plans";
import { clearCreatorCode, getStoredCreatorCode } from "@/lib/creator-code";
import { track } from "@/lib/datafast";
import { EXISTING_SUBSCRIPTION_NEEDS_PAYMENT } from "@/lib/subscription-status";

async function requestCheckout(plan: BillingPlanId, interval: BillingInterval, code: string | null, returnTo?: string) {
  return postCheckout({ plan, interval, ...(code ? { code } : {}), ...(returnTo ? { return_to: returnTo } : {}) });
}

async function postCheckout(body: object) {
  const response = await fetch("/api/billing/checkout", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data: { url?: string; error?: string; code?: string } = await response.json().catch(() => ({}));
  return { response, data };
}

/**
 * Sends the user to Stripe for `plan`, billed every `interval`. New subscribers get Checkout; existing
 * subscribers get the portal's plan-change confirmation (see the checkout route).
 * A remembered creator code is applied; if it stopped being valid it is dropped
 * and checkout continues at the regular price.
 */
export async function startUpgrade(
  plan: BillingPlanId,
  source: string,
  interval: BillingInterval = "month",
  /** A path on this site that checkout returns to with `?billing=success|cancelled` (Settings by default). */
  returnTo?: string,
): Promise<void> {
  const code = getStoredCreatorCode();
  let { response, data } = await requestCheckout(plan, interval, code, returnTo);
  if (data.code === EXISTING_SUBSCRIPTION_NEEDS_PAYMENT) {
    const portal = await fetch("/api/billing/portal", { method: "POST" });
    const portalData: { url?: string; error?: string } = await portal.json().catch(() => ({}));
    if (!portal.ok || !portalData.url) {
      throw new Error(portalData.error || data.error || "We couldn't open checkout. Please try again.");
    }
    window.location.href = portalData.url;
    return;
  }
  // Must match INVALID_CREATOR_CODE in server/affiliates.ts (server-only module).
  if (code && data.code === "invalid_creator_code") {
    clearCreatorCode();
    ({ response, data } = await requestCheckout(plan, interval, null, returnTo));
  }
  if (!response.ok || !data.url) {
    throw new Error(data.error || "We couldn't open checkout. Please try again.");
  }
  track("upgrade_started", { plan, interval, source, ...(code ? { creator_code: code } : {}) });
  window.location.href = data.url;
}

/** Redeems a custom plan code: Stripe Checkout, or the plan change for someone who already subscribes. */
export async function startCustomPlan(code: string): Promise<void> {
  const { response, data } = await postCheckout({ custom_plan_code: code });
  // An empty message lets the field show its translated "not valid" text.
  if (data.code === "invalid_custom_plan_code") throw new Error("");
  if (!response.ok || !data.url) {
    throw new Error(data.error || "We couldn't open checkout. Please try again.");
  }
  track("custom_plan_redeemed");
  window.location.href = data.url;
}

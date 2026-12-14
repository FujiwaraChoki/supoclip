import crypto from "node:crypto";
import { restoreAffiliateProIfApproved } from "@/server/affiliates";
import { NextResponse } from "next/server";
import { buildBackendAuthHeaders } from "@/lib/backend-auth";
import { WebhookAnalytics, intervalFromPeriod } from "@/server/analytics";
import { fetchBackend } from "@/server/backend-api";
import { getPrismaClient } from "@/server/prisma";

type SubscriptionEmailEvent = "subscribed" | "unsubscribed";
type BillingPlan = "pro" | "scale";

type RevenueCatWebhookBody = {
  event?: RevenueCatEvent;
  api_version?: string;
};

type RevenueCatEvent = {
  id?: string;
  type?: string;
  app_user_id?: string;
  aliases?: unknown;
  product_id?: string | null;
  period_type?: string | null;
  purchased_at_ms?: number | string | null;
  expiration_at_ms?: number | string | null;
  grace_period_expiration_at_ms?: number | string | null;
  transferred_from?: unknown;
  transferred_to?: unknown;
  cancel_reason?: string | null;
  expiration_reason?: string | null;
  event_timestamp_ms?: number | string | null;
};

const DEFAULT_PRODUCT_IDS: Record<BillingPlan, string[]> = {
  pro: ["com.samihindi.supoclip.pro.monthly", "com.samihindi.supoclip.pro.annual"],
  scale: ["com.samihindi.supoclip.scale.monthly", "com.samihindi.supoclip.scale.annual"],
};
// PRODUCT_CHANGE is intentionally excluded: it announces a pending plan switch
// (App Store downgrades apply at the next renewal), and the effective change
// arrives as a RENEWAL/INITIAL_PURCHASE carrying the new product_id.
const GRANT_EVENTS = new Set([
  "INITIAL_PURCHASE",
  "RENEWAL",
  "UNCANCELLATION",
]);
// Refund and developer revocations end Apple access immediately instead of at the original period end.
const IMMEDIATE_REVOKE_REASONS = new Set([
  "CUSTOMER_SUPPORT",
  "DEVELOPER_INITIATED",
]);
const ANONYMOUS_PREFIX = "$RCAnonymousID:";

function parseProductIds(value: string | undefined): string[] {
  if (!value) {
    return [];
  }
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function getProductPlan(productId: string | null | undefined): BillingPlan | null {
  if (!productId) {
    return null;
  }

  const productIds: Record<BillingPlan, string[]> = {
    pro: [
      ...DEFAULT_PRODUCT_IDS.pro,
      ...parseProductIds(process.env.REVENUECAT_PRO_PRODUCT_IDS),
    ],
    scale: [
      ...DEFAULT_PRODUCT_IDS.scale,
      ...parseProductIds(process.env.REVENUECAT_SCALE_PRODUCT_IDS),
    ],
  };

  if (productIds.pro.includes(productId)) {
    return "pro";
  }
  if (productIds.scale.includes(productId)) {
    return "scale";
  }
  return null;
}

/** Product ids end in `.monthly` / `.annual`; otherwise the purchased period decides. */
function appleInterval(event: RevenueCatEvent): "month" | "year" | null {
  const productId = event.product_id?.toLowerCase() ?? "";
  if (/(annual|yearly|year)$/.test(productId)) return "year";
  if (/(monthly|month)$/.test(productId)) return "month";
  const start = toDate(event.purchased_at_ms)?.getTime();
  const end = toDate(event.expiration_at_ms)?.getTime();
  return intervalFromPeriod(start === undefined ? null : start / 1000, end === undefined ? null : end / 1000);
}

/** RevenueCat's own enum (UNSUBSCRIBE, BILLING_ERROR, ...); anything else is dropped. */
function cancelReason(value: unknown): string | null {
  return typeof value === "string" && /^[A-Z_]{1,40}$/.test(value) ? value : null;
}

function toDate(ms: number | string | null | undefined): Date | null {
  if (ms === null || ms === undefined || ms === "") {
    return null;
  }

  const numericValue = typeof ms === "number" ? ms : Number(ms);
  if (!Number.isFinite(numericValue)) {
    return null;
  }

  return new Date(numericValue);
}

function constantTimeEqual(actual: string | null, expected: string): boolean {
  const actualBuffer = Buffer.from(actual || "");
  const expectedBuffer = Buffer.from(expected);
  const length = Math.max(actualBuffer.length, expectedBuffer.length);
  const actualPadded = Buffer.alloc(length);
  const expectedPadded = Buffer.alloc(length);

  actualBuffer.copy(actualPadded);
  expectedBuffer.copy(expectedPadded);

  return (
    crypto.timingSafeEqual(actualPadded, expectedPadded) &&
    actualBuffer.length === expectedBuffer.length
  );
}

function normalizeStringArray(value: unknown): string[] {
  if (typeof value === "string") {
    return [value];
  }
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter((item): item is string => typeof item === "string");
}

function isAnonymousUserId(userId: string): boolean {
  return userId.startsWith(ANONYMOUS_PREFIX);
}

async function resolveUserId(
  appUserId: string | null | undefined,
  aliases: unknown
): Promise<string | null> {
  if (!appUserId) {
    return null;
  }

  const candidates = isAnonymousUserId(appUserId)
    ? normalizeStringArray(aliases).filter((alias) => !isAnonymousUserId(alias))
    : [appUserId];

  for (const candidate of candidates) {
    const user = await getPrismaClient().user.findUnique({
      where: { id: candidate },
      select: { id: true },
    });
    if (user?.id) {
      return user.id;
    }
  }

  return null;
}

async function sendBackendSubscriptionEmail(userId: string, event: SubscriptionEmailEvent) {
  const response = await fetchBackend("/billing/subscription-email", {
    method: "POST",
    userId,
    extraHeaders: {
      ...buildBackendAuthHeaders(userId),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ event }),
    cache: "no-store",
  });

  if (!response.ok) {
    const detail = await response.text();
    throw new Error(
      `Backend subscription email failed with ${response.status}: ${detail || "unknown error"}`
    );
  }
}

async function sendSubscriptionEmailBestEffort(
  userId: string,
  event: SubscriptionEmailEvent
) {
  try {
    await sendBackendSubscriptionEmail(userId, event);
  } catch (error) {
    console.error("Subscription email side effect failed", {
      userId,
      event,
      error,
    });
  }
}

// Grants intentionally apply even over an active Stripe subscription: a
// completed Apple purchase must confer the plan that was paid for. Checkout
// and portal routes return 409 for Apple-managed users, so dual-provider
// overlap is limited to restore edge cases resolved in the user's favor.
async function grantAppleSubscription(userId: string, event: RevenueCatEvent) {
  const plan = getProductPlan(event.product_id);
  if (!plan) {
    console.warn("RevenueCat event has no mapped product", {
      eventId: event.id,
      productId: event.product_id,
    });
    return;
  }

  const isTrial = event.period_type === "TRIAL";
  const expiration = toDate(event.expiration_at_ms);
  await getPrismaClient().user.update({
    where: { id: userId },
    data: {
      plan,
      subscription_status: isTrial ? "trialing" : "active",
      subscription_provider: "apple",
      billing_period_start: toDate(event.purchased_at_ms),
      billing_period_end: expiration,
      trial_ends_at: isTrial ? expiration : null,
      // Any scheduled cancellation belonged to the Stripe subscription Apple replaces.
      subscription_cancel_at: null,
    },
  });

  await sendSubscriptionEmailBestEffort(userId, "subscribed");
}

/** "creator_pro" when an approved creator went back to their free Pro. */
async function downgradeAppleSubscription(
  userId: string,
  options: {
    eventExpiration?: Date | null;
    refundedPeriodStart?: Date | null;
  } = {},
): Promise<"unchanged" | "downgraded" | "creator_pro"> {
  // Normal EXPIRATION: a retried/out-of-order event must not revoke a newer RENEWAL.
  // Refund/revocation: Apple moves expiration_at_ms backwards to the refund time, so
  // compare billing_period_start against the refunded period's purchased_at_ms instead.
  const stalenessFilter = options.refundedPeriodStart
    ? {
        OR: [
          { billing_period_start: null },
          { billing_period_start: { lte: options.refundedPeriodStart } },
        ],
      }
    : options.eventExpiration
      ? {
          OR: [
            { billing_period_end: null },
            { billing_period_end: { lte: options.eventExpiration } },
          ],
        }
      : {};
  const result = await getPrismaClient().user.updateMany({
    where: {
      id: userId,
      subscription_provider: "apple",
      ...stalenessFilter,
    },
    data: {
      plan: "free",
      subscription_status: "inactive",
      subscription_provider: null,
      billing_period_start: null,
      billing_period_end: null,
      trial_ends_at: null,
      subscription_cancel_at: null,
      // Grandfathered 1080p ends with the subscription it was granted for.
      legacy_hd: false,
    },
  });

  if (result.count > 0) {
    if (await restoreAffiliateProIfApproved(getPrismaClient(), userId)) return "creator_pro";
    await sendSubscriptionEmailBestEffort(userId, "unsubscribed");
    return "downgraded";
  }
  return "unchanged";
}

async function handleBillingIssue(userId: string, event: RevenueCatEvent) {
  const gracePeriodEnd = toDate(event.grace_period_expiration_at_ms);
  if (gracePeriodEnd && gracePeriodEnd.getTime() > Date.now()) {
    await getPrismaClient().user.updateMany({
      where: {
        id: userId,
        subscription_provider: "apple",
      },
      data: {
        billing_period_end: gracePeriodEnd,
      },
    });
    return;
  }

  await getPrismaClient().user.updateMany({
    where: {
      id: userId,
      subscription_provider: "apple",
    },
    data: {
      subscription_status: "past_due",
    },
  });
}

async function resolveTransferUsers(value: unknown): Promise<string[]> {
  const resolvedUsers: string[] = [];
  for (const appUserId of normalizeStringArray(value)) {
    const userId = await resolveUserId(appUserId, []);
    if (userId) {
      resolvedUsers.push(userId);
    }
  }
  return resolvedUsers;
}

async function handleTransfer(event: RevenueCatEvent) {
  const transferredTo = await resolveTransferUsers(event.transferred_to);
  const transferredFrom = await resolveTransferUsers(event.transferred_from);

  if (transferredTo.length === 0 || transferredFrom.length === 0) {
    console.warn("RevenueCat transfer event did not resolve both sides", {
      eventId: event.id,
    });
    return;
  }

  for (const userId of transferredTo) {
    await grantAppleSubscription(userId, event);
  }
  for (const userId of transferredFrom) {
    await downgradeAppleSubscription(userId);
  }
}

async function handleRevenueCatEvent(event: RevenueCatEvent, analytics: WebhookAnalytics) {
  if (event.type === "TRANSFER") {
    await handleTransfer(event);
    return;
  }

  const userId = await resolveUserId(event.app_user_id, event.aliases);
  if (!userId) {
    console.warn("RevenueCat event did not resolve to a user", {
      eventId: event.id,
      appUserId: event.app_user_id,
    });
    return;
  }

  const plan = getProductPlan(event.product_id);
  const interval = appleInterval(event);

  if (GRANT_EVENTS.has(event.type || "")) {
    await grantAppleSubscription(userId, event);
    if (plan && event.type === "INITIAL_PURCHASE") {
      const trial = event.period_type === "TRIAL";
      analytics.add({
        event: "subscription_started",
        distinctId: userId,
        properties: { plan, interval, provider: "apple", trial },
        set: { plan, subscription_status: trial ? "trialing" : "active" },
      });
    } else if (plan && event.type === "RENEWAL") {
      analytics.add({
        event: "subscription_renewed",
        distinctId: userId,
        properties: { plan, interval, provider: "apple" },
        set: { plan, subscription_status: "active" },
      });
    }
    return;
  }

  if (event.type === "CANCELLATION") {
    const reason = cancelReason(event.cancel_reason);
    if (reason && IMMEDIATE_REVOKE_REASONS.has(reason)) {
      const outcome = await downgradeAppleSubscription(userId, {
        refundedPeriodStart: toDate(event.purchased_at_ms),
      });
      if (outcome !== "unchanged") {
        analytics.add({
          event: "subscription_canceled",
          distinctId: userId,
          properties: { plan, interval, provider: "apple", kept_creator_pro: outcome === "creator_pro" },
          set: outcome === "creator_pro"
            ? { plan: "pro", subscription_status: "active" }
            : { plan: "free", subscription_status: "inactive" },
        });
      }
      return;
    }
    // Auto-renew turned off: access lasts until EXPIRATION.
    analytics.add({
      event: "subscription_cancel_scheduled",
      distinctId: userId,
      properties: { plan, interval, provider: "apple", reason },
    });
    return;
  }

  if (event.type === "EXPIRATION") {
    const reason = cancelReason(event.expiration_reason) ?? cancelReason(event.cancel_reason);
    const isImmediateRevoke = Boolean(reason && IMMEDIATE_REVOKE_REASONS.has(reason));
    const outcome = await downgradeAppleSubscription(
      userId,
      isImmediateRevoke
        ? { refundedPeriodStart: toDate(event.purchased_at_ms) }
        : { eventExpiration: toDate(event.expiration_at_ms) },
    );
    if (outcome !== "unchanged") {
      analytics.add({
        event: "subscription_canceled",
        distinctId: userId,
        properties: { plan, interval, provider: "apple", kept_creator_pro: outcome === "creator_pro" },
        set: outcome === "creator_pro"
          ? { plan: "pro", subscription_status: "active" }
          : { plan: "free", subscription_status: "inactive" },
      });
    }
    return;
  }

  if (event.type === "BILLING_ISSUE") {
    await handleBillingIssue(userId, event);
  }
}

export async function POST(request: Request) {
  const expectedAuthHeader = process.env.REVENUECAT_WEBHOOK_AUTH_HEADER;
  if (!expectedAuthHeader) {
    return NextResponse.json(
      { error: "RevenueCat webhook auth header is not configured" },
      { status: 503 }
    );
  }

  if (!constantTimeEqual(request.headers.get("authorization"), expectedAuthHeader)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: RevenueCatWebhookBody;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 });
  }

  const event = body.event;
  if (!event?.id || !event.type) {
    return NextResponse.json({ error: "Invalid RevenueCat event" }, { status: 400 });
  }

  try {
    await getPrismaClient().revenueCatWebhookEvent.create({
      data: {
        id: event.id,
        type: event.type,
      },
    });
  } catch (error) {
    const knownError = error as { code?: string };
    if (knownError.code === "P2002") {
      return NextResponse.json({ ok: true });
    }
    throw error;
  }

  const eventTime = toDate(event.event_timestamp_ms);
  const analytics = new WebhookAnalytics(
    `revenuecat:${event.id}`,
    eventTime && !Number.isNaN(eventTime.getTime()) ? eventTime : undefined,
  );

  try {
    await handleRevenueCatEvent(event, analytics);
  } catch (error) {
    await getPrismaClient()
      .revenueCatWebhookEvent.delete({ where: { id: event.id } })
      .catch(() => {});
    console.error("RevenueCat webhook handler failed", { eventId: event.id, error });
    return NextResponse.json({ error: "RevenueCat webhook handler failed" }, { status: 500 });
  }

  // Only after the handler succeeded, so a delivery that RevenueCat retries is counted once.
  await analytics.flush();
  return NextResponse.json({ ok: true });
}

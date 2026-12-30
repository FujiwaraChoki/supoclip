import { guardedBillingUpdate } from "@/server/stripe-migration-store";
import { withUserBillingAccount } from "@/server/stripe-account-routing";
import { stripeAccountsEnabled } from "@/lib/stripe-accounts";
import { isGrandfatheredProPrice } from "@/server/billing-plans";
import { entitlementsForPrices, markCustomPlanRedeemed, type Entitlement } from "@/server/custom-plans";
import { getPrismaClient } from "@/server/prisma";
import { getServerStripeClient } from "@/server/stripe";
import type { BillingPlanId } from "@/lib/billing-plans";
import Stripe from "stripe";

// past_due stays entitled: Stripe is still retrying the invoice. unpaid and
// incomplete are not — retries are over, or the first invoice was never paid.
const ENTITLED_SUBSCRIPTION_STATUSES = new Set(["active", "trialing", "past_due"]);

// An upgrade invoice that is still open, or a subscription that is not in good
// standing, must not unlock a higher tier. The tier already paid for stays.
const UPGRADE_BLOCKING_SUBSCRIPTION_STATUSES = new Set([
  "incomplete",
  "incomplete_expired",
  "past_due",
  "unpaid",
  "canceled",
]);

type PaidPlan = BillingPlanId;

function toDate(unixSeconds: number | null | undefined): Date | null {
  if (!unixSeconds) {
    return null;
  }
  return new Date(unixSeconds * 1000);
}

function planRank(plan: string | null | undefined): number {
  if (plan === "scale") return 2;
  if (plan === "pro") return 1;
  return 0;
}

function asPaidPlan(plan: string | null | undefined): PaidPlan | null {
  if (plan === "pro" || plan === "scale") return plan;
  return null;
}

/** Whether `next` is worth more than `current`. Any custom plan outranks standard Creator, whatever its minutes. */
function outranks(next: Entitlement, current: Entitlement | null): boolean {
  if (!current) return true;
  const byPlan = planRank(next.plan) - planRank(current.plan);
  if (byPlan !== 0) return byPlan > 0;
  return next.minutes !== null && (current.minutes === null || next.minutes > current.minutes);
}

function highest(entitlements: Array<Entitlement | undefined>): Entitlement | null {
  let best: Entitlement | null = null;
  for (const entitlement of entitlements) {
    if (entitlement && outranks(entitlement, best)) best = entitlement;
  }
  return best;
}

/** What the account has now. */
function currentEntitlement(user: { plan: string; custom_minute_limit?: number | null }): Entitlement | null {
  const plan = asPaidPlan(user.plan);
  return plan && { plan, minutes: plan === "scale" ? user.custom_minute_limit ?? null : null };
}

export async function getPaidSubscriptionPlan(subscription: Stripe.Subscription): Promise<PaidPlan | null> {
  if (!ENTITLED_SUBSCRIPTION_STATUSES.has(subscription.status)) {
    return null;
  }

  return (await priceEntitlement(subscription))?.plan ?? null;
}

function priceIdOf(price: string | Stripe.Price | null | undefined): string | null {
  if (!price) return null;
  return typeof price === "string" ? price : price.id;
}

/** What the subscription's item prices grant, ignoring subscription status. */
async function priceEntitlement(subscription: Stripe.Subscription): Promise<Entitlement | null> {
  const priceIds = [
    ...(subscription.items?.data ?? []),
    ...(subscription.pending_update?.subscription_items ?? []),
  ].map((item) => item.price?.id);
  const entitlements = await entitlementsForPrices(priceIds);
  return highest(priceIds.map((id) => entitlements.get(id ?? "")));
}

function getSubscriptionPeriod(subscription: Stripe.Subscription): {
  currentPeriodStart: number | null;
  currentPeriodEnd: number | null;
} {
  const starts = subscription.items.data
    .map((item) => item.current_period_start)
    .filter((value): value is number => typeof value === "number");
  const ends = subscription.items.data
    .map((item) => item.current_period_end)
    .filter((value): value is number => typeof value === "number");

  return {
    currentPeriodStart: starts.length > 0 ? Math.min(...starts) : null,
    currentPeriodEnd: ends.length > 0 ? Math.max(...ends) : null,
  };
}

function customerIdOf(
  customer: string | { id: string } | null | undefined,
): string | null {
  if (!customer) return null;
  return typeof customer === "string" ? customer : customer.id;
}

type SubscriptionWriteOptions = {
  /** Persist this instead of what the subscription's price grants. */
  entitlementOverride?: Entitlement | "free";
  /** Only update a row still on this plan and allowance, so a paid grant cannot be overwritten. */
  onlyIf?: { plan: string; custom_minute_limit?: number | null };
  /** Unpaid upgrades must not take over an App Store or affiliate entitlement. */
  restrictToStripeProvider?: boolean;
  statusOverride?: string;
  pendingPlan?: PaidPlan | null;
  pendingPlanInvoiceId?: string | null;
  /** Leave the paid billing window alone until the upgrade invoice is paid. */
  preserveBillingPeriod?: boolean;
};

export async function upsertSubscriptionState(
  subscription: Stripe.Subscription,
  options?: SubscriptionWriteOptions,
) {
  const priced = await priceEntitlement(subscription);
  if (stripeAccountsEnabled() && !priced) return;
  const customerId = customerIdOf(subscription.customer);
  if (!customerId) return;

  const subscriptionId = subscription.id;
  const status = options?.statusOverride ?? subscription.status;
  const { currentPeriodStart, currentPeriodEnd } = getSubscriptionPeriod(subscription);
  // Portal cancellations set cancel_at_period_end (and usually cancel_at too).
  const cancelAt =
    subscription.cancel_at ?? (subscription.cancel_at_period_end ? currentPeriodEnd : null);

  const granted =
    options?.entitlementOverride === "free"
      ? null
      : options?.entitlementOverride ??
        (ENTITLED_SUBSCRIPTION_STATUSES.has(subscription.status) ? priced : null);
  const plan = granted?.plan ?? "free";
  // Subscribers still on the pre-2026-10 Pro price keep 1080p, even if they
  // were past due when the flag was backfilled.
  const onGrandfatheredPrice =
    plan === "pro" && subscription.items.data.some((item) => isGrandfatheredProPrice(item.price?.id));

  // A non-paid Stripe state must not clobber an entitlement owned by the App
  // Store; only a paid Stripe grant may take over from an Apple subscription.
  const writingPaidGrant = plan === "pro" || plan === "scale";
  const providerFilter =
    options?.restrictToStripeProvider || !writingPaidGrant
      ? { OR: [{ subscription_provider: "stripe" }, { subscription_provider: null }] }
      : {};

  const { count } = await guardedBillingUpdate(customerId, subscription.id, {
      stripe_customer_id: customerId,
      ...options?.onlyIf,
      ...providerFilter,
    }, {
      plan,
      custom_minute_limit: granted?.minutes ?? null,
      subscription_status: status,
      subscription_provider: "stripe",
      stripe_subscription_id: subscriptionId,
      ...(options?.preserveBillingPeriod
        ? {}
        : {
            billing_period_start: toDate(currentPeriodStart),
            billing_period_end: toDate(currentPeriodEnd),
          }),
      trial_ends_at: toDate(subscription.trial_end),
      subscription_cancel_at: toDate(cancelAt),
      pending_plan: options?.pendingPlan ?? null,
      pending_plan_invoice_id: options?.pendingPlanInvoiceId ?? null,
      // Grandfathered 1080p ends once the subscription is cancelled; a failed
      // payment (past_due/unpaid) keeps it so recovering customers retain it.
      ...(onGrandfatheredPrice
        ? { legacy_hd: true }
        : status === "canceled" || status === "incomplete_expired"
          ? { legacy_hd: false }
          : {}),
    });
  if (count > 0 && granted?.customPlanId) await markCustomPlanRedeemed(granted.customPlanId);
}

/**
 * Status to store while a higher tier is waiting on payment.
 * `unpaid` and `canceled` would drop access in billing even if `plan` stays
 * on the tier already paid for, so those stay `past_due` (access continues,
 * and the billing screen still asks for a payment update).
 */
function statusWhileUpgradeUnpaid(
  incoming: string,
  previous: string | null | undefined,
  keptPlan: PaidPlan | "free",
): string {
  if (keptPlan === "free") return incoming;
  if (incoming === "active" || incoming === "trialing" || incoming === "past_due") return incoming;
  if (previous === "trialing") return "trialing";
  return "past_due";
}

/** Paid, or nothing left to collect. Void and uncollectible invoices are not. */
function invoiceSettlesUpgrade(invoice: Stripe.Invoice | null | undefined): boolean {
  if (!invoice) return false;
  if (invoice.status === "void" || invoice.status === "uncollectible") return false;
  if (invoice.status === "paid") return true;
  return invoice.amount_due === 0;
}

async function resolveLatestInvoice(subscription: Stripe.Subscription): Promise<Stripe.Invoice | null> {
  const latest = subscription.latest_invoice;
  if (!latest) return null;
  if (typeof latest !== "string") return latest;
  return getServerStripeClient().invoices.retrieve(latest);
}

function invoiceIdOf(invoice: Stripe.Invoice | string | null | undefined): string | null {
  if (!invoice) return null;
  return typeof invoice === "string" ? invoice : invoice.id;
}

/**
 * `customer.subscription.updated`. Downgrades and same-tier changes are written
 * immediately. A higher tier is written only when its latest invoice is paid
 * (or amount_due is 0) and the subscription is active or trialing. Otherwise
 * the previous paid tier stays, and the unpaid tier is stored as pending.
 */
export async function syncSubscriptionUpdate(subscription: Stripe.Subscription) {
  const prisma = getPrismaClient();
  const customerId = customerIdOf(subscription.customer);
  if (!customerId) {
    await upsertSubscriptionState(subscription);
    return;
  }

  const user = await prisma.user.findFirst({
    where: { stripe_customer_id: customerId },
    select: {
      plan: true,
      custom_minute_limit: true,
      subscription_status: true,
      subscription_provider: true,
    },
  });

  // No linked user yet (checkout links the customer before the first paid
  // event). Apply the subscription as-is; checkout.session.completed does too.
  if (!user) {
    await upsertSubscriptionState(subscription);
    return;
  }

  // Terminal checkout attempts have no collectible upgrade. Clear any pending
  // invoice without asking Stripe to resolve an expired invoice.
  if (user.plan === "free" && (subscription.status === "incomplete_expired" || subscription.status === "canceled")) {
    await upsertSubscriptionState(subscription, { entitlementOverride: "free", onlyIf: { plan: "free" } });
    return;
  }
  const target = await priceEntitlement(subscription);
  const current = currentEntitlement(user);

  if (!target || !outranks(target, current)) {
    await upsertSubscriptionState(subscription);
    return;
  }

  // App Store and affiliate Pro stay put until the upgrade invoice is paid.
  // invoice.paid grants the higher tier and switches the provider then.
  if (user.subscription_provider === "apple" || user.subscription_provider === "affiliate") {
    const invoice = await resolveLatestInvoice(subscription);
    if (
      invoiceSettlesUpgrade(invoice) &&
      !UPGRADE_BLOCKING_SUBSCRIPTION_STATUSES.has(subscription.status)
    ) {
      await upsertSubscriptionState(subscription, { entitlementOverride: target });
    }
    return;
  }

  const invoice = await resolveLatestInvoice(subscription);
  const blockedBySubscription = UPGRADE_BLOCKING_SUBSCRIPTION_STATUSES.has(subscription.status);
  const blockedByInvoice = !invoiceSettlesUpgrade(invoice);

  if (!blockedBySubscription && !blockedByInvoice) {
    await upsertSubscriptionState(subscription, { entitlementOverride: target });
    return;
  }

  const kept = current ?? "free";
  await upsertSubscriptionState(subscription, {
    entitlementOverride: kept,
    onlyIf: { plan: user.plan, custom_minute_limit: user.custom_minute_limit },
    restrictToStripeProvider: true,
    preserveBillingPeriod: true,
    statusOverride: statusWhileUpgradeUnpaid(subscription.status, user.subscription_status, current?.plan ?? "free"),
    pendingPlan: target.plan,
    pendingPlanInvoiceId: invoiceIdOf(invoice) ?? invoiceIdOf(subscription.latest_invoice),
  });
}

function priceIdFromInvoiceLine(line: Stripe.InvoiceLineItem): string | null {
  const priced = line.pricing?.price_details?.price;
  const fromPricing = priceIdOf(priced);
  if (fromPricing) return fromPricing;
  // Webhook endpoints still on an older API version send `price` on the line.
  const legacy = (line as Stripe.InvoiceLineItem & { price?: string | Stripe.Price | null }).price;
  return priceIdOf(legacy);
}

/** Highest entitlement on a non-credit line. Proration credits (negative amounts) are the old price. */
async function highestOnInvoice(invoice: Stripe.Invoice): Promise<Entitlement | null> {
  const priceIds = (invoice.lines?.data ?? [])
    .filter((line) => !(typeof line.amount === "number" && line.amount < 0))
    .map(priceIdFromInvoiceLine);
  const entitlements = await entitlementsForPrices(priceIds);
  return highest(priceIds.map((id) => entitlements.get(id ?? "")));
}

function invoiceSubscriptionId(invoice: Stripe.Invoice): string | null {
  const parentSub = invoice.parent?.subscription_details?.subscription;
  if (typeof parentSub === "string") return parentSub;
  if (parentSub && typeof parentSub === "object" && "id" in parentSub) return parentSub.id;

  const legacy = (invoice as Stripe.Invoice & { subscription?: string | Stripe.Subscription | null }).subscription;
  if (typeof legacy === "string") return legacy;
  if (legacy && typeof legacy === "object") return legacy.id;

  for (const line of invoice.lines?.data ?? []) {
    if (typeof line.subscription === "string") return line.subscription;
    if (line.subscription && typeof line.subscription === "object") return line.subscription.id;
  }
  return null;
}

function plansStrictlyBelow(plan: PaidPlan): string[] {
  return plan === "scale" ? ["free", "pro"] : ["free"];
}

/**
 * `invoice.paid` and `invoice.payment_succeeded`. Grants a pending higher tier,
 * or the tier on the invoice when that event arrives before subscription.updated.
 * Applying the same invoice twice does not change a plan that is already granted.
 */
export async function applyPaidUpgradeInvoice(invoice: Stripe.Invoice) {
  if (!invoiceSettlesUpgrade(invoice)) return;

  const prisma = getPrismaClient();
  const customerId = customerIdOf(invoice.customer);
  if (!customerId || !invoice.id) return;

  const user = await prisma.user.findFirst({
    where: { stripe_customer_id: customerId },
    select: {
      plan: true,
      pending_plan: true,
      pending_plan_invoice_id: true,
      subscription_provider: true,
    },
  });
  if (!user || user.subscription_provider === "apple") return;

  const paidFor = await highestOnInvoice(invoice);
  const subscriptionId = invoiceSubscriptionId(invoice);
  const pendingPlan = asPaidPlan(user.pending_plan);
  // Only the invoice that subscription.updated stored may grant a pending tier
  // when the invoice lines themselves do not name that price. A different paid
  // invoice (a renewal of the current tier) must not.
  const pendingMatchesInvoice =
    pendingPlan !== null && user.pending_plan_invoice_id === invoice.id;

  // A custom plan is on the same tier as Creator, so the tier rules below can't place it. The live
  // subscription can, and a late payment can't bring back a custom plan the customer has since left.
  const customPending = pendingMatchesInvoice && pendingPlan === user.plan;
  if (subscriptionId && (paidFor?.customPlanId || customPending)) {
    await syncSubscriptionUpdate(await getServerStripeClient().subscriptions.retrieve(subscriptionId));
    return;
  }

  const invoicePlan = paidFor?.plan ?? null;
  let grant: PaidPlan | null = null;
  if (invoicePlan && planRank(invoicePlan) > planRank(user.plan)) {
    grant = invoicePlan;
  } else if (pendingMatchesInvoice && pendingPlan && planRank(pendingPlan) > planRank(user.plan)) {
    grant = pendingPlan;
  }

  if (!grant) {
    if (user.pending_plan_invoice_id === invoice.id) {
      await guardedBillingUpdate(customerId, invoiceSubscriptionId(invoice) || "", { stripe_customer_id: customerId, pending_plan_invoice_id: invoice.id }, { pending_plan: null, pending_plan_invoice_id: null });
    }
    return;
  }

  await guardedBillingUpdate(customerId, invoiceSubscriptionId(invoice) || "", {
      stripe_customer_id: customerId,
      plan: { in: plansStrictlyBelow(grant) },
      OR: [
        { subscription_provider: "stripe" },
        { subscription_provider: null },
        { subscription_provider: "affiliate" },
      ],
    }, {
      plan: grant,
      custom_minute_limit: null,
      pending_plan: null,
      pending_plan_invoice_id: null,
      subscription_provider: "stripe",
      subscription_status: "active",
      ...(subscriptionId ? { stripe_subscription_id: subscriptionId } : {}),
    });
}

/**
 * `invoice.payment_failed`. Records the unpaid higher tier and leaves the plan
 * the customer already paid for in place. A later paid event can still grant it.
 */
export async function noteUpgradePaymentFailed(invoice: Stripe.Invoice) {
  if (invoice.status === "void") return;

  const prisma = getPrismaClient();
  const customerId = customerIdOf(invoice.customer);
  if (!customerId || !invoice.id) return;

  const user = await prisma.user.findFirst({
    where: { stripe_customer_id: customerId },
    select: {
      plan: true,
      custom_minute_limit: true,
      pending_plan: true,
      pending_plan_invoice_id: true,
      subscription_provider: true,
    },
  });
  if (!user || user.subscription_provider === "apple" || user.subscription_provider === "affiliate") {
    return;
  }

  const billedFor = await highestOnInvoice(invoice);
  const pendingPlan = asPaidPlan(user.pending_plan);
  const failedUpgrade =
    billedFor && outranks(billedFor, currentEntitlement(user))
      ? billedFor.plan
      : user.pending_plan_invoice_id === invoice.id && planRank(pendingPlan) > planRank(user.plan)
        ? pendingPlan
        : null;

  // Already on this plan (or a higher one): a failed charge must not revoke it.
  if (!failedUpgrade) return;

  await guardedBillingUpdate(customerId, invoiceSubscriptionId(invoice) || "", {
      stripe_customer_id: customerId,
      plan: user.plan,
      OR: [{ subscription_provider: "stripe" }, { subscription_provider: null }],
    }, {
      pending_plan: failedUpgrade,
      pending_plan_invoice_id: invoice.id,
    });
}

/**
 * Rows written before past_due kept its plan still say `free`. The next
 * subscription webhook would fix them; this applies the same sync on read so
 * a customer already inside the retry window is not stuck on Free.
 * Returns true when the stored subscription was rewritten and the caller
 * should reload billing.
 */
export async function restorePastDueEntitlement(userId: string): Promise<boolean> {
  if (!stripeAccountsEnabled()) return restorePastDueEntitlementInAccount(userId);
  const migration = await getPrismaClient().stripeAccountMigration.findUnique({ where: { user_id: userId } });
  if (migration && !["destination_active", "prepared", "rollback_verified", "cancelled"].includes(migration.stage)) return false;
  return withUserBillingAccount(userId, "recovery", () => restorePastDueEntitlementInAccount(userId));
}

async function restorePastDueEntitlementInAccount(userId: string): Promise<boolean> {
  const prisma = getPrismaClient();
  const user = await prisma.user.findUnique({
    where: { id: userId },
    select: {
      plan: true,
      subscription_status: true,
      subscription_provider: true,
      stripe_subscription_id: true,
      pending_plan: true,
    },
  });
  if (
    !user?.stripe_subscription_id ||
    user.subscription_provider !== "stripe" ||
    user.subscription_status !== "past_due" ||
    user.plan === "pro" ||
    user.plan === "scale" ||
    user.pending_plan === "pro" ||
    user.pending_plan === "scale"
  ) {
    return false;
  }

  const subscription = await getServerStripeClient().subscriptions.retrieve(user.stripe_subscription_id);
  await upsertSubscriptionState(subscription);
  return true;
}

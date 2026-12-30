import type Stripe from "stripe";
import type { PrismaClient } from "@/generated/prisma";
import {
  BillingAccountHoldError,
  BillingAccountUnavailableError,
  checkoutStripeAccountId,
  type RetiredStripeCustomer,
  sourceStripeAccountId,
  stripeAccountContext,
} from "@/lib/stripe-accounts";
import { CHECKOUT_BLOCKING_STATUSES } from "@/lib/subscription-status";
import { restoreAffiliateProIfApproved } from "@/server/affiliates";
import { getPostHogServer } from "@/server/posthog";

type BillingOwner = {
  stripe_customer_id: string | null;
  stripe_account_id: string | null;
  stripe_subscription_id: string | null;
};

/** A failed Stripe call decides nothing about someone's billing: log it and answer that they can try again. */
export async function retryableBilling<T>(call: Promise<T>): Promise<T> {
  try {
    return await call;
  } catch (error) {
    console.error("Could not check billing in Stripe", error);
    throw new BillingAccountUnavailableError();
  }
}

/**
 * A subscription that must not get a second one beside it. Payment problems win over an active
 * one, so nothing opens a checkout or a plan change while an invoice is unpaid.
 *
 * Reads every subscription and compares statuses here: with one query per status, a subscription
 * that changes status between two of them is in neither.
 */
export async function findBlockingSubscription(
  stripe: Stripe,
  customerId: string,
): Promise<Stripe.Subscription | null> {
  const subscriptions: Stripe.Subscription[] = [];
  let page: Stripe.ApiList<Stripe.Subscription>;
  do {
    page = await retryableBilling(
      stripe.subscriptions.list({
        customer: customerId,
        status: "all",
        limit: 100,
        ...(subscriptions.length ? { starting_after: subscriptions[subscriptions.length - 1].id } : {}),
      }),
    );
    subscriptions.push(...page.data);
  } while (page.has_more);
  for (const status of CHECKOUT_BLOCKING_STATUSES) {
    const found = subscriptions.find((subscription) => subscription.status === status);
    if (found) return found;
  }
  return null;
}

/**
 * The account a checkout opens in. Someone still on the source account stays there only while
 * Stripe has a subscription there that can charge them; everyone else buys in the account new
 * checkouts use. Reads only: the user is moved by `createCheckoutCustomer`.
 */
export async function resolveCheckoutAccount(
  owner: BillingOwner,
  accountId: string,
  clientFor: (accountId: string) => Promise<Stripe>,
): Promise<{
  accountId: string;
  customerId?: string;
  retired?: RetiredStripeCustomer;
  existingSubscriptionOnly?: boolean;
}> {
  const customerId = owner.stripe_customer_id || undefined;
  const target = checkoutStripeAccountId();
  if (accountId === target || accountId !== sourceStripeAccountId()) return { accountId, customerId };
  if (!customerId) return { accountId: target };
  const client = await clientFor(accountId);
  if (await findBlockingSubscription(client, customerId)) {
    return { accountId, customerId, existingSubscriptionOnly: true };
  }
  return { accountId: target, retired: { customerId, subscriptionId: owner.stripe_subscription_id, client } };
}

/**
 * Call before anything new is sold. If the source account was picked for a subscription that is
 * gone by now, this checkout stops with the retryable error; the next click opens the right account.
 */
export function assertNewCheckoutAllowed(): void {
  if (stripeAccountContext()?.existingSubscriptionOnly) throw new BillingAccountUnavailableError();
}

/** The customer this checkout may charge; null while the stored one belongs to the account being left. */
export function checkoutCustomerId(owner: Omit<BillingOwner, "stripe_subscription_id"> | null): string | null {
  const context = stripeAccountContext();
  const customerId = owner?.stripe_customer_id || null;
  if (!context || !customerId) return customerId;
  if (customerId === context.retired?.customerId) return null;
  // Another request moved this user after the account was picked.
  if ((owner?.stripe_account_id || sourceStripeAccountId()) !== context.accountId) {
    throw new BillingAccountHoldError();
  }
  return customerId;
}

/** Close what could still be paid on the old account, then check that nothing was. */
async function closeRetiredCheckouts({ client, customerId }: RetiredStripeCustomer): Promise<void> {
  const { sessions } = client.checkout;
  let open: Stripe.ApiList<Stripe.Checkout.Session>;
  do {
    // Expired sessions leave this list, so the next page is the first one again.
    open = await retryableBilling(sessions.list({ customer: customerId, status: "open", limit: 100 }));
    // A session paid in this moment refuses to expire, which stops the move.
    for (const session of open.data) await retryableBilling(sessions.expire(session.id));
  } while (open.has_more);
  if (await findBlockingSubscription(client, customerId)) throw new BillingAccountUnavailableError();
}

/**
 * Create the user's customer in the checkout account and store it, replacing a retired one. The
 * row changes only after the new customer exists, and only where it still names what this request
 * read. Of two requests one writes; the other uses that customer and leaves its own unused. No
 * idempotency key: Stripe would also replay a failed creation, and block this checkout with it.
 */
export async function createCheckoutCustomer(
  prisma: PrismaClient,
  stripe: Stripe,
  userId: string,
  params: Stripe.CustomerCreateParams,
): Promise<string> {
  const context = stripeAccountContext();
  const retired = context?.retired;
  if (retired) await closeRetiredCheckouts(retired);
  const customer = await stripe.customers.create(params);
  const stored = { stripe_customer_id: customer.id, ...(context ? { stripe_account_id: context.accountId } : {}) };
  const where = { id: userId, stripe_customer_id: retired?.customerId ?? null, stripe_migration: { is: null } };
  const claimed = retired
    ? await replaceRetiredCustomer(prisma, { ...where, stripe_subscription_id: retired.subscriptionId }, stored)
    : (await prisma.user.updateMany({ where, data: stored })).count > 0;
  if (claimed) return customer.id;
  const current = checkoutCustomerId(
    await prisma.user.findUnique({
      where: { id: userId },
      select: { stripe_customer_id: true, stripe_account_id: true },
    }),
  );
  if (!current) throw new BillingAccountHoldError();
  return current;
}

/**
 * Stripe just said the old subscription is over. Its own webhook can't write that once the
 * customer is replaced, so a plan it still grants ends here, with the creator's free Pro in the
 * same transaction: a retry would no longer find the old customer.
 */
async function replaceRetiredCustomer(
  prisma: PrismaClient,
  where: { id: string; stripe_customer_id: string | null; stripe_subscription_id: string | null },
  stored: { stripe_customer_id: string; stripe_account_id?: string },
): Promise<boolean> {
  const data = { ...stored, stripe_subscription_id: null, pending_plan: null, pending_plan_invoice_id: null };
  return prisma.$transaction(async (tx) => {
    if (where.stripe_subscription_id) {
      const ended = await tx.user.updateMany({
        where: { ...where, subscription_provider: "stripe" },
        data: {
          ...data,
          plan: "free",
          subscription_status: "canceled",
          subscription_provider: null,
          billing_period_start: null,
          billing_period_end: null,
          trial_ends_at: null,
          subscription_cancel_at: null,
          legacy_hd: false,
        },
      });
      if (ended.count > 0) {
        await restoreAffiliateProIfApproved(tx, where.id);
        return true;
      }
    }
    return (await tx.user.updateMany({ where, data })).count > 0;
  });
}

/**
 * A checkout on the old account was paid by a user who has already moved, through an old recovery
 * link. The app can't use that subscription and doesn't guess what to do with the money: it is
 * recorded and reported for someone to settle in Stripe.
 *
 * Several events can describe one payment, so the session is claimed in `stripe_webhook_events`.
 * That row is the record: it is written first and stays when the report can't be sent. If it can't
 * be written this throws, and Stripe sends the event again. Find them all with
 * `SELECT id, created_at FROM stripe_webhook_events WHERE type = 'retired_checkout_paid'`;
 * the ID is `retired_checkout_paid:<account>:<checkout session>`.
 */
export async function reportRetiredCheckout(
  prisma: PrismaClient,
  userId: string,
  ownerAccountId: string | null | undefined,
  sessionId: string,
): Promise<void> {
  const accountId = stripeAccountContext()?.accountId;
  if (!accountId || !ownerAccountId || ownerAccountId === accountId || accountId === checkoutStripeAccountId()) return;
  try {
    await prisma.stripeWebhookEvent.create({
      data: {
        id: `retired_checkout_paid:${accountId}:${sessionId}`,
        type: "retired_checkout_paid",
        status: "processed",
      },
    });
  } catch (error) {
    if ((error as { code?: string }).code === "P2002") return;
    throw error;
  }
  const error = new Error("A checkout was paid on the previous Stripe account after its user moved; settle it by hand");
  error.name = "RetiredCheckoutPaidError";
  console.error(error.message, { sessionId });
  try {
    await getPostHogServer()?.captureExceptionImmediate(error, userId, {
      platform: "web-server",
      stripe_account_id: accountId,
      stripe_checkout_session_id: sessionId,
    });
  } catch (captureError) {
    console.error("Failed to report a paid checkout on the previous Stripe account", captureError);
  }
}

import { createHash } from "node:crypto";
import type Stripe from "stripe";
import type { PrismaClient } from "@/generated/prisma";
import {
  BillingAccountHoldError,
  BillingAccountUnavailableError,
  checkoutStripeAccountId,
  type RetiredStripeCustomer,
  sourceStripeAccountId,
  stripeAccountContext,
  stripeAccountsEnabled,
} from "@/lib/stripe-accounts";
import { stripeObjectId } from "@/lib/stripe-migration-engine";
import { CHECKOUT_BLOCKING_STATUSES } from "@/lib/subscription-status";
import { restoreAffiliateProIfApproved } from "@/server/affiliates";

/** The billing columns `users` and `teams` share. */
type BillingOwner = {
  stripe_customer_id: string | null;
  stripe_account_id?: string | null;
  stripe_subscription_id?: string | null;
};

/** What an ended subscription leaves on `users` and `teams`; the same columns the deletion webhook writes. */
export const ENDED_SUBSCRIPTION = {
  plan: "free",
  subscription_status: "canceled",
  subscription_provider: null,
  billing_period_start: null,
  billing_period_end: null,
  subscription_cancel_at: null,
};

/** How `createCheckoutCustomer` reads and writes the row that owns the customer. */
type CustomerRow = {
  /** Write only where the row still has the retired customer (or none) and names no other subscription. */
  claim(
    retired: RetiredStripeCustomer | undefined,
    data: { stripe_customer_id: string; stripe_account_id?: string },
  ): Promise<{ count: number }>;
  reload(): Promise<BillingOwner | null>;
};

/**
 * A subscription that must not get a second one beside it. Payment problems win over an
 * active one, so nothing opens a checkout or a plan change while an invoice is unpaid.
 */
export async function findBlockingSubscription(
  stripe: Stripe,
  customerId: string,
): Promise<Stripe.Subscription | null> {
  const pages = await Promise.all(
    CHECKOUT_BLOCKING_STATUSES.map((status) =>
      stripe.subscriptions.list({ customer: customerId, status, limit: 1 }),
    ),
  );
  for (const page of pages) {
    if (page.data[0]) return page.data[0];
  }
  return null;
}

/**
 * The account a checkout opens in. Someone still on the source account stays there only while
 * Stripe has a subscription there that can charge them; everyone else buys in the account new
 * checkouts use. Reads only: the owner is moved by `createCheckoutCustomer`.
 */
export async function resolveCheckoutAccount(
  owner: BillingOwner,
  accountId: string,
  clientFor: (accountId: string) => Promise<Stripe>,
): Promise<{ accountId: string; customerId?: string; retired?: RetiredStripeCustomer }> {
  const customerId = owner.stripe_customer_id || undefined;
  const target = checkoutStripeAccountId();
  if (accountId === target || accountId !== sourceStripeAccountId()) return { accountId, customerId };
  if (!customerId) return { accountId: target };
  const client = await clientFor(accountId);
  if (await findBlockingSubscription(client, customerId)) return { accountId, customerId };
  return {
    accountId: target,
    retired: { customerId, subscriptionId: owner.stripe_subscription_id ?? null, client },
  };
}

/** The customer this checkout may charge; null while the stored one belongs to the account being left. */
export function checkoutCustomerId(owner: BillingOwner | null): string | null {
  const context = stripeAccountContext();
  const customerId = owner?.stripe_customer_id || null;
  if (!context || !customerId) return customerId;
  if (customerId === context.retired?.customerId) return null;
  // Another request moved this owner after the account was picked.
  if ((owner?.stripe_account_id || sourceStripeAccountId()) !== context.accountId) {
    throw new BillingAccountHoldError();
  }
  return customerId;
}

/** Whether an event's account is one new checkouts left, and its owner has already moved off it. */
export function leftStripeAccount(ownerAccountId: string | null | undefined): boolean {
  const accountId = stripeAccountContext()?.accountId;
  return Boolean(
    stripeAccountsEnabled() &&
      accountId &&
      ownerAccountId &&
      ownerAccountId !== accountId &&
      accountId !== checkoutStripeAccountId(),
  );
}

/** Close what could still be paid on the old account, then check that nothing was. */
async function closeRetiredCheckouts({ client, customerId }: RetiredStripeCustomer): Promise<void> {
  try {
    const open = await client.checkout.sessions.list({ customer: customerId, status: "open", limit: 100 });
    // A session paid in this moment refuses to expire, which stops the move.
    for (const session of open.data) await client.checkout.sessions.expire(session.id);
    if (!(await findBlockingSubscription(client, customerId))) return;
  } catch (error) {
    console.error("Could not close the previous Stripe account's checkouts", error);
  }
  throw new BillingAccountUnavailableError();
}

/**
 * Create the owner's customer in the checkout account and store it, replacing a retired one.
 * The row changes only after the new customer exists. `claim` writes it only where the row
 * still has the customer it had before, so of two clicks one writes and both use the same one.
 */
export async function createCheckoutCustomer(
  stripe: Stripe,
  params: Stripe.CustomerCreateParams,
  row: CustomerRow,
): Promise<string> {
  const context = stripeAccountContext();
  const retired = context?.retired;
  if (retired) await closeRetiredCheckouts(retired);
  // Hashed with the details sent: Stripe refuses a reused key whose parameters changed.
  const idempotencyKey = `checkout-customer:${createHash("sha256")
    .update(JSON.stringify([retired?.customerId ?? null, params]))
    .digest("hex")}`;
  const customer = await stripe.customers.create(params, { idempotencyKey });
  const claimed = await row.claim(retired, {
    stripe_customer_id: customer.id,
    ...(context ? { stripe_account_id: context.accountId } : {}),
  });
  if (claimed.count > 0) return customer.id;
  const stored = checkoutCustomerId(await row.reload());
  if (!stored) throw new BillingAccountHoldError();
  return stored;
}

/** The `users` row for `createCheckoutCustomer`. A migration armed meanwhile keeps the row as it is. */
export function userCustomerRow(prisma: PrismaClient, userId: string): CustomerRow {
  return {
    async claim(retired, data) {
      const where = {
        id: userId,
        stripe_customer_id: retired?.customerId ?? null,
        stripe_migration: { is: null },
        ...(retired ? { stripe_subscription_id: retired.subscriptionId } : {}),
      };
      if (!retired) return prisma.user.updateMany({ where, data });
      const subscription = { stripe_subscription_id: null, pending_plan: null, pending_plan_invoice_id: null };
      // Stripe just said this subscription is over. Its own webhook can't write that any more
      // once the customer is replaced, so a plan it still grants ends here.
      if (retired.subscriptionId) {
        const ended = await prisma.user.updateMany({
          where: { ...where, subscription_provider: "stripe" },
          data: { ...ENDED_SUBSCRIPTION, trial_ends_at: null, ...subscription, ...data },
        });
        if (ended.count > 0) {
          await restoreAffiliateProIfApproved(prisma, userId);
          return ended;
        }
      }
      return prisma.user.updateMany({ where, data: { ...subscription, ...data } });
    },
    reload: () =>
      prisma.user.findUnique({
        where: { id: userId },
        select: { stripe_customer_id: true, stripe_account_id: true },
      }),
  };
}

/**
 * A checkout on the old account was paid after its customer moved (an old recovery link reopens
 * one for up to 30 days). The app can't use that subscription, so give the money back and end it.
 * Refund first: a retry only gets here while the subscription is still running.
 */
export async function undoRetiredCheckout(
  stripe: Stripe,
  session: Stripe.Checkout.Session,
  subscription: Stripe.Subscription,
): Promise<void> {
  if (!["active", "trialing", "past_due"].includes(subscription.status)) return;
  const invoiceId = stripeObjectId(session.invoice);
  if (!invoiceId || stripeObjectId(subscription.latest_invoice) !== invoiceId) {
    // It has renewed since, so this is not a late first payment. Nothing here may guess a refund.
    console.error(`Subscription ${subscription.id} runs on the previous Stripe account; review it by hand`);
    return;
  }
  console.error(`Refunding checkout ${session.id}: paid on the previous Stripe account after its customer moved`);
  const payments = await stripe.invoicePayments.list({ invoice: invoiceId, status: "paid", limit: 100 });
  for (const { payment } of payments.data) {
    const paymentIntent = stripeObjectId(payment.payment_intent);
    const charge = stripeObjectId(payment.charge);
    if (!paymentIntent && !charge) continue;
    try {
      await stripe.refunds.create(paymentIntent ? { payment_intent: paymentIntent } : { charge }, {
        idempotencyKey: `retired-checkout-refund:${paymentIntent || charge}`,
      });
    } catch (error) {
      if ((error as { code?: string }).code !== "charge_already_refunded") throw error;
    }
  }
  await stripe.subscriptions.cancel(
    subscription.id,
    { cancellation_details: { comment: "Checkout on a retired account, refunded" } },
    { idempotencyKey: `retired-checkout-cancel:${subscription.id}` },
  );
}

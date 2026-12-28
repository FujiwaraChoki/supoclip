import { NextResponse } from "next/server";
import { headers } from "next/headers";
import { auth } from "@/lib/auth";
import prisma from "@/lib/prisma";
import { monetizationEnabled } from "@/lib/monetization";
import { getStripeClient } from "@/lib/stripe";
import { getServerBillingPlan } from "@/server/billing-plans";
import { billingAccountRoute } from "@/server/stripe-account-routing";
import { planChangeSale } from "@/server/sale-coupon";
import type Stripe from "stripe";

const PAID_SUBSCRIPTION_STATUSES = new Set(["active", "trialing"]);

/** No preview: the client shows the plan without an amount (checkout still states it). */
const NO_PREVIEW = { preview: null } as const;

type ProrationLine = {
  amount: number;
  proration?: boolean;
  parent?: { subscription_item_details?: { proration?: boolean } | null } | null;
};

function isProration(line: ProrationLine): boolean {
  return Boolean(line.parent?.subscription_item_details?.proration ?? line.proration);
}

/**
 * What switching an existing Stripe subscription to `plan` costs for the rest of
 * the current billing period, so an upgrade offer can name the amount instead of
 * "the prorated difference". Read-only: Stripe previews the invoice, nothing is
 * changed. Anyone without a live Stripe subscription gets `{ preview: null }`.
 */
export async function POST(request: Request) {
  if (!monetizationEnabled) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  const body: { plan?: unknown } = await request.json().catch(() => ({}));
  const requestedPlan = typeof body.plan === "string" ? body.plan : "";
  const userId = session.user.id;

  return billingAccountRoute(userId, "checkout", async () => {
    // Inside the account scope: each Stripe account has its own price ids, and a price
    // from the other account can't be previewed on this subscription.
    const plan = getServerBillingPlan(requestedPlan);
    if (!plan) {
      return NextResponse.json({ error: "Unknown billing plan" }, { status: 400 });
    }
    const user = await prisma.user.findUnique({
      where: { id: userId },
      select: {
        stripe_customer_id: true,
        stripe_subscription_id: true,
        subscription_provider: true,
        subscription_status: true,
      },
    });
    if (
      !user?.stripe_customer_id ||
      !user.stripe_subscription_id ||
      user.subscription_provider !== "stripe" ||
      !PAID_SUBSCRIPTION_STATUSES.has(user.subscription_status)
    ) {
      return NextResponse.json(NO_PREVIEW);
    }

    try {
      const stripe = getStripeClient();
      const subscription = await stripe.subscriptions.retrieve(user.stripe_subscription_id, { expand: ["discounts.source.coupon"] });
      const item = subscription.items.data[0];
      // The new plan keeps the subscription's billing period (monthly stays monthly).
      const interval = item?.price.recurring?.interval === "year" ? "year" : "month";
      const priceId = plan.priceIds[interval];
      if (!item || !priceId || item.price.id === priceId) {
        return NextResponse.json(NO_PREVIEW);
      }
      // Proration lines come back already discounted: Stripe prices the remaining time on the new
      // plan "with 40% off" and credits the unused time on the old one in full.
      const sale = await planChangeSale(stripe, subscription, plan.id, interval);
      const invoice: Stripe.Invoice = await stripe.invoices.createPreview({
        customer: user.stripe_customer_id,
        subscription: subscription.id,
        ...(sale ? { discounts: [{ coupon: sale.couponId }] } : {}),
        subscription_details: {
          items: [{ id: item.id, price: priceId, quantity: 1 }],
          proration_behavior: "create_prorations",
        },
      });
      const prorated = (invoice.lines?.data ?? [])
        .filter((line) => isProration(line as unknown as ProrationLine))
        .reduce((total, line) => total + line.amount, 0);
      if (!Number.isFinite(prorated) || prorated <= 0) {
        return NextResponse.json(NO_PREVIEW);
      }
      return NextResponse.json({
        preview: {
          plan: plan.id,
          interval,
          /** Minor units (cents), as Stripe counts them. */
          prorated_amount: prorated,
          currency: invoice.currency,
        },
      });
    } catch (error) {
      console.error("Failed to preview plan change", error);
      return NextResponse.json(NO_PREVIEW);
    }
  });
}

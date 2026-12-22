import { billingAccountRoute } from "@/server/stripe-account-routing";
import { NextResponse } from "next/server";
import { headers } from "next/headers";
import { auth } from "@/lib/auth";
import { monetizationEnabled } from "@/lib/monetization";
import { getPrismaClient } from "@/server/prisma";
import { releaseSubscriptionSchedule } from "@/lib/stripe-subscription-schedule";
import { getServerStripeClient } from "@/server/stripe";
import { subscriptionChangeFailure } from "@/server/stripe-route-errors";
import { syncSubscriptionUpdate } from "@/server/stripe-subscription-sync";
import type Stripe from "stripe";

// Undo a scheduled cancellation so the subscription renews as normal.
export async function POST() {
  if (!monetizationEnabled) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }

  const session = await auth.api.getSession({ headers: await headers() });
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  return billingAccountRoute(session.user.id, "resume", async () => {
    // The lookup is inside the handled path too: a database failure is a retryable 503.
    try {
      const user = await getPrismaClient().user.findUnique({
        where: { id: session.user.id },
        select: { stripe_subscription_id: true, subscription_provider: true },
      });

      if (!user?.stripe_subscription_id || user.subscription_provider === "apple") {
        return NextResponse.json(
          { error: "No Stripe subscription to restart" },
          { status: 400 },
        );
      }

      const stripe = getServerStripeClient();
      let subscription: Stripe.Subscription = await stripe.subscriptions.retrieve(
        user.stripe_subscription_id,
      );
      if (subscription.status === "canceled") {
        return NextResponse.json(
          {
            error:
              "This subscription has already ended. Choose a plan to subscribe again.",
          },
          { status: 409 },
        );
      }

      if (subscription.cancel_at_period_end || subscription.cancel_at) {
        subscription = await releaseSubscriptionSchedule(stripe, subscription);
      }
      if (subscription.cancel_at_period_end) {
        subscription = await stripe.subscriptions.update(subscription.id, {
          cancel_at_period_end: false,
        });
      } else if (subscription.cancel_at) {
        subscription = await stripe.subscriptions.update(subscription.id, {
          cancel_at: "",
        });
      }

      // Sync immediately instead of waiting for the webhook. An unpaid upgrade
      // still waits for its invoice, the same as customer.subscription.updated.
      await syncSubscriptionUpdate(subscription);
      return NextResponse.json({ ok: true });
    } catch (error) {
      return subscriptionChangeFailure("resume", error);
    }
  });
}

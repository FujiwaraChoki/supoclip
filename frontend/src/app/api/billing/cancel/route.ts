import { NextResponse } from "next/server";
import { headers } from "next/headers";
import { auth } from "@/lib/auth";
import { monetizationEnabled } from "@/lib/monetization";
import { cancellationReasonLimit, cancellationUpdate } from "@/lib/cancellation-feedback";
import { billingAccountRoute } from "@/server/stripe-account-routing";
import { getPrismaClient } from "@/server/prisma";
import { releaseSubscriptionSchedule } from "@/lib/stripe-subscription-schedule";
import { getServerStripeClient } from "@/server/stripe";
import { subscriptionChangeFailure } from "@/server/stripe-route-errors";
import { syncSubscriptionUpdate } from "@/server/stripe-subscription-sync";

/** Explicit cancellation remains available while a staged import holds plan changes. */
export async function POST(request: Request): Promise<Response> {
  if (!monetizationEnabled)
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session?.user?.id)
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const body = await request.json().catch(() => null);
  const reason = typeof body?.reason === "string" ? body.reason.trim() : "";
  if (!reason || reason.length > cancellationReasonLimit)
    return NextResponse.json({ error: "Invalid cancellation reason" }, { status: 400 });

  return billingAccountRoute(session.user.id, "cancel", async () => {
    // The lookup is inside the handled path too: a database failure is a retryable 503.
    try {
      const user = await getPrismaClient().user.findUniqueOrThrow({
        where: { id: session.user.id },
      });
      if (!user.stripe_subscription_id || user.subscription_provider !== "stripe")
        return NextResponse.json(
          { error: "No Stripe subscription" },
          { status: 400 },
        );
      const stripe = getServerStripeClient();
      const current = await stripe.subscriptions.retrieve(
        user.stripe_subscription_id,
      );
      const owner = typeof current.customer === "string" ? current.customer : current.customer.id;
      if (!user.stripe_customer_id || owner !== user.stripe_customer_id)
        return NextResponse.json({ error: "Subscription unavailable" }, { status: 409 });
      if (current.status !== "canceled") {
        // A retry after a local sync failure must preserve the original feedback.
        let updated = current;
        if (!current.cancel_at_period_end && !current.cancel_at) {
          await releaseSubscriptionSchedule(stripe, current);
          updated = await stripe.subscriptions.update(current.id, cancellationUpdate(reason));
        }
        await syncSubscriptionUpdate(updated);
      }
      return NextResponse.json({ ok: true });
    } catch (error) {
      return subscriptionChangeFailure("cancel", error);
    }
  }, reason);
}

import type Stripe from "stripe";
import { stripeObjectId } from "@/lib/stripe-migration-engine";

const LIVE_SCHEDULE_STATUSES = new Set(["not_started", "active"]);

/**
 * Stripe refuses cancel_at_period_end and cancel_at updates on a subscription
 * a schedule manages, so release the schedule first. The subscription keeps
 * its current phase; only the schedule's future phases are dropped. A schedule
 * that was already released, cancelled or completed is fine.
 */
export async function releaseSubscriptionSchedule(
  stripe: Stripe,
  subscription: Pick<Stripe.Subscription, "schedule">,
): Promise<void> {
  const scheduleId = stripeObjectId(subscription.schedule);
  if (!scheduleId) return;
  try {
    await stripe.subscriptionSchedules.release(scheduleId);
  } catch (error) {
    const schedule = await stripe.subscriptionSchedules
      .retrieve(scheduleId)
      .catch(() => null);
    if (!schedule || LIVE_SCHEDULE_STATUSES.has(schedule.status)) throw error;
  }
}

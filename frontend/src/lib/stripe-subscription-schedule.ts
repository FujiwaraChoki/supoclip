import type Stripe from "stripe";

type ScheduleClient = Pick<Stripe, "subscriptionSchedules">;

function scheduleIdOf(subscription: Pick<Stripe.Subscription, "schedule">): string | null {
  const schedule = subscription.schedule;
  if (!schedule) return null;
  return typeof schedule === "string" ? schedule : schedule.id;
}

/**
 * Detaches the subscription from its schedule so it can be cancelled. Subscriptions moved
 * between Stripe accounts were started by a schedule, and Stripe refuses to change the
 * cancellation of a subscription a schedule still manages. Releasing leaves the subscription,
 * its price and its paid period as they are. A retry finds no schedule and does nothing.
 */
export async function releaseSubscriptionSchedule(
  stripe: ScheduleClient,
  subscription: Pick<Stripe.Subscription, "schedule">,
  options?: Stripe.RequestOptions,
): Promise<void> {
  const scheduleId = scheduleIdOf(subscription);
  if (!scheduleId) return;
  await stripe.subscriptionSchedules.release(scheduleId, {}, options);
}

/**
 * Before a plan change: the billing portal can't update a subscription that a schedule manages.
 * Opening the portal is not yet a change, so the schedule is only released when it has nothing
 * left to do (no later phase, and it lets go of the subscription at the end anyway).
 */
export async function releaseFinishedSubscriptionSchedule(
  stripe: ScheduleClient,
  subscription: Pick<Stripe.Subscription, "schedule">,
  now: Date = new Date(),
): Promise<void> {
  const scheduleId = scheduleIdOf(subscription);
  if (!scheduleId) return;
  const schedule = await stripe.subscriptionSchedules.retrieve(scheduleId);
  const nowSeconds = Math.floor(now.getTime() / 1000);
  const hasLaterPhase = schedule.phases.some((phase) => phase.start_date > nowSeconds);
  if (schedule.status !== "active" || schedule.end_behavior !== "release" || hasLaterPhase) return;
  await stripe.subscriptionSchedules.release(scheduleId);
}

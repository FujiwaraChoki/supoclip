import type Stripe from "stripe";

/**
 * Stripe refuses cancellation changes on a subscription that a schedule
 * manages (subscriptions moved between accounts were created that way).
 * Releasing the schedule leaves the subscription exactly as it is (price,
 * period, discounts, no invoice or proration) and only stops future phases,
 * so the cancellation can then be set on the subscription itself. A
 * cancellation date already on the subscription is kept: only the caller's
 * own update changes it, so a webhook read in between never sees a stopped
 * subscription renewing again. Returns a fresh copy without a schedule.
 */
export async function releaseSubscriptionSchedule(
  client: Stripe,
  subscription: Stripe.Subscription,
  options?: { idempotencyKey?: string },
): Promise<Stripe.Subscription> {
  const schedule = subscription.schedule;
  const scheduleId = typeof schedule === "string" ? schedule : schedule?.id;
  if (!scheduleId) return subscription;
  try {
    await client.subscriptionSchedules.release(
      scheduleId,
      { preserve_cancel_date: true },
      options?.idempotencyKey
        ? { idempotencyKey: options.idempotencyKey + ":release" }
        : undefined,
    );
  } catch (error) {
    // A concurrent request may have released it first; that is the same outcome.
    const current = await client.subscriptions.retrieve(subscription.id);
    if (current.schedule) throw error;
    return current;
  }
  return client.subscriptions.retrieve(subscription.id);
}

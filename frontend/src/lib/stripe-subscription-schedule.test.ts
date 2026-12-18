import Stripe from "stripe";
import { describe, expect, it, vi } from "vitest";
import { releaseSubscriptionSchedule } from "./stripe-subscription-schedule";

const subscription = (schedule: unknown) =>
  ({ id: "sub_test_123", schedule, cancel_at: 1792540866 }) as unknown as Stripe.Subscription;

function client({ release, retrieve }: { release?: unknown; retrieve?: unknown } = {}) {
  return {
    subscriptionSchedules: { release: vi.fn(async () => release ?? { status: "released" }) },
    subscriptions: { retrieve: vi.fn(async () => retrieve ?? subscription(null)) },
  };
}

describe("releaseSubscriptionSchedule", () => {
  it("leaves a subscription without a schedule untouched", async () => {
    const stripe = client();
    const current = subscription(null);
    expect(await releaseSubscriptionSchedule(stripe as never, current)).toBe(current);
    expect(stripe.subscriptionSchedules.release).not.toHaveBeenCalled();
  });

  it("releases an expanded schedule, keeps the cancellation date and returns a fresh copy", async () => {
    const stripe = client();
    const released = await releaseSubscriptionSchedule(
      stripe as never,
      subscription({ id: "sub_sched_test_123" }),
      { idempotencyKey: "op_test" },
    );
    expect(stripe.subscriptionSchedules.release).toHaveBeenCalledWith(
      "sub_sched_test_123",
      { preserve_cancel_date: true },
      { idempotencyKey: "op_test:release" },
    );
    expect(released.schedule).toBeNull();
  });

  it("treats a schedule another request released as released", async () => {
    const stripe = client();
    stripe.subscriptionSchedules.release.mockRejectedValue(
      new Stripe.errors.StripeInvalidRequestError({ type: "invalid_request_error", message: "already released" }),
    );
    const released = await releaseSubscriptionSchedule(stripe as never, subscription("sub_sched_test_123"));
    expect(released.schedule).toBeNull();
  });

  it("rethrows when the schedule is still attached", async () => {
    const error = new Stripe.errors.StripeInvalidRequestError({ type: "invalid_request_error", message: "cannot release" });
    const stripe = client({ retrieve: subscription("sub_sched_test_123") });
    stripe.subscriptionSchedules.release.mockRejectedValue(error);
    await expect(
      releaseSubscriptionSchedule(stripe as never, subscription("sub_sched_test_123")),
    ).rejects.toBe(error);
  });
});

import Stripe from "stripe";
import { POST } from "./route";
import { auth } from "@/lib/auth";
import { getPrismaClient } from "@/server/prisma";
import { getServerStripeClient } from "@/server/stripe";
import { syncSubscriptionUpdate } from "@/server/stripe-subscription-sync";

vi.mock("next/headers", () => ({
  headers: vi.fn().mockResolvedValue(new Headers()),
}));

vi.mock("@/lib/monetization", () => ({
  monetizationEnabled: true,
}));

vi.mock("@/lib/auth", () => ({
  auth: {
    api: {
      getSession: vi.fn(),
    },
  },
}));

vi.mock("@/server/prisma", () => ({
  getPrismaClient: vi.fn(),
}));

vi.mock("@/server/stripe", () => ({
  getServerStripeClient: vi.fn(),
}));

vi.mock("@/server/stripe-subscription-sync", () => ({
  syncSubscriptionUpdate: vi.fn(),
}));

function mockUser(user: Record<string, unknown> | null) {
  vi.mocked(getPrismaClient).mockReturnValue({
    user: { findUnique: vi.fn().mockResolvedValue(user) },
  } as never);
}

describe("/api/billing/resume", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(auth.api.getSession).mockResolvedValue({
      user: { id: "user-1", email: "user@example.com" },
    } as never);
  });

  it("clears cancel_at_period_end and syncs the subscription", async () => {
    mockUser({ stripe_subscription_id: "sub_123", subscription_provider: "stripe" });
    const resumed = { id: "sub_123", status: "active", cancel_at_period_end: false, cancel_at: null };
    const update = vi.fn().mockResolvedValue(resumed);
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn().mockResolvedValue({
          id: "sub_123",
          status: "active",
          cancel_at_period_end: true,
          cancel_at: 1792540866,
        }),
        update,
      },
    } as never);

    const response = await POST();

    expect(response.status).toBe(200);
    expect(update).toHaveBeenCalledWith("sub_123", { cancel_at_period_end: false });
    expect(syncSubscriptionUpdate).toHaveBeenCalledWith(resumed);
  });

  it("unsets an explicit cancel_at date", async () => {
    mockUser({ stripe_subscription_id: "sub_123", subscription_provider: "stripe" });
    const update = vi.fn().mockResolvedValue({ id: "sub_123", status: "active" });
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn().mockResolvedValue({
          id: "sub_123",
          status: "active",
          cancel_at_period_end: false,
          cancel_at: 1792540866,
        }),
        update,
      },
    } as never);

    const response = await POST();

    expect(response.status).toBe(200);
    expect(update).toHaveBeenCalledWith("sub_123", { cancel_at: "" });
  });

  it("releases a schedule before clearing the cancellation it can no longer block", async () => {
    mockUser({ stripe_subscription_id: "sub_test_123", subscription_provider: "stripe" });
    const state: Record<string, unknown> = {
      id: "sub_test_123", status: "active", cancel_at_period_end: false,
      cancel_at: 1792540866, schedule: "sub_sched_test_123",
    };
    const release = vi.fn<(...args: unknown[]) => Promise<unknown>>(async () => {
      state.schedule = null;
      return { id: "sub_sched_test_123", status: "released" };
    });
    const update = vi.fn(async (_id: string, params: Record<string, unknown>) => {
      if (state.schedule)
        throw new Stripe.errors.StripeInvalidRequestError({
          type: "invalid_request_error", statusCode: 400,
          message: "The subscription is managed by the subscription schedule `sub_sched_test_123`.",
        });
      Object.assign(state, params, { cancel_at: null });
      return { ...state };
    });
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: { retrieve: vi.fn(async () => ({ ...state })), update },
      subscriptionSchedules: { release },
    } as never);

    const response = await POST();

    expect(response.status).toBe(200);
    expect(release).toHaveBeenCalledWith("sub_sched_test_123", { preserve_cancel_date: true }, undefined);
    expect(update).toHaveBeenCalledWith("sub_test_123", { cancel_at: "" });
    expect(syncSubscriptionUpdate).toHaveBeenCalledWith(
      expect.objectContaining({ cancel_at: null, schedule: null }),
    );
  });

  it("answers a Stripe rejection with a JSON 409", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    mockUser({ stripe_subscription_id: "sub_test_123", subscription_provider: "stripe" });
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn().mockResolvedValue({
          id: "sub_test_123", status: "active", cancel_at_period_end: true, cancel_at: null,
        }),
        update: vi.fn().mockRejectedValue(new Stripe.errors.StripeInvalidRequestError({
          type: "invalid_request_error", statusCode: 400, message: "rejected",
        })),
      },
    } as never);

    const response = await POST();

    expect(response.status).toBe(409);
    expect((await response.json()).code).toBe("subscription_change_rejected");
    expect(syncSubscriptionUpdate).not.toHaveBeenCalled();
  });

  it("answers Stripe being unreachable with 502 and a sync failure with a retryable 503", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    mockUser({ stripe_subscription_id: "sub_test_123", subscription_provider: "stripe" });
    const subscription = { id: "sub_test_123", status: "active", cancel_at_period_end: true, cancel_at: null };
    const update = vi.fn().mockRejectedValueOnce(
      new Stripe.errors.StripeConnectionError({ type: "api_error", message: "offline" }),
    ).mockResolvedValue({ ...subscription, cancel_at_period_end: false });
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: { retrieve: vi.fn().mockResolvedValue(subscription), update },
    } as never);

    const outage = await POST();
    expect(outage.status).toBe(502);
    expect((await outage.json()).code).toBe("billing_unavailable");

    vi.mocked(syncSubscriptionUpdate).mockRejectedValueOnce(new Error("database unavailable"));
    const syncFailure = await POST();
    expect(syncFailure.status).toBe(503);
    expect(await syncFailure.json()).toMatchObject({ code: "billing_retry", retryable: true });
  });

  it("answers the user lookup failing with a retryable 503 before calling Stripe", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.mocked(getPrismaClient).mockReturnValue({
      user: { findUnique: vi.fn().mockRejectedValue(new Error("database unavailable")) },
    } as never);
    const response = await POST();
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ code: "billing_retry", retryable: true });
    expect(getServerStripeClient).not.toHaveBeenCalled();
  });

  it("refuses subscriptions that have already ended", async () => {
    mockUser({ stripe_subscription_id: "sub_123", subscription_provider: "stripe" });
    const update = vi.fn();
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn().mockResolvedValue({ id: "sub_123", status: "canceled" }),
        update,
      },
    } as never);

    const response = await POST();

    expect(response.status).toBe(409);
    expect(update).not.toHaveBeenCalled();
  });

  it("rejects users without a Stripe subscription", async () => {
    mockUser({ stripe_subscription_id: null, subscription_provider: "apple" });

    const response = await POST();

    expect(response.status).toBe(400);
    expect(getServerStripeClient).not.toHaveBeenCalled();
  });
});

import Stripe from "stripe";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { POST } from "./route";
import { auth } from "@/lib/auth";
import { billingAccountRoute } from "@/server/stripe-account-routing";
import { getPrismaClient } from "@/server/prisma";
import { getServerStripeClient } from "@/server/stripe";
import { syncSubscriptionUpdate } from "@/server/stripe-subscription-sync";

vi.mock("next/headers", () => ({ headers: vi.fn(async () => new Headers()) }));
vi.mock("@/lib/monetization", () => ({ monetizationEnabled: true }));
vi.mock("@/lib/stripe-accounts", () => ({ stripeAccountsEnabled: () => true }));
vi.mock("@/lib/auth", () => ({ auth: { api: { getSession: vi.fn() } } }));
vi.mock("@/server/stripe-account-routing", () => ({
  billingAccountRoute: vi.fn(),
}));
vi.mock("@/server/prisma", () => ({ getPrismaClient: vi.fn() }));
vi.mock("@/server/stripe", () => ({ getServerStripeClient: vi.fn() }));
vi.mock("@/server/stripe-subscription-sync", () => ({
  syncSubscriptionUpdate: vi.fn(),
}));

function request(reason: unknown = "  I finished my project.  ") {
  return new Request("https://example.com/api/billing/cancel", {
    method: "POST", body: JSON.stringify({ reason }),
  });
}

describe("authenticated cancellation", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(auth.api.getSession).mockResolvedValue({
      user: { id: "user_test" },
    } as never);
  });
  it.each(["", "   ", null, 123, "a".repeat(501)])("rejects invalid feedback %# before routing", async (reason) => {
    expect((await POST(request(reason))).status).toBe(400);
    expect(billingAccountRoute).not.toHaveBeenCalled();
  });
  it("rejects unauthenticated requests before routing or Stripe", async () => {
    vi.mocked(auth.api.getSession).mockResolvedValue(null);
    expect((await POST(request())).status).toBe(401);
    expect(billingAccountRoute).not.toHaveBeenCalled();
  });
  it("does not repeat legacy cancellation after the migration saga handled it", async () => {
    vi.mocked(billingAccountRoute).mockResolvedValue(
      Response.json({ ok: true }),
    );
    expect((await POST(request())).status).toBe(200);
    expect(billingAccountRoute).toHaveBeenCalledWith(
      "user_test",
      "cancel",
      expect.any(Function),
      "I finished my project.",
    );
    expect(getServerStripeClient).not.toHaveBeenCalled();
  });
  it.each([
    ["owner", false, 200],
    ["owner", true, 200],
    ["different", false, 409],
  ] as const)("checks ownership and scheduled state (%s, %s)", async (customer, scheduled, status) => {
    vi.mocked(billingAccountRoute).mockImplementation(
      async (_id, _action, callback) => callback(),
    );
    vi.mocked(getPrismaClient).mockReturnValue({
      user: {
        findUniqueOrThrow: vi.fn(async () => ({
          subscription_provider: "stripe", stripe_customer_id: "owner",
          stripe_subscription_id: "sub_owned",
        })),
      },
    } as never);
    const result = {
      id: "sub_owned",
      status: "active",
      cancel_at_period_end: true,
    };
    const update = vi.fn(async () => result);
    const current = { ...result, customer, cancel_at_period_end: scheduled };
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn(async () => current),
        update,
      },
    } as never);
    expect((await POST(request())).status).toBe(status);
    if (status === 409 || scheduled) {
      expect(update).not.toHaveBeenCalled();
      if (scheduled) expect(syncSubscriptionUpdate).toHaveBeenCalledWith(current);
      else expect(syncSubscriptionUpdate).not.toHaveBeenCalled();
      return;
    }
    expect(update).toHaveBeenCalledWith("sub_owned", {
      cancel_at_period_end: true,
      cancellation_details: { feedback: "other", comment: "I finished my project." },
    });
    expect(syncSubscriptionUpdate).toHaveBeenCalledWith(result);
  });
});

describe("cancelling a subscription that a schedule manages", () => {
  const scheduleError = () => new Stripe.errors.StripeInvalidRequestError({
    type: "invalid_request_error",
    statusCode: 400,
    message: "The subscription is managed by the subscription schedule `sub_sched_test_123`, "
      + "and updating any cancelation behavior directly is not allowed.",
  });

  type State = {
    id: string; customer: string; status: string; cancel_at_period_end: boolean;
    cancel_at: number | null; schedule: string | null;
  };

  function stripeWithSchedule(overrides: { release?: (state: State) => Promise<unknown> } = {}) {
    const state: State = {
      id: "sub_test_123", customer: "cus_test_123", status: "active",
      cancel_at_period_end: false, cancel_at: null, schedule: "sub_sched_test_123",
    };
    const release = vi.fn<(...args: unknown[]) => Promise<unknown>>(async () => {
      if (overrides.release) return overrides.release(state);
      state.schedule = null;
      return { id: "sub_sched_test_123", status: "released" };
    });
    // Stripe refuses cancellation changes while the schedule is attached.
    const update = vi.fn(async (_id: string, params: Record<string, unknown>) => {
      if (state.schedule) throw scheduleError();
      Object.assign(state, params);
      return { ...state };
    });
    const client = {
      subscriptions: { retrieve: vi.fn(async () => ({ ...state })), update },
      subscriptionSchedules: { release },
    };
    vi.mocked(getServerStripeClient).mockReturnValue(client as never);
    return { release, update };
  }

  beforeEach(() => {
    vi.resetAllMocks();
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.mocked(auth.api.getSession).mockResolvedValue({ user: { id: "user_test" } } as never);
    vi.mocked(billingAccountRoute).mockImplementation(async (_id, _action, callback) => callback());
    vi.mocked(getPrismaClient).mockReturnValue({
      user: {
        findUniqueOrThrow: vi.fn(async () => ({
          subscription_provider: "stripe", stripe_customer_id: "cus_test_123",
          stripe_subscription_id: "sub_test_123",
        })),
      },
    } as never);
  });

  it("releases the schedule, keeps its cancellation date, then cancels at period end", async () => {
    const { release, update } = stripeWithSchedule();
    const response = await POST(request());
    expect(response.status).toBe(200);
    expect(release).toHaveBeenCalledWith("sub_sched_test_123", { preserve_cancel_date: true }, undefined);
    expect(release.mock.invocationCallOrder[0]).toBeLessThan(update.mock.invocationCallOrder[0]);
    expect(update).toHaveBeenCalledWith("sub_test_123", {
      cancel_at_period_end: true,
      cancellation_details: { feedback: "other", comment: "I finished my project." },
    });
    expect(syncSubscriptionUpdate).toHaveBeenCalledWith(
      expect.objectContaining({ cancel_at_period_end: true, schedule: null }),
    );
  });

  it("continues when a concurrent request already released the schedule", async () => {
    const { update } = stripeWithSchedule({
      release: async (state) => {
        state.schedule = null;
        throw new Stripe.errors.StripeInvalidRequestError({ type: "invalid_request_error", message: "already released" });
      },
    });
    expect((await POST(request())).status).toBe(200);
    expect(update).toHaveBeenCalledTimes(1);
  });

  it("answers a Stripe rejection with a JSON 409 and logs no Stripe message", async () => {
    stripeWithSchedule({ release: async () => { throw scheduleError(); } });
    const response = await POST(request());
    expect(response.status).toBe(409);
    expect(await response.json()).toEqual({
      error: expect.stringContaining("couldn't cancel"),
      code: "subscription_change_rejected",
    });
    expect(syncSubscriptionUpdate).not.toHaveBeenCalled();
    expect(console.error).toHaveBeenCalledWith(
      "[billing/cancel] Stripe request failed",
      expect.objectContaining({ type: "StripeInvalidRequestError" }),
    );
    expect(JSON.stringify(vi.mocked(console.error).mock.calls)).not.toContain("sub_");
  });

  it("answers a Stripe outage with a JSON 502", async () => {
    stripeWithSchedule({
      release: async () => { throw new Stripe.errors.StripeConnectionError({ type: "api_error", message: "offline" }); },
    });
    const response = await POST(request());
    expect(response.status).toBe(502);
    expect((await response.json()).code).toBe("billing_unavailable");
  });

  it("answers the user lookup failing with a retryable 503 before calling Stripe", async () => {
    const { release, update } = stripeWithSchedule();
    vi.mocked(getPrismaClient).mockReturnValue({
      user: { findUniqueOrThrow: vi.fn().mockRejectedValue(new Error("database unavailable")) },
    } as never);
    const response = await POST(request());
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ code: "billing_retry", retryable: true });
    expect(release).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it("answers a database or sync failure with a retryable 503, never a raw 500", async () => {
    stripeWithSchedule();
    vi.mocked(syncSubscriptionUpdate).mockRejectedValue(new Error("database unavailable"));
    const response = await POST(request());
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({
      error: expect.stringContaining("try again"),
      code: "billing_retry",
      retryable: true,
    });
  });
});

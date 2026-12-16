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
  it.each([
    ["string", "sched_managed"],
    ["object", { id: "sched_managed" }],
  ] as const)("releases a %s subscription schedule before cancelling", async (_kind, schedule) => {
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
    const calls: string[] = [];
    const result = { id: "sub_owned", status: "active", cancel_at_period_end: true };
    const release = vi.fn(async () => { calls.push("release"); return {}; });
    const update = vi.fn(async () => { calls.push("update"); return result; });
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn(async () => ({
          id: "sub_owned", status: "active", customer: "owner",
          cancel_at_period_end: false, cancel_at: null, schedule,
        })),
        update,
      },
      subscriptionSchedules: { release, retrieve: vi.fn() },
    } as never);
    expect((await POST(request())).status).toBe(200);
    expect(release).toHaveBeenCalledWith("sched_managed");
    expect(calls).toEqual(["release", "update"]);
    expect(syncSubscriptionUpdate).toHaveBeenCalledWith(result);
  });
  it.each([
    ["released", 200],
    ["active", 409],
  ] as const)("handles a release failure when the schedule is %s", async (status, code) => {
    vi.spyOn(console, "error").mockImplementation(() => {});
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
    const update = vi.fn(async () => ({ id: "sub_owned", status: "active" }));
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn(async () => ({
          id: "sub_owned", status: "active", customer: "owner",
          cancel_at_period_end: false, cancel_at: null, schedule: "sched_managed",
        })),
        update,
      },
      subscriptionSchedules: {
        release: vi.fn(async () => {
          throw new Stripe.errors.StripeInvalidRequestError({
            type: "invalid_request_error", message: "schedule is not active",
          });
        }),
        retrieve: vi.fn(async () => ({ id: "sched_managed", status })),
      },
    } as never);
    if (code === 200) {
      expect((await POST(request())).status).toBe(200);
      expect(update).toHaveBeenCalled();
    } else {
      const response = await POST(request());
      expect(response.status).toBe(409);
      expect(await response.json()).toMatchObject({ code: "subscription_change_rejected" });
      expect(update).not.toHaveBeenCalled();
    }
  });
  it.each([
    [
      "Stripe refuses the change",
      () => new Stripe.errors.StripeInvalidRequestError({
        type: "invalid_request_error",
        message: "The subscription is managed by the subscription schedule",
      }),
      409, "subscription_change_rejected",
    ],
    [
      "Stripe is unreachable",
      () => new Stripe.errors.StripeConnectionError({ type: "api_error", message: "socket hang up" }),
      502, "billing_unavailable",
    ],
    ["the local sync fails", () => new Error("database unavailable"), 503, "billing_retry"],
  ] as const)("answers with JSON instead of a 500 when %s", async (_case, makeError, status, code) => {
    vi.spyOn(console, "error").mockImplementation(() => {});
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
    const error = makeError();
    const fromStripe = error instanceof Stripe.errors.StripeError;
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn(async () => ({
          id: "sub_owned", status: "active", customer: "owner",
          cancel_at_period_end: false, cancel_at: null, schedule: null,
        })),
        update: vi.fn(async () => {
          if (fromStripe) throw error;
          return { id: "sub_owned", status: "active", cancel_at_period_end: true };
        }),
      },
    } as never);
    if (!fromStripe) vi.mocked(syncSubscriptionUpdate).mockRejectedValue(error);
    const response = await POST(request());
    expect(response.status).toBe(status);
    expect(await response.json()).toMatchObject({ code, error: expect.any(String) });
  });
});

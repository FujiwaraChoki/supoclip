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

  it("releases a subscription schedule before clearing the cancellation", async () => {
    mockUser({ stripe_subscription_id: "sub_123", subscription_provider: "stripe" });
    const calls: string[] = [];
    const resumed = { id: "sub_123", status: "active", cancel_at_period_end: false };
    const release = vi.fn(async () => { calls.push("release"); return {}; });
    const update = vi.fn(async () => { calls.push("update"); return resumed; });
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn().mockResolvedValue({
          id: "sub_123",
          status: "active",
          cancel_at_period_end: true,
          schedule: { id: "sched_managed" },
        }),
        update,
      },
      subscriptionSchedules: { release, retrieve: vi.fn() },
    } as never);

    const response = await POST();

    expect(response.status).toBe(200);
    expect(release).toHaveBeenCalledWith("sched_managed");
    expect(calls).toEqual(["release", "update"]);
    expect(syncSubscriptionUpdate).toHaveBeenCalledWith(resumed);
  });

  it("leaves a schedule alone when nothing is cancelled", async () => {
    mockUser({ stripe_subscription_id: "sub_123", subscription_provider: "stripe" });
    const release = vi.fn();
    const update = vi.fn();
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn().mockResolvedValue({
          id: "sub_123",
          status: "active",
          cancel_at_period_end: false,
          cancel_at: null,
          schedule: "sched_managed",
        }),
        update,
      },
      subscriptionSchedules: { release, retrieve: vi.fn() },
    } as never);

    expect((await POST()).status).toBe(200);
    expect(release).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it("answers 409 JSON when Stripe refuses the change", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    mockUser({ stripe_subscription_id: "sub_123", subscription_provider: "stripe" });
    vi.mocked(getServerStripeClient).mockReturnValue({
      subscriptions: {
        retrieve: vi.fn().mockResolvedValue({
          id: "sub_123",
          status: "active",
          cancel_at_period_end: true,
          schedule: null,
        }),
        update: vi.fn().mockRejectedValue(
          new Stripe.errors.StripeInvalidRequestError({
            type: "invalid_request_error",
            message: "The subscription is managed by the subscription schedule",
          }),
        ),
      },
    } as never);

    const response = await POST();

    expect(response.status).toBe(409);
    expect(await response.json()).toMatchObject({
      code: "subscription_change_rejected",
      error: "Unable to restart subscription",
    });
    expect(syncSubscriptionUpdate).not.toHaveBeenCalled();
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

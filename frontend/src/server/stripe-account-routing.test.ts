import { beforeEach, describe, expect, it, vi } from "vitest";
import Stripe from "stripe";

const db = {
  user: { findUniqueOrThrow: vi.fn() },
  stripeAccountMigration: { findUnique: vi.fn() },
};
const verifiedStripeClient = vi.fn();

vi.mock("@/lib/stripe-accounts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/stripe-accounts")>()),
  stripeAccountsEnabled: () => true,
  verifiedStripeClient: (id: string) => verifiedStripeClient(id),
  sourceStripeAccountId: () => "acct_source_test",
  checkoutStripeAccountId: () => "acct_checkout_test",
  runWithStripeAccount: (_context: unknown, callback: () => unknown) => callback(),
}));
vi.mock("@/server/prisma", () => ({ getPrismaClient: () => db }));

import { billingAccountRoute } from "./stripe-account-routing";

describe("billingAccountRoute when the account can't be selected", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.spyOn(console, "error").mockImplementation(() => {});
    db.user.findUniqueOrThrow.mockResolvedValue({ stripe_account_id: "acct_test", stripe_customer_id: "cus_test" });
    db.stripeAccountMigration.findUnique.mockResolvedValue(null);
  });

  const route = () => billingAccountRoute("user_test", "cancel", async () => new Response("ran"));

  it("answers Stripe being unreachable with 502", async () => {
    verifiedStripeClient.mockRejectedValue(
      new Stripe.errors.StripeConnectionError({ type: "api_error", message: "offline" }),
    );
    const response = await route();
    expect(response.status).toBe(502);
    expect((await response.json()).code).toBe("billing_unavailable");
  });

  it("answers a Stripe API failure with 502", async () => {
    verifiedStripeClient.mockRejectedValue(
      new Stripe.errors.StripeAPIError({ type: "api_error", message: "upstream" }),
    );
    expect((await route()).status).toBe(502);
  });

  it("answers an invalid request (such as a schedule in the wrong state) with 409", async () => {
    verifiedStripeClient.mockRejectedValue(
      new Stripe.errors.StripeInvalidRequestError({ type: "invalid_request_error", message: "schedule is not active" }),
    );
    const response = await route();
    expect(response.status).toBe(409);
    const body = await response.json();
    expect(body.code).toBe("subscription_change_rejected");
    expect(body.error).not.toContain("schedule is not active");
  });

  it("answers our own lookup failing with a retryable 503", async () => {
    db.user.findUniqueOrThrow.mockRejectedValue(new Error("database unavailable"));
    const response = await route();
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ code: "billing_retry", retryable: true });
    expect(response.headers.get("Retry-After")).toBe("30");
  });

  it("still lets the route's own errors through once it has run", async () => {
    verifiedStripeClient.mockResolvedValue({});
    const failure = new Error("route failed");
    await expect(billingAccountRoute("user_test", "cancel", async () => { throw failure; })).rejects.toBe(failure);
  });
});

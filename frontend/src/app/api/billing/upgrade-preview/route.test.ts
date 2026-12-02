import { POST } from "./route";
import { auth } from "@/lib/auth";
import prisma from "@/lib/prisma";
import { getStripeClient } from "@/lib/stripe";
import { runWithStripeAccount } from "@/lib/stripe-accounts";
import { billingAccountRoute } from "@/server/stripe-account-routing";

vi.mock("@/server/stripe-account-routing", () => ({
  billingAccountRoute: vi.fn(),
}));

vi.mock("next/headers", () => ({
  headers: vi.fn().mockResolvedValue(new Headers()),
}));

vi.mock("@/lib/monetization", () => ({
  monetizationEnabled: true,
}));

vi.mock("@/lib/auth", () => ({
  auth: { api: { getSession: vi.fn() } },
}));

vi.mock("@/lib/prisma", () => ({
  default: { user: { findUnique: vi.fn() } },
}));

vi.mock("@/lib/stripe", () => ({
  getStripeClient: vi.fn(),
}));

const subscriber = {
  stripe_customer_id: "cus_test",
  stripe_subscription_id: "sub_test",
  subscription_provider: "stripe",
  subscription_status: "active",
};

function stripeMock({ interval = "month", currentPrice = "price_pro", lines = [] as unknown[] } = {}) {
  return {
    subscriptions: {
      retrieve: vi.fn().mockResolvedValue({
        id: "sub_test",
        items: { data: [{ id: "si_test", price: { id: currentPrice, recurring: { interval } } }] },
      }),
    },
    invoices: {
      createPreview: vi.fn().mockResolvedValue({ currency: "usd", lines: { data: lines } }),
    },
  };
}

function preview(plan: unknown = "scale") {
  return POST(new Request("http://localhost/api/billing/upgrade-preview", {
    method: "POST",
    body: JSON.stringify({ plan }),
  }));
}

describe("/api/billing/upgrade-preview", () => {
  const env = process.env;

  beforeEach(() => {
    vi.resetAllMocks();
    process.env = {
      ...env,
      STRIPE_PRO_PRICE_ID: "price_pro",
      STRIPE_SCALE_PRICE_ID: "price_scale",
      STRIPE_PRO_ANNUAL_PRICE_ID: "price_pro_annual",
      STRIPE_SCALE_ANNUAL_PRICE_ID: "price_scale_annual",
    };
    vi.mocked(auth.api.getSession).mockResolvedValue({ user: { id: "user-1" } } as never);
    vi.mocked(prisma.user.findUnique).mockResolvedValue(subscriber as never);
    vi.mocked(billingAccountRoute).mockImplementation((_userId, _action, callback) => callback());
  });

  afterAll(() => {
    process.env = env;
  });

  it("sums the proration lines of the previewed plan change", async () => {
    const stripe = stripeMock({
      lines: [
        { amount: -450, parent: { subscription_item_details: { proration: true } } },
        { amount: 1853, parent: { subscription_item_details: { proration: true } } },
        // The next period's full charge is not part of the difference.
        { amount: 2499, parent: { subscription_item_details: { proration: false } } },
      ],
    });
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);

    const response = await preview();

    await expect(response.json()).resolves.toEqual({
      preview: { plan: "scale", interval: "month", prorated_amount: 1403, currency: "usd" },
    });
    expect(stripe.invoices.createPreview).toHaveBeenCalledWith({
      customer: "cus_test",
      subscription: "sub_test",
      subscription_details: {
        items: [{ id: "si_test", price: "price_scale", quantity: 1 }],
        proration_behavior: "create_prorations",
      },
    });
  });

  it("keeps a yearly subscription yearly", async () => {
    const stripe = stripeMock({
      interval: "year",
      currentPrice: "price_pro_annual",
      lines: [{ amount: 9000, proration: true }],
    });
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);

    const body = await (await preview()).json();

    expect(body.preview).toMatchObject({ interval: "year", prorated_amount: 9000 });
    expect(stripe.invoices.createPreview.mock.calls[0][0].subscription_details.items[0].price).toBe("price_scale_annual");
  });

  it("previews with the prices of the Stripe account that bills the subscriber", async () => {
    process.env.STRIPE_SOURCE_ACCOUNT_ID = "acct_source";
    process.env.STRIPE_DESTINATION_ACCOUNT_ID = "acct_destination";
    process.env.STRIPE_DESTINATION_PRO_PRICE_ID = "price_destination_pro";
    process.env.STRIPE_DESTINATION_SCALE_PRICE_ID = "price_destination_scale";
    const stripe = stripeMock({ currentPrice: "price_destination_pro", lines: [{ amount: 700, proration: true }] });
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);
    // The account is only known inside the route's billing scope, as in production.
    vi.mocked(billingAccountRoute).mockImplementation((_userId, _action, callback) =>
      runWithStripeAccount({ accountId: "acct_destination", client: stripe as never }, callback),
    );

    const body = await (await preview()).json();

    expect(body.preview).toMatchObject({ plan: "scale", prorated_amount: 700 });
    expect(stripe.invoices.createPreview.mock.calls[0][0].subscription_details.items[0].price).toBe("price_destination_scale");
  });

  it.each([
    ["no Stripe subscription", { ...subscriber, stripe_subscription_id: null }],
    ["an App Store subscription", { ...subscriber, subscription_provider: "apple" }],
    ["a lapsed subscription", { ...subscriber, subscription_status: "canceled" }],
  ])("has nothing to preview for %s", async (_label, user) => {
    vi.mocked(prisma.user.findUnique).mockResolvedValue(user as never);
    const stripe = stripeMock();
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);

    await expect((await preview()).json()).resolves.toEqual({ preview: null });
    expect(stripe.subscriptions.retrieve).not.toHaveBeenCalled();
  });

  it("has nothing to preview when already on the plan", async () => {
    const stripe = stripeMock({ currentPrice: "price_scale" });
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);

    await expect((await preview()).json()).resolves.toEqual({ preview: null });
    expect(stripe.invoices.createPreview).not.toHaveBeenCalled();
  });

  it("answers without an amount when Stripe fails or owes nothing", async () => {
    const failing = stripeMock();
    failing.invoices.createPreview.mockRejectedValue(new Error("stripe down"));
    vi.mocked(getStripeClient).mockReturnValue(failing as never);
    vi.spyOn(console, "error").mockImplementation(() => {});
    await expect((await preview()).json()).resolves.toEqual({ preview: null });

    vi.mocked(getStripeClient).mockReturnValue(stripeMock({ lines: [{ amount: -300, proration: true }] }) as never);
    await expect((await preview()).json()).resolves.toEqual({ preview: null });
  });

  describe("during a sale", () => {
    const duringSale = new Date("2026-11-28T12:00:00Z");
    const afterSale = new Date("2026-12-07T08:00:00Z");

    afterEach(() => {
      vi.useRealTimers();
    });

    function saleStripe(options: Parameters<typeof stripeMock>[0] = {}) {
      return {
        ...stripeMock(options),
        coupons: { retrieve: vi.fn().mockResolvedValue({ id: "blackfriday-2026", valid: true, percent_off: 40 }) },
      };
    }

    it("previews the upgrade with the sale coupon, so the amount matches what the portal charges", async () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(duringSale);
      // Stripe prices the remaining Creator time "with 40% off" and credits the unused Pro time in full.
      const stripe = saleStripe({
        lines: [
          { amount: -584, parent: { subscription_item_details: { proration: true } } },
          { amount: 876, parent: { subscription_item_details: { proration: true } } },
          { amount: 2499, parent: { subscription_item_details: { proration: false } } },
        ],
      });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await preview();

      await expect(response.json()).resolves.toEqual({
        preview: { plan: "scale", interval: "month", prorated_amount: 292, currency: "usd" },
      });
      expect(stripe.invoices.createPreview).toHaveBeenCalledWith({
        customer: "cus_test",
        subscription: "sub_test",
        discounts: [{ coupon: "blackfriday-2026" }],
        subscription_details: {
          items: [{ id: "si_test", price: "price_scale", quantity: 1 }],
          proration_behavior: "create_prorations",
        },
      });
    });

    it("previews at full price after the sale and for plan changes the sale does not cover", async () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(afterSale);
      const ended = saleStripe({ lines: [{ amount: 877, proration: true }] });
      vi.mocked(getStripeClient).mockReturnValue(ended as never);
      await preview();
      expect(ended.invoices.createPreview.mock.calls[0][0].discounts).toBeUndefined();

      vi.setSystemTime(duringSale);
      const downgrade = saleStripe({ currentPrice: "price_scale", lines: [{ amount: 877, proration: true }] });
      vi.mocked(getStripeClient).mockReturnValue(downgrade as never);
      await preview("pro");
      expect(downgrade.invoices.createPreview.mock.calls[0][0].discounts).toBeUndefined();
    });
  });

  it("refuses unknown plans and signed-out callers", async () => {
    expect((await preview("enterprise")).status).toBe(400);
    vi.mocked(auth.api.getSession).mockResolvedValue(null as never);
    expect((await preview()).status).toBe(401);
  });
});

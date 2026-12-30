import Stripe from "stripe";
import { runWithStripeAccount } from "@/lib/stripe-accounts";
import { POST } from "./route";
import { auth } from "@/lib/auth";
import prisma from "@/lib/prisma";
import { getStripeClient } from "@/lib/stripe";
import { clearPixMandateCache } from "@/server/pix-mandate";
import { captureServerEvent } from "@/server/analytics";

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

vi.mock("@/lib/prisma", () => ({
  default: {
    user: {
      findUnique: vi.fn(),
      update: vi.fn(),
    },
    userAcquisition: {
      findUnique: vi.fn(),
    },
    affiliate: {
      findUnique: vi.fn(),
    },
  },
}));

vi.mock("@/lib/stripe", () => ({
  getStripeClient: vi.fn(),
}));

vi.mock("@/server/analytics", () => ({
  captureServerEvent: vi.fn(),
}));

describe("/api/billing/checkout", () => {
  const env = process.env;

  beforeEach(() => {
    vi.resetAllMocks();
    process.env = {
      ...env,
      STRIPE_PRO_PRICE_ID: "price_pro",
      STRIPE_SCALE_PRICE_ID: "price_scale",
      STRIPE_PRO_ANNUAL_PRICE_ID: "price_pro_annual",
      STRIPE_SCALE_ANNUAL_PRICE_ID: "price_scale_annual",
      NEXT_PUBLIC_APP_URL: "http://localhost:3107",
    };
    vi.mocked(auth.api.getSession).mockResolvedValue({
      user: { id: "user-1", email: "user@example.com", name: "User" },
    } as never);
    vi.mocked(prisma.user.findUnique).mockResolvedValue({
      stripe_customer_id: "cus_123",
      subscription_provider: null,
      subscription_status: "inactive",
    } as never);
  });

  afterAll(() => {
    process.env = env;
  });

  it("creates checkout for the selected Scale plan", async () => {
    const stripe = {
      checkout: {
        sessions: {
          create: vi.fn().mockResolvedValue({ url: "https://checkout.example/scale" }),
        },
      },
      subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
    };
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);

    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "scale" }),
      }),
    );

    expect(response.status).toBe(200);
    expect(stripe.checkout.sessions.create).toHaveBeenCalledWith(
      expect.objectContaining({
        line_items: [{ price: "price_scale", quantity: 1 }],
        metadata: { app: "supoclip", userId: "user-1", plan: "scale", interval: "month" },
        // The Stripe account is shared with Shiori, so SupoClip's branding rides on the session.
        branding_settings: expect.objectContaining({
          display_name: "SupoClip",
          icon: { type: "url", url: "https://www.supoclip.com/logo.png" },
        }),
      }),
    );
    await expect(response.json()).resolves.toEqual({ url: "https://checkout.example/scale" });
  });

  it("expires an unfinished checkout after an hour with a recovery link", async () => {
    const stripe = {
      checkout: {
        sessions: {
          create: vi.fn().mockResolvedValue({ url: "https://checkout.example/pro" }),
        },
      },
      subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
    };
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);
    const before = Math.floor(Date.now() / 1000);

    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "pro" }),
      }),
    );

    expect(response.status).toBe(200);
    const params = stripe.checkout.sessions.create.mock.calls[0][0];
    expect(params.after_expiration).toEqual({ recovery: { enabled: true } });
    expect(params.expires_at).toBeGreaterThanOrEqual(before + 3600);
    expect(params.expires_at).toBeLessThanOrEqual(Math.floor(Date.now() / 1000) + 3600);
  });

  describe("Pix mandate", () => {
    beforeEach(() => clearPixMandateCache());

    function stripeWithPrice(retrieve: ReturnType<typeof vi.fn>) {
      return {
        checkout: {
          sessions: { create: vi.fn().mockResolvedValue({ url: "https://checkout.example/pro" }) },
        },
        prices: { retrieve },
        subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
      };
    }

    function checkout(body: Record<string, unknown>) {
      return POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify(body),
        }),
      );
    }

    it("caps a monthly Pix mandate at twice the price's BRL amount", async () => {
      const retrieve = vi.fn().mockResolvedValue({
        currency: "usd",
        unit_amount: 999,
        currency_options: { usd: { unit_amount: 999 }, brl: { unit_amount: 5999 } },
      });
      const stripe = stripeWithPrice(retrieve);
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro" });

      expect(response.status).toBe(200);
      expect(retrieve).toHaveBeenCalledWith("price_pro", { expand: ["currency_options"] });
      expect(stripe.checkout.sessions.create.mock.calls[0][0].payment_method_options).toEqual({
        pix: { mandate_options: { amount: 11998, payment_schedule: "monthly" } },
      });
    });

    it("uses a yearly schedule for annual prices", async () => {
      const retrieve = vi.fn().mockResolvedValue({
        currency: "usd",
        unit_amount: 9990,
        currency_options: { brl: { unit_amount: 59990 } },
      });
      const stripe = stripeWithPrice(retrieve);
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      await checkout({ plan: "pro", interval: "year" });

      expect(retrieve).toHaveBeenCalledWith("price_pro_annual", { expand: ["currency_options"] });
      expect(stripe.checkout.sessions.create.mock.calls[0][0].payment_method_options).toEqual({
        pix: { mandate_options: { amount: 119980, payment_schedule: "yearly" } },
      });
    });

    it("reads each price once and reuses it for later checkouts", async () => {
      const retrieve = vi.fn().mockResolvedValue({
        currency: "usd",
        unit_amount: 999,
        currency_options: { brl: { unit_amount: 5999 } },
      });
      vi.mocked(getStripeClient).mockReturnValue(stripeWithPrice(retrieve) as never);

      await checkout({ plan: "pro" });
      await checkout({ plan: "pro" });

      expect(retrieve).toHaveBeenCalledTimes(1);
    });

    it("leaves Pix out when the price has no BRL amount", async () => {
      const retrieve = vi.fn().mockResolvedValue({
        currency: "usd",
        unit_amount: 999,
        currency_options: { usd: { unit_amount: 999 } },
      });
      const stripe = stripeWithPrice(retrieve);
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      await checkout({ plan: "pro" });

      expect(stripe.checkout.sessions.create.mock.calls[0][0]).not.toHaveProperty("payment_method_options");
    });

    it("still opens checkout when the price can't be read", async () => {
      const stripe = stripeWithPrice(vi.fn().mockRejectedValue(new Error("Stripe is down")));
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);
      const warn = vi.spyOn(console, "warn").mockImplementation(() => {});

      const response = await checkout({ plan: "pro" });

      expect(response.status).toBe(200);
      expect(stripe.checkout.sessions.create.mock.calls[0][0]).not.toHaveProperty("payment_method_options");
      warn.mockRestore();
    });
  });

  it("uses the annual price when yearly billing is selected", async () => {
    const stripe = {
      checkout: {
        sessions: { create: vi.fn().mockResolvedValue({ url: "https://checkout.example/annual" }) },
      },
      subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
    };
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);

    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "pro", interval: "year" }),
      }),
    );

    expect(response.status).toBe(200);
    expect(stripe.checkout.sessions.create).toHaveBeenCalledWith(
      expect.objectContaining({
        line_items: [{ price: "price_pro_annual", quantity: 1 }],
        metadata: { app: "supoclip", userId: "user-1", plan: "pro", interval: "year" },
      }),
    );
  });

  it("rejects an unknown billing interval", async () => {
    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "pro", interval: "week" }),
      }),
    );

    expect(response.status).toBe(400);
    expect(getStripeClient).not.toHaveBeenCalled();
  });

  it("reports a missing annual price instead of charging monthly", async () => {
    delete process.env.STRIPE_SCALE_ANNUAL_PRICE_ID;
    vi.mocked(getStripeClient).mockReturnValue({ checkout: { sessions: { create: vi.fn() } } } as never);

    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "scale", interval: "year" }),
      }),
    );

    expect(response.status).toBe(500);
    await expect(response.json()).resolves.toEqual({ error: "Stripe yearly price is not configured for scale" });
  });

  describe("creator codes", () => {
    const approvedMaya = { user_id: "creator-1", status: "approved", stripe_promotion_code_id: "promo_maya" };

    function stripeForCheckout(promotionCodes: unknown[] = []) {
      return {
        checkout: {
          sessions: { create: vi.fn().mockResolvedValue({ url: "https://checkout.example/creator" }) },
        },
        promotionCodes: { list: vi.fn().mockResolvedValue({ data: promotionCodes }) },
        subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
      };
    }

    function checkout(body: Record<string, unknown>) {
      return POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify(body),
        }),
      );
    }

    it("applies the creator discount for a signup that came through a creator link", async () => {
      vi.mocked(prisma.userAcquisition.findUnique).mockResolvedValue({ ref: "Maya" } as never);
      vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(approvedMaya as never);
      const stripe = stripeForCheckout();
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro" });

      expect(response.status).toBe(200);
      expect(prisma.affiliate.findUnique).toHaveBeenCalledWith(expect.objectContaining({ where: { slug: "maya" } }));
      const params = stripe.checkout.sessions.create.mock.calls[0][0];
      expect(params).toMatchObject({
        discounts: [{ promotion_code: "promo_maya" }],
        metadata: { app: "supoclip", userId: "user-1", plan: "pro", creator_code: "MAYA" },
        // Commission follows the subscription after the 3-month discount ends.
        subscription_data: { metadata: { userId: "user-1", creator_code: "MAYA" } },
      });
    });

    it("applies a typed code", async () => {
      vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(approvedMaya as never);
      const stripe = stripeForCheckout();
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "scale", code: "MAYA" });

      expect(response.status).toBe(200);
      expect(stripe.checkout.sessions.create.mock.calls[0][0].discounts).toEqual([{ promotion_code: "promo_maya" }]);
    });

    it.each([
      ["doesn't exist", null],
      ["is still pending review", { ...approvedMaya, status: "pending", stripe_promotion_code_id: null }],
      ["was revoked", { ...approvedMaya, status: "revoked" }],
    ])("rejects a typed code that %s", async (_label, affiliate) => {
      vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(affiliate as never);
      const stripe = stripeForCheckout();
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro", code: "MAYA" });

      expect(response.status).toBe(400);
      await expect(response.json()).resolves.toEqual({ error: "That creator code isn't valid", code: "invalid_creator_code" });
      expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();
    });

    it("rejects a creator's own code", async () => {
      vi.mocked(prisma.affiliate.findUnique).mockResolvedValue({ ...approvedMaya, user_id: "user-1" } as never);
      vi.mocked(getStripeClient).mockReturnValue(stripeForCheckout() as never);

      const response = await checkout({ plan: "pro", code: "maya" });

      expect(response.status).toBe(400);
    });

    describe("house codes", () => {
      const houseCode = { id: "promo_ph", promotion: { type: "coupon", coupon: "creator-20-3mo" }, expires_at: null };

      it("applies an active Stripe promotion code on the creator coupon that no creator owns", async () => {
        vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(null as never);
        const stripe = stripeForCheckout([houseCode]);
        vi.mocked(getStripeClient).mockReturnValue(stripe as never);

        const response = await checkout({ plan: "pro", code: "ProductHunt" });

        expect(response.status).toBe(200);
        expect(stripe.promotionCodes.list).toHaveBeenCalledWith({ code: "PRODUCTHUNT", active: true, limit: 1 });
        expect(stripe.checkout.sessions.create.mock.calls[0][0]).toMatchObject({
          discounts: [{ promotion_code: "promo_ph" }],
          metadata: { creator_code: "PRODUCTHUNT" },
        });
      });

      it("applies a house code from the signup ref", async () => {
        vi.mocked(prisma.userAcquisition.findUnique).mockResolvedValue({ ref: "producthunt" } as never);
        vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(null as never);
        const stripe = stripeForCheckout([houseCode]);
        vi.mocked(getStripeClient).mockReturnValue(stripe as never);

        const response = await checkout({ plan: "pro" });

        expect(response.status).toBe(200);
        expect(stripe.checkout.sessions.create.mock.calls[0][0].discounts).toEqual([{ promotion_code: "promo_ph" }]);
      });

      it.each([
        ["is on another coupon", { ...houseCode, promotion: { type: "coupon", coupon: { id: "staff-100" } } }],
        ["has expired", { ...houseCode, expires_at: Math.floor(Date.now() / 1000) - 60 }],
      ])("rejects a Stripe promotion code that %s", async (_label, promotionCode) => {
        vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(null as never);
        const stripe = stripeForCheckout([promotionCode]);
        vi.mocked(getStripeClient).mockReturnValue(stripe as never);

        const response = await checkout({ plan: "pro", code: "PRODUCTHUNT" });

        expect(response.status).toBe(400);
        expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();
      });

      it("never falls back to Stripe for a code a creator holds", async () => {
        vi.mocked(prisma.affiliate.findUnique).mockResolvedValue({ ...approvedMaya, status: "revoked" } as never);
        const stripe = stripeForCheckout([houseCode]);
        vi.mocked(getStripeClient).mockReturnValue(stripe as never);

        const response = await checkout({ plan: "pro", code: "MAYA" });

        expect(response.status).toBe(400);
        expect(stripe.promotionCodes.list).not.toHaveBeenCalled();
      });
    });

    it("checks out at full price when the signup ref is not a creator or house code", async () => {
      vi.mocked(prisma.userAcquisition.findUnique).mockResolvedValue({ ref: "producthunt" } as never);
      vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(null as never);
      const stripe = stripeForCheckout();
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro" });

      expect(response.status).toBe(200);
      const params = stripe.checkout.sessions.create.mock.calls[0][0];
      expect(params.discounts).toBeUndefined();
      expect(params.subscription_data).toBeUndefined();
    });
  });

  it("rejects an unknown billing plan", async () => {
    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "enterprise" }),
      }),
    );

    expect(response.status).toBe(400);
  });

  it("blocks Stripe checkout for active App Store subscriptions", async () => {
    vi.mocked(prisma.user.findUnique).mockResolvedValue({
      stripe_customer_id: null,
      subscription_provider: "apple",
      subscription_status: "active",
    } as never);

    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "pro" }),
      }),
    );

    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toEqual({
      error: "Your subscription is managed through the App Store",
    });
    expect(getStripeClient).not.toHaveBeenCalled();
  });

  it("returns a configuration error when the selected plan has no Stripe price", async () => {
    process.env.STRIPE_SCALE_PRICE_ID = "";

    const response = await POST(
      new Request("http://localhost/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ plan: "scale" }),
      }),
    );

    expect(response.status).toBe(500);
  });

  describe("when the Stripe customer already has a subscription", () => {
    function stripeListing(
      byStatus: Record<string, { id: string; status: string }[]>,
      extras: Record<string, unknown> = {},
    ) {
      return {
        checkout: { sessions: { create: vi.fn() } },
        subscriptions: {
          list: vi.fn().mockImplementation(async ({ status }: { status: string }) => ({
            data: byStatus[status] ?? [],
          })),
          retrieve: vi.fn().mockResolvedValue({
            items: { data: [{ id: "si_1", price: { id: "price_pro" } }] },
          }),
        },
        billingPortal: {
          sessions: { create: vi.fn().mockResolvedValue({ url: "https://portal.example/change" }) },
        },
        ...extras,
      };
    }

    function checkout() {
      return POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify({ plan: "scale" }),
        }),
      );
    }

    it.each(["past_due", "unpaid", "incomplete"])(
      "refuses a second checkout when Stripe has a %s subscription",
      async (status) => {
        const stripe = stripeListing({ [status]: [{ id: "sub_open", status }] });
        vi.mocked(getStripeClient).mockReturnValue(stripe as never);

        const response = await checkout();

        expect(response.status).toBe(409);
        await expect(response.json()).resolves.toEqual({
          error: "Your last payment failed. Update your payment method to keep your plan.",
          code: "existing_subscription_needs_payment",
        });
        expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();
        expect(stripe.billingPortal.sessions.create).not.toHaveBeenCalled();
      },
    );

    it("asks for payment before changing plans when a failed subscription exists beside an active one", async () => {
      const stripe = stripeListing({
        past_due: [{ id: "sub_due", status: "past_due" }],
        active: [{ id: "sub_live", status: "active" }],
      });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout();

      expect(response.status).toBe(409);
      expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();
      expect(stripe.subscriptions.retrieve).not.toHaveBeenCalled();
    });

    it("updates the live subscription in the portal when the database still says free", async () => {
      const stripe = stripeListing({ active: [{ id: "sub_live", status: "active" }] });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout();

      expect(response.status).toBe(200);
      await expect(response.json()).resolves.toEqual({ url: "https://portal.example/change" });
      expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();
      expect(stripe.billingPortal.sessions.create).toHaveBeenCalledWith(
        expect.objectContaining({
          customer: "cus_123",
          flow_data: expect.objectContaining({
            subscription_update_confirm: expect.objectContaining({ subscription: "sub_live" }),
          }),
        }),
      );
    });

    it("checks out when every blocking status is empty", async () => {
      const stripe = stripeListing({});
      stripe.checkout.sessions.create.mockResolvedValue({ url: "https://checkout.example/new" });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout();

      expect(response.status).toBe(200);
      expect(stripe.subscriptions.list.mock.calls.map((call) => call[0].status)).toEqual([
        "past_due",
        "unpaid",
        "incomplete",
        "active",
        "trialing",
      ]);
      expect(stripe.checkout.sessions.create).toHaveBeenCalled();
    });
  });

  describe("for an active Stripe subscriber", () => {
    beforeEach(() => {
      vi.mocked(prisma.user.findUnique).mockResolvedValue({
        stripe_customer_id: "cus_123",
        stripe_subscription_id: "sub_123",
        subscription_provider: "stripe",
        subscription_status: "active",
      } as never);
    });

    function stripeWithSubscription(priceId: string, portalCreate = vi.fn().mockResolvedValue({ url: "https://portal.example/upgrade" })) {
      return {
        checkout: { sessions: { create: vi.fn() } },
        subscriptions: {
          retrieve: vi.fn().mockResolvedValue({ items: { data: [{ id: "si_1", price: { id: priceId } }] } }),
        },
        billingPortal: { sessions: { create: portalCreate } },
      };
    }

    it("confirms the plan change in the billing portal instead of opening a second checkout", async () => {
      const stripe = stripeWithSubscription("price_pro");
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify({ plan: "scale" }),
        }),
      );

      expect(response.status).toBe(200);
      await expect(response.json()).resolves.toEqual({ url: "https://portal.example/upgrade" });
      expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();
      expect(stripe.billingPortal.sessions.create).toHaveBeenCalledWith(
        expect.objectContaining({
          customer: "cus_123",
          flow_data: expect.objectContaining({
            type: "subscription_update_confirm",
            subscription_update_confirm: {
              subscription: "sub_123",
              items: [{ id: "si_1", price: "price_scale", quantity: 1 }],
            },
          }),
        }),
      );
    });

    it("returns a plan change to the page it started from", async () => {
      const stripe = stripeWithSubscription("price_pro");
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      await POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify({ plan: "scale", return_to: "/?resume=generation" }),
        }),
      );

      const args = stripe.billingPortal.sessions.create.mock.calls[0][0];
      expect(args.return_url).toBe("http://localhost:3107/?resume=generation");
      expect(args.flow_data.after_completion.redirect.return_url).toBe(
        "http://localhost:3107/?resume=generation&billing=upgraded",
      );
    });

    it("returns a plan change to Settings by default and ignores outside addresses", async () => {
      const stripe = stripeWithSubscription("price_pro");
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      await POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify({ plan: "scale", return_to: "//evil.example/" }),
        }),
      );

      const args = stripe.billingPortal.sessions.create.mock.calls[0][0];
      expect(args.return_url).toBe("http://localhost:3107/settings");
      expect(args.flow_data.after_completion.redirect.return_url).toBe("http://localhost:3107/settings?billing=upgraded");
    });

    it("rejects switching to the plan they already have", async () => {
      const stripe = stripeWithSubscription("price_scale");
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify({ plan: "scale" }),
        }),
      );

      expect(response.status).toBe(409);
      expect(stripe.billingPortal.sessions.create).not.toHaveBeenCalled();
    });

    it("falls back to the plain portal when plan switching is not enabled", async () => {
      const portalCreate = vi
        .fn()
        .mockRejectedValueOnce(new Error("subscription_update is disabled"))
        .mockResolvedValueOnce({ url: "https://portal.example/home" });
      const stripe = stripeWithSubscription("price_pro", portalCreate);
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);
      vi.spyOn(console, "error").mockImplementation(() => {});

      const response = await POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify({ plan: "scale" }),
        }),
      );

      expect(response.status).toBe(200);
      await expect(response.json()).resolves.toEqual({ url: "https://portal.example/home" });
    });
  });

  describe("during a sale", () => {
    const duringSale = new Date("2026-11-28T12:00:00Z");
    const afterSale = new Date("2026-12-07T08:00:00Z");

    function stripeWithCoupon(coupon: unknown) {
      return {
        checkout: {
          sessions: { create: vi.fn().mockResolvedValue({ url: "https://checkout.example/sale" }) },
        },
        coupons: {
          retrieve: coupon instanceof Error ? vi.fn().mockRejectedValue(coupon) : vi.fn().mockResolvedValue(coupon),
        },
        promotionCodes: { list: vi.fn().mockResolvedValue({ data: [] }) },
        subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
      };
    }

    function checkout(body: Record<string, unknown>) {
      return POST(
        new Request("http://localhost/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify(body),
        }),
      );
    }

    afterEach(() => {
      vi.useRealTimers();
    });

    it("applies the sale coupon to a new subscription", async () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(duringSale);
      const stripe = stripeWithCoupon({ id: "blackfriday-2026", valid: true, percent_off: 40 });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro", interval: "year" });

      expect(response.status).toBe(200);
      expect(stripe.coupons.retrieve).toHaveBeenCalledWith("blackfriday-2026");
      expect(stripe.checkout.sessions.create.mock.calls[0][0]).toMatchObject({
        discounts: [{ coupon: "blackfriday-2026" }],
        metadata: { plan: "pro", interval: "year", sale: "black-friday-2026" },
      });
    });

    it("applies the sale to monthly plans too", async () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(duringSale);
      const stripe = stripeWithCoupon({ id: "blackfriday-2026", valid: true, percent_off: 40 });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro", interval: "month" });

      expect(response.status).toBe(200);
      expect(stripe.checkout.sessions.create.mock.calls[0][0]).toMatchObject({
        discounts: [{ coupon: "blackfriday-2026" }],
        metadata: { plan: "pro", interval: "month", sale: "black-friday-2026" },
      });
    });

    it("prefers the sale over a creator code but keeps the creator's attribution", async () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(duringSale);
      vi.mocked(prisma.affiliate.findUnique).mockResolvedValue(
        { user_id: "creator-1", status: "approved", stripe_promotion_code_id: "promo_maya" } as never,
      );
      const stripe = stripeWithCoupon({ id: "blackfriday-2026", valid: true, percent_off: 40 });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "scale", interval: "year", code: "MAYA" });

      expect(response.status).toBe(200);
      const params = stripe.checkout.sessions.create.mock.calls[0][0];
      expect(params.discounts).toEqual([{ coupon: "blackfriday-2026" }]);
      expect(params.subscription_data).toEqual({ metadata: { userId: "user-1", creator_code: "MAYA" } });
    });

    it.each([
      ["is missing from the Stripe account", new Error("No such coupon")],
      ["has been deleted or expired", { id: "blackfriday-2026", valid: false, percent_off: 40 }],
      ["has a different discount", { id: "blackfriday-2026", valid: true, percent_off: 10 }],
    ])("checks out at full price when the coupon %s", async (_label, coupon) => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(duringSale);
      const error = vi.spyOn(console, "error").mockImplementation(() => {});
      const stripe = stripeWithCoupon(coupon);
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro", interval: "year" });

      expect(response.status).toBe(200);
      const params = stripe.checkout.sessions.create.mock.calls[0][0];
      expect(params.discounts).toBeUndefined();
      expect(params.metadata.sale).toBeUndefined();
      error.mockRestore();
    });

    it("stops discounting when the sale ends", async () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(afterSale);
      const stripe = stripeWithCoupon({ id: "blackfriday-2026", valid: true, percent_off: 40 });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);

      const response = await checkout({ plan: "pro", interval: "year" });

      expect(response.status).toBe(200);
      expect(stripe.coupons.retrieve).not.toHaveBeenCalled();
      expect(stripe.checkout.sessions.create.mock.calls[0][0].discounts).toBeUndefined();
    });
  });

  describe("plan change during a sale", () => {
    const duringSale = new Date("2026-11-28T12:00:00Z");
    const afterSale = new Date("2026-12-07T08:00:00Z");
    const coupon = { id: "blackfriday-2026", valid: true, percent_off: 40 };

    beforeEach(() => {
      vi.mocked(prisma.user.findUnique).mockResolvedValue({
        stripe_customer_id: "cus_123",
        stripe_subscription_id: "sub_123",
        subscription_provider: "stripe",
        subscription_status: "active",
      } as never);
    });

    afterEach(() => {
      vi.useRealTimers();
    });

    function stripeOnPrice(priceId: string, discounts: unknown[] = []) {
      return {
        checkout: { sessions: { create: vi.fn() } },
        coupons: { retrieve: vi.fn().mockResolvedValue(coupon) },
        subscriptions: {
          retrieve: vi.fn().mockResolvedValue({ items: { data: [{ id: "si_1", price: { id: priceId } }] }, discounts }),
        },
        billingPortal: { sessions: { create: vi.fn().mockResolvedValue({ url: "https://portal.example/upgrade" }) } },
      };
    }

    async function change(body: Record<string, unknown>, now: Date, stripe: ReturnType<typeof stripeOnPrice>) {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(now);
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);
      const response = await POST(
        new Request("http://localhost/api/billing/checkout", { method: "POST", body: JSON.stringify(body) }),
      );
      expect(response.status).toBe(200);
      return stripe.billingPortal.sessions.create.mock.calls[0][0].flow_data.subscription_update_confirm;
    }

    it("puts the sale coupon on a Pro subscriber's switch to Creator", async () => {
      const stripe = stripeOnPrice("price_pro");

      const update = await change({ plan: "scale" }, duringSale, stripe);

      expect(update).toEqual({
        subscription: "sub_123",
        items: [{ id: "si_1", price: "price_scale", quantity: 1 }],
        discounts: [{ coupon: "blackfriday-2026" }],
      });
      expect(stripe.subscriptions.retrieve).toHaveBeenCalledWith("sub_123", { expand: ["discounts.source.coupon"] });
    });

    it("covers yearly subscribers and the grandfathered Pro price", async () => {
      process.env.STRIPE_PRO_LEGACY_PRICE_IDS = "price_pro_old";
      const yearly = await change({ plan: "scale", interval: "year" }, duringSale, stripeOnPrice("price_pro_annual"));
      expect(yearly.items[0].price).toBe("price_scale_annual");
      expect(yearly.discounts).toEqual([{ coupon: "blackfriday-2026" }]);

      const legacy = await change({ plan: "scale" }, duringSale, stripeOnPrice("price_pro_old"));
      expect(legacy.discounts).toEqual([{ coupon: "blackfriday-2026" }]);
    });

    it("replaces a smaller discount such as a creator code", async () => {
      const twentyOff = { source: { coupon: { id: "creator-20-3mo", percent_off: 20 } } };

      const update = await change({ plan: "scale" }, duringSale, stripeOnPrice("price_pro", [twentyOff]));

      expect(update.discounts).toEqual([{ coupon: "blackfriday-2026" }]);
    });

    it("keeps a discount the subscription already has when it is the sale or better", async () => {
      const sale = { source: { coupon: { id: "blackfriday-2026", percent_off: 40 } } };
      const deeper = { source: { coupon: { id: "friends", percent_off: 60 } } };
      const fixed = { source: { coupon: { id: "ten-off", percent_off: null, amount_off: 1000 } } };

      for (const existing of [sale, deeper, fixed]) {
        const update = await change({ plan: "scale" }, duringSale, stripeOnPrice("price_pro", [existing]));
        expect(update.discounts).toBeUndefined();
      }
    });

    it("gives nothing once the sale has ended", async () => {
      const stripe = stripeOnPrice("price_pro");

      const update = await change({ plan: "scale" }, afterSale, stripe);

      expect(update.discounts).toBeUndefined();
      expect(stripe.coupons.retrieve).not.toHaveBeenCalled();
    });

    it("does not discount other plan changes", async () => {
      // Downgrade, switching Pro to yearly billing, and Creator to yearly billing.
      const downgrade = await change({ plan: "pro" }, duringSale, stripeOnPrice("price_scale"));
      expect(downgrade.discounts).toBeUndefined();

      const yearlyPro = await change({ plan: "pro", interval: "year" }, duringSale, stripeOnPrice("price_pro"));
      expect(yearlyPro.discounts).toBeUndefined();

      const yearlyCreator = await change({ plan: "scale", interval: "year" }, duringSale, stripeOnPrice("price_scale"));
      expect(yearlyCreator.discounts).toBeUndefined();
    });

    it("still opens the plan change at the regular price when the portal rejects the coupon", async () => {
      const stripe = stripeOnPrice("price_pro");
      stripe.billingPortal.sessions.create
        .mockRejectedValueOnce(new Error("coupon cannot be applied"))
        .mockResolvedValueOnce({ url: "https://portal.example/upgrade" });
      vi.mocked(getStripeClient).mockReturnValue(stripe as never);
      vi.spyOn(console, "error").mockImplementation(() => {});
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(duringSale);

      const response = await POST(
        new Request("http://localhost/api/billing/checkout", { method: "POST", body: JSON.stringify({ plan: "scale" }) }),
      );

      await expect(response.json()).resolves.toEqual({ url: "https://portal.example/upgrade" });
      const [first, second] = stripe.billingPortal.sessions.create.mock.calls.map((call) => call[0]);
      expect(first.flow_data.subscription_update_confirm.discounts).toEqual([{ coupon: "blackfriday-2026" }]);
      expect(second.flow_data.type).toBe("subscription_update_confirm");
      expect(second.flow_data.subscription_update_confirm.discounts).toBeUndefined();
    });

    it("switches without the discount when the coupon is missing from the account", async () => {
      const stripe = stripeOnPrice("price_pro");
      stripe.coupons.retrieve.mockRejectedValue(new Error("No such coupon"));
      vi.spyOn(console, "error").mockImplementation(() => {});

      const update = await change({ plan: "scale" }, duringSale, stripe);

      expect(update.discounts).toBeUndefined();
    });
  });
});

describe("/api/billing/checkout analytics", () => {
  const env = process.env;

  beforeEach(() => {
    vi.resetAllMocks();
    process.env = {
      ...env,
      STRIPE_PRO_PRICE_ID: "price_pro",
      STRIPE_PRO_ANNUAL_PRICE_ID: "price_pro_annual",
      NEXT_PUBLIC_APP_URL: "http://localhost:3107",
    };
    vi.mocked(auth.api.getSession).mockResolvedValue({
      user: { id: "user-1", email: "user@example.com", name: "User" },
    } as never);
    vi.mocked(prisma.user.findUnique).mockResolvedValue({
      stripe_customer_id: "cus_123",
      subscription_provider: null,
      subscription_status: "inactive",
    } as never);
  });

  afterAll(() => {
    process.env = env;
  });

  it("sends checkout_started for the signed-in user when Checkout opens", async () => {
    vi.mocked(getStripeClient).mockReturnValue({
      checkout: { sessions: { create: vi.fn().mockResolvedValue({ url: "https://checkout.example/pro" }) } },
      subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
    } as never);

    const response = await POST(new Request("http://localhost/api/billing/checkout", {
      method: "POST",
      body: JSON.stringify({ plan: "pro", interval: "year" }),
    }));

    expect(response.status).toBe(200);
    expect(captureServerEvent).toHaveBeenCalledExactlyOnceWith({
      event: "checkout_started",
      distinctId: "user-1",
      properties: { plan: "pro", interval: "year", provider: "stripe", has_creator_code: false, flow: "checkout" },
    });
  });

  it("does not send checkout_started when Checkout could not be created", async () => {
    vi.mocked(getStripeClient).mockReturnValue({
      checkout: { sessions: { create: vi.fn().mockResolvedValue({ url: null }) } },
      subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
    } as never);

    const response = await POST(new Request("http://localhost/api/billing/checkout", {
      method: "POST",
      body: JSON.stringify({ plan: "pro" }),
    }));

    expect(response.status).toBe(500);
    expect(captureServerEvent).not.toHaveBeenCalled();
  });
});

describe("destination tax request contract", () => {
  it("adds exclusive-account automatic tax and required billing information to the actual session", async () => {
    vi.resetAllMocks();
    vi.mocked(auth.api.getSession).mockResolvedValue({
      user: { id: "synthetic", email: "synthetic@example.invalid" },
    } as never);
    vi.mocked(prisma.user.findUnique).mockResolvedValue({
      stripe_customer_id: "cus_owned",
      stripe_account_id: "acct_destination",
      subscription_status: "inactive",
    } as never);
    const stripe = {
      checkout: {
        sessions: {
          create: vi
            .fn()
            .mockResolvedValue({
              url: "https://checkout.stripe.com/synthetic",
            }),
        },
      },
      subscriptions: { list: vi.fn().mockResolvedValue({ data: [] }) },
    };
    vi.mocked(getStripeClient).mockReturnValue(stripe as never);
    const keys = [
      "STRIPE_SOURCE_ACCOUNT_ID",
      "STRIPE_DESTINATION_ACCOUNT_ID",
      "STRIPE_DESTINATION_REQUIRED_TAX_REGISTRATION_IDS",
      "STRIPE_DESTINATION_PRO_PRICE_ID",
    ];
    const saved = new Map(keys.map((key) => [key, process.env[key]]));
    const sdk = new Stripe("sk_test_synthetic", {
      httpClient: Stripe.createFetchHttpClient(async () => {
        throw new Error("External network forbidden");
      }),
    });
    vi.spyOn(sdk.tax.settings, "retrieve").mockResolvedValue({
      status: "active",
      defaults: { tax_behavior: "exclusive" },
    } as Stripe.Response<Stripe.Tax.Settings>);
    vi.spyOn(sdk.tax.registrations, "retrieve").mockResolvedValue({
      id: "taxreg_confirmed",
      country: "IE",
      country_options: { ie: { type: "oss_non_union" } },
      status: "active",
      active_from: 1,
    } as Stripe.Response<Stripe.Tax.Registration>);
    try {
      process.env.STRIPE_SOURCE_ACCOUNT_ID = "acct_source";
      process.env.STRIPE_DESTINATION_ACCOUNT_ID = "acct_destination";
      process.env.STRIPE_DESTINATION_REQUIRED_TAX_REGISTRATION_IDS =
        "taxreg_confirmed";
      process.env.STRIPE_DESTINATION_PRO_PRICE_ID = "price_destination_pro";
      const response = await runWithStripeAccount(
        { accountId: "acct_destination", client: sdk },
        () =>
          POST(
            new Request("http://localhost/api/billing/checkout", {
              method: "POST",
              body: JSON.stringify({ plan: "pro" }),
            }),
          ),
      );
      expect(response.status).toBe(200);
      expect(stripe.checkout.sessions.create).toHaveBeenCalledWith(
        expect.objectContaining({
          automatic_tax: { enabled: true },
          billing_address_collection: "required",
          tax_id_collection: { enabled: true },
        }),
      );
      const params = vi
        .mocked(stripe.checkout.sessions.create)
        .mock.calls.at(-1)?.[0];
      expect(params).not.toHaveProperty("payment_method_types");
    } finally {
      for (const key of keys) {
        const value = saved.get(key);
        if (value === undefined) delete process.env[key];
        else process.env[key] = value;
      }
    }
  });
});

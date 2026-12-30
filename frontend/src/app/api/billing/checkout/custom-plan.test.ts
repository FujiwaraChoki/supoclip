// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from "vitest";
import { POST as checkout } from "./route";
import { DELETE as revoke, POST as offer } from "@/app/api/admin/users/[id]/custom-plan/route";

type StripeCreate = (params: Record<string, unknown>, options?: object) => Promise<{ id?: string; url?: string }>;
type Plan = Record<string, unknown> & { id: string };

const mocks = vi.hoisted(() => ({
  plans: [] as Plan[],
  user: {} as Record<string, unknown>,
  signedIn: "customer",
  admin: true,
  ref: null as string | null,
  stripe: null as unknown,
  hosted: { monetizationEnabled: true },
}));

/** Enough of Prisma's `where` for the custom plan queries. */
const matches = (row: Plan, where: Record<string, unknown>) =>
  Object.entries(where).every(([key, value]) => (row[key] ?? null) === value);

const db = vi.hoisted(() => ({ client: {} as Record<string, unknown> }));
vi.mock("@/server/prisma", () => ({ getPrismaClient: () => db.client }));
vi.mock("@/lib/prisma", () => ({ default: new Proxy({}, { get: (_, key) => db.client[key as string] }) }));
vi.mock("next/headers", () => ({ headers: vi.fn(async () => new Headers()) }));
vi.mock("@/lib/monetization", () => mocks.hosted);
vi.mock("@/lib/auth", () => ({
  auth: { api: { getSession: async () => ({ user: { id: mocks.signedIn, email: "customer@example.com", name: "Customer" } }) } },
}));
vi.mock("@/server/session", () => ({ getServerSession: async () => (mocks.signedIn ? { user: { id: mocks.signedIn } } : null) }));
vi.mock("@/lib/stripe", () => ({ getStripeClient: () => mocks.stripe }));
vi.mock("@/server/analytics", () => ({ captureServerEvent: vi.fn() }));
vi.mock("@/server/affiliates", () => ({
  findCreatorOffer: async (_: unknown, code: string) => ({ code, promotionCodeId: "promo_1", affiliateUserId: "creator" }),
  INVALID_CREATOR_CODE: "invalid_creator_code",
}));

function fakeStripe(subscription?: Record<string, unknown>) {
  const sessions = new Map<string, { id: string; status: string }>();
  return {
    sessions,
    prices: {
      retrieve: vi.fn(async (id: string) =>
        id === "price_scale"
          ? { id, tax_behavior: "exclusive", product: { id: "prod_creator", tax_code: "txcd_10000000" } }
          : { id, product: "prod_custom" }),
      create: vi.fn<StripeCreate>(async () => ({ id: "price_custom" })),
      update: vi.fn(async () => ({})),
    },
    checkout: { sessions: {
      create: vi.fn<StripeCreate>(async () => {
        const session = { id: `cs_${sessions.size + 1}`, url: `https://checkout.example/${sessions.size + 1}`, status: "open" };
        sessions.set(session.id, session);
        return session;
      }),
      retrieve: vi.fn(async (id: string) => {
        if (!sessions.has(id)) throw Object.assign(new Error("No such session"), { code: "resource_missing" });
        return sessions.get(id);
      }),
      expire: vi.fn(async (id: string) => { sessions.get(id)!.status = "expired"; }),
    } },
    subscriptions: { list: vi.fn(async () => ({ data: [] })), retrieve: vi.fn(async () => subscription) },
    billingPortal: {
      configurations: { create: vi.fn<StripeCreate>(async () => ({ id: "bpc_custom" })), retrieve: vi.fn() },
      sessions: { create: vi.fn<StripeCreate>(async () => ({ url: "https://portal.example/change" })) },
    },
  };
}

const redeem = (code: string) =>
  checkout(new Request("https://example.com/api/billing/checkout", { method: "POST", body: JSON.stringify({ custom_plan_code: code }) }));

const admin = (handler: typeof offer, body: unknown, userId = "customer") => {
  mocks.signedIn = "admin";
  const response = handler(
    new Request("https://example.com", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    { params: Promise.resolve({ id: userId }) },
  );
  return response.finally(() => { mocks.signedIn = "customer"; });
};

async function newOffer(terms = { priceCents: 39900, minutes: 12000 }) {
  const response = await admin(offer, terms);
  expect(response.status).toBe(201);
  return (await response.json()) as { id: string; code: string };
}

describe("custom plans", () => {
  let stripe: ReturnType<typeof fakeStripe>;
  const use = (next: ReturnType<typeof fakeStripe>) => { mocks.stripe = stripe = next; };

  beforeEach(() => {
    process.env.STRIPE_SCALE_PRICE_ID = "price_scale";
    mocks.plans = [];
    mocks.user = { stripe_customer_id: "cus_1", stripe_subscription_id: null, subscription_provider: null, subscription_status: "inactive" };
    mocks.admin = true;
    mocks.ref = null;
    mocks.hosted.monetizationEnabled = true;
    use(fakeStripe());
    const update = (where: Record<string, unknown>, data: object) => {
      const rows = mocks.plans.filter((row) => matches(row, where));
      for (const row of rows) Object.assign(row, data);
      return { count: rows.length };
    };
    db.client = {
      user: { findUnique: async () => ({ ...mocks.user, is_admin: mocks.admin }) },
      userAcquisition: { findUnique: async () => ({ ref: mocks.ref }) },
      customPlan: {
        create: async ({ data }: { data: Record<string, unknown> }) => {
          if (mocks.plans.some((row) => matches(row, { user_id: data.user_id, redeemed_at: null, revoked_at: null }))) {
            throw Object.assign(new Error("unique"), { code: "P2002" });
          }
          const row = {
            id: `plan-${mocks.plans.length + 1}`, redeemed_at: null, revoked_at: null, stripe_price_id: null,
            stripe_account_id: null, stripe_checkout_session_id: null, stripe_portal_configuration_id: null, ...data,
          };
          mocks.plans.push(row);
          return row;
        },
        findFirst: async ({ where }: { where: Record<string, unknown> }) => {
          const row = mocks.plans.find((plan) => matches(plan, where));
          return row ? { ...row } : null;
        },
        findUniqueOrThrow: async ({ where }: { where: Record<string, unknown> }) => ({ ...mocks.plans.find((plan) => matches(plan, where))! }),
        update: async ({ where, data }: { where: Record<string, unknown>; data: object }) => update(where, data),
        updateMany: async ({ where, data }: { where: Record<string, unknown>; data: object }) => update(where, data),
      },
    };
  });

  it("sells the offer to its account at exactly the agreed price, crediting the creator who referred it", async () => {
    mocks.ref = "maya";
    const { id, code } = await newOffer();
    expect(code).toMatch(/^SUPO-[2-9A-Z]{4}-[2-9A-Z]{4}$/);

    const response = await redeem(`  ${code.toLowerCase()} `);
    expect(await response.json()).toEqual({ url: "https://checkout.example/1" });
    expect(stripe.prices.create).toHaveBeenCalledWith(
      expect.objectContaining({
        currency: "usd", unit_amount: 39900, recurring: { interval: "month" }, tax_behavior: "exclusive",
        product_data: expect.objectContaining({ name: "SupoClip Custom (12,000 minutes a month)", tax_code: "txcd_10000000" }),
      }),
      { idempotencyKey: `custom-plan:${id}:price` },
    );
    const session = stripe.checkout.sessions.create.mock.calls[0][0];
    expect(session).toMatchObject({
      line_items: [{ price: "price_custom", quantity: 1 }],
      metadata: { plan: "scale", custom_plan_id: id, creator_code: "maya" },
      subscription_data: { metadata: { creator_code: "maya" } },
    });
    expect(session).not.toHaveProperty("discounts");
    // A recovery link would outlive a revoked offer.
    expect(session).not.toHaveProperty("after_expiration");
  });

  it("refuses a code that belongs to another account, was redeemed or was revoked", async () => {
    const { id, code } = await newOffer();
    const refused = async () => {
      const response = await redeem(code);
      expect(response.status).toBe(400);
      expect(await response.json()).toMatchObject({ code: "invalid_custom_plan_code" });
    };
    mocks.signedIn = "someone-else";
    await refused();
    mocks.signedIn = "customer";
    mocks.plans[0].redeemed_at = new Date();
    await refused();
    mocks.plans[0].redeemed_at = null;
    expect((await admin(revoke, { id })).status).toBe(200);
    await refused();
    expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();
  });

  it("keeps one open checkout per code, so it can't be paid twice", async () => {
    const { code } = await newOffer();
    await redeem(code);
    expect((await redeem(code)).status).toBe(200);
    expect([...stripe.sessions.values()].map((session) => session.status)).toEqual(["expired", "open"]);
    expect(stripe.prices.create).toHaveBeenCalledOnce();

    stripe.sessions.get("cs_2")!.status = "complete";
    expect((await redeem(code)).status).toBe(409);
    expect(stripe.sessions.get("cs_3")!.status).toBe("expired");
  });

  it("still opens when the last checkout was in the Stripe account the customer moved away from", async () => {
    const { code } = await newOffer();
    await redeem(code);
    stripe.sessions.clear();
    expect((await redeem(code)).status).toBe(200);
  });

  it("closes a checkout that opened while the offer was being revoked", async () => {
    const { id, code } = await newOffer();
    const create = stripe.checkout.sessions.create.getMockImplementation()!;
    stripe.checkout.sessions.create.mockImplementation(async (params) => {
      await admin(revoke, { id });
      return create(params);
    });
    expect((await redeem(code)).status).toBe(409);
    expect(stripe.sessions.get("cs_1")!.status).toBe("expired");
  });

  it("closes the open checkout and the price when an offer is revoked", async () => {
    const { id, code } = await newOffer();
    await redeem(code);
    expect((await admin(revoke, { id }, "another-account")).status).toBe(409);
    expect((await admin(revoke, { id })).status).toBe(200);
    expect(stripe.sessions.get("cs_1")!.status).toBe("expired");
    expect(stripe.prices.update).toHaveBeenCalledWith("price_custom", { active: false });
    expect((await admin(revoke, { id })).status).toBe(409);
  });

  describe("for someone who already subscribes", () => {
    const subscription = (discounts: unknown[] = []) => ({
      id: "sub_1", discounts, items: { data: [{ id: "si_1", price: { id: "price_scale" } }] },
    });
    beforeEach(() => {
      Object.assign(mocks.user, { stripe_subscription_id: "sub_1", subscription_provider: "stripe", subscription_status: "active" });
    });

    it("confirms the change of the same subscription in a portal that sells only this price", async () => {
      use(fakeStripe(subscription()));
      const { code } = await newOffer();
      expect(await (await redeem(code)).json()).toEqual({ url: "https://portal.example/change" });
      expect(stripe.billingPortal.configurations.create.mock.calls[0][0]).toMatchObject({
        features: { subscription_update: {
          enabled: true, proration_behavior: "always_invoice", billing_cycle_anchor: "now",
          products: [{ product: "prod_custom", prices: ["price_custom"] }],
        } },
      });
      expect(stripe.billingPortal.sessions.create.mock.calls[0][0]).toMatchObject({
        configuration: "bpc_custom",
        flow_data: { subscription_update_confirm: { subscription: "sub_1", items: [{ id: "si_1", price: "price_custom" }] } },
      });
      expect(stripe.checkout.sessions.create).not.toHaveBeenCalled();

      await redeem(code);
      expect(stripe.billingPortal.configurations.create).toHaveBeenCalledOnce();
    });

    it("stops when a running discount would cut the agreed price", async () => {
      use(fakeStripe(subscription([{ id: "di_1" }])));
      const { code } = await newOffer();
      expect((await redeem(code)).status).toBe(409);
      expect(stripe.billingPortal.sessions.create).not.toHaveBeenCalled();
    });

    it("says so when Stripe refuses the change, instead of opening a portal without the plan", async () => {
      vi.spyOn(console, "error").mockImplementation(() => {});
      use(fakeStripe(subscription()));
      stripe.billingPortal.sessions.create.mockRejectedValue(new Error("no"));
      const { code } = await newOffer();
      expect((await redeem(code)).status).toBe(502);
      expect(stripe.billingPortal.sessions.create).toHaveBeenCalledOnce();
    });
  });

  it("lets only admins of a hosted install make offers, one open offer per account", async () => {
    const terms = { priceCents: 39900, minutes: 12000 };
    mocks.admin = false;
    expect((await admin(offer, terms)).status).toBe(403);
    expect((await admin(revoke, { id: "plan-1" })).status).toBe(403);
    mocks.admin = true;
    mocks.hosted.monetizationEnabled = false;
    expect((await admin(offer, terms)).status).toBe(404);
    mocks.hosted.monetizationEnabled = true;
    await newOffer(terms);
    expect((await admin(offer, terms)).status).toBe(409);
    expect(mocks.plans).toHaveLength(1);
    expect(mocks.plans[0].created_by).toBe("admin");
  });

  it.each([{ priceCents: 0 }, { priceCents: 99 }, { priceCents: 1_000_001 }, { priceCents: 100.5 }, { priceCents: "39900" },
    { minutes: 0 }, { minutes: 1.5 }, { minutes: 1_000_001 }, { minutes: null }])("rejects the terms %j", async (terms) => {
    expect((await admin(offer, { priceCents: 39900, minutes: 12000, ...terms })).status).toBe(400);
    expect(mocks.plans).toHaveLength(0);
  });
});

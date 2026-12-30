// The routes, the account routing and the webhook dispatcher run for real; only the two
// Stripe accounts and the database table behind Prisma are in-memory stand-ins.
import type Stripe from "stripe";
import { runWithStripeAccount } from "@/lib/stripe-accounts";

type Row = Record<string, unknown>;

const mocks = vi.hoisted(() => ({
  db: {} as Record<string, unknown>,
  client: vi.fn(),
  session: vi.fn(),
  backend: vi.fn(),
}));

vi.mock("next/headers", () => ({ headers: vi.fn(async () => new Headers()) }));
vi.mock("@/lib/monetization", () => ({ monetizationEnabled: true }));
vi.mock("@/lib/auth", () => ({ auth: { api: { getSession: mocks.session } } }));
vi.mock("@/server/session", () => ({ getServerSession: mocks.session }));
vi.mock("@/lib/prisma", () => ({ default: mocks.db }));
vi.mock("@/server/backend-api", () => ({ fetchBackend: mocks.backend }));
vi.mock("@/server/tilly", () => ({ trackTillySubscriptionStarted: vi.fn() }));
vi.mock("@/server/analytics", async (original) => ({
  ...(await original<typeof import("@/server/analytics")>()),
  captureServerEvent: vi.fn(),
}));
vi.mock("@/lib/stripe-accounts", async (original) => ({
  ...(await original<typeof import("@/lib/stripe-accounts")>()),
  verifiedStripeClient: mocks.client,
}));

import { POST as checkoutRoute } from "@/app/api/billing/checkout/route";
import { POST as portalRoute } from "@/app/api/billing/portal/route";
import { POST as teamCheckoutRoute } from "@/app/api/teams/[teamId]/billing/checkout/route";
import { dispatchBillingEvent } from "@/server/stripe-billing-webhook";

const OLD = "acct_old";
const NEW = "acct_new";

function matches(row: Row, where: Row): boolean {
  return Object.entries(where).every(([key, want]) => {
    if (key === "OR") return (want as Row[]).some((part) => matches(row, part));
    if (key === "AND") return (want as Row[]).every((part) => matches(row, part));
    const value = row[key] ?? null;
    if (want && typeof want === "object") {
      if ("not" in want) return value !== want.not;
      if ("in" in want) return (want.in as unknown[]).includes(value);
      if ("is" in want) return value === want.is;
      throw new Error(`Unsupported filter on ${key}`);
    }
    return value === want;
  });
}

function table(rows: Row[]) {
  const find = async ({ where }: { where: Row }) => {
    const row = rows.find((candidate) => matches(candidate, where));
    return row ? { ...row } : null;
  };
  const updateMany = async ({ where, data }: { where: Row; data: Row }) => {
    const found = rows.filter((row) => matches(row, where));
    for (const row of found) Object.assign(row, data);
    return { count: found.length };
  };
  return {
    findUnique: find,
    findFirst: find,
    findMany: async ({ where }: { where: Row }) => rows.filter((row) => matches(row, where)),
    findUniqueOrThrow: async (args: { where: Row }) => {
      const row = await find(args);
      if (!row) throw new Error("Not found");
      return row;
    },
    updateMany,
    update: updateMany,
  };
}

/** One Stripe account. It refuses customers and prices of the other one, as Stripe does. */
function account(id: string) {
  const subscriptions: Row[] = [];
  const sessions: Row[] = [];
  const customers: string[] = [];
  const byKey = new Map<string, string>();
  const own = (customer: unknown) => {
    if (!String(customer).startsWith(`cus_${id}`)) throw new Error(`No such customer: ${customer}`);
  };
  const client = {
    customers: {
      create: vi.fn(async (_params: unknown, options?: { idempotencyKey?: string }) => {
        const key = options?.idempotencyKey ?? `none-${customers.length}`;
        if (!byKey.has(key)) {
          byKey.set(key, `cus_${id}_created_${customers.length + 1}`);
          customers.push(byKey.get(key)!);
        }
        return { id: byKey.get(key)! };
      }),
    },
    subscriptions: {
      list: vi.fn(async ({ customer, status }: Row) => {
        own(customer);
        return { data: subscriptions.filter((sub) => sub.customer === customer && sub.status === status) };
      }),
      retrieve: vi.fn(async (subId: string) => subscriptions.find((sub) => sub.id === subId)),
      cancel: vi.fn(async (subId: string) =>
        Object.assign(subscriptions.find((sub) => sub.id === subId)!, { status: "canceled" }),
      ),
    },
    checkout: {
      sessions: {
        list: vi.fn(async ({ customer, status }: Row) => {
          own(customer);
          return { data: sessions.filter((s) => s.customer === customer && s.status === status) };
        }),
        expire: vi.fn(async (sessionId: string) =>
          Object.assign(sessions.find((s) => s.id === sessionId)!, { status: "expired" }),
        ),
        retrieve: vi.fn(async (sessionId: string) => sessions.find((s) => s.id === sessionId)),
        create: vi.fn(async (params: { customer: string; line_items: { price: string }[] }) => {
          own(params.customer);
          for (const item of params.line_items) {
            if (!item.price.startsWith(`price_${id}`)) throw new Error(`No such price: ${item.price}`);
          }
          return { id: "cs_created", url: `https://checkout.example/${id}` };
        }),
      },
    },
    billingPortal: {
      sessions: {
        create: vi.fn(async ({ customer }: Row) => {
          own(customer);
          return { url: `https://portal.example/${id}` };
        }),
      },
    },
    prices: { retrieve: vi.fn(async () => ({ currency_options: {} })) },
    coupons: { retrieve: vi.fn(async () => ({ valid: false })) },
    invoicePayments: {
      list: vi.fn(async () => ({
        data: [{ payment: { type: "payment_intent", payment_intent: "pi_late" } }],
        has_more: false,
      })),
    },
    refunds: { create: vi.fn(async () => ({ id: "re_1" })) },
    charges: {
      retrieve: vi.fn(async () => ({
        id: "ch_1", customer: `cus_${id}_1`, refunded: true, metadata: {}, payment_intent: "pi_late",
      })),
    },
    invoices: {
      retrieve: vi.fn(async (invoiceId: string) => ({
        id: invoiceId, customer: `cus_${id}_1`, status: "paid",
        parent: { subscription_details: { subscription: `sub_${id}_1` } },
      })),
    },
    tax: {
      settings: { retrieve: vi.fn(async () => ({ status: "active", defaults: { tax_behavior: "exclusive" } })) },
      registrations: {
        retrieve: vi.fn(async (registration: string) => ({
          id: registration, status: "active", active_from: 1, country: "IE",
          country_options: { ie: { type: "oss_non_union" } },
        })),
      },
    },
  };
  return { id, client, subscriptions, sessions, customers };
}

function subscription(owner: string, status: string, extra: Row = {}): Row {
  return {
    id: `sub_${owner}_1`, customer: `cus_${owner}_1`, status, metadata: {}, discounts: [],
    cancel_at: null, cancel_at_period_end: false, latest_invoice: "in_late",
    items: { data: [{ id: "si_1", price: { id: `price_${owner}_pro`, recurring: { interval: "month" } } }] },
    ...extra,
  };
}

let user: Row;
let team: Row;
let migration: Row | null;
let old: ReturnType<typeof account>;
let current: ReturnType<typeof account>;

beforeEach(() => {
  vi.resetAllMocks();
  for (const [name, value] of Object.entries({
    STRIPE_ACCOUNT_MIGRATION_ENABLED: "true",
    STRIPE_SOURCE_ACCOUNT_ID: OLD,
    STRIPE_DESTINATION_ACCOUNT_ID: NEW,
    STRIPE_CHECKOUT_ACCOUNT_ID: NEW,
    STRIPE_PRO_PRICE_ID: `price_${OLD}_pro`,
    STRIPE_SCALE_PRICE_ID: `price_${OLD}_scale`,
    STRIPE_TEAM_PRICE_ID: `price_${OLD}_team`,
    STRIPE_DESTINATION_PRO_PRICE_ID: `price_${NEW}_pro`,
    STRIPE_DESTINATION_SCALE_PRICE_ID: `price_${NEW}_scale`,
    STRIPE_DESTINATION_TEAM_PRICE_ID: `price_${NEW}_team`,
    STRIPE_DESTINATION_CUSTOMER_PORTAL_CONFIGURATION_ID: "bpc_new",
    STRIPE_DESTINATION_REQUIRED_TAX_REGISTRATION_IDS: "taxreg_oss",
  })) vi.stubEnv(name, value);
  vi.spyOn(console, "error").mockImplementation(() => {});

  old = account(OLD);
  current = account(NEW);
  migration = null;
  user = {
    id: "user-1", email: "buyer@example.com", plan: "free", subscription_status: "inactive",
    subscription_provider: null, stripe_customer_id: `cus_${OLD}_1`, stripe_account_id: null,
    stripe_subscription_id: null, stripe_migration: null,
  };
  team = {
    id: "team-1", name: "Crew", owner_id: "user-1", plan: "free", subscription_status: "inactive",
    subscription_provider: null, seat_limit: 3, stripe_customer_id: `cus_${OLD}_1`, stripe_account_id: null,
    stripe_subscription_id: null,
  };
  for (const key of Object.keys(mocks.db)) delete mocks.db[key];
  Object.assign(mocks.db, {
    user: table([user]),
    team: table([team]),
    teamMember: { findUnique: async () => ({ role: "owner" }), count: async () => 1 },
    teamInvitation: { count: async () => 0 },
    userAcquisition: { findUnique: async () => null },
    affiliate: { findUnique: async () => null },
    stripeAccountMigration: { findUnique: async () => migration },
    stripeWebhookEvent: { create: async () => ({}) },
    $transaction: async (run: (tx: unknown) => unknown) => run(mocks.db),
    $queryRawUnsafe: async () => [],
    // Both callers lock a user: by id in bindAccountCheckout, by customer in guardedBillingUpdate.
    $queryRaw: async (_sql: unknown, value: string) =>
      [user].filter((row) => row.id === value || row.stripe_customer_id === value),
  });
  mocks.client.mockImplementation(async (id: string) => (id === OLD ? old : current).client);
  mocks.session.mockResolvedValue({ user: { id: "user-1", email: "buyer@example.com", name: "Buyer" } });
  mocks.backend.mockResolvedValue(new Response("{}"));
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const post = (body: unknown = { plan: "pro" }) =>
  new Request("http://localhost/api/billing/checkout", { method: "POST", body: JSON.stringify(body) });
const checkout = (plan = "pro") => checkoutRoute(post({ plan }));
const teamCheckout = () => teamCheckoutRoute(post({}), { params: Promise.resolve({ teamId: "team-1" }) });
const deliver = (accountId: string, type: string, object: Row) =>
  runWithStripeAccount(
    { accountId, client: (accountId === OLD ? old : current).client as unknown as Stripe },
    () => dispatchBillingEvent({ id: "evt_1", type, data: { object } } as unknown as Stripe.Event),
  );

async function expectNewCheckout(response: Response) {
  expect(response.status).toBe(200);
  await expect(response.json()).resolves.toEqual({ url: `https://checkout.example/${NEW}` });
  expect(old.client.checkout.sessions.create).not.toHaveBeenCalled();
}

describe("which account a checkout opens in", () => {
  it.each([
    ["never subscribed", null],
    ["had a subscription that ended", "canceled"],
    ["left a first payment unfinished", "incomplete_expired"],
  ])("moves an old customer who %s to the new account", async (_label, status) => {
    if (status) old.subscriptions.push(subscription(OLD, status));

    await expectNewCheckout(await checkout());

    expect(current.client.checkout.sessions.create).toHaveBeenCalledWith(
      expect.objectContaining({
        customer: `cus_${NEW}_created_1`,
        line_items: [{ price: `price_${NEW}_pro`, quantity: 1 }],
        automatic_tax: { enabled: true },
        billing_address_collection: "required",
      }),
    );
    expect(user).toMatchObject({ stripe_customer_id: `cus_${NEW}_created_1`, stripe_account_id: NEW });
  });

  it("ends a plan the database still grants when Stripe says its subscription is over", async () => {
    old.subscriptions.push(subscription(OLD, "canceled"));
    Object.assign(user, {
      plan: "pro", subscription_status: "active", subscription_provider: "stripe", stripe_subscription_id: `sub_${OLD}_1`,
    });

    await expectNewCheckout(await checkout());

    expect(user).toMatchObject({ plan: "free", subscription_status: "canceled", stripe_subscription_id: null });
  });

  it("leaves an App Store plan alone when it replaces the old customer", async () => {
    Object.assign(user, { plan: "pro", subscription_status: "past_due", subscription_provider: "apple" });

    await expectNewCheckout(await checkout());

    expect(user).toMatchObject({ plan: "pro", subscription_status: "past_due", subscription_provider: "apple" });
  });

  it.each([
    ["active", {}],
    ["trialing", {}],
    ["active", { cancel_at_period_end: true, cancel_at: 1_900_000_000 }],
  ])("changes the plan of a %s subscription on the old account (%o)", async (status, extra) => {
    // The database says Free: Stripe's answer decides.
    old.subscriptions.push(subscription(OLD, status, extra));

    const response = await checkout("scale");

    await expect(response.json()).resolves.toEqual({ url: `https://portal.example/${OLD}` });
    expect(current.client.customers.create).not.toHaveBeenCalled();
    expect(user).toMatchObject({ stripe_customer_id: `cus_${OLD}_1`, stripe_account_id: null });
  });

  it.each(["past_due", "unpaid", "incomplete"])("asks for payment on the old account when it is %s", async (status) => {
    old.subscriptions.push(subscription(OLD, status));

    const response = await checkout();

    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toMatchObject({ code: "existing_subscription_needs_payment" });
    expect(current.client.customers.create).not.toHaveBeenCalled();
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);
  });

  it("opens the new account for a brand-new user without asking the old one", async () => {
    user.stripe_customer_id = null;

    await expectNewCheckout(await checkout());

    expect(mocks.client).not.toHaveBeenCalledWith(OLD);
    expect(user.stripe_account_id).toBe(NEW);
  });

  it("keeps the customer of a user who is already on the new account", async () => {
    Object.assign(user, { stripe_customer_id: `cus_${NEW}_1`, stripe_account_id: NEW });

    await expectNewCheckout(await checkout());

    expect(current.client.customers.create).not.toHaveBeenCalled();
    expect(mocks.client).not.toHaveBeenCalledWith(OLD);
  });

  it("keeps everyone on the old account until checkout is switched", async () => {
    vi.stubEnv("STRIPE_CHECKOUT_ACCOUNT_ID", OLD);

    const response = await checkout();

    await expect(response.json()).resolves.toEqual({ url: `https://checkout.example/${OLD}` });
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);
  });

  it("does not move someone who only opens the billing portal", async () => {
    const response = await portalRoute();

    await expect(response.json()).resolves.toEqual({ url: `https://portal.example/${OLD}` });
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);
  });
});

describe("migrations", () => {
  const row = (stage: string) => ({
    id: "migration-1", user_id: "user-1", revision: 1, livemode: false, stage,
    source_account: OLD, source_customer: `cus_${OLD}_1`, source_subscription: `sub_${OLD}_1`,
    destination_account: NEW, destination_customer: `cus_${NEW}_1`, destination_subscription: null,
    destination_schedule: "sub_sched_1", paid_through: new Date(1_900_000_000_000), source_stopped_verified: true,
    destination_paid_invoice: null, source_resumed_verified: false,
    destination_disabled_verified: stage === "cancelled", cancellation_requested: stage === "cancelled",
    recovery_required: false, review_reason: null,
  });

  it("still holds checkout while a transfer is staged", async () => {
    migration = row("destination_staged");

    const response = await checkout();

    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toMatchObject({ code: "billing_transfer_pending" });
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);
  });

  it("leaves a user with a settled ledger row on the account it names", async () => {
    migration = row("cancelled");
    Object.assign(user, { subscription_status: "canceled" });

    const response = await checkout();

    await expect(response.json()).resolves.toEqual({ url: `https://checkout.example/${OLD}` });
    expect(current.client.customers.create).not.toHaveBeenCalled();
  });

  it("does not replace the customer when a transfer is armed during the checkout", async () => {
    current.client.customers.create.mockImplementationOnce(async () => {
      user.stripe_migration = { id: "migration-1" };
      return { id: `cus_${NEW}_created_1` };
    });

    // The row is still on the old customer, so nothing is guessed.
    expect((await checkout()).status).toBe(409);
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);
    expect(current.client.checkout.sessions.create).not.toHaveBeenCalled();
  });
});

describe("when something fails", () => {
  it("returns the recoverable error when the old account can't be read", async () => {
    old.client.subscriptions.list.mockRejectedValue(new Error("Stripe is down"));

    const response = await checkout();

    expect(response.status).toBe(503);
    await expect(response.json()).resolves.toEqual({ error: "Billing account is temporarily unavailable" });
    expect(current.client.customers.create).not.toHaveBeenCalled();
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);
  });

  it("keeps the old customer when the new one can't be created", async () => {
    current.client.customers.create.mockRejectedValueOnce(new Error("Stripe is down"));

    await expect(checkout()).rejects.toThrow("Stripe is down");
    expect(user).toMatchObject({ stripe_customer_id: `cus_${OLD}_1`, stripe_account_id: null });

    await expectNewCheckout(await checkout());
  });

  it("can try again after the session failed, with the same customer", async () => {
    current.client.checkout.sessions.create.mockRejectedValueOnce(new Error("Stripe is down"));

    await expect(checkout()).rejects.toThrow("Stripe is down");
    await expectNewCheckout(await checkout());

    expect(current.customers).toEqual([`cus_${NEW}_created_1`]);
  });

  it.each([`cus_${OLD}_1`, null])("creates one customer for two clicks at once (from %s)", async (customer) => {
    user.stripe_customer_id = customer;

    const responses = await Promise.all([checkout(), checkout()]);

    expect(responses.map((response) => response.status)).toEqual([200, 200]);
    expect(current.customers).toHaveLength(1);
    const used = current.client.checkout.sessions.create.mock.calls.map(([params]) => params.customer);
    expect(used).toEqual([user.stripe_customer_id, user.stripe_customer_id]);
  });
});

describe("checkouts left open on the old account", () => {
  it("does not replace the customer when a payment on the old account is bound meanwhile", async () => {
    current.client.customers.create.mockImplementationOnce(async () => {
      user.stripe_subscription_id = `sub_${OLD}_1`;
      return { id: `cus_${NEW}_created_1` };
    });

    expect((await checkout()).status).toBe(409);
    expect(user).toMatchObject({ stripe_customer_id: `cus_${OLD}_1`, stripe_subscription_id: `sub_${OLD}_1` });
  });

  it("expires them before the customer is replaced", async () => {
    old.sessions.push({ id: "cs_open", customer: `cus_${OLD}_1`, status: "open" });

    await expectNewCheckout(await checkout());

    expect(old.client.checkout.sessions.expire).toHaveBeenCalledWith("cs_open");
  });

  it("does not move someone whose old checkout is paid in that moment", async () => {
    old.sessions.push({ id: "cs_open", customer: `cus_${OLD}_1`, status: "open" });
    old.client.checkout.sessions.expire.mockImplementationOnce(async () => {
      old.subscriptions.push(subscription(OLD, "active"));
      throw new Error("Only open sessions can be expired");
    });

    expect((await checkout("scale")).status).toBe(503);
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);

    // The next click finds the subscription and changes its plan.
    await expect((await checkout("scale")).json()).resolves.toEqual({ url: `https://portal.example/${OLD}` });
  });

  it("emails no recovery link for the old account, and still does for the new one", async () => {
    const session = {
      id: "cs_expired", mode: "subscription", metadata: { userId: "user-1" },
      after_expiration: { recovery: { url: "https://buy.stripe.com/r/test" } },
    };

    await deliver(OLD, "checkout.session.expired", session);
    expect(mocks.backend).not.toHaveBeenCalled();

    await deliver(NEW, "checkout.session.expired", session);
    expect(mocks.backend).toHaveBeenCalledOnce();
  });
});

describe("late events from the old account after the move", () => {
  beforeEach(() => {
    Object.assign(user, {
      plan: "pro", subscription_status: "active", subscription_provider: "stripe",
      stripe_customer_id: `cus_${NEW}_1`, stripe_account_id: NEW, stripe_subscription_id: `sub_${NEW}_1`,
    });
    current.subscriptions.push(subscription(NEW, "active"));
    team.stripe_customer_id = null;
  });

  it.each([
    ["customer.subscription.deleted", subscription(OLD, "canceled")],
    ["customer.subscription.updated", subscription(OLD, "unpaid")],
    ["invoice.paid", { id: "in_1", customer: `cus_${OLD}_1`, status: "paid", amount_due: 0, lines: { data: [] } }],
    ["invoice.payment_failed", { id: "in_1", customer: `cus_${OLD}_1`, status: "open", lines: { data: [] } }],
    ["charge.refunded", { id: "ch_1", customer: `cus_${OLD}_1`, refunded: true }],
    ["charge.dispute.created", { id: "dp_1", charge: "ch_1", status: "warning_needs_response" }],
  ])("%s does not touch the new subscription", async (type, object) => {
    const before = { ...user };

    await deliver(OLD, type, object as Row);

    expect(user).toEqual(before);
    expect(current.client.subscriptions.cancel).not.toHaveBeenCalled();
  });

  const paid = {
    id: "cs_late", mode: "subscription", payment_status: "paid", customer: `cus_${OLD}_1`,
    subscription: `sub_${OLD}_1`, invoice: "in_late", metadata: { userId: "user-1" },
  };

  it("refunds and ends a subscription bought through an old recovery link", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push(paid);
    const before = { ...user };

    await deliver(OLD, "checkout.session.completed", paid);

    expect(old.client.refunds.create).toHaveBeenCalledWith(
      { payment_intent: "pi_late" },
      { idempotencyKey: "retired-checkout-refund:pi_late" },
    );
    expect(old.client.subscriptions.cancel).toHaveBeenCalledOnce();
    expect(user).toEqual(before);

    // Delivered again, it is already over.
    await deliver(OLD, "checkout.session.completed", paid);
    expect(old.client.refunds.create).toHaveBeenCalledOnce();
  });

  it("keeps the subscription running when the refund fails, so Stripe's retry repeats both", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push(paid);
    old.client.refunds.create.mockRejectedValueOnce(new Error("Stripe is down"));

    await expect(deliver(OLD, "checkout.session.completed", paid)).rejects.toThrow("Stripe is down");
    expect(old.client.subscriptions.cancel).not.toHaveBeenCalled();

    await deliver(OLD, "checkout.session.completed", paid);
    expect(old.client.subscriptions.cancel).toHaveBeenCalledOnce();
  });

  it("never refunds an older subscription that has renewed since", async () => {
    old.subscriptions.push(subscription(OLD, "active", { latest_invoice: "in_renewal" }));
    old.sessions.push(paid);

    await deliver(OLD, "checkout.session.completed", paid);
    expect(old.client.refunds.create).not.toHaveBeenCalled();
    expect(old.client.subscriptions.cancel).not.toHaveBeenCalled();
  });

  it("leaves people with a transfer to the migration ledger", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push(paid);
    user.stripe_migration = { id: "migration-1" };

    await deliver(OLD, "checkout.session.completed", paid);

    expect(old.client.refunds.create).not.toHaveBeenCalled();
  });
});

describe("teams", () => {
  it.each([null, "canceled"])("moves a team whose old subscription is %s", async (status) => {
    if (status) old.subscriptions.push(subscription(OLD, status));
    old.sessions.push({ id: "cs_open", customer: `cus_${OLD}_1`, status: "open" });

    await expectNewCheckout(await teamCheckout());

    expect(old.client.checkout.sessions.expire).toHaveBeenCalledWith("cs_open");
    expect(current.client.checkout.sessions.create).toHaveBeenCalledWith(
      expect.objectContaining({
        customer: `cus_${NEW}_created_1`,
        line_items: [{ price: `price_${NEW}_team`, quantity: 1 }],
        automatic_tax: { enabled: true },
      }),
    );
    expect(team).toMatchObject({ stripe_customer_id: `cus_${NEW}_created_1`, stripe_account_id: NEW });
  });

  it.each([
    ["active", "already_subscribed"],
    ["past_due", "existing_subscription_needs_payment"],
  ])("keeps a team with an %s subscription on the old account", async (status, code) => {
    old.subscriptions.push(subscription(OLD, status));

    const response = await teamCheckout();

    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toMatchObject({ code });
    expect(team.stripe_customer_id).toBe(`cus_${OLD}_1`);
    expect(current.client.customers.create).not.toHaveBeenCalled();
  });

  it("returns the recoverable error when the old account can't be read", async () => {
    old.client.subscriptions.list.mockRejectedValue(new Error("Stripe is down"));

    const response = await teamCheckout();

    expect(response.status).toBe(503);
    await expect(response.json()).resolves.toEqual({ error: "Billing account is temporarily unavailable" });
    expect(team.stripe_customer_id).toBe(`cus_${OLD}_1`);
  });

  it("creates one customer for two clicks at once", async () => {
    const responses = await Promise.all([teamCheckout(), teamCheckout()]);

    expect(responses.map((response) => response.status)).toEqual([200, 200]);
    expect(current.customers).toEqual([team.stripe_customer_id]);
  });

  it("refunds a late payment on the old account instead of taking it over", async () => {
    Object.assign(team, {
      plan: "team", subscription_status: "active", subscription_provider: "stripe",
      stripe_customer_id: `cus_${NEW}_1`, stripe_account_id: NEW, stripe_subscription_id: `sub_${NEW}_1`,
    });
    old.subscriptions.push(subscription(OLD, "active", { metadata: { teamId: "team-1" } }));
    const before = { ...team };

    await deliver(OLD, "checkout.session.completed", {
      id: "cs_late", mode: "subscription", payment_status: "paid", customer: `cus_${OLD}_1`,
      subscription: `sub_${OLD}_1`, invoice: "in_late", metadata: { teamId: "team-1", plan: "team" },
    });

    expect(team).toEqual(before);
    expect(old.client.refunds.create).toHaveBeenCalledOnce();
    expect(old.client.subscriptions.cancel).toHaveBeenCalledOnce();
  });
});

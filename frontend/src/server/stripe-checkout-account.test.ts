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
  captureException: vi.fn(),
}));

vi.mock("next/headers", () => ({ headers: vi.fn(async () => new Headers()) }));
vi.mock("@/lib/monetization", () => ({ monetizationEnabled: true }));
vi.mock("@/lib/auth", () => ({ auth: { api: { getSession: mocks.session } } }));
vi.mock("@/server/posthog", () => ({
  getPostHogServer: () => ({ captureExceptionImmediate: mocks.captureException }),
}));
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
      if ("notIn" in want) return !(want.notIn as unknown[]).includes(value);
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

function page(rows: Row[], limit: unknown, after?: unknown) {
  const start = after ? rows.findIndex((row) => row.id === after) + 1 : 0;
  const end = start + Number(limit);
  return { data: rows.slice(start, end), has_more: rows.length > end };
}

/** One Stripe account. It refuses customers and prices of the other one, as Stripe does. */
function account(id: string) {
  const subscriptions: Row[] = [];
  const sessions: Row[] = [];
  const customers: string[] = [];
  const replies = new Map<string, () => { id: string }>();
  const outage = { customers: 0 };
  const own = (customer: unknown) => {
    if (!String(customer).startsWith(`cus_${id}`)) throw new Error(`No such customer: ${customer}`);
  };
  const client = {
    customers: {
      create: vi.fn(async (_params: unknown, options?: { idempotencyKey?: string }) => {
        const key = options?.idempotencyKey;
        // Like Stripe: a reused key gets the first reply again, also when that was a failure.
        const replayed = key && replies.get(key);
        if (replayed) return replayed();
        let reply = () => ({ id: "" });
        if (outage.customers-- > 0) {
          reply = () => {
            throw new Error("Stripe is down");
          };
        } else {
          const created = `cus_${id}_created_${customers.length + 1}`;
          customers.push(created);
          reply = () => ({ id: created });
        }
        if (key) replies.set(key, reply);
        return reply();
      }),
    },
    subscriptions: {
      list: vi.fn(async ({ customer, status, limit, starting_after }: Row) => {
        own(customer);
        const found = subscriptions.filter(
          (sub) => sub.customer === customer && (status === "all" || sub.status === status),
        );
        return page(found, limit, starting_after);
      }),
      retrieve: vi.fn(async (subId: string) => subscriptions.find((sub) => sub.id === subId)),
      cancel: vi.fn(async (subId: string) =>
        Object.assign(subscriptions.find((sub) => sub.id === subId)!, { status: "canceled" }),
      ),
    },
    checkout: {
      sessions: {
        list: vi.fn(async ({ customer, status, limit }: Row) => {
          own(customer);
          return page(sessions.filter((s) => s.customer === customer && s.status === status), limit);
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
          const created = { id: `cs_${id}_created_${sessions.length + 1}`, customer: params.customer, status: "open" };
          sessions.push(created);
          return { id: created.id, url: `https://checkout.example/${id}` };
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
    promotionCodes: { list: vi.fn(async () => ({ data: [] })) },
    prices: { retrieve: vi.fn(async () => ({ currency_options: {} })) },
    coupons: { retrieve: vi.fn(async () => ({ valid: false })) },
    invoicePayments: { list: vi.fn(async () => ({ data: [], has_more: false })) },
    refunds: { create: vi.fn(async () => ({ id: "re_1" })) },
    charges: {
      retrieve: vi.fn(async () => ({
        id: "ch_1", customer: `cus_${id}_1`, refunded: true, metadata: {}, invoice: "in_1",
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
  return { id, client, subscriptions, sessions, customers, outage };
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
let affiliate: { findUnique: ReturnType<typeof vi.fn> };
let migration: Row | null;
let webhookRows: Row[];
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
    STRIPE_DESTINATION_PRO_PRICE_ID: `price_${NEW}_pro`,
    STRIPE_DESTINATION_SCALE_PRICE_ID: `price_${NEW}_scale`,
    STRIPE_DESTINATION_CUSTOMER_PORTAL_CONFIGURATION_ID: "bpc_new",
    STRIPE_DESTINATION_CREATOR_COUPON_ID: "creator-new",
    STRIPE_DESTINATION_REQUIRED_TAX_REGISTRATION_IDS: "taxreg_oss",
  })) vi.stubEnv(name, value);
  vi.spyOn(console, "error").mockImplementation(() => {});

  old = account(OLD);
  current = account(NEW);
  migration = null;
  webhookRows = [];
  user = {
    id: "user-1", email: "buyer@example.com", plan: "free", subscription_status: "inactive",
    subscription_provider: null, stripe_customer_id: `cus_${OLD}_1`, stripe_account_id: null,
    stripe_subscription_id: null, stripe_migration: null,
  };
  affiliate = { findUnique: vi.fn(async () => null) };
  for (const key of Object.keys(mocks.db)) delete mocks.db[key];
  Object.assign(mocks.db, {
    user: table([user]),
    team: table([]),
    userAcquisition: { findUnique: async () => null },
    affiliate,
    stripeAccountMigration: { findUnique: async () => migration },
    stripeWebhookEvent: {
      create: async ({ data }: { data: Row }) => {
        if (webhookRows.some((row) => row.id === data.id)) throw Object.assign(new Error("Unique"), { code: "P2002" });
        webhookRows.push(data);
        return data;
      },
    },
    $transaction: async (run: (tx: unknown) => unknown) => {
      const before = { ...user };
      try {
        return await run(mocks.db);
      } catch (error) {
        for (const key of Object.keys(user)) delete user[key];
        Object.assign(user, before);
        throw error;
      }
    },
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
      legacy_hd: true,
    });

    await expectNewCheckout(await checkout());

    expect(user).toMatchObject({
      plan: "free", subscription_status: "canceled", stripe_subscription_id: null,
      // A cancelled subscription ends grandfathered 1080p, as its webhook would have done.
      legacy_hd: false,
    });
  });

  it("leaves grandfathered 1080p alone when the move ends no plan", async () => {
    Object.assign(user, { subscription_status: "canceled", legacy_hd: true });

    await expectNewCheckout(await checkout());

    expect(user.legacy_hd).toBe(true);
  });

  it("gives an approved creator their free Pro in the same write that ends the paid plan", async () => {
    Object.assign(user, {
      plan: "scale", subscription_status: "active", subscription_provider: "stripe", stripe_subscription_id: `sub_${OLD}_1`,
    });
    const before = { ...user };
    affiliate.findUnique.mockResolvedValue({ status: "approved" });
    // The signup-link lookup is mocked away, so the first affiliate read is the creator check.
    affiliate.findUnique.mockRejectedValueOnce(new Error("Database connection lost"));

    await expect(checkout()).rejects.toThrow("Database connection lost");
    expect(user).toEqual(before);

    await expectNewCheckout(await checkout());
    expect(user).toMatchObject({ plan: "pro", subscription_status: "active", subscription_provider: "affiliate" });
  });

  it("finds a subscription whose status changes while Stripe is read", async () => {
    const running = subscription(OLD, "active");
    old.subscriptions.push(running);
    const list = old.client.subscriptions.list.getMockImplementation()!;
    old.client.subscriptions.list.mockImplementation((params) => {
      const reply = list(params);
      // Before any other query of the same moment is answered.
      running.status = "past_due";
      return reply;
    });

    const response = await checkout();

    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toMatchObject({ code: "existing_subscription_needs_payment" });
    expect(user.stripe_customer_id).toBe(`cus_${OLD}_1`);
  });

  it("finds a running subscription behind a page of ended ones", async () => {
    for (let index = 0; index < 100; index++) {
      old.subscriptions.push(subscription(OLD, "canceled", { id: `sub_ended_${index}` }));
    }
    old.subscriptions.push(subscription(OLD, "past_due"));

    expect((await checkout()).status).toBe(409);
    expect(current.customers).toEqual([]);
  });

  it("checks a creator code before it moves anyone", async () => {
    old.sessions.push({ id: "cs_open", customer: `cus_${OLD}_1`, status: "open" });
    const before = { ...user };

    const response = await checkoutRoute(post({ plan: "pro", code: "nobody" }));

    expect(response.status).toBe(400);
    await expect(response.json()).resolves.toMatchObject({ code: "invalid_creator_code" });
    expect(user).toEqual(before);
    expect(current.customers).toEqual([]);
    expect(old.client.checkout.sessions.expire).not.toHaveBeenCalled();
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

  // Runs between the pick of the account and the route's own work: the route reads the user first.
  function afterRouting(change: () => void) {
    const users = mocks.db.user as ReturnType<typeof table>;
    const find = users.findUnique;
    users.findUnique = async (args) => {
      users.findUnique = find;
      change();
      return find(args);
    };
  }

  it.each([
    ["incomplete", "incomplete_expired", {}],
    ["active", "canceled", {}],
    // The row has lost its customer too, so the route would create one in the picked account.
    ["incomplete", "incomplete_expired", { stripe_customer_id: null }],
  ])("sells nothing on the old account when its %s subscription becomes %s meanwhile (%o)", async (from, to, row) => {
    const ending = subscription(OLD, from);
    old.subscriptions.push(ending);
    afterRouting(() => {
      ending.status = to;
      Object.assign(user, row);
    });

    const response = await checkout();

    expect(response.status).toBe(503);
    await expect(response.json()).resolves.toEqual({ error: "Billing account is temporarily unavailable" });
    expect(old.client.checkout.sessions.create).not.toHaveBeenCalled();
    expect(old.client.customers.create).not.toHaveBeenCalled();

    await expectNewCheckout(await checkout());
  });

  it("opens no checkout for a paid plan in the database whose subscription ends meanwhile", async () => {
    const ending = subscription(OLD, "active");
    old.subscriptions.push(ending);
    Object.assign(user, {
      plan: "pro", subscription_status: "active", subscription_provider: "stripe", stripe_subscription_id: ending.id,
    });
    afterRouting(() => {
      ending.status = "canceled";
    });

    // The plan change only ever opens the portal, also for an ended subscription.
    await expect((await checkout("scale")).json()).resolves.toEqual({ url: `https://portal.example/${OLD}` });
    expect(old.client.checkout.sessions.create).not.toHaveBeenCalled();

    await expectNewCheckout(await checkout("scale"));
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

  it("returns the recoverable error when the old account fails after the account was picked", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    const users = mocks.db.user as ReturnType<typeof table>;
    const find = users.findUnique;
    // The route's own read of the user comes right after routing.
    users.findUnique = async (args) => {
      old.client.subscriptions.list.mockRejectedValue(new Error("Stripe is down"));
      return find(args);
    };

    const response = await checkout("scale");

    expect(response.status).toBe(503);
    await expect(response.json()).resolves.toEqual({ error: "Billing account is temporarily unavailable" });
  });

  it("returns the recoverable error when the subscription to change can't be read", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.client.subscriptions.retrieve.mockRejectedValue(new Error("Stripe is down"));

    expect((await checkout("scale")).status).toBe(503);
  });

  it("keeps the old customer when the new one can't be created, and works on the next click", async () => {
    current.outage.customers = 1;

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

  // Not prevented, here or before: both requests still get a session that can be paid.
  it.each([`cus_${OLD}_1`, null])("charges the stored customer in both of two requests (from %s)", async (customer) => {
    user.stripe_customer_id = customer;

    const responses = await Promise.all([checkout(), checkout()]);

    expect(responses.map((response) => response.status)).toEqual([200, 200]);
    expect(new Set(current.sessions.map((session) => session.id)).size).toBe(2);
    expect(current.sessions.map((session) => session.customer)).toEqual([
      user.stripe_customer_id,
      user.stripe_customer_id,
    ]);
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

  it("expires every one of them, also past the first page", async () => {
    for (let index = 0; index < 101; index++) {
      old.sessions.push({ id: `cs_open_${index}`, customer: `cus_${OLD}_1`, status: "open" });
    }

    await expectNewCheckout(await checkout());

    expect(old.sessions.filter((session) => session.status === "open")).toEqual([]);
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

  function expectNothingChanged(before: Row) {
    expect(user).toEqual(before);
    for (const { client } of [old, current]) {
      expect(client.subscriptions.cancel).not.toHaveBeenCalled();
      expect(client.refunds.create).not.toHaveBeenCalled();
      expect(client.checkout.sessions.expire).not.toHaveBeenCalled();
    }
  }

  it.each([`cus_${OLD}_1`, `cus_${OLD}_other`])(
    "a checkout paid through an old link changes nothing and is reported once (customer %s)",
    async (customer) => {
      old.subscriptions.push(subscription(OLD, "active", { customer }));
      old.sessions.push({ ...paid, customer });
      const before = { ...user };

      await deliver(OLD, "checkout.session.completed", { ...paid, customer });

      expectNothingChanged(before);
      expect(mocks.captureException).toHaveBeenCalledOnce();
      expect(mocks.captureException).toHaveBeenCalledWith(
        expect.objectContaining({ name: "RetiredCheckoutPaidError" }),
        "user-1",
        expect.objectContaining({ stripe_checkout_session_id: "cs_late" }),
      );
    },
  );

  it("does not fail the webhook when the report can't be sent, so Stripe never repeats it", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push(paid);
    const before = { ...user };
    mocks.captureException.mockRejectedValue(new Error("Error tracking is down"));

    await expect(deliver(OLD, "checkout.session.completed", paid)).resolves.toBeUndefined();

    expectNothingChanged(before);
    // The payment can still be found in the database.
    expect(webhookRows).toEqual([
      { id: `retired_checkout_paid:${OLD}:cs_late`, type: "retired_checkout_paid", status: "processed" },
    ]);
  });

  it("fails the webhook when the payment can't be recorded, so Stripe sends it again", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push(paid);
    const events = mocks.db.stripeWebhookEvent as { create: () => Promise<unknown> };
    const create = events.create;
    events.create = async () => {
      throw new Error("Database connection lost");
    };

    await expect(deliver(OLD, "checkout.session.completed", paid)).rejects.toThrow("Database connection lost");
    expect(mocks.captureException).not.toHaveBeenCalled();

    events.create = create;
    await deliver(OLD, "checkout.session.completed", paid);
    expect(mocks.captureException).toHaveBeenCalledOnce();
  });

  it("reports a payment for a price the app doesn't know, and grants nothing", async () => {
    old.subscriptions.push(subscription(OLD, "active", { items: { data: [{ id: "si_1", price: { id: "price_retired" } }] } }));
    old.sessions.push(paid);
    const before = { ...user };

    await deliver(OLD, "checkout.session.completed", paid);

    expectNothingChanged(before);
    expect(mocks.captureException).toHaveBeenCalledOnce();
    expect(webhookRows).toHaveLength(1);
  });

  it("does not report a session that isn't paid yet", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push({ ...paid, payment_status: "unpaid" });

    await deliver(OLD, "checkout.session.completed", { ...paid, payment_status: "unpaid" });

    expect(mocks.captureException).not.toHaveBeenCalled();
    expect(webhookRows).toEqual([]);
  });

  it("leaves people with a transfer to the migration ledger", async () => {
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push(paid);
    user.stripe_migration = { id: "migration-1" };

    await deliver(OLD, "checkout.session.completed", paid);

    expect(mocks.captureException).not.toHaveBeenCalled();
  });
});

describe("a checkout paid on the old account by someone who is still there", () => {
  const paid = {
    id: "cs_own", mode: "subscription", payment_status: "paid", customer: `cus_${OLD}_1`,
    subscription: `sub_${OLD}_1`, metadata: { userId: "user-1" },
  };

  // Old rows never stored their account; that means the source account.
  it.each([null, OLD])("becomes their plan and is not reported (stored account %s)", async (stored) => {
    user.stripe_account_id = stored;
    old.subscriptions.push(subscription(OLD, "active"));
    old.sessions.push(paid);

    await deliver(OLD, "checkout.session.completed", paid);

    expect(user).toMatchObject({
      plan: "pro", subscription_status: "active", stripe_customer_id: `cus_${OLD}_1`,
      stripe_account_id: OLD, stripe_subscription_id: `sub_${OLD}_1`,
    });
    expect(mocks.captureException).not.toHaveBeenCalled();
    expect(webhookRows).toEqual([]);
  });

  it.each([null, OLD])("binds and grants nothing for an unknown price (stored account %s)", async (stored) => {
    user.stripe_account_id = stored;
    old.subscriptions.push(subscription(OLD, "active", { items: { data: [{ id: "si_1", price: { id: "price_retired" } }] } }));
    old.sessions.push(paid);
    const before = { ...user };

    await deliver(OLD, "checkout.session.completed", paid);

    expect(user).toEqual(before);
    expect(mocks.captureException).not.toHaveBeenCalled();
    expect(webhookRows).toEqual([]);
  });
});

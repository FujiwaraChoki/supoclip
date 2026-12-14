import { POST } from "./route";
import { fetchBackend } from "@/server/backend-api";
import { getPostHogServer } from "@/server/posthog";
import { getPrismaClient } from "@/server/prisma";

vi.mock("@/server/prisma", () => ({
  getPrismaClient: vi.fn(),
}));

vi.mock("@/server/backend-api", () => ({
  fetchBackend: vi.fn(),
}));

vi.mock("@/server/posthog", () => ({
  getPostHogServer: vi.fn(),
}));

describe("/api/billing/revenuecat-webhook", () => {
  const env = process.env;

  beforeEach(() => {
    vi.resetAllMocks();
    process.env = {
      ...env,
      REVENUECAT_WEBHOOK_AUTH_HEADER: "rc_secret",
    };
    vi.mocked(fetchBackend).mockResolvedValue(new Response("{}", { status: 200 }));
  });

  afterAll(() => {
    process.env = env;
  });

  function createRequest(body: unknown, authorization: string | null = "rc_secret") {
    return new Request("http://localhost/api/billing/revenuecat-webhook", {
      method: "POST",
      headers: authorization ? { Authorization: authorization } : {},
      body: JSON.stringify(body),
    });
  }

  function event(overrides: Record<string, unknown> = {}) {
    return {
      event: {
        id: "rc_evt_1",
        type: "INITIAL_PURCHASE",
        app_user_id: "user-1",
        product_id: "com.samihindi.supoclip.pro.monthly",
        period_type: "NORMAL",
        purchased_at_ms: 1770000000000,
        expiration_at_ms: 1772592000000,
        ...overrides,
      },
      api_version: "1.0",
    };
  }

  it.each([null, "wrong_secret"])(
    "rejects requests with missing or wrong auth header",
    async (authorization) => {
      const response = await POST(createRequest(event(), authorization));

      expect(response.status).toBe(401);
    },
  );

  it("treats duplicate event IDs as idempotent without side effects", async () => {
    const update = vi.fn();
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockRejectedValue({ code: "P2002" }),
      },
      user: {
        update,
      },
    } as never);

    const response = await POST(createRequest(event()));

    expect(response.status).toBe(200);
    expect(update).not.toHaveBeenCalled();
    expect(fetchBackend).not.toHaveBeenCalled();
  });

  it("grants Pro for an initial purchase", async () => {
    const update = vi.fn().mockResolvedValue({});
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        update,
      },
    } as never);

    const response = await POST(createRequest(event()));

    expect(response.status).toBe(200);
    expect(update).toHaveBeenCalledWith({
      where: { id: "user-1" },
      data: expect.objectContaining({
        plan: "pro",
        subscription_status: "active",
        subscription_provider: "apple",
        trial_ends_at: null,
        subscription_cancel_at: null,
      }),
    });
    expect(fetchBackend).toHaveBeenCalled();
  });

  it("downgrades an Apple user on expiration", async () => {
    const updateMany = vi.fn().mockResolvedValue({ count: 1 });
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      affiliate: { findUnique: vi.fn().mockResolvedValue(null) },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        updateMany,
      },
    } as never);

    const response = await POST(createRequest(event({ type: "EXPIRATION" })));

    expect(response.status).toBe(200);
    expect(updateMany).toHaveBeenCalledWith({
      where: {
        id: "user-1",
        subscription_provider: "apple",
        OR: [
          { billing_period_end: null },
          { billing_period_end: { lte: new Date(1772592000000) } },
        ],
      },
      data: {
        plan: "free",
        subscription_status: "inactive",
        subscription_provider: null,
        billing_period_start: null,
        billing_period_end: null,
        trial_ends_at: null,
        subscription_cancel_at: null,
        legacy_hd: false,
      },
    });
    expect(fetchBackend).toHaveBeenCalled();
  });

  it("returns an approved creator to their free Pro when their App Store plan expires", async () => {
    const updateMany = vi.fn().mockResolvedValue({ count: 1 });
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      affiliate: { findUnique: vi.fn().mockResolvedValue({ status: "approved" }) },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        updateMany,
      },
    } as never);

    const response = await POST(createRequest(event({ type: "EXPIRATION" })));

    expect(response.status).toBe(200);
    expect(updateMany).toHaveBeenLastCalledWith(
      expect.objectContaining({
        data: { plan: "pro", subscription_status: "active", subscription_provider: "affiliate" },
      }),
    );
    expect(fetchBackend).not.toHaveBeenCalled();
  });

  it("does not treat PRODUCT_CHANGE as an immediate grant", async () => {
    const update = vi.fn();
    const updateMany = vi.fn();
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        update,
        updateMany,
      },
    } as never);

    const response = await POST(
      createRequest(
        event({
          type: "PRODUCT_CHANGE",
          product_id: "com.samihindi.supoclip.scale.monthly",
        }),
      ),
    );

    expect(response.status).toBe(200);
    expect(update).not.toHaveBeenCalled();
    expect(updateMany).not.toHaveBeenCalled();
    expect(fetchBackend).not.toHaveBeenCalled();
  });

  it("does not downgrade a Stripe user on expiration", async () => {
    const updateMany = vi.fn().mockResolvedValue({ count: 0 });
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        updateMany,
      },
    } as never);

    const response = await POST(createRequest(event({ type: "EXPIRATION" })));

    expect(response.status).toBe(200);
    expect(updateMany).toHaveBeenCalledWith(
      expect.objectContaining({
        where: expect.objectContaining({ subscription_provider: "apple" }),
      }),
    );
    expect(fetchBackend).not.toHaveBeenCalled();
  });

  it("acknowledges anonymous app user IDs with no alias as no-ops", async () => {
    const update = vi.fn();
    const consoleWarn = vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      user: {
        findUnique: vi.fn(),
        update,
      },
    } as never);

    const response = await POST(
      createRequest(event({ app_user_id: "$RCAnonymousID:abc", aliases: [] })),
    );

    expect(response.status).toBe(200);
    expect(update).not.toHaveBeenCalled();
    expect(fetchBackend).not.toHaveBeenCalled();
    consoleWarn.mockRestore();
  });

  it.each(["CUSTOMER_SUPPORT", "DEVELOPER_INITIATED"])(
    "revokes Apple access immediately on %s cancellation using purchased_at_ms",
    async (reason) => {
      const updateMany = vi.fn().mockResolvedValue({ count: 1 });
      vi.mocked(getPrismaClient).mockReturnValue({
        revenueCatWebhookEvent: {
          create: vi.fn().mockResolvedValue({}),
          delete: vi.fn().mockResolvedValue({}),
        },
        affiliate: { findUnique: vi.fn().mockResolvedValue(null) },
        user: {
          findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
          updateMany,
        },
      } as never);

      const response = await POST(
        createRequest(
          event({
            type: "CANCELLATION",
            cancel_reason: reason,
            purchased_at_ms: 1770000000000,
            expiration_at_ms: 1770086400000, // moved backwards to refund time
          }),
        ),
      );

      expect(response.status).toBe(200);
      expect(updateMany).toHaveBeenCalledWith({
        where: {
          id: "user-1",
          subscription_provider: "apple",
          OR: [
            { billing_period_start: null },
            { billing_period_start: { lte: new Date(1770000000000) } },
          ],
        },
        data: {
          plan: "free",
          subscription_status: "inactive",
          subscription_provider: null,
          billing_period_start: null,
          billing_period_end: null,
          trial_ends_at: null,
          subscription_cancel_at: null,
          legacy_hd: false,
        },
      });
      expect(fetchBackend).toHaveBeenCalled();
    },
  );

  it("does not downgrade on normal UNSUBSCRIBE cancellation", async () => {
    const updateMany = vi.fn();
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        updateMany,
      },
    } as never);

    const response = await POST(
      createRequest(event({ type: "CANCELLATION", cancel_reason: "UNSUBSCRIBE" })),
    );

    expect(response.status).toBe(200);
    expect(updateMany).not.toHaveBeenCalled();
    expect(fetchBackend).not.toHaveBeenCalled();
  });

  it("checks billing_period_start instead of billing_period_end on refund expiration", async () => {
    const updateMany = vi.fn().mockResolvedValue({ count: 1 });
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      affiliate: { findUnique: vi.fn().mockResolvedValue(null) },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        updateMany,
      },
    } as never);

    const response = await POST(
      createRequest(
        event({
          type: "EXPIRATION",
          expiration_reason: "CUSTOMER_SUPPORT",
          purchased_at_ms: 1770000000000,
          expiration_at_ms: 1770086400000,
        }),
      ),
    );

    expect(response.status).toBe(200);
    expect(updateMany).toHaveBeenCalledWith(
      expect.objectContaining({
        where: {
          id: "user-1",
          subscription_provider: "apple",
          OR: [
            { billing_period_start: null },
            { billing_period_start: { lte: new Date(1770000000000) } },
          ],
        },
      }),
    );
  });

  it("maps trial RevenueCat purchases to trialing", async () => {
    const update = vi.fn().mockResolvedValue({});
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn().mockResolvedValue({}),
        delete: vi.fn().mockResolvedValue({}),
      },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        update,
      },
    } as never);

    const response = await POST(createRequest(event({ period_type: "TRIAL" })));

    expect(response.status).toBe(200);
    expect(update).toHaveBeenCalledWith(
      expect.objectContaining({
        data: expect.objectContaining({
          subscription_status: "trialing",
          trial_ends_at: new Date(1772592000000),
        }),
      }),
    );
  });
});

describe("/api/billing/revenuecat-webhook analytics", () => {
  const env = process.env;
  const capture = vi.fn();

  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(getPostHogServer).mockReturnValue({ capture } as never);
    vi.mocked(fetchBackend).mockResolvedValue(new Response("{}", { status: 200 }));
    process.env = { ...env, REVENUECAT_WEBHOOK_AUTH_HEADER: "rc_secret" };
  });

  afterAll(() => {
    process.env = env;
  });

  function deliver(overrides: Record<string, unknown>) {
    return POST(new Request("http://localhost/api/billing/revenuecat-webhook", {
      method: "POST",
      headers: { Authorization: "rc_secret" },
      body: JSON.stringify({
        event: {
          id: "rc_evt_analytics",
          type: "INITIAL_PURCHASE",
          app_user_id: "user-1",
          product_id: "com.samihindi.supoclip.scale.annual",
          period_type: "NORMAL",
          purchased_at_ms: 1770000000000,
          expiration_at_ms: 1801536000000,
          event_timestamp_ms: 1770000001000,
          ...overrides,
        },
        api_version: "1.0",
      }),
    }));
  }

  function mockPrisma(user: Record<string, unknown> = {}) {
    const ids = new Set<string>();
    const update = vi.fn().mockResolvedValue({});
    vi.mocked(getPrismaClient).mockReturnValue({
      revenueCatWebhookEvent: {
        create: vi.fn(async ({ data }: { data: { id: string } }) => {
          if (ids.has(data.id)) throw { code: "P2002" };
          ids.add(data.id);
          return {};
        }),
        delete: vi.fn(async ({ where }: { where: { id: string } }) => {
          ids.delete(where.id);
          return {};
        }),
      },
      affiliate: { findUnique: vi.fn().mockResolvedValue(null) },
      user: {
        findUnique: vi.fn().mockResolvedValue({ id: "user-1" }),
        update,
        updateMany: vi.fn().mockResolvedValue({ count: 1 }),
        ...user,
      },
    } as never);
    return { update };
  }

  it("sends subscription_started once per App Store purchase", async () => {
    mockPrisma();

    expect((await deliver({})).status).toBe(200);
    expect((await deliver({})).status).toBe(200);

    expect(capture).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      distinctId: "user-1",
      event: "subscription_started",
      timestamp: new Date(1770000001000),
      properties: expect.objectContaining({
        plan: "scale",
        interval: "year",
        provider: "apple",
        trial: false,
        $set: { plan: "scale", subscription_status: "active" },
      }),
    }));
  });

  it("sends nothing when the handler fails, and once when RevenueCat retries", async () => {
    const { update } = mockPrisma();
    update.mockRejectedValueOnce(new Error("database down"));
    const error = vi.spyOn(console, "error").mockImplementation(() => {});

    expect((await deliver({ type: "RENEWAL" })).status).toBe(500);
    expect(capture).not.toHaveBeenCalled();
    expect((await deliver({ type: "RENEWAL" })).status).toBe(200);
    expect(capture).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ event: "subscription_renewed" }));
    error.mockRestore();
  });

  it("maps cancellation and expiration", async () => {
    mockPrisma();

    expect((await deliver({ id: "rc_cancel", type: "CANCELLATION", cancel_reason: "UNSUBSCRIBE" })).status).toBe(200);
    expect((await deliver({ id: "rc_expire", type: "EXPIRATION" })).status).toBe(200);

    expect(capture.mock.calls.map(([call]) => [call.event, call.properties.reason ?? null, call.properties.$set ?? null])).toEqual([
      ["subscription_cancel_scheduled", "UNSUBSCRIBE", null],
      ["subscription_canceled", null, { plan: "free", subscription_status: "inactive" }],
    ]);
  });

  it("records subscription_canceled immediately for CUSTOMER_SUPPORT refunds", async () => {
    mockPrisma();

    expect(
      (await deliver({ id: "rc_refund", type: "CANCELLATION", cancel_reason: "CUSTOMER_SUPPORT" })).status,
    ).toBe(200);

    expect(capture).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      distinctId: "user-1",
      event: "subscription_canceled",
      properties: expect.objectContaining({
        provider: "apple",
        kept_creator_pro: false,
        $set: { plan: "free", subscription_status: "inactive" },
      }),
    }));
  });

  it("does not send an event when an expiration changed nothing", async () => {
    mockPrisma({ updateMany: vi.fn().mockResolvedValue({ count: 0 }) });
    expect((await deliver({ type: "EXPIRATION" })).status).toBe(200);
    expect(capture).not.toHaveBeenCalled();
  });
});

import { GET } from "./route";
import { auth } from "@/lib/auth";
import { restorePastDueEntitlement } from "@/server/stripe-subscription-sync";

vi.mock("next/headers", () => ({
  headers: vi.fn().mockResolvedValue(new Headers()),
}));

vi.mock("@/lib/auth", () => ({
  auth: { api: { getSession: vi.fn() } },
}));

vi.mock("@/server/stripe-subscription-sync", () => ({
  restorePastDueEntitlement: vi.fn(),
}));

const pastDueFree = {
  plan: "free",
  subscription_status: "past_due",
  subscription_provider: "stripe",
};

describe("/api/tasks/billing-summary", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(auth.api.getSession).mockResolvedValue({ user: { id: "user-1" } } as never);
  });

  it("reloads billing after a past-due plan is restored from Stripe", async () => {
    vi.mocked(restorePastDueEntitlement).mockResolvedValue(true);
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json(pastDueFree))
      .mockResolvedValueOnce(Response.json({ ...pastDueFree, plan: "pro" }));

    const response = await GET(new Request("http://localhost/api/tasks/billing-summary"));

    expect(response.status).toBe(200);
    expect(restorePastDueEntitlement).toHaveBeenCalledWith("user-1");
    await expect(response.json()).resolves.toMatchObject({ plan: "pro", subscription_status: "past_due" });
  });

  it("leaves an active summary alone", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({ plan: "pro", subscription_status: "active", subscription_provider: "stripe" }),
    );

    const response = await GET(new Request("http://localhost/api/tasks/billing-summary"));

    expect(restorePastDueEntitlement).not.toHaveBeenCalled();
    await expect(response.json()).resolves.toMatchObject({ plan: "pro", subscription_status: "active" });
  });

  it("returns ETag and 304 Not Modified when If-None-Match matches", async () => {
    const payload = { plan: "pro", subscription_status: "active", subscription_provider: "stripe" };
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json(payload))
      .mockResolvedValueOnce(Response.json(payload));

    const first = await GET(new Request("http://localhost/api/tasks/billing-summary"));
    expect(first.status).toBe(200);
    const etag = first.headers.get("etag");
    expect(etag).toMatch(/^W\/"[a-f0-9]{32}"$/);

    const second = await GET(
      new Request("http://localhost/api/tasks/billing-summary", {
        headers: { "If-None-Match": etag! },
      }),
    );
    expect(second.status).toBe(304);
    expect(second.headers.get("etag")).toBe(etag);
    expect(await second.text()).toBe("");
  });
});

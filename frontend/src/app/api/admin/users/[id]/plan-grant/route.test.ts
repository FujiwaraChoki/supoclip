// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { POST } from "./route";

const { session, user, team, hosted, audit } = vi.hoisted(() => ({
  session: vi.fn(),
  audit: vi.fn(),
  user: { findUnique: vi.fn(), updateMany: vi.fn() },
  team: { updateMany: vi.fn() },
  hosted: { monetizationEnabled: true },
}));
vi.mock("@/server/prisma", () => ({ getPrismaClient: () => ({
  user, team, $transaction: (fn: (client: unknown) => unknown) => fn({ user, team, planGrantEvent: { create: audit } }),
}) }));
vi.mock("@/server/session", () => ({ getServerSession: session }));
vi.mock("@/lib/monetization", () => hosted);

const grant = { action: "grant", teamId: null, plan: "pro", start: null, days: 14 };
const start = new Date("2030-12-28T09:00:00Z");
const end = new Date("2031-01-11T09:00:00Z");
function post(body: unknown) {
  return POST(new Request("https://example.com", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }), { params: Promise.resolve({ id: "owner" }) });
}

describe("temporary access", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.useFakeTimers();
    vi.setSystemTime(start);
    hosted.monetizationEnabled = true;
    session.mockResolvedValue({ user: { id: "admin" } });
    user.findUnique.mockResolvedValue({ is_admin: true });
    user.updateMany.mockResolvedValue({ count: 1 });
    team.updateMany.mockResolvedValue({ count: 1 });
  });
  afterEach(() => { vi.useRealTimers(); });

  it("requires a hosted session and rechecks admin privileges", async () => {
    hosted.monetizationEnabled = false;
    expect((await post(grant)).status).toBe(404);
    hosted.monetizationEnabled = true;
    session.mockResolvedValueOnce(null);
    expect((await post(grant)).status).toBe(401);
    user.findUnique.mockResolvedValueOnce({ is_admin: false });
    expect((await post(grant)).status).toBe(403);
    expect(user.updateMany).not.toHaveBeenCalled();
  });

  it.each([{ days: 0 }, { days: 366 }, { days: 2.5 }, { start: "invalid" },
    { start: "2020-01-01" }, { plan: "team" }, { plan: "free" }, { teamId: "studio" }])(
    "rejects incompatible or unbounded access %j", async (input) => {
      expect((await post({ ...grant, ...input })).status).toBe(400);
      expect(user.updateMany).not.toHaveBeenCalled();
      expect(team.updateMany).not.toHaveBeenCalled();
    },
  );

  it("sets only grant fields and guards against existing access and open invoices", async () => {
    expect((await post(grant)).status).toBe(200);
    expect(user.updateMany).toHaveBeenCalledWith({
      where: {
        id: "owner", plan: "free",
        AND: [
          { OR: [
            { subscription_status: { in: ["canceled", "incomplete_expired"] } },
            { subscription_status: "inactive", pending_plan: null, pending_plan_invoice_id: null },
          ] },
          { OR: [{ grant_end: null }, { grant_end: { lte: start } }] },
        ],
      },
      data: { grant_plan: "pro", grant_start: start, grant_end: end, grant_by: "admin" },
    });
    user.updateMany.mockResolvedValueOnce({ count: 0 });
    expect((await post(grant)).status).toBe(409);
    expect(audit).toHaveBeenCalledTimes(1);
  });

  it("schedules a grant only for the selected owner's team", async () => {
    vi.setSystemTime(new Date("2030-12-01"));
    expect((await post({ ...grant, teamId: "studio", plan: "team", start: start.toISOString() })).status).toBe(200);
    expect(team.updateMany).toHaveBeenCalledWith({
      where: expect.objectContaining({ id: "studio", owner_id: "owner", plan: "free" }),
      data: { grant_plan: "team", grant_start: start, grant_end: end, grant_by: "admin" },
    });
    expect(user.updateMany).not.toHaveBeenCalled();
  });

  it("revokes only the grant displayed by the admin", async () => {
    user.findUnique.mockResolvedValueOnce({ is_admin: true })
      .mockResolvedValueOnce({ grant_plan: "pro", grant_start: start, grant_end: end });
    expect((await post({ action: "revoke", teamId: null, expectedEnd: end.toISOString() })).status).toBe(200);
    expect(user.updateMany).toHaveBeenCalledWith({
      where: { id: "owner", grant_end: end, grant_start: start, grant_plan: "pro" },
      data: { grant_plan: null, grant_start: null, grant_end: null, grant_by: null },
    });
    expect(audit).toHaveBeenCalledWith({ data: {
      actor_id: "admin", owner_id: "owner", team_id: null, action: "revoke",
      plan: "pro", starts_at: start, ends_at: end,
    } });
  });
});

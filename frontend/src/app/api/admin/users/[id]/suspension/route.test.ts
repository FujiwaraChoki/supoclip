import { POST } from "./route";
import { notifySuspended, restoreAccount, suspendAccount } from "@/server/account-suspension";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";

vi.mock("@/server/session", () => ({ getServerSession: vi.fn() }));
vi.mock("@/server/prisma", () => ({ getPrismaClient: vi.fn() }));
vi.mock("@/server/account-suspension", () => ({ notifySuspended: vi.fn(), restoreAccount: vi.fn(), suspendAccount: vi.fn() }));

const post = (body: unknown) =>
  POST(
    new Request("http://localhost/api/admin/users/user-1/suspension", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
    { params: Promise.resolve({ id: "user-1" }) },
  );

describe("/api/admin/users/[id]/suspension", () => {
  const findUnique = vi.fn();

  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(getServerSession).mockResolvedValue({ user: { id: "admin-1" } } as never);
    vi.mocked(getPrismaClient).mockReturnValue({ user: { findUnique } } as never);
    findUnique.mockResolvedValue({ is_admin: true });
    vi.mocked(suspendAccount).mockResolvedValue(null);
  });

  it("checks admin access in the database, not in the session", async () => {
    findUnique.mockResolvedValue({ is_admin: false });
    expect((await post({ suspended: true })).status).toBe(403);
    expect(suspendAccount).not.toHaveBeenCalled();
  });

  it("emails only when asked, and reports a failed email without undoing the suspension", async () => {
    expect(await (await post({ suspended: true, reason: " spam " })).json()).toEqual({ suspended: true, emailed: null });
    expect(suspendAccount).toHaveBeenCalledWith("user-1", { by: "admin-1", reason: "spam" });
    expect(notifySuspended).not.toHaveBeenCalled();

    vi.mocked(notifySuspended).mockResolvedValue(false);
    const response = await post({ suspended: true, notify: true });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ suspended: true, emailed: false });
  });

  it("doesn't email when the suspension is refused", async () => {
    vi.mocked(suspendAccount).mockResolvedValue("subscribed");
    expect((await post({ suspended: true, notify: true })).status).toBe(409);
    expect(notifySuspended).not.toHaveBeenCalled();
  });

  it("lifts a suspension", async () => {
    vi.mocked(restoreAccount).mockResolvedValue(true);
    expect(await (await post({ suspended: false })).json()).toEqual({ suspended: false });
  });
});

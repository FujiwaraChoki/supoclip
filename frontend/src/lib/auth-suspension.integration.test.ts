// @vitest-environment node
import { expect, it, vi } from "vitest";
import { memoryAdapter } from "better-auth/adapters/memory";

const state = vi.hoisted(() => ({
  database: { user: [] as Record<string, unknown>[], session: [] as Record<string, unknown>[], account: [], verification: [] },
}));
vi.mock("better-auth/adapters/prisma", () => ({ prismaAdapter: () => memoryAdapter(state.database) }));
vi.mock("@/lib/prisma", () => ({ default: {} }));
vi.mock("@/server/account-deletion", () => ({ prepareAccountDeletion: vi.fn() }));
vi.mock("@/server/backend-api", () => ({ fetchBackend: vi.fn() }));

process.env.BETTER_AUTH_URL = "http://localhost:3107";
process.env.BETTER_AUTH_SECRET = "test-suspension-secret-at-least-32-characters";
delete process.env.EMAIL_VERIFICATION_REQUIRED_SINCE;
const { auth } = await import("./auth");

const post = (path: string, body: object) =>
  auth.handler(new Request(`http://localhost:3107/api/auth/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", origin: "http://localhost:3107" },
    body: JSON.stringify(body),
  }));

it("refuses a session while the account is suspended, and never lets anyone set the flag", async () => {
  const email = "person@example.com";
  const password = "test-password-123";
  await post("sign-up/email", { name: "Person", email, password });
  const user = state.database.user[0];
  user.suspended_at = new Date();

  // Only someone with the password learns that the account is suspended.
  expect((await post("sign-in/email", { email, password: "not-the-password" })).status).toBe(401);
  const blocked = await post("sign-in/email", { email, password });
  expect(blocked.status).toBe(403);
  expect(await blocked.json()).toMatchObject({ code: "ACCOUNT_SUSPENDED", message: expect.stringContaining("support@supoclip.com") });
  expect(blocked.headers.get("set-cookie") ?? "").not.toContain("session_token");

  user.suspended_at = null;
  const allowed = await post("sign-in/email", { email, password });
  expect(allowed.status).toBe(200);
  expect((await allowed.json()).user).not.toHaveProperty("suspended_at");

  const cookie = allowed.headers.getSetCookie().map((value) => value.split(";")[0]).join("; ");
  const update = await auth.handler(new Request("http://localhost:3107/api/auth/update-user", {
    method: "POST",
    headers: { "content-type": "application/json", origin: "http://localhost:3107", cookie },
    body: JSON.stringify({ suspended_at: new Date().toISOString() }),
  }));
  expect(update.status).toBe(400);
  expect(user.suspended_at).toBeNull();
});

it("drops a session created while the suspension was being saved", async () => {
  const email = "racing@example.com";
  const password = "test-password-123";
  await post("sign-up/email", { name: "Racing", email, password });
  const user = state.database.user.find((row) => row.email === email)!;
  state.database.session.length = 0;
  const push = vi.spyOn(state.database.session, "push").mockImplementation(function (this: unknown[], ...rows) {
    user.suspended_at = new Date();
    return Array.prototype.push.apply(this, rows);
  });
  try {
    const response = await post("sign-in/email", { email, password });
    expect(push).toHaveBeenCalled();
    expect(response.status).toBe(403);
    expect((await response.json()).code).toBe("ACCOUNT_SUSPENDED");
    expect(response.headers.get("set-cookie") ?? "").not.toContain("session_token");
    expect(state.database.session).toHaveLength(0);
  } finally {
    push.mockRestore();
  }
});

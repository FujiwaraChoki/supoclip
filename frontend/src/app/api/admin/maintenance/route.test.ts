import { GET, POST } from "./route";
import { DELETE, PATCH } from "./[id]/route";
import { GET as publicFeed } from "../../maintenance/route";
import { getServerSession } from "@/server/session";
import { getPrismaClient } from "@/server/prisma";

vi.mock("@/server/session", () => ({ getServerSession: vi.fn() }));
vi.mock("@/server/prisma", () => ({ getPrismaClient: vi.fn() }));

const body = {
  title: "Server updates", description: "SupoClip will be briefly unavailable.",
  startsAt: "2026-12-06T15:00:00Z", endsAt: "2026-12-06T16:00:00Z", isPublished: true, hostedOnly: true,
};
const request = (value: unknown, method = "POST", origin?: string) => new Request("https://supoclip.com/api/admin/maintenance", {
  method, headers: { "Content-Type": "application/json", ...(origin ? { origin } : {}) }, body: JSON.stringify(value),
});
const params = { params: Promise.resolve({ id: "window-1" }) };
const maintenanceWindow = { findMany: vi.fn(), create: vi.fn(), updateMany: vi.fn(), deleteMany: vi.fn() };

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubEnv("NEXT_PUBLIC_APP_URL", "https://www.supoclip.com");
  vi.mocked(getServerSession).mockResolvedValue({ user: { id: "admin", is_admin: true } } as never);
  vi.mocked(getPrismaClient).mockReturnValue({ maintenanceWindow } as never);
  maintenanceWindow.findMany.mockResolvedValue([]);
  maintenanceWindow.create.mockResolvedValue({ id: "window-1", ...body });
  maintenanceWindow.updateMany.mockResolvedValue({ count: 1 });
  maintenanceWindow.deleteMany.mockResolvedValue({ count: 1 });
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

it.each([null, { user: { id: "user", is_admin: false } }])("restricts management to admins", async (session) => {
  vi.mocked(getServerSession).mockResolvedValue(session as never);
  const status = session ? 403 : 401;
  expect((await GET()).status).toBe(status);
  expect((await POST(request(body))).status).toBe(status);
  expect((await PATCH(request(body, "PATCH"), params)).status).toBe(status);
  expect((await DELETE(request(null, "DELETE"), params)).status).toBe(status);
  expect(maintenanceWindow.create).not.toHaveBeenCalled();
  expect(maintenanceWindow.updateMany).not.toHaveBeenCalled();
  expect(maintenanceWindow.deleteMany).not.toHaveBeenCalled();
});

it("rejects cross-origin writes even for an admin", async () => {
  expect((await POST(request(body, "POST", "https://other.example"))).status).toBe(403);
  expect((await DELETE(request(null, "DELETE", "https://other.example"), params)).status).toBe(403);
  expect(maintenanceWindow.create).not.toHaveBeenCalled();
  expect(maintenanceWindow.deleteMany).not.toHaveBeenCalled();
});

it.each([
  [{ ...body, title: " " }, "title must be between 1 and 120 characters"],
  [{ ...body, startsAt: "soon" }, "Choose a valid start and end time"],
  [{ ...body, endsAt: body.startsAt }, "The window must end after it starts"],
  [{ ...body, isPublished: "yes" }, "Choose draft or published"],
])("validates the window before saving", async (input, error) => {
  const response = await POST(request(input));
  expect(response.status).toBe(400);
  expect(await response.json()).toEqual({ error });
  expect(maintenanceWindow.create).not.toHaveBeenCalled();
});

it("creates, updates and deletes a window", async () => {
  expect((await POST(request(body))).status).toBe(201);
  expect(maintenanceWindow.create).toHaveBeenCalledWith({ data: {
    ...body, startsAt: new Date(body.startsAt), endsAt: new Date(body.endsAt),
  } });
  expect((await PATCH(request({ ...body, isPublished: false }, "PATCH"), params)).status).toBe(200);
  expect(maintenanceWindow.updateMany).toHaveBeenCalledWith(expect.objectContaining({ where: { id: "window-1" } }));
  expect((await DELETE(request(null, "DELETE"), params)).status).toBe(200);
  expect(maintenanceWindow.deleteMany).toHaveBeenCalledWith({ where: { id: "window-1" } });
  maintenanceWindow.deleteMany.mockResolvedValue({ count: 0 });
  expect((await DELETE(request(null, "DELETE"), params)).status).toBe(404);
});

it("feeds the app only published windows that are on now or start within 48 hours", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-04T12:00:00Z"));
  vi.stubEnv("NEXT_PUBLIC_SELF_HOST", "false");
  const response = await publicFeed();
  expect(response.status).toBe(200);
  expect(response.headers.get("Cache-Control")).toBe("no-store");
  expect(maintenanceWindow.findMany).toHaveBeenCalledWith(expect.objectContaining({
    where: {
      isPublished: true,
      endsAt: { gt: new Date("2026-12-04T12:00:00Z") },
      startsAt: { lte: new Date("2026-12-06T12:00:00Z") },
    },
  }));
});

it("keeps hosted-only windows off self-hosted installs", async () => {
  vi.stubEnv("NEXT_PUBLIC_SELF_HOST", "true");
  await publicFeed();
  expect(maintenanceWindow.findMany).toHaveBeenCalledWith(expect.objectContaining({
    where: expect.objectContaining({ hostedOnly: false }),
  }));
});

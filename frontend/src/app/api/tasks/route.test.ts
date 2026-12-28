import { GET } from "./route";
import { fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

vi.mock("@/server/session", () => ({
  getServerSession: vi.fn(),
}));

vi.mock("@/server/backend-api", async () => {
  const actual = await vi.importActual<typeof import("@/server/backend-api")>(
    "@/server/backend-api",
  );
  return {
    ...actual,
    fetchBackend: vi.fn(),
  };
});

describe("/api/tasks", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("returns 401 when unauthenticated", async () => {
    vi.mocked(getServerSession).mockResolvedValue(null);

    const response = await GET(new Request("http://localhost/api/tasks"));

    expect(response.status).toBe(401);
  });

  it("forwards the backend response and trace headers", async () => {
    vi.mocked(getServerSession).mockResolvedValue({
      user: { id: "user-1" },
    } as never);
    vi.mocked(fetchBackend).mockResolvedValue(
      new Response(JSON.stringify({ tasks: [] }), {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "Cache-Control": "no-store",
          "x-trace-id": "trace-1",
        },
      }),
    );

    const response = await GET(new Request("http://localhost/api/tasks"));

    expect(fetchBackend).toHaveBeenCalledWith(
      "/tasks/",
      expect.objectContaining({
        method: "GET",
        userId: "user-1",
      }),
    );
    expect(response.headers.get("x-trace-id")).toBe("trace-1");
    await expect(response.json()).resolves.toEqual({ tasks: [] });
  });

  it("forwards only valid paging parameters", async () => {
    vi.mocked(getServerSession).mockResolvedValue({ user: { id: "user-1" } } as never);
    vi.mocked(fetchBackend).mockResolvedValue(Response.json({ tasks: [] }));

    await GET(new Request("http://localhost/api/tasks?limit=50&offset=100&team_id=x"));
    await GET(new Request("http://localhost/api/tasks?limit=-1&offset=abc"));

    expect(vi.mocked(fetchBackend).mock.calls.map(([path]) => path)).toEqual([
      "/tasks/?limit=50&offset=100",
      "/tasks/",
    ]);
  });

  it("forwards If-None-Match and returns 304 Not Modified cleanly", async () => {
    vi.mocked(getServerSession).mockResolvedValue({ user: { id: "user-1" } } as never);
    vi.mocked(fetchBackend).mockResolvedValue(
      new Response(null, {
        status: 304,
        headers: {
          ETag: 'W/"abc123"',
          "Cache-Control": "private, no-cache",
          Vary: "Accept-Encoding",
        },
      }),
    );

    const response = await GET(
      new Request("http://localhost/api/tasks?limit=25", {
        headers: { "If-None-Match": 'W/"abc123"' },
      }),
    );

    expect(fetchBackend).toHaveBeenCalledWith(
      "/tasks/?limit=25",
      expect.objectContaining({
        method: "GET",
        userId: "user-1",
        extraHeaders: { "If-None-Match": 'W/"abc123"' },
      }),
    );
    expect(response.status).toBe(304);
    expect(response.headers.get("etag")).toBe('W/"abc123"');
    expect(response.headers.get("vary")).toBe("Accept-Encoding");
    expect(await response.text()).toBe("");
  });

  it("omits compressed Content-Length when upstream was transparently decompressed", async () => {
    vi.mocked(getServerSession).mockResolvedValue({ user: { id: "user-1" } } as never);
    const body = JSON.stringify({ tasks: Array.from({ length: 20 }, (_, i) => ({ id: `t-${i}` })) });
    vi.mocked(fetchBackend).mockResolvedValue(
      new Response(body, {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "Content-Encoding": "br",
          "Content-Length": "42",
          Vary: "Accept-Encoding",
        },
      }),
    );

    const response = await GET(new Request("http://localhost/api/tasks"));

    expect(response.status).toBe(200);
    expect(response.headers.get("content-length")).toBeNull();
    expect(response.headers.get("vary")).toBe("Accept-Encoding");
    await expect(response.json()).resolves.toEqual(JSON.parse(body));
  });
});

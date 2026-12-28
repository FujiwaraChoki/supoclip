import { headers } from "next/headers";

import { auth } from "@/lib/auth";
import { buildBackendAuthHeaders } from "@/lib/backend-auth";

import { DELETE, GET } from "./route";

vi.mock("next/headers", () => ({
  headers: vi.fn(),
}));

vi.mock("@/lib/auth", () => ({
  auth: {
    api: {
      getSession: vi.fn(),
    },
  },
}));

vi.mock("@/lib/backend-auth", () => ({
  buildBackendAuthHeaders: vi.fn(),
}));

describe("DELETE /api/fonts/[fontName]", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(headers).mockResolvedValue(new Headers() as never);
    vi.mocked(buildBackendAuthHeaders).mockReturnValue({
      "x-supoclip-user-id": "user-1",
    });
    process.env.BACKEND_INTERNAL_URL = "http://backend:8000";
  });

  it("returns 401 without an authenticated session", async () => {
    vi.mocked(auth.api.getSession).mockResolvedValue(null);
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const response = await DELETE(new Request("http://localhost/api/fonts/Inter"), {
      params: Promise.resolve({ fontName: "Inter" }),
    });

    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards an owner-authenticated delete request to the backend", async () => {
    vi.mocked(auth.api.getSession).mockResolvedValue({
      user: { id: "user-1" },
    } as never);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ message: "Font deleted successfully" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await DELETE(new Request("http://localhost/api/fonts/Brand%20Font"), {
      params: Promise.resolve({ fontName: "Brand Font" }),
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://backend:8000/fonts/Brand%20Font",
      expect.objectContaining({
        method: "DELETE",
        headers: { "x-supoclip-user-id": "user-1", "x-trace-id": expect.any(String) },
      }),
    );
    expect(response.status).toBe(200);
  });
  it("revalidates font files so deleted uploads cannot stay cached", async () => {
    vi.mocked(auth.api.getSession).mockResolvedValue({ user: { id: "user-1" } } as never);
    const fetchMock = vi.fn().mockResolvedValue(new Response("font", { headers: { "Content-Type": "font/ttf" } }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await GET(new Request("http://localhost/api/fonts/Custom"), { params: Promise.resolve({ fontName: "Custom" }) });
    expect(fetchMock).toHaveBeenCalledWith("http://backend:8000/fonts/Custom", expect.objectContaining({ cache: "no-store" }));
    expect(response.headers.get("cache-control")).toBe("private, no-cache");
  });

  it("forwards If-None-Match and returns 304 Not Modified without downloading font bytes", async () => {
    vi.mocked(auth.api.getSession).mockResolvedValue({ user: { id: "user-1" } } as never);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(null, {
        status: 304,
        headers: { ETag: '"font-v1"', "Last-Modified": "Wed, 09 Dec 2026 00:00:00 GMT" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET(
      new Request("http://localhost/api/fonts/Inter", {
        headers: { "If-None-Match": '"font-v1"' },
      }),
      { params: Promise.resolve({ fontName: "Inter" }) },
    );

    expect(fetchMock).toHaveBeenCalledWith(
      "http://backend:8000/fonts/Inter",
      expect.objectContaining({
        headers: expect.objectContaining({ "If-None-Match": '"font-v1"' }),
      }),
    );
    expect(response.status).toBe(304);
    expect(response.headers.get("etag")).toBe('"font-v1"');
    expect(response.headers.get("cache-control")).toBe("private, no-cache");
  });

});

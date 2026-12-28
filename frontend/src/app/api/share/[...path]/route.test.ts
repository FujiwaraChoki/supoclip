import { GET } from "./route";
import { fetchBackend } from "@/server/backend-api";

vi.mock("@/server/backend-api", async () => {
  const actual = await vi.importActual<typeof import("@/server/backend-api")>(
    "@/server/backend-api",
  );
  return {
    ...actual,
    fetchBackend: vi.fn(),
  };
});

describe("/api/share/[...path]", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("proxies shared results without requiring a session", async () => {
    vi.mocked(fetchBackend).mockResolvedValue(
      new Response(JSON.stringify({ source_title: "Shared result" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const response = await GET(
      new Request("http://localhost/api/share/token-1"),
      { params: Promise.resolve({ path: ["token-1"] }) },
    );

    expect(fetchBackend).toHaveBeenCalledWith(
      "/tasks/shared/token-1",
      expect.objectContaining({ method: "GET", cache: "no-store" }),
    );
    await expect(response.json()).resolves.toEqual({ source_title: "Shared result" });
  });

  it("forwards range headers for shared video playback", async () => {
    vi.mocked(fetchBackend).mockResolvedValue(
      new Response("video", {
        status: 206,
        headers: { "Content-Type": "video/mp4", "Content-Range": "bytes 0-4/5" },
      }),
    );

    await GET(
      new Request("http://localhost/api/share/token-1/clips/clip-1/file", {
        headers: { Range: "bytes=0-4" },
      }),
      { params: Promise.resolve({ path: ["token-1", "clips", "clip-1", "file"] }) },
    );

    expect(fetchBackend).toHaveBeenCalledWith(
      "/tasks/shared/token-1/clips/clip-1/file",
      expect.objectContaining({
        extraHeaders: expect.objectContaining({ Range: "bytes=0-4" }),
      }),
    );
  });

  it("rejects traversal segments without contacting the backend", async () => {
    const response = await GET(
      new Request("http://localhost/api/share/%2e%2e/%2e%2e/api-keys"),
      { params: Promise.resolve({ path: ["..", "..", "api-keys"] }) },
    );

    expect(response.status).toBe(404);
    expect(fetchBackend).not.toHaveBeenCalled();
  });

  it("preserves attachment downloads through a signed storage redirect", async () => {
    vi.mocked(fetchBackend).mockResolvedValue(new Response(null, {
      status: 307, headers: { Location: "https://storage.test/signed-download", "Cache-Control": "private, no-store" },
    }));
    const response = await GET(new Request("http://localhost/api/share/token/clips/clip/file?download=true&v=123"), {
      params: Promise.resolve({ path: ["token", "clips", "clip", "file"] }),
    });
    expect(fetchBackend).toHaveBeenCalledWith("/tasks/shared/token/clips/clip/file?download=true", expect.anything());
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe("https://storage.test/signed-download");
  });

  it("forwards safe width and version parameters for shared clip thumbnails", async () => {
    vi.mocked(fetchBackend).mockResolvedValue(
      new Response(new Uint8Array([82, 73, 70, 70]), {
        status: 200,
        headers: { "Content-Type": "image/webp", "Cache-Control": "public, max-age=86400, immutable" },
      }),
    );

    const response = await GET(
      new Request("http://localhost/api/share/token-1/clips/clip-1/thumbnail?w=360&v=deadbeef&evil=1"),
      { params: Promise.resolve({ path: ["token-1", "clips", "clip-1", "thumbnail"] }) },
    );

    expect(fetchBackend).toHaveBeenCalledWith(
      "/tasks/shared/token-1/clips/clip-1/thumbnail?w=360&v=deadbeef",
      expect.objectContaining({ method: "GET" }),
    );
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("image/webp");
  });

});

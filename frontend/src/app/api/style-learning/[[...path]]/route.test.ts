// @vitest-environment node
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { http, passthrough } from "msw";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";

import { MAX_CLIP_BYTES } from "@/lib/style-learning";
import { server as mocks } from "@/test/setup";

const session = vi.hoisted(() => ({ user: { id: "user-1" } as { id: string } | null }));
vi.mock("@/server/session", () => ({ getServerSession: async () => (session.user ? { user: session.user } : null) }));
vi.mock("@/server/workspace", () => ({ getVerifiedActiveTeamId: async () => null }));

import { DELETE, GET, PATCH, POST } from "./route";

// A real server as the API: streams, ranges and status codes go over a socket.
type Seen = { method?: string; url?: string; headers: IncomingMessage["headers"]; body: string };
let api: Server;
let seen: Seen[] = [];
let closed: Promise<void>;

beforeAll(async () => {
  api = createServer((request, response) => {
    let body = "";
    request.on("data", (chunk) => (body += chunk));
    request.on("end", () => {
      seen.push({ method: request.method, url: request.url, headers: request.headers, body });
      if (request.url?.includes("/events")) {
        closed = new Promise((resolve) => response.on("close", resolve));
        response.writeHead(200, { "Content-Type": "text/event-stream" }).write("id: 1-0\nevent: step\ndata: {}\n\n");
      } else if (request.url?.endsWith("/video")) {
        response.writeHead(307, { Location: "https://media.example.com/clip.mp4?signature=x", "Cache-Control": "private, no-store" }).end();
      } else if (request.url?.endsWith("/poster")) {
        response.writeHead(206, { "Content-Type": "image/jpeg", "Content-Range": "bytes 0-2/9", "X-Content-Type-Options": "nosniff" })
          .end(Buffer.from([0xff, 0xd8, 0x00]));
      } else if (request.method === "DELETE") response.writeHead(204).end();
      else response.writeHead(request.method === "POST" ? 409 : 200, { "Content-Type": "application/json" }).end('{"detail":{"code":"RUN_FULL"}}');
    });
  });
  await new Promise<void>((resolve) => api.listen(0, "127.0.0.1", resolve));
  vi.stubEnv("BACKEND_INTERNAL_URL", `http://127.0.0.1:${(api.address() as AddressInfo).port}`);
  vi.stubEnv("BACKEND_AUTH_SECRET", "test-secret");
});
afterAll(() => { api.closeAllConnections(); api.close(); vi.unstubAllEnvs(); });
beforeEach(() => { mocks.use(http.all(/http:\/\/127\.0\.0\.1/, () => passthrough())); seen = []; session.user = { id: "user-1" }; });

const call = (handler: typeof GET, path: string, init?: RequestInit) => {
  const [route] = path.split("?");
  return handler(new Request(`http://localhost/api/style-learning${path}`, init), {
    params: Promise.resolve({ path: route ? route.slice(1).split("/") : undefined }),
  });
};

it("asks the API as the signed-in person, and nobody else", async () => {
  expect((await call(GET, "")).status).toBe(200);
  expect(seen[0].url).toBe("/style-learning");
  expect(seen[0].headers["x-supoclip-user-id"]).toBe("user-1");
  expect((await call(GET, "/runs/../../admin")).status).toBe(404);
  session.user = null;
  expect((await call(GET, "")).status).toBe(401);
  expect(seen).toHaveLength(1);
});

it("sends JSON and passes errors and empty answers on", async () => {
  await call(PATCH, "/runs/r/styles/s", { method: "PATCH", body: '{"kept":false}' });
  expect(seen[0]).toMatchObject({ method: "PATCH", body: '{"kept":false}' });
  const refused = await call(POST, "/runs/r/save", { method: "POST", body: "{}" });
  expect([refused.status, await refused.json()]).toEqual([409, { detail: { code: "RUN_FULL" } }]);
  expect((await call(DELETE, "/runs/r", { method: "DELETE" })).status).toBe(204);
  await call(POST, "/runs/r/watching", { method: "POST", body: '{"watcher":"a-page-123","gone":true}' });
  expect(seen.at(-1)).toMatchObject({ method: "POST", url: "/style-learning/runs/r/watching", body: '{"watcher":"a-page-123","gone":true}' });
});

it("streams a clip up and refuses one that is too large before reading it", async () => {
  const form = new FormData();
  form.append("file", new File(["moving pictures"], "a.mp4", { type: "video/mp4" }));
  const encoded = new Response(form);
  const body = await encoded.arrayBuffer();
  const headers = { "content-type": encoded.headers.get("content-type")!, "content-length": String(body.byteLength) };
  await call(POST, "/runs/r/clips", { method: "POST", body, headers });
  expect(seen[0].body).toContain("moving pictures");
  expect(seen[0].headers["content-type"]).toBe(headers["content-type"]);

  for (const [length, status] of [[String(MAX_CLIP_BYTES + 2 * 1024 * 1024), 413], ["", 411]] as const) {
    const sent = { method: "POST", body, headers: { "content-type": headers["content-type"], ...(length ? { "content-length": length } : {}) } };
    expect((await call(POST, "/runs/r/clips", sent)).status).toBe(status);
  }
  expect(seen).toHaveLength(1);
});

it("hands on the video's address, ranges and binary posters", async () => {
  const video = await call(GET, "/runs/r/clips/c/video", { headers: { range: "bytes=0-99" } });
  expect([video.status, video.headers.get("location")]).toEqual([307, "https://media.example.com/clip.mp4?signature=x"]);
  expect(seen[0].headers.range).toBe("bytes=0-99");
  const poster = await call(GET, "/runs/r/clips/c/poster");
  expect([...new Uint8Array(await poster.arrayBuffer())]).toEqual([0xff, 0xd8, 0x00]);
  expect(poster.headers.get("content-range")).toBe("bytes 0-2/9");
  expect(poster.headers.get("x-content-type-options")).toBe("nosniff");
});

it("streams live events as they come, and hangs up when the page does", async () => {
  const page = new AbortController();
  const response = await call(GET, "/runs/r/events?after=0-0", { headers: { "last-event-id": "0-9" }, signal: page.signal });
  expect(response.headers.get("cache-control")).toBe("no-cache, no-transform");
  expect(seen[0]).toMatchObject({ url: "/style-learning/runs/r/events?after=0-0" });
  expect(seen[0].headers["last-event-id"]).toBe("0-9");
  const first = await response.body!.getReader().read();
  expect(new TextDecoder().decode(first.value)).toContain("event: step");
  page.abort();
  await closed;
});

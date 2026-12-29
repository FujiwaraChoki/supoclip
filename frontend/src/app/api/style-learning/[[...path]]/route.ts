import { NextResponse } from "next/server";

import { createProxyResponse, DEFAULT_FORWARDED_HEADERS, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";
import { MAX_CLIP_BYTES } from "@/lib/style-learning";

/**
 * Same-origin proxy for learning from clips (/style-learning/* on the backend). Bodies stream both ways: a clip on
 * its way up, and the live events, posters and videos on their way down.
 */
export const dynamic = "force-dynamic";
// A clip of 300 MB on a slow line, and the live events, take longer than the platform's default.
export const maxDuration = 1800;

type RouteContext = { params: Promise<{ path?: string[] }> };

const SAFE_PATH_SEGMENT = /^[A-Za-z0-9_-]+$/;
const REQUEST_HEADERS = ["accept", "last-event-id", "range", "if-range"];
const RESPONSE_HEADERS = [...DEFAULT_FORWARDED_HEADERS, "x-content-type-options"];
// What the API allows for multipart boundaries around a file on the cap.
const UPLOAD_FRAMING_BYTES = 1024 * 1024;

const refuse = (status: number, code: string, message: string) => NextResponse.json({ detail: { code, message } }, { status });

/** The body as a stream, or why it can't be sent on. The length is checked before a byte is read. */
function clipBody(request: Request): Response | { body: BodyInit; headers: Record<string, string> } {
  const length = request.headers.get("content-length");
  const type = request.headers.get("content-type");
  if (!length || !/^\d+$/.test(length)) return refuse(411, "LENGTH_REQUIRED", "A Content-Length is required for this upload.");
  if (Number(length) > MAX_CLIP_BYTES + UPLOAD_FRAMING_BYTES) {
    return refuse(413, "CLIP_TOO_LARGE", `A clip can be up to ${MAX_CLIP_BYTES / 1024 / 1024} MB.`);
  }
  if (!request.body || !type?.startsWith("multipart/form-data")) return refuse(422, "NOT_A_VIDEO", "A multipart upload is required.");
  return { body: request.body, headers: { "content-type": type, "content-length": length } };
}

async function proxy(request: Request, { params }: RouteContext) {
  const session = await getServerSession();
  if (!session?.user?.id) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });

  const path = (await params).path ?? [];
  if (!path.every((segment) => SAFE_PATH_SEGMENT.test(segment))) return refuse(404, "NOT_FOUND", "Not found");

  const extraHeaders: Record<string, string> = {};
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) extraHeaders[name] = value;
  }
  // `duplex` is what Node's fetch asks for when the body is a stream.
  const init: RequestInit & { duplex?: "half" } = { method: request.method, signal: request.signal, cache: "no-store" };
  if (request.method === "POST" && path.at(-1) === "clips") {
    const clip = clipBody(request);
    if (clip instanceof Response) return clip;
    Object.assign(extraHeaders, clip.headers);
    init.body = clip.body;
    init.duplex = "half";
  } else if (request.method === "POST" || request.method === "PATCH") {
    init.body = await request.text();
    extraHeaders["content-type"] = "application/json";
  }

  let upstream: Response;
  try {
    upstream = await fetchBackend(`/style-learning${path.map((segment) => `/${segment}`).join("")}${new URL(request.url).search}`, {
      ...init, userId: session.user.id, extraHeaders,
    });
  } catch (error) {
    // The page went away in the middle of it. Nobody reads this answer.
    if (request.signal.aborted) return new Response(null, { status: 499 });
    console.error("A learning request could not be forwarded to the API", error);
    return refuse(502, "UNAVAILABLE", "This isn't reachable right now. Please try again.");
  }
  const response = createProxyResponse(upstream, RESPONSE_HEADERS);
  if (upstream.headers.get("content-type")?.includes("text/event-stream")) {
    response.headers.set("cache-control", "no-cache, no-transform");
    response.headers.set("x-accel-buffering", "no");
  }
  return response;
}

export { proxy as DELETE, proxy as GET, proxy as PATCH, proxy as POST };

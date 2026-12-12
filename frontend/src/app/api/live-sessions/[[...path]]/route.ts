import { NextResponse } from "next/server";

import { createProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

/** Continuous live clipping sessions (backend `/live-sessions`): list, read, stop. */
async function proxyLiveSessionRequest(
  request: Request,
  { params }: { params: Promise<{ path?: string[] }> },
) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  const { path = [] } = await params;
  if (path.some((part) => !/^[A-Za-z0-9-]+$/.test(part))) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }
  const ifNoneMatch = request.method === "GET" ? request.headers.get("if-none-match") : null;
  const ifModifiedSince = request.method === "GET" ? request.headers.get("if-modified-since") : null;
  const upstream = await fetchBackend(`/live-sessions/${path.join("/")}`, {
    method: request.method,
    signal: request.signal,
    userId: session.user.id,
    ...(ifNoneMatch || ifModifiedSince
      ? {
          extraHeaders: {
            ...(ifNoneMatch ? { "If-None-Match": ifNoneMatch } : {}),
            ...(ifModifiedSince ? { "If-Modified-Since": ifModifiedSince } : {}),
          },
        }
      : {}),
    cache: "no-store",
  });
  if (upstream.status === 304) {
    void upstream.body?.cancel();
    const headers = new Headers();
    for (const name of ["etag", "cache-control", "vary", "x-trace-id"]) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new Response(null, { status: 304, headers });
  }
  return createProxyResponse(upstream);
}

export const GET = proxyLiveSessionRequest;
export const POST = proxyLiveSessionRequest;

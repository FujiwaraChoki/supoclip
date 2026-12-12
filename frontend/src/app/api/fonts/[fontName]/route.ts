import { headers } from "next/headers";
import { NextResponse } from "next/server";

import { auth } from "@/lib/auth";
import { buildBackendAuthHeaders } from "@/lib/backend-auth";
import { backendTraceHeaders } from "@/server/backend-api";

interface Params {
  params: Promise<{ fontName: string }>;
}

export async function GET(request: Request, { params }: Params) {
  const incomingHeaders = await headers();
  const session = await auth.api.getSession({ headers: incomingHeaders });
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { fontName } = await params;
  const apiUrl =
    process.env.BACKEND_INTERNAL_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000";
  const normalizedApiUrl = apiUrl.replace(/\/$/, "");
  const encodedFontName = encodeURIComponent(fontName);
  const ifNoneMatch = request.headers.get("if-none-match") ?? incomingHeaders.get("if-none-match");
  const ifModifiedSince = request.headers.get("if-modified-since") ?? incomingHeaders.get("if-modified-since");
  const backendAuthHeaders: Record<string, string> = {
    ...buildBackendAuthHeaders(session.user.id),
    ...(await backendTraceHeaders()),
    ...(ifNoneMatch ? { "If-None-Match": ifNoneMatch } : {}),
    ...(ifModifiedSince ? { "If-Modified-Since": ifModifiedSince } : {}),
  };

  let upstream = await fetch(`${normalizedApiUrl}/fonts/${encodedFontName}`, {
    headers: {
      ...backendAuthHeaders,
    },
    cache: "no-store",
  });

  if (upstream.status === 404) {
    upstream = await fetch(`${normalizedApiUrl}/api/fonts/${encodedFontName}`, {
      headers: {
        ...backendAuthHeaders,
      },
      cache: "no-store",
    });
  }

  const responseHeaders = new Headers({
    "Cache-Control": "private, no-cache",
  });
  for (const name of ["content-type", "etag", "last-modified", "x-trace-id"]) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  if (upstream.status === 304) {
    void upstream.body?.cancel();
    return new NextResponse(null, { status: 304, headers: responseHeaders });
  }
  if (!responseHeaders.has("content-type")) {
    responseHeaders.set("content-type", "application/octet-stream");
  }
  return new NextResponse(upstream.body, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

export async function DELETE(_: Request, { params }: Params) {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { fontName } = await params;
  const apiUrl =
    process.env.BACKEND_INTERNAL_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000";
  const normalizedApiUrl = apiUrl.replace(/\/$/, "");
  const encodedFontName = encodeURIComponent(fontName);
  const backendAuthHeaders = { ...buildBackendAuthHeaders(session.user.id), ...(await backendTraceHeaders()) };

  const upstream = await fetch(`${normalizedApiUrl}/fonts/${encodedFontName}`, {
    method: "DELETE",
    headers: {
      ...backendAuthHeaders,
    },
  });

  const responseText = await upstream.text();
  return new NextResponse(responseText, {
    status: upstream.status,
    headers: {
      "Content-Type": upstream.headers.get("content-type") || "application/json",
    },
  });
}

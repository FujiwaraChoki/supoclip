import { randomUUID } from "crypto";

import { buildBackendAuthHeaders } from "@/lib/backend-auth";
import { getVerifiedActiveTeamId } from "@/server/workspace";

export const DEFAULT_FORWARDED_HEADERS = [
  "accept-ranges",
  "cache-control",
  "content-length",
  "content-range",
  "content-disposition",
  "content-type",
  "etag",
  "last-modified",
  "location",
  "retry-after",
  "vary",
  "x-trace-id",
] as const;

const NULL_BODY_STATUSES = new Set([204, 205, 304]);

export function conditionalRequestHeaders(request: Request): Record<string, string> {
  const out: Record<string, string> = {};
  const ifNoneMatch = request.headers.get("if-none-match");
  if (ifNoneMatch) out["If-None-Match"] = ifNoneMatch;
  const ifModifiedSince = request.headers.get("if-modified-since");
  if (ifModifiedSince) out["If-Modified-Since"] = ifModifiedSince;
  return out;
}

export function getBackendApiBaseUrl() {
  const apiUrl =
    process.env.BACKEND_INTERNAL_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000";

  return apiUrl.replace(/\/$/, "");
}

export function buildBackendUrl(path: string) {
  return `${getBackendApiBaseUrl()}${path.startsWith("/") ? path : `/${path}`}`;
}

const TRACE_ID_PATTERN = /^[A-Za-z0-9._-]{8,128}$/;

/** Which app made the request. The backend evaluates feature flags per platform. */
export const CLIENT_HEADER = "x-supoclip-client";

const CLIENT_IP_HEADER = "x-supoclip-client-ip";

/**
 * Headers every backend call carries from the incoming request:
 *
 * - `x-trace-id` (set per request in `lib/trace-fetch.ts`) so backend logs and
 *   PostHog errors share an id. Outside a request, or when the header is
 *   missing or malformed, a fresh id is used.
 * - `x-supoclip-client: ios` when the iOS app sent it, so feature flags are
 *   evaluated for iOS. Anything else is web, and isn't forwarded.
 * - `x-supoclip-client-ip`, the browser's address as nginx saw it. The backend trusts it only
 *   on signed requests and uses it to limit free previews per network.
 */
export async function backendTraceHeaders(): Promise<Record<string, string>> {
  let trace: string | null = null;
  let client: string | null = null;
  let ip: string | null = null;
  try {
    const { headers } = await import("next/headers");
    const incoming = await headers();
    trace = incoming.get("x-trace-id");
    client = incoming.get(CLIENT_HEADER);
    ip = incoming.get("x-real-ip")?.trim() || incoming.get("x-forwarded-for")?.split(",").at(-1)?.trim() || null;
  } catch {
    // Not inside a request scope (scripts, tests).
  }
  return {
    "x-trace-id": trace && TRACE_ID_PATTERN.test(trace) ? trace : randomUUID(),
    ...(client?.trim().toLowerCase() === "ios" ? { [CLIENT_HEADER]: "ios" } : {}),
    ...(ip && /^[0-9A-Fa-f:.]{2,45}$/.test(ip) ? { [CLIENT_IP_HEADER]: ip } : {}),
  };
}

export async function fetchBackend(
  path: string,
  init: RequestInit & {
    userId?: string;
    /** A team id, `null` for the personal workspace, or omit for the caller's active workspace (the cookie, checked against their memberships). */
    teamId?: string | null;
    extraHeaders?: HeadersInit;
  } = {},
) {
  const { userId, teamId, extraHeaders, headers, ...rest } = init;
  const resolvedTeamId = userId
    ? teamId === undefined
      ? await getVerifiedActiveTeamId(userId)
      : teamId
    : null;

  return fetch(buildBackendUrl(path), {
    redirect: "manual",
    ...rest,
    headers: {
      ...(await backendTraceHeaders()),
      ...(userId ? buildBackendAuthHeaders(userId, resolvedTeamId) : {}),
      ...(headers ?? {}),
      ...(extraHeaders ?? {}),
    },
  });
}

export function createProxyResponse(
  upstream: Response,
  forwardedHeaders: readonly string[] = DEFAULT_FORWARDED_HEADERS,
) {
  const responseHeaders = new Headers();
  // Node fetch transparently decompresses br/gzip responses while keeping the
  // compressed content-length header; forwarding it would truncate the stream.
  const decompressed = Boolean(upstream.headers.get("content-encoding"));
  for (const headerName of forwardedHeaders) {
    if (decompressed && headerName.toLowerCase() === "content-length") {
      continue;
    }
    const value = upstream.headers.get(headerName);
    if (value) {
      responseHeaders.set(headerName, value);
    }
  }

  if (NULL_BODY_STATUSES.has(upstream.status)) {
    void upstream.body?.cancel();
    return new Response(null, {
      status: upstream.status,
      headers: responseHeaders,
    });
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

export async function createTextProxyResponse(
  upstream: Response,
  contentTypeFallback = "application/json",
) {
  const body = await upstream.text();
  return new Response(body, {
    status: upstream.status,
    headers: {
      "Content-Type": upstream.headers.get("content-type") || contentTypeFallback,
      ...(upstream.headers.get("x-trace-id")
        ? { "x-trace-id": upstream.headers.get("x-trace-id") as string }
        : {}),
    },
  });
}

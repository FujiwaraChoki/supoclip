import type { NextRequest } from "next/server";

import { createProxyResponse, fetchBackend } from "@/server/backend-api";

/** Studio requests preview styles for the caption sample. `fx` adds the animated (dynamic edits) templates, asked for only when they're enabled. */
const INCLUDES = new Set(["fx", "studio"]);

export async function GET(request: NextRequest) {
  const include = (request.nextUrl.searchParams.get("include") ?? "")
    .split(",")
    .map((part) => part.trim().toLowerCase())
    .filter((part) => INCLUDES.has(part));
  const query = include.length ? `?include=${[...new Set(include)].join(",")}` : "";
  const ifNoneMatch = request.headers.get("if-none-match");
  return createProxyResponse(
    await fetchBackend(`/caption-templates${query}`, {
      cache: "no-store",
      ...(ifNoneMatch ? { extraHeaders: { "If-None-Match": ifNoneMatch } } : {}),
    }),
  );
}

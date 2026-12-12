import { NextResponse } from "next/server";

import { conditionalRequestHeaders, createProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

const PAGING_PARAMS = ["limit", "offset"] as const;

export async function GET(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  // Only paging goes through; without it the backend returns its default first page.
  const incoming = new URL(request.url).searchParams;
  const paging = new URLSearchParams();
  for (const key of PAGING_PARAMS) {
    const value = incoming.get(key);
    if (value && /^\d{1,6}$/.test(value)) paging.set(key, value);
  }
  const query = paging.toString();

  const conditionalHeaders = conditionalRequestHeaders(request);
  const upstream = await fetchBackend(query ? `/tasks/?${query}` : "/tasks/", {
    method: "GET",
    userId: session.user.id,
    ...(Object.keys(conditionalHeaders).length > 0 ? { extraHeaders: conditionalHeaders } : {}),
    cache: "no-store",
  });

  return createProxyResponse(upstream);
}

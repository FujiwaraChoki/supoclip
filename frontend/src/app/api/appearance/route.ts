import { NextResponse } from "next/server";

import { createProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

async function proxyAppearance(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const body =
    request.method === "GET" || request.method === "HEAD"
      ? undefined
      : await request.text();

  const upstream = await fetchBackend("/appearance", {
    method: request.method,
    userId: session.user.id,
    body,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    cache: "no-store",
  });
  return createProxyResponse(upstream);
}

export async function GET(request: Request) {
  return proxyAppearance(request);
}

export async function PUT(request: Request) {
  return proxyAppearance(request);
}

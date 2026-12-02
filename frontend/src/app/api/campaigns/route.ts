import { NextResponse } from "next/server";

import { buildBackendAuthHeaders } from "@/lib/backend-auth";
import { backendTraceHeaders, buildBackendUrl, createProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

export async function GET() {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const upstream = await fetchBackend("/campaigns/", {
    method: "GET",
    userId: session.user.id,
    cache: "no-store",
  });

  return createProxyResponse(upstream);
}

export async function POST(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const formData = await request.formData();
  const upstream = await fetch(buildBackendUrl("/campaigns/"), {
    method: "POST",
    headers: {
      ...buildBackendAuthHeaders(session.user.id),
      ...(await backendTraceHeaders()),
    },
    body: formData,
  });

  return createProxyResponse(upstream);
}

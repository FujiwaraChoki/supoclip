import { NextResponse } from "next/server";

import { buildBackendAuthHeaders } from "@/lib/backend-auth";
import { backendTraceHeaders, buildBackendUrl, createProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

interface Params {
  params: Promise<{ id: string }>;
}

export async function GET(_: Request, { params }: Params) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { id } = await params;
  const upstream = await fetchBackend(`/campaigns/${encodeURIComponent(id)}`, {
    method: "GET",
    userId: session.user.id,
    cache: "no-store",
  });

  return createProxyResponse(upstream);
}

export async function PATCH(request: Request, { params }: Params) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { id } = await params;
  const contentType = (request.headers.get("content-type") || "").toLowerCase();
  const target = `/campaigns/${encodeURIComponent(id)}`;

  if (contentType.includes("multipart/form-data")) {
    const formData = await request.formData();
    const upstream = await fetch(buildBackendUrl(target), {
      method: "PATCH",
      headers: {
        ...buildBackendAuthHeaders(session.user.id),
        ...(await backendTraceHeaders()),
      },
      body: formData,
    });
    return createProxyResponse(upstream);
  }

  const body = await request.text();
  const upstream = await fetchBackend(target, {
    method: "PATCH",
    userId: session.user.id,
    headers: { "Content-Type": "application/json" },
    body,
  });

  return createProxyResponse(upstream);
}

export async function DELETE(_: Request, { params }: Params) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { id } = await params;
  const upstream = await fetchBackend(`/campaigns/${encodeURIComponent(id)}`, {
    method: "DELETE",
    userId: session.user.id,
  });

  return createProxyResponse(upstream);
}

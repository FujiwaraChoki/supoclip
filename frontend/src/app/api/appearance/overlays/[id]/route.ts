import { NextResponse } from "next/server";

import { createProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

async function proxyOverlay(
  request: Request,
  { params }: { params: Promise<{ id: string }> }
) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { id } = await params;
  const upstream = await fetchBackend(`/appearance/overlays/${encodeURIComponent(id)}`, {
    method: request.method,
    userId: session.user.id,
    signal: request.signal,
    cache: "no-store",
  });
  return createProxyResponse(upstream);
}

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> }
) {
  return proxyOverlay(request, context);
}

export async function DELETE(
  request: Request,
  context: { params: Promise<{ id: string }> }
) {
  return proxyOverlay(request, context);
}

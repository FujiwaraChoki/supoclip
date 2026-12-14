import { NextResponse } from "next/server";

import { createTextProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

/** Import a task's clips (or the clip_ids given) into the project open in Resolve. */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  const { id } = await params;
  const body = await request.json().catch(() => ({}));
  const clipIds = Array.isArray(body?.clip_ids) ? body.clip_ids.filter((value: unknown) => typeof value === "string").slice(0, 100) : undefined;
  const upstream = await fetchBackend(`/resolve/tasks/${encodeURIComponent(id)}/send`, {
    method: "POST",
    userId: session.user.id,
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(clipIds?.length ? { clip_ids: clipIds } : {}),
  });
  return createTextProxyResponse(upstream);
}

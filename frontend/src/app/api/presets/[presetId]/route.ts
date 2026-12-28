import { createTextProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

type RouteContext = { params: Promise<{ presetId: string }> };

async function forward(request: Request, { params }: RouteContext, method: "PATCH" | "DELETE") {
  const session = await getServerSession();
  if (!session?.user?.id) return Response.json({ error: "Unauthorized" }, { status: 401 });
  const { presetId } = await params;
  return createTextProxyResponse(await fetchBackend(`/presets/${encodeURIComponent(presetId)}`, {
    method,
    userId: session.user.id,
    ...(method === "PATCH" ? { headers: { "Content-Type": "application/json" }, body: await request.text() } : {}),
  }));
}

export async function PATCH(request: Request, context: RouteContext) {
  return forward(request, context, "PATCH");
}

export async function DELETE(request: Request, context: RouteContext) {
  return forward(request, context, "DELETE");
}

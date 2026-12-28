import { createProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

type RouteContext = { params: Promise<{ logoId: string }> };

const LOGO_HEADERS = ["content-type", "content-length", "cache-control", "x-content-type-options", "content-security-policy", "x-trace-id"];

export async function GET(request: Request, { params }: RouteContext) {
  const session = await getServerSession();
  if (!session?.user?.id) return Response.json({ error: "Unauthorized" }, { status: 401 });

  const { logoId } = await params;
  const taskId = new URL(request.url).searchParams.get("task_id");
  const upstream = await fetchBackend(
    `/logos/${encodeURIComponent(logoId)}${taskId ? `?task_id=${encodeURIComponent(taskId)}` : ""}`,
    { userId: session.user.id, cache: "no-store" },
  );
  return createProxyResponse(upstream, LOGO_HEADERS);
}

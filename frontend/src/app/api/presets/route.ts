import { createTextProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

/** Clip presets of the active workspace. */
export async function GET() {
  const session = await getServerSession();
  if (!session?.user?.id) return Response.json({ error: "Unauthorized" }, { status: 401 });
  return createTextProxyResponse(await fetchBackend("/presets", { userId: session.user.id, cache: "no-store" }));
}

export async function POST(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) return Response.json({ error: "Unauthorized" }, { status: 401 });
  return createTextProxyResponse(await fetchBackend("/presets", {
    method: "POST",
    userId: session.user.id,
    headers: { "Content-Type": "application/json" },
    body: await request.text(),
  }));
}

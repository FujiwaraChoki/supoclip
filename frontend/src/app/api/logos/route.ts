import { createTextProxyResponse, fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

/** Stores a logo in the active workspace, or in the workspace of the project named by `task_id`. */
export async function POST(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) return Response.json({ error: "Unauthorized" }, { status: 401 });

  let logo: FormDataEntryValue | null;
  try {
    logo = (await request.formData()).get("logo");
  } catch {
    return Response.json({ detail: "Choose a logo to upload." }, { status: 400 });
  }
  if (!(logo instanceof File)) return Response.json({ detail: "Choose a logo to upload." }, { status: 400 });
  const body = new FormData();
  body.set("logo", logo, "logo");
  const taskId = new URL(request.url).searchParams.get("task_id");
  const upstream = await fetchBackend(`/logos${taskId ? `?task_id=${encodeURIComponent(taskId)}` : ""}`, {
    method: "POST",
    userId: session.user.id,
    body,
  });
  return createTextProxyResponse(upstream);
}

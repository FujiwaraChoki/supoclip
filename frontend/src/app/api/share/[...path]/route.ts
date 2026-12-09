import { conditionalRequestHeaders, createProxyResponse, fetchBackend } from "@/server/backend-api";

// Share tokens, clip IDs, and the fixed "clips"/"file" segments are all URL-safe;
// anything else (".." traversal, encoded slashes) must not reach the backend URL.
const SAFE_PATH_SEGMENT = /^[A-Za-z0-9_-]+$/;

export async function GET(
  request: Request,
  { params }: { params: Promise<{ path: string[] }> },
) {
  const { path } = await params;
  if (path.length === 0 || !path.every((segment) => SAFE_PATH_SEGMENT.test(segment))) {
    return Response.json({ detail: "Shared result not found" }, { status: 404 });
  }
  const incomingParams = new URL(request.url).searchParams;
  const forwardedParams = new URLSearchParams();
  if (incomingParams.get("download") === "true") {
    forwardedParams.set("download", "true");
  }
  if (path[path.length - 1] === "thumbnail") {
    const widthParam = incomingParams.get("w");
    if (widthParam && /^\d{3,4}$/.test(widthParam)) {
      forwardedParams.set("w", widthParam);
    }
    const versionParam = incomingParams.get("v");
    if (versionParam && /^[A-Za-z0-9_-]{1,32}$/.test(versionParam)) {
      forwardedParams.set("v", versionParam);
    }
  }
  const query = forwardedParams.toString();
  const upstream = await fetchBackend(`/tasks/shared/${path.join("/")}${query ? `?${query}` : ""}`, {
    method: "GET",
    // Close the backend stream even when the client leaves before headers arrive.
    signal: request.signal,
    extraHeaders: {
      ...(request.headers.get("accept")
        ? { Accept: request.headers.get("accept") as string }
        : {}),
      ...(request.headers.get("range")
        ? { Range: request.headers.get("range") as string }
        : {}),
      ...(request.headers.get("if-range")
        ? { "If-Range": request.headers.get("if-range") as string }
        : {}),
      ...conditionalRequestHeaders(request),
    },
    cache: "no-store",
  });

  return createProxyResponse(upstream);
}

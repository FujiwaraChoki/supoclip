import type { Instrumentation } from "next";

function firstHeader(value: string | string[] | undefined) {
  return Array.isArray(value) ? value[0] : value;
}

export async function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { registerLens } = await import("@yvescomputer/lens/next");
  // Every console call on the server goes to Lens; console: false, because the original call still prints.
  registerLens({ service: "frontend", captureConsole: true, console: false });
  const { warnIfSchemaOutOfDate } = await import("@/server/schema-check");
  // Not awaited: the check must never delay startup.
  void warnIfSchemaOutOfDate();
}

export const onRequestError: Instrumentation.onRequestError = async (error, request, context) => {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;

  const { distinctIdFromCookie, getPostHogServer } = await import("@/server/posthog");
  const posthog = getPostHogServer();
  if (!posthog) return;

  const traceId = firstHeader(request.headers["x-trace-id"]);
  try {
    await posthog.captureExceptionImmediate(error, distinctIdFromCookie(firstHeader(request.headers.cookie)), {
      platform: "web-server",
      path: request.path,
      method: request.method,
      route_path: context.routePath,
      route_type: context.routeType,
      router_kind: context.routerKind,
      ...(traceId ? { trace_id: traceId } : {}),
    });
  } catch (captureError) {
    console.error("Failed to report request error to PostHog", captureError);
  }
};

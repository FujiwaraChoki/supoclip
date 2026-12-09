import { createHash } from "node:crypto";
import { headers } from "next/headers";
import { NextResponse } from "next/server";

import { auth } from "@/lib/auth";
import { buildBackendAuthHeaders } from "@/lib/backend-auth";
import { backendTraceHeaders } from "@/server/backend-api";
import { restorePastDueEntitlement } from "@/server/stripe-subscription-sync";
import { getVerifiedActiveTeamId } from "@/server/workspace";

function matchesWeakEtag(ifNoneMatch: string | null, etag: string): boolean {
  if (!ifNoneMatch) return false;
  const normalize = (tag: string) => tag.trim().replace(/^[Ww]\//, "").trim();
  const target = normalize(etag);
  return ifNoneMatch.split(",").some((part) => {
    const token = part.trim();
    return token === "*" || normalize(token) === target;
  });
}

export async function GET(request?: Request) {
  const incomingHeaders = await headers();
  const session = await auth.api.getSession({ headers: incomingHeaders });
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const teamId = await getVerifiedActiveTeamId(session.user.id);
  const apiUrl =
    process.env.BACKEND_INTERNAL_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000";
  const loadSummary = async () => {
    const upstream = await fetch(`${apiUrl}/tasks/billing/summary`, {
      method: "GET",
      headers: {
        ...buildBackendAuthHeaders(session.user.id, teamId),
        ...(await backendTraceHeaders()),
      },
      cache: "no-store",
    });
    return { upstream, responseText: await upstream.text() };
  };

  let { upstream, responseText } = await loadSummary();
  if (!teamId && upstream.ok && storedPastDuePlanIsFree(responseText)) {
    try {
      if (await restorePastDueEntitlement(session.user.id)) {
        ({ upstream, responseText } = await loadSummary());
      }
    } catch (error) {
      console.error("Failed to restore past-due subscription", error);
    }
  }

  const traceId = upstream.headers.get("x-trace-id");
  const responseHeaders: Record<string, string> = {
    "Content-Type": upstream.headers.get("content-type") || "application/json",
    "Cache-Control": "private, no-cache",
    ...(traceId ? { "x-trace-id": traceId } : {}),
  };

  if (upstream.status === 200) {
    const etag = `W/"${createHash("sha256").update(responseText).digest("hex").slice(0, 32)}"`;
    responseHeaders.ETag = etag;
    const ifNoneMatch = request?.headers?.get("if-none-match") ?? incomingHeaders?.get("if-none-match") ?? null;
    if (matchesWeakEtag(ifNoneMatch, etag)) {
      return new NextResponse(null, { status: 304, headers: responseHeaders });
    }
  }

  return new NextResponse(responseText, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

function storedPastDuePlanIsFree(responseText: string): boolean {
  try {
    const summary = JSON.parse(responseText) as {
      plan?: string;
      subscription_status?: string;
      subscription_provider?: string | null;
    };
    return (
      summary.plan === "free" &&
      summary.subscription_status === "past_due" &&
      summary.subscription_provider === "stripe"
    );
  } catch {
    return false;
  }
}

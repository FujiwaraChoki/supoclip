import { NextResponse } from "next/server";
import { notifySuspended, restoreAccount, suspendAccount, type SuspensionRefusal } from "@/server/account-suspension";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";

const REFUSALS: Record<SuspensionRefusal, { status: number; error: string }> = {
  not_found: { status: 404, error: "User not found" },
  admin: { status: 409, error: "Remove admin access before suspending this account." },
  subscribed: { status: 409, error: "Cancel this account's subscription first, or it keeps being charged." },
  already: { status: 409, error: "This account is already suspended." },
};

/**
 * `{ suspended: true, reason?, notify? }` suspends the account and, with `notify`, emails the
 * person (`emailed` says whether that worked). `{ suspended: false }` lifts it. `reason` is internal.
 */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const session = await getServerSession();
    if (!session?.user?.id) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
    const admin = await getPrismaClient().user.findUnique({ where: { id: session.user.id }, select: { is_admin: true } });
    if (!admin?.is_admin) return NextResponse.json({ error: "Forbidden" }, { status: 403 });
    if (!request.headers.get("content-type")?.startsWith("application/json")) {
      return NextResponse.json({ error: "Send JSON" }, { status: 415 });
    }

    const { id } = await params;
    const body = (await request.json().catch(() => null)) as { suspended?: unknown; reason?: unknown; notify?: unknown } | null;
    if (typeof body?.suspended !== "boolean") {
      return NextResponse.json({ error: "suspended must be a boolean" }, { status: 400 });
    }

    if (!body.suspended) {
      if (!(await restoreAccount(id))) return NextResponse.json({ error: "This account isn't suspended." }, { status: 409 });
      console.info("Admin lifted a suspension", { adminId: session.user.id, userId: id });
      return NextResponse.json({ suspended: false });
    }

    const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 500) || null : null;
    const refusal = await suspendAccount(id, { by: session.user.id, reason });
    if (refusal) return NextResponse.json({ error: REFUSALS[refusal].error }, { status: REFUSALS[refusal].status });
    console.info("Admin suspended an account", { adminId: session.user.id, userId: id });
    const emailed = body.notify === true ? await notifySuspended(id) : null;
    return NextResponse.json({ suspended: true, emailed });
  } catch (error) {
    console.error("Failed to change a suspension:", error);
    return NextResponse.json({ error: "Internal server error" }, { status: 500 });
  }
}

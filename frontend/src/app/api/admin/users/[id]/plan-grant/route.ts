import { NextResponse } from "next/server";
import { monetizationEnabled } from "@/lib/monetization";
import { grantableStatuses, parseGrant } from "@/server/plan-grants";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";

export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  if (!monetizationEnabled) return new NextResponse(null, { status: 404 });
  const session = await getServerSession();
  if (!session?.user?.id) return new NextResponse(null, { status: 401 });
  const prisma = getPrismaClient();
  const admin = await prisma.user.findUnique({ where: { id: session.user.id }, select: { is_admin: true } });
  if (!admin?.is_admin) return new NextResponse(null, { status: 403 });
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return new NextResponse(null, { status: 415 });
  }
  const { id } = await params;
  const now = new Date();
  const input = parseGrant(await request.json().catch(() => null), now);
  if (!input) return new NextResponse(null, { status: 400 });

  // Atomic predicates protect paid accounts, concurrent grants and stale revoke buttons.
  const where = input.action === "grant" ? {
    plan: "free",
    pending_plan: null,
    pending_plan_invoice_id: null,
    subscription_status: { in: grantableStatuses },
    OR: [{ grant_end: null }, { grant_end: { lte: now } }],
  } : { grant_end: input.end };
  const data = input.action === "grant" ? {
    grant_plan: input.plan, grant_start: input.from, grant_end: input.end, grant_by: session.user.id,
  } : { grant_plan: null, grant_start: null, grant_end: null, grant_by: null };
  const result = input.teamId
    ? await prisma.team.updateMany({ where: { ...where, id: input.teamId, owner_id: id }, data })
    : await prisma.user.updateMany({ where: { ...where, id }, data });
  if (!result.count) return new NextResponse(null, { status: 409 });
  return NextResponse.json({ ok: true });
}

import { NextResponse } from "next/server";
import { monetizationEnabled } from "@/lib/monetization";
import { newCustomPlanCode, parseCustomPlan, revokeCustomPlan } from "@/server/custom-plans";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";

type Context = { params: Promise<{ id: string }> };

/** The admin's id, or the response that turns the request away. */
async function requireAdmin(request: Request): Promise<string | NextResponse> {
  if (!monetizationEnabled) return new NextResponse(null, { status: 404 });
  const session = await getServerSession();
  if (!session?.user?.id) return new NextResponse(null, { status: 401 });
  const admin = await getPrismaClient().user.findUnique({
    where: { id: session.user.id },
    select: { is_admin: true },
  });
  if (!admin?.is_admin) return new NextResponse(null, { status: 403 });
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return new NextResponse(null, { status: 415 });
  }
  return session.user.id;
}

/** Offer this account a custom plan. One open offer at a time; the code is shown in /admin. */
export async function POST(request: Request, { params }: Context) {
  const adminId = await requireAdmin(request);
  if (typeof adminId !== "string") return adminId;
  const { id: userId } = await params;
  const input = parseCustomPlan(await request.json().catch(() => null));
  if (!input) return new NextResponse(null, { status: 400 });

  try {
    const plan = await getPrismaClient().customPlan.create({
      data: {
        user_id: userId,
        code: newCustomPlanCode(),
        price_cents: input.priceCents,
        minute_limit: input.minutes,
        created_by: adminId,
      },
      select: { id: true, code: true },
    });
    return NextResponse.json(plan, { status: 201 });
  } catch (error) {
    const code = (error as { code?: string }).code;
    // The one-open-offer index, or a user that no longer exists.
    if (code === "P2002") return new NextResponse(null, { status: 409 });
    if (code === "P2003") return new NextResponse(null, { status: 404 });
    throw error;
  }
}

/** Withdraw an offer nobody has paid for yet. */
export async function DELETE(request: Request, { params }: Context) {
  const adminId = await requireAdmin(request);
  if (typeof adminId !== "string") return adminId;
  const { id: userId } = await params;
  const body = await request.json().catch(() => null);
  if (typeof body?.id !== "string") return new NextResponse(null, { status: 400 });
  if (!(await revokeCustomPlan(userId, body.id))) return new NextResponse(null, { status: 409 });
  return NextResponse.json({ ok: true });
}

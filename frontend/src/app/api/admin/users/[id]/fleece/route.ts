import { NextResponse } from "next/server";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";

async function requireAdmin() {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return { error: NextResponse.json({ error: "Unauthorized" }, { status: 401 }) };
  }

  const isAdmin = Boolean((session.user as { is_admin?: boolean }).is_admin);
  if (!isAdmin) {
    return { error: NextResponse.json({ error: "Forbidden" }, { status: 403 }) };
  }

  return { session };
}

/**
 * Give an account Fleece or take it away (`users.fleece_enabled_at`): `{ fleece: boolean }`. Its next clips use it,
 * and the account gets the tour on its next visit. Clips made with it stay as they are when it is taken away.
 */
export async function PATCH(request: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const adminCheck = await requireAdmin();
    if (adminCheck.error) {
      return adminCheck.error;
    }

    const { id } = await params;
    const body = await request.json().catch(() => null);
    const fleece = (body as { fleece?: unknown } | null)?.fleece;
    if (typeof fleece !== "boolean") {
      return NextResponse.json({ error: "fleece must be a boolean" }, { status: 400 });
    }

    const result = await getPrismaClient().user.updateMany({
      where: { id },
      data: { fleece_enabled_at: fleece ? new Date() : null },
    });
    if (result.count === 0) {
      return NextResponse.json({ error: "User not found" }, { status: 404 });
    }

    console.info("Admin changed Fleece access", {
      adminId: adminCheck.session.user.id,
      userId: id,
      fleece,
    });
    return NextResponse.json({ user: { id, fleece } });
  } catch (error) {
    console.error("Failed to update Fleece access:", error);
    return NextResponse.json({ error: "Internal server error" }, { status: 500 });
  }
}

import { NextResponse } from "next/server";
import { parseMaintenanceWindow, requireMaintenanceAdmin } from "@/server/maintenance";
import { getPrismaClient } from "@/server/prisma";

export const dynamic = "force-dynamic";

export async function GET() {
  try {
    const denied = await requireMaintenanceAdmin();
    if (denied) return denied;
    const windows = await getPrismaClient().maintenanceWindow.findMany({ orderBy: [{ startsAt: "desc" }, { id: "desc" }] });
    return NextResponse.json({ windows }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    console.error("Failed to load managed maintenance windows:", error);
    return NextResponse.json({ error: "Unable to load maintenance windows" }, { status: 500 });
  }
}

export async function POST(request: Request) {
  try {
    const denied = await requireMaintenanceAdmin(request);
    if (denied) return denied;
    const parsed = parseMaintenanceWindow(await request.json().catch(() => null));
    if ("error" in parsed) return NextResponse.json({ error: parsed.error }, { status: 400 });
    const window = await getPrismaClient().maintenanceWindow.create({ data: parsed.data });
    return NextResponse.json({ window }, { status: 201 });
  } catch (error) {
    console.error("Failed to create maintenance window:", error);
    return NextResponse.json({ error: "Unable to save maintenance window" }, { status: 500 });
  }
}

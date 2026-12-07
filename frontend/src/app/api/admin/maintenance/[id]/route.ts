import { NextResponse } from "next/server";
import { parseMaintenanceWindow, requireMaintenanceAdmin } from "@/server/maintenance";
import { getPrismaClient } from "@/server/prisma";

type Params = { params: Promise<{ id: string }> };

export async function PATCH(request: Request, { params }: Params) {
  try {
    const denied = await requireMaintenanceAdmin(request);
    if (denied) return denied;
    const parsed = parseMaintenanceWindow(await request.json().catch(() => null));
    if ("error" in parsed) return NextResponse.json({ error: parsed.error }, { status: 400 });
    const { id } = await params;
    const { count } = await getPrismaClient().maintenanceWindow.updateMany({ where: { id }, data: parsed.data });
    if (!count) return NextResponse.json({ error: "Maintenance window not found" }, { status: 404 });
    return NextResponse.json({ success: true });
  } catch (error) {
    console.error("Failed to update maintenance window:", error);
    return NextResponse.json({ error: "Unable to save maintenance window" }, { status: 500 });
  }
}

export async function DELETE(request: Request, { params }: Params) {
  try {
    const denied = await requireMaintenanceAdmin(request);
    if (denied) return denied;
    const { id } = await params;
    const { count } = await getPrismaClient().maintenanceWindow.deleteMany({ where: { id } });
    if (!count) return NextResponse.json({ error: "Maintenance window not found" }, { status: 404 });
    return NextResponse.json({ success: true });
  } catch (error) {
    console.error("Failed to delete maintenance window:", error);
    return NextResponse.json({ error: "Unable to delete maintenance window" }, { status: 500 });
  }
}

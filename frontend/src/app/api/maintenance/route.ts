import { NextResponse } from "next/server";
import { findPublicMaintenanceWindows } from "@/server/maintenance";

export const dynamic = "force-dynamic";

/** Windows the in-app banner should show now: in progress, or starting within the notice period. */
export async function GET() {
  try {
    const windows = await findPublicMaintenanceWindows({ noticeOnly: true });
    return NextResponse.json({ windows }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    console.error("Failed to load maintenance windows:", error);
    return NextResponse.json({ error: "Unable to load maintenance windows" }, { status: 500 });
  }
}

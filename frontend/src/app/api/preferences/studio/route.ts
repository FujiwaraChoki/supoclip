import { NextResponse, type NextRequest } from "next/server";
import { changeStudioSettings, parseStudioSettings } from "@/lib/studio-settings";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";

async function preferences(request?: NextRequest) {
  const session = await getServerSession();
  const id = session?.user?.id;
  if (!id) return new NextResponse(null, { status: 401 });

  const prisma = getPrismaClient();
  const user = await prisma.user.findUnique({ where: { id }, select: { studio_settings: true } });
  if (!user) return new NextResponse(null, { status: 404 });
  const current = parseStudioSettings(user.studio_settings);
  if (!request) return NextResponse.json(current, { headers: { "Cache-Control": "private, no-store" } });

  const raw = await request.text();
  if (raw.length > 256_000) return new NextResponse(null, { status: 413 });
  let body;
  try {
    body = JSON.parse(raw);
  } catch {
    return new NextResponse(null, { status: 400 });
  }
  if (body?.revision !== current.revision) return new NextResponse(null, { status: 409 });
  const next = changeStudioSettings(current, body.change);
  if (!next) return new NextResponse(null, { status: 400 });
  // A second tab might have saved a spelling or preset since the read above.
  const result = await prisma.user.updateMany({
    where: { id, studio_settings: { equals: user.studio_settings ?? {} } },
    data: { studio_settings: next },
  });
  if (!result.count) return new NextResponse(null, { status: 409 });
  return NextResponse.json(next);
}

export function GET() {
  return preferences();
}

export function PATCH(request: NextRequest) {
  return preferences(request);
}

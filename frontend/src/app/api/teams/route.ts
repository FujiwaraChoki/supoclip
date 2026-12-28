import { teamAccess } from "@/server/plan-grants";
import { NextResponse } from "next/server";
import { teamErrorResponse } from "@/app/api/teams/responses";
import { monetizationEnabled } from "@/lib/monetization";
import { teamPlanAvailable } from "@/server/billing-plans";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";
import { createTeamForUser } from "@/server/teams";
import {
  getActiveTeamIdFromCookies,
  getVerifiedActiveTeamId,
  setWorkspaceCookie,
} from "@/server/workspace";

export async function GET() {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const prisma = getPrismaClient();
  const now = new Date();
  const [memberships, activeTeamId] = await Promise.all([
    prisma.teamMember.findMany({
      where: { user_id: session.user.id },
      include: {
        team: {
          include: {
            _count: { select: { members: true } },
            invitations: {
              where: {
                accepted_at: null,
                revoked_at: null,
                expires_at: { gt: now },
              },
              select: { id: true },
            },
          },
        },
      },
      orderBy: { created_at: "asc" },
    }),
    getVerifiedActiveTeamId(session.user.id),
  ]);

  const teams = memberships.map((membership) => {
    const team = teamAccess(membership.team, now);
    return {
      id: team.id,
      name: team.name,
      slug: team.slug,
      ownerId: team.owner_id,
      role: membership.role,
      plan: team.plan,
      subscriptionStatus: team.subscription_status,
      seatLimit: team.seat_limit,
      memberCount: team._count.members,
      pendingInviteCount: team.invitations.length,
      occupiedSeats:
        team._count.members + team.invitations.length,
    };
  });

  const response = NextResponse.json(
    { activeTeamId, teams, available: teamPlanAvailable(monetizationEnabled) },
    { headers: { "Cache-Control": "no-store" } },
  );
  // A cookie left behind by a removed membership, a deleted team or another
  // account on this browser is dropped, so it is not carried for a year.
  if (!activeTeamId && (await getActiveTeamIdFromCookies())) {
    setWorkspaceCookie(response, null);
  }
  return response;
}

export async function POST(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: { name?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body" }, { status: 400 });
  }

  if (!teamPlanAvailable(monetizationEnabled)) {
    return NextResponse.json(
      { error: "Team workspaces aren't available yet.", code: "teams_unavailable" },
      { status: 503 },
    );
  }

  try {
    const team = await createTeamForUser(session.user.id, body?.name);
    const response = NextResponse.json(
      {
        team: {
          id: team.id,
          name: team.name,
          slug: team.slug,
          ownerId: team.owner_id,
          role: "owner",
          plan: team.plan,
          subscriptionStatus: team.subscription_status,
          seatLimit: team.seat_limit,
          memberCount: 1,
          pendingInviteCount: 0,
          occupiedSeats: 1,
        },
      },
      { status: 201 },
    );
    setWorkspaceCookie(response, team.id);
    return response;
  } catch (error) {
    return teamErrorResponse(error, "Failed to create team", { includeDetails: true });
  }
}

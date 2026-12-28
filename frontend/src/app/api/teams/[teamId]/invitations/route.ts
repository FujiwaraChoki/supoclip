import { NextResponse } from "next/server";
import { teamErrorResponse } from "@/app/api/teams/responses";
import { sendInviteEmail } from "@/app/api/teams/invite-email";
import { getServerSession } from "@/server/session";
import { createTeamInvitation } from "@/server/teams";

export async function POST(
  request: Request,
  context: { params: Promise<{ teamId: string }> },
) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { teamId } = await context.params;
  let body: { email?: unknown; role?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body" }, { status: 400 });
  }

  try {
    const result = await createTeamInvitation({
      teamId,
      inviterUserId: session.user.id,
      rawEmail: body?.email,
      role: body?.role ?? "member",
    });

    const { invitation } = result;
    const { inviteUrl, emailSent } = await sendInviteEmail(session.user.id, result);

    return NextResponse.json(
      {
        invitation: {
          id: invitation.id,
          email: invitation.email,
          role: invitation.role,
          expiresAt: invitation.expires_at.toISOString(),
          createdAt: invitation.created_at.toISOString(),
        },
        inviteUrl,
        emailSent,
      },
      { status: 201 },
    );
  } catch (error) {
    return teamErrorResponse(error, "Failed to create invitation", {
      includeDetails: true,
      logMessage: "Failed to create team invitation",
    });
  }
}

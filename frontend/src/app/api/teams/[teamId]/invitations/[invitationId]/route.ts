import { NextResponse } from "next/server";
import { teamErrorResponse } from "@/app/api/teams/responses";
import { sendInviteEmail } from "@/app/api/teams/invite-email";
import { getServerSession } from "@/server/session";
import {
  resendTeamInvitation,
  revokeTeamInvitation,
} from "@/server/teams";

export async function POST(
  _request: Request,
  context: { params: Promise<{ teamId: string; invitationId: string }> },
) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { teamId, invitationId } = await context.params;
  try {
    const result = await resendTeamInvitation({
      teamId,
      invitationId,
      actorUserId: session.user.id,
    });
    const { invitation } = result;
    const { inviteUrl, emailSent } = await sendInviteEmail(session.user.id, result);

    return NextResponse.json({
      invitation: {
        id: invitation.id,
        email: invitation.email,
        role: invitation.role,
        expiresAt: invitation.expires_at.toISOString(),
      },
      inviteUrl,
      emailSent,
    });
  } catch (error) {
    return teamErrorResponse(error, "Failed to resend invitation");
  }
}

export async function DELETE(
  _request: Request,
  context: { params: Promise<{ teamId: string; invitationId: string }> },
) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { teamId, invitationId } = await context.params;
  try {
    await revokeTeamInvitation({
      teamId,
      invitationId,
      actorUserId: session.user.id,
    });
    return NextResponse.json({ revoked: true });
  } catch (error) {
    return teamErrorResponse(error, "Failed to revoke invitation");
  }
}

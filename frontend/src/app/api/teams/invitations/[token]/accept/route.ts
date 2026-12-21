import { NextResponse } from "next/server";
import { teamErrorResponse } from "@/app/api/teams/responses";
import { getServerSession } from "@/server/session";
import { acceptTeamInvitation } from "@/server/teams";
import { setWorkspaceCookie } from "@/server/workspace";

export async function POST(
  _request: Request,
  context: { params: Promise<{ token: string }> },
) {
  const session = await getServerSession();
  if (!session?.user?.id || !session.user.email) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { token } = await context.params;
  try {
    const joined = await acceptTeamInvitation({
      rawToken: token,
      userId: session.user.id,
      userEmail: session.user.email,
    });
    const response = NextResponse.json({ joined });
    setWorkspaceCookie(response, joined.teamId);
    return response;
  } catch (error) {
    return teamErrorResponse(error, "Failed to accept invitation", {
      includeDetails: true,
      logMessage: "Failed to accept team invitation",
    });
  }
}

import { NextResponse } from "next/server";
import { monetizationEnabled } from "@/lib/monetization";
import { getServerSession } from "@/server/session";
import {
  createTeamBillingPortalSession,
  withTeamBillingAccount,
} from "@/server/stripe-team-billing";
import { billingErrorResponse, isBillingOwner } from "@/app/api/teams/billing";

export async function POST(
  _request: Request,
  context: { params: Promise<{ teamId: string }> },
) {
  if (!monetizationEnabled) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }

  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { teamId } = await context.params;
  if (!(await isBillingOwner(teamId, session.user.id))) {
    return NextResponse.json(
      { error: "Only the team owner can manage team billing" },
      { status: 403 },
    );
  }

  try {
    const result = await withTeamBillingAccount(teamId, () =>
      createTeamBillingPortalSession({ teamId }),
    );
    return NextResponse.json(result);
  } catch (error) {
    return billingErrorResponse(error, "Unable to open billing portal", {
      logMessage: "Failed to create team billing portal session",
    });
  }
}

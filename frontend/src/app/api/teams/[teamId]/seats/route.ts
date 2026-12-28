import { NextResponse } from "next/server";
import { monetizationEnabled } from "@/lib/monetization";
import { getServerSession } from "@/server/session";
import { updateTeamSeats, withTeamBillingAccount } from "@/server/stripe-team-billing";
import { billingErrorResponse, isBillingOwner } from "@/app/api/teams/billing";

export async function POST(
  request: Request,
  context: { params: Promise<{ teamId: string }> },
) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { teamId } = await context.params;
  if (!(await isBillingOwner(teamId, session.user.id))) {
    return NextResponse.json(
      { error: "Only the team owner can manage team seats" },
      { status: 403 },
    );
  }

  let body: { seats?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body" }, { status: 400 });
  }

  const seats = Number(body?.seats);
  try {
    const result = await withTeamBillingAccount(teamId, () =>
      updateTeamSeats({
        teamId,
        newSeats: seats,
        monetizationEnabled,
      }),
    );
    return NextResponse.json(result);
  } catch (error) {
    return billingErrorResponse(error, "Failed to update team seats", { includeDetails: true });
  }
}

import { NextResponse } from "next/server";
import { BillingAccountHoldError, BillingAccountUnavailableError } from "@/lib/stripe-accounts";
import { getPrismaClient } from "@/server/prisma";
import { canManageBilling } from "@/server/teams";
import { teamErrorResponse } from "./responses";

export async function isBillingOwner(teamId: string, userId: string) {
  const membership = await getPrismaClient().teamMember.findUnique({
    where: { team_id_user_id: { team_id: teamId, user_id: userId } },
    select: { role: true },
  });
  return canManageBilling(membership?.role);
}

export function billingErrorResponse(
  error: unknown,
  fallback: string,
  options: { includeDetails?: boolean; logMessage?: string },
) {
  if (error instanceof BillingAccountHoldError) {
    return NextResponse.json(
      { error: error.message, code: "billing_transfer_pending" },
      { status: 409 },
    );
  }
  if (error instanceof BillingAccountUnavailableError) {
    return NextResponse.json({ error: error.message }, { status: 503 });
  }
  return teamErrorResponse(error, fallback, options);
}

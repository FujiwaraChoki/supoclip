import { fetchBackend } from "@/server/backend-api";
import { getPrismaClient } from "@/server/prisma";

// Stripe or Apple keeps charging in these states, for an account the person couldn't use.
const BILLABLE_STATUSES = ["active", "trialing", "past_due", "unpaid"];

export type SuspensionRefusal = "not_found" | "admin" | "subscribed" | "already";

/**
 * Suspend an account: every session ends, sign-in (`lib/auth.ts`) and API keys
 * (`auth_headers.py`) are refused, posts waiting to be published are cancelled, and live
 * clipping and agent jobs pause. Nothing the person made is deleted, so it can be undone.
 * Jobs already rendering finish. Returns why not, or null when done.
 */
export async function suspendAccount(
  userId: string,
  { by, reason }: { by: string; reason: string | null },
): Promise<SuspensionRefusal | null> {
  return getPrismaClient().$transaction(async (tx) => {
    // A new session needs a share lock on this row (its foreign key), so one being created now
    // either commits before the delete below or waits and is caught by the check in lib/auth.ts.
    await tx.$queryRaw`SELECT id FROM users WHERE id = ${userId} FOR UPDATE`;
    // The conditions are in the update, so a subscription starting meanwhile isn't missed.
    const { count } = await tx.user.updateMany({
      where: {
        id: userId,
        is_admin: false,
        suspended_at: null,
        OR: [
          { subscription_status: { notIn: BILLABLE_STATUSES } },
          { subscription_cancel_at: { not: null } },
          { subscription_provider: "affiliate" },
        ],
        owned_teams: {
          none: {
            stripe_subscription_id: { not: null },
            subscription_status: { in: BILLABLE_STATUSES },
            subscription_cancel_at: null,
          },
        },
      },
      data: { suspended_at: new Date(), suspended_by: by, suspension_reason: reason, suspension_notified_at: null },
    });
    if (!count) {
      const user = await tx.user.findUnique({ where: { id: userId }, select: { is_admin: true, suspended_at: true } });
      if (!user) return "not_found";
      if (user.is_admin) return "admin";
      return user.suspended_at ? "already" : "subscribed";
    }
    await tx.session.deleteMany({ where: { userId } });
    // Posts made in someone else's team belong to that team and still go out.
    await tx.$executeRaw`
      UPDATE social_posts SET status = 'cancelled', updated_at = NOW()
      WHERE user_id = ${userId} AND status IN ('scheduled', 'queued')
        AND (team_id IS NULL OR team_id IN (SELECT id FROM teams WHERE owner_id = ${userId}))`;
    return null;
  });
}

/** Lift a suspension. The person signs in again; cancelled posts stay cancelled. */
export async function restoreAccount(userId: string): Promise<boolean> {
  const { count } = await getPrismaClient().user.updateMany({
    where: { id: userId, suspended_at: { not: null } },
    data: { suspended_at: null, suspended_by: null, suspension_reason: null, suspension_notified_at: null },
  });
  return count > 0;
}

/** Email the person that they were suspended. The backend sends it once per suspension. */
export async function notifySuspended(userId: string): Promise<boolean> {
  try {
    const response = await fetchBackend("/account/suspension-email", {
      method: "POST", userId, teamId: null, cache: "no-store",
    });
    if (!response.ok) console.error(`Suspension email failed (HTTP ${response.status})`);
    return response.ok;
  } catch (error) {
    console.error("Suspension email failed", error);
    return false;
  }
}

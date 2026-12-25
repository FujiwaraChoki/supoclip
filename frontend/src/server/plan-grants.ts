import { getTeamBillingConfig } from "@/lib/billing-plans";

export const grantFields = {
  plan: true,
  subscription_status: true,
  pending_plan: true,
  pending_plan_invoice_id: true,
  grant_start: true,
  grant_end: true,
  grant_plan: true,
} as const;

export const terminalStatuses = ["canceled", "incomplete_expired"];

export type GrantRow = {
  plan: string;
  subscription_status: string;
  pending_plan: string | null;
  pending_plan_invoice_id: string | null;
  grant_start: Date | null;
  grant_end: Date | null;
  grant_plan: string | null;
};

export function canGrant(row: GrantRow) {
  return row.plan === "free" && (terminalStatuses.includes(row.subscription_status)
    || (row.subscription_status === "inactive" && !row.pending_plan && !row.pending_plan_invoice_id));
}

// Keep in sync with active_grant in the API. Never write a grant into a subscription.
export function teamAccess<T extends GrantRow & { seat_limit: number }>(team: T, now = new Date()) {
  if (canGrant(team) &&
      team.grant_plan === "team" && team.grant_start && team.grant_end &&
      team.grant_start <= now && now < team.grant_end) {
    return {
      ...team,
      plan: "team",
      subscription_status: "trialing",
      subscription_provider: "grant",
      billing_period_start: team.grant_start,
      billing_period_end: team.grant_end,
      subscription_cancel_at: null,
      seat_limit: getTeamBillingConfig().includedSeats,
    };
  }
  return team;
}

function parseInstant(value: unknown) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,3})?)?(Z|[+-]\d{2}:\d{2})$/.test(value)) return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date : null;
}

export function parseGrant(value: unknown, now: Date) {
  if (!value || typeof value !== "object") return null;
  const input = value as Record<string, unknown>;
  const teamId = input.teamId;
  if (teamId !== null && (typeof teamId !== "string" || !teamId.trim() || teamId.length > 36)) return null;
  if (input.action === "revoke") {
    const end = parseInstant(input.expectedEnd);
    if (!end || end <= now) return null;
    return { action: "revoke" as const, teamId, end };
  }
  const { plan, start, days } = input;
  if (input.action !== "grant" || (plan !== "pro" && plan !== "scale" && plan !== "team")) return null;
  if ((plan === "team") !== Boolean(teamId)) return null;
  if (typeof days !== "number" || !Number.isInteger(days) || days < 1 || days > 365) return null;
  const requested = start === null ? now : parseInstant(start);
  // The datetime-local control has minute precision. Start immediately if the
  // admin selected the current minute, preserving the full duration.
  if (!requested || requested.getTime() < Math.floor(now.getTime() / 60000) * 60000 ||
      requested.getUTCFullYear() > 9998) return null;
  const from = requested < now ? now : requested;
  return { action: "grant" as const, teamId, plan, from, end: new Date(from.getTime() + days * 86_400_000) };
}

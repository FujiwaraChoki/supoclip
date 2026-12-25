import { expect, it } from "vitest";
import { canGrant, parseGrant, teamAccess } from "./plan-grants";
import { getTeamBillingConfig } from "@/lib/billing-plans";

it("uses the included Team seats only while temporary access is active", () => {
  const team = {
    plan: "free", subscription_status: "inactive", seat_limit: 99,
    pending_plan: null, pending_plan_invoice_id: null,
    grant_plan: "team", grant_start: new Date(1000), grant_end: new Date(2000),
  };
  expect(teamAccess(team, new Date(999))).toBe(team);
  expect(teamAccess(team, new Date(1000))).toMatchObject({
    plan: "team", subscription_status: "trialing", subscription_provider: "grant",
    seat_limit: getTeamBillingConfig().includedSeats,
  });
  expect(teamAccess(team, new Date(2000))).toBe(team);
  const paid = { ...team, plan: "team", subscription_status: "active" };
  expect(teamAccess(paid, new Date(1000))).toBe(paid);
  const pending = { ...team, pending_plan: "team" };
  expect(teamAccess(pending, new Date(1000))).toBe(pending);
  expect(canGrant({ ...pending, subscription_status: "incomplete_expired" })).toBe(true);
  expect(canGrant({ ...pending, subscription_status: "canceled" })).toBe(true);
  expect(canGrant({ ...pending, subscription_status: "incomplete" })).toBe(false);
});

it("accepts the current minute with a timezone and gives the full duration", () => {
  const now = new Date("2030-03-01T10:00:32Z");
  const grant = { action: "grant", teamId: null, plan: "pro", days: 14 };
  expect(parseGrant({ ...grant, start: "2030-03-01T11:00:00+01:00" }, now)).toMatchObject({
    from: now, end: new Date("2030-03-15T10:00:32Z"),
  });
  expect(parseGrant({ ...grant, start: "2030-03-01T09:59:59Z" }, now)).toBeNull();
  expect(parseGrant({ ...grant, start: "2030-03-02T10:00:00" }, now)).toBeNull();
});

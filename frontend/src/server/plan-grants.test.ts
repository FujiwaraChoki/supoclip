import { expect, it } from "vitest";
import { teamAccess } from "./plan-grants";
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
});

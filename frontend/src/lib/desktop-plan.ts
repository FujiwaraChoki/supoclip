import { isBillingInterval, type BillingInterval, type BillingPlanId } from "@/lib/billing-plans";

/** A suggestion for the plan picker. Only the user's click in Settings starts checkout. */
export function desktopPlan(params: URLSearchParams): { plan: BillingPlanId; interval: BillingInterval } | null {
  const plan = params.get("desktopPlan");
  const interval = params.get("interval");
  if ((plan !== "pro" && plan !== "scale") || !isBillingInterval(interval)) return null;
  return { plan, interval };
}

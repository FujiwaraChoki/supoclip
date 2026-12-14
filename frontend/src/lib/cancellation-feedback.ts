import { annualFullPrice, getPublicBillingPlans, type BillingInterval, type PublicBillingPlan } from "@/lib/billing-plans";

export const cancellationReasonLimit = 500;

export function cancellationDetails(reason?: string) {
  return reason
    ? { cancellation_details: { feedback: "other" as const, comment: reason } }
    : {};
}

export function cancellationUpdate(reason?: string) {
  return {
    cancel_at_period_end: true,
    ...cancellationDetails(reason),
  };
}

/** One offer shown before cancelling; reviewing it opens Stripe and never cancels. */
export type CancellationOffer =
  | { kind: "smaller"; plan: PublicBillingPlan; interval: BillingInterval }
  | { kind: "upgrade"; plan: PublicBillingPlan; interval: BillingInterval }
  | { kind: "annual"; plan: PublicBillingPlan; interval: "year"; savings: number };

/**
 * Creator subscribers whose usage fits Pro can review the smaller plan.
 * Other monthly subscribers who would save by paying yearly see that saving. Pro
 * subscribers who use most of their minutes, or who already pay yearly, see
 * Creator instead. Anyone else (annual Creator, a pending payment, a team)
 * goes straight from feedback to confirmation.
 */
export function pickCancellationOffer({
  eligible,
  currentPlan,
  nextPlan,
  interval,
  usagePct,
}: {
  eligible: boolean;
  currentPlan: PublicBillingPlan | undefined;
  nextPlan: PublicBillingPlan | null | undefined;
  interval: BillingInterval | undefined;
  usagePct: number;
}): CancellationOffer | null {
  if (!eligible || !currentPlan || !interval) return null;
  if (currentPlan.id === "scale") {
    const pro = getPublicBillingPlans().find(plan => plan.id === "pro");
    if (pro && currentPlan.minuteLimit * usagePct / 100 <= pro.minuteLimit)
      return { kind: "smaller", plan: pro, interval };
  }
  const savings = interval === "month"
    ? Math.round((Number(annualFullPrice(currentPlan)) - Number(currentPlan.priceAnnual)) * 100) / 100
    : 0;
  if (nextPlan && (usagePct >= 80 || !(savings > 0)))
    return { kind: "upgrade", plan: nextPlan, interval };
  if (savings >= 0.01) return { kind: "annual", plan: currentPlan, interval: "year", savings };
  return null;
}

import type Stripe from "stripe";
import type { BillingInterval } from "@/lib/billing-plans";
import { activeSale, saleApplies, type Sale } from "@/lib/sale";
import { getPlanIdForStripePrice } from "@/server/billing-plans";

const CACHE_MS = 5 * 60 * 1000;
// Keyed by the Stripe client, which is per account: the coupon must exist in the account that bills.
const cache = new WeakMap<Stripe, Map<string, { ok: boolean; at: number }>>();

/**
 * The running sale whose coupon this Stripe account can apply to this billing interval, or null.
 * A missing or expired coupon never blocks checkout: the customer pays full price
 * and the error is logged so the coupon can be created.
 */
export async function checkoutSale(
  stripe: Stripe,
  interval: BillingInterval,
  now: Date = new Date(),
): Promise<Sale | null> {
  const sale = activeSale(now);
  if (!sale || !saleApplies(sale, interval)) return null;
  let entries = cache.get(stripe);
  if (!entries) {
    entries = new Map();
    cache.set(stripe, entries);
  }
  const cached = entries.get(sale.couponId);
  if (cached && now.getTime() - cached.at < CACHE_MS) return cached.ok ? sale : null;

  let ok = false;
  try {
    const coupon = await stripe.coupons.retrieve(sale.couponId);
    ok = coupon.valid && coupon.percent_off === sale.percentOff;
    if (!ok) console.error(`Sale coupon ${sale.couponId} is not valid in this Stripe account`);
  } catch (error) {
    console.error(`Sale coupon ${sale.couponId} could not be read; checking out at full price`, error);
  }
  entries.set(sale.couponId, { ok, at: now.getTime() });
  return ok ? sale : null;
}

export function clearSaleCouponCache(stripe: Stripe): void {
  cache.delete(stripe);
}

/**
 * The sale discount for an existing Stripe subscriber moving from Pro to Creator, or null. A new
 * Creator checkout gets the sale through `checkoutSale`; a plan change goes through the billing
 * portal instead and needs the coupon on the change itself. Other changes (downgrades, a switch
 * to yearly billing, Team) never get it. A discount the subscription already has stays when it is
 * the sale, a deeper percentage, or a fixed amount we can't compare; anything smaller (a creator
 * code) is replaced, as a new checkout would.
 *
 * `subscription.discounts` must be expanded (`expand: ["discounts.source.coupon"]`) to see what they have.
 */
export async function planChangeSale(
  stripe: Stripe,
  subscription: Pick<Stripe.Subscription, "items" | "discounts">,
  targetPlan: string,
  interval: BillingInterval,
  now: Date = new Date(),
): Promise<Sale | null> {
  const currentPrice = subscription.items.data[0]?.price.id;
  if (targetPlan !== "scale" || getPlanIdForStripePrice(currentPrice) !== "pro") return null;
  const sale = await checkoutSale(stripe, interval, now);
  if (!sale) return null;
  for (const discount of subscription.discounts ?? []) {
    const coupon = typeof discount === "string" ? null : discount.source?.coupon;
    if (!coupon || typeof coupon === "string") return null;
    if (coupon.id === sale.couponId || coupon.percent_off === null || coupon.percent_off > sale.percentOff) {
      return null;
    }
  }
  return sale;
}

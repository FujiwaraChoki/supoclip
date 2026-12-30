import { destinationCheckoutTax } from "@/lib/stripe-billing-safety";
import { safeReturnPath, withQuery } from "@/lib/return-path";
import { accountPortalConfiguration } from "@/lib/stripe-accounts";
import { stripeAccountsEnabled } from "@/lib/stripe-accounts";
import { billingAccountRoute } from "@/server/stripe-account-routing";
import { stripeAccountContext, stripePriceEnvPrefix } from "@/lib/stripe-accounts";
import { NextResponse } from "next/server";
import { headers } from "next/headers";
import { auth } from "@/lib/auth";
import prisma from "@/lib/prisma";
import { monetizationEnabled } from "@/lib/monetization";
import { getStripeClient } from "@/lib/stripe";
import { getServerBillingPlan } from "@/server/billing-plans";
import { isBillingInterval, type BillingInterval } from "@/lib/billing-plans";
import { findCreatorOffer, INVALID_CREATOR_CODE, type CreatorOffer } from "@/server/affiliates";
import { captureServerEvent, type ServerEventProperties } from "@/server/analytics";
import {
  CHECKOUT_BLOCKING_STATUSES,
  EXISTING_SUBSCRIPTION_NEEDS_PAYMENT,
  EXISTING_SUBSCRIPTION_NEEDS_PAYMENT_MESSAGE,
  subscriptionNeedsPayment,
} from "@/lib/subscription-status";
import type Stripe from "stripe";
import type { CustomPlan } from "@/generated/prisma";
import { HOSTED_APP_URL } from "@/lib/site";
import { pixPaymentMethodOptions } from "@/server/pix-mandate";
import { checkoutSale, planChangeSale } from "@/server/sale-coupon";
import {
  claimCustomPlanCheckout,
  CUSTOM_PLAN_ID,
  customPlanPortal,
  customPlanPrice,
  findOpenCustomPlan,
  INVALID_CUSTOM_PLAN_CODE,
} from "@/server/custom-plans";
import { releaseFinishedSubscriptionSchedule } from "@/lib/stripe-subscription-schedule";

// The Stripe account (Yves Computer Company LLC) also sells other products, so SupoClip's look is set per session
// instead of in the account's branding settings. The icon comes from the hosted site so Stripe can
// always fetch it, including from local and self-hosted checkouts.
const CHECKOUT_BRANDING: Stripe.Checkout.SessionCreateParams.BrandingSettings = {
  display_name: "SupoClip",
  icon: { type: "url", url: `${HOSTED_APP_URL}/logo.png` },
  button_color: "#eb5116",
  background_color: "#ffffff",
  font_family: "inter",
  border_style: "rounded",
};

const APP_STORE_MANAGED_MESSAGE = "Your subscription is managed through the App Store";
const CUSTOM_PLAN_DISCOUNT_MESSAGE =
  "Your current subscription has a discount that doesn't apply to a custom plan. Contact support and we'll switch you.";
const CUSTOM_PLAN_CHANGE_FAILED_MESSAGE =
  "We couldn't move your subscription to the custom plan. Nothing was charged. Contact support and we'll switch you.";
const PAID_SUBSCRIPTION_STATUSES = new Set(["active", "trialing"]);
/** Stripe accepts 30 minutes to 24 hours. */
const CHECKOUT_EXPIRES_AFTER_SECONDS = 60 * 60;

export async function POST(request: Request) {
  if (!monetizationEnabled) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }

  const session = await auth.api.getSession({ headers: await headers() });
  if (!session?.user?.id || !session.user.email) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let requestedPlan = "pro";
  let interval: BillingInterval = "month";
  let enteredCode: string | null = null;
  let customPlanCode: string | null = null;
  // Where checkout comes back to (the onboarding's preview project); Settings otherwise.
  let returnPath = "/settings";
  try {
    const body = await request.json();
    if (typeof body?.plan === "string") {
      requestedPlan = body.plan;
    }
    if (body?.interval !== undefined) {
      if (!isBillingInterval(body.interval)) {
        return NextResponse.json({ error: "Unknown billing interval" }, { status: 400 });
      }
      interval = body.interval;
    }
    if (typeof body?.code === "string" && body.code.trim()) {
      enteredCode = body.code.trim();
    }
    if (typeof body?.custom_plan_code === "string" && body.custom_plan_code.trim()) {
      customPlanCode = body.custom_plan_code;
      requestedPlan = CUSTOM_PLAN_ID;
      interval = "month";
    }
    returnPath = safeReturnPath(body?.return_to) ?? returnPath;
  } catch {
    requestedPlan = "pro";
  }

  return billingAccountRoute(session.user.id, "checkout", async () => {
    const billingPlan = getServerBillingPlan(requestedPlan);
    if (!billingPlan) {
      return NextResponse.json(
        { error: "Unknown billing plan" },
        { status: 400 },
      );
    }
    const userId = session.user.id;
    const trackCheckout = (
      flow: ServerEventProperties["checkout_started"]["flow"],
      hasCreatorCode = false,
    ) =>
      captureServerEvent({
        event: "checkout_started",
        distinctId: userId,
        properties: {
          plan: billingPlan.id,
          interval,
          provider: "stripe",
          has_creator_code: hasCreatorCode,
          flow,
        },
      });

    const user = await prisma.user.findUnique({
      where: { id: session.user.id },
      select: {
        stripe_customer_id: true,
        stripe_subscription_id: true,
        subscription_provider: true,
        subscription_status: true,
      },
    });

    if (
      user?.subscription_provider === "apple" &&
      PAID_SUBSCRIPTION_STATUSES.has(user.subscription_status)
    ) {
      return NextResponse.json(
        { error: APP_STORE_MANAGED_MESSAGE },
        { status: 409 },
      );
    }

    const customPlan = customPlanCode ? await findOpenCustomPlan(userId, customPlanCode) : null;
    if (customPlanCode && !customPlan) {
      return NextResponse.json(
        { error: "That code isn't valid for this account", code: INVALID_CUSTOM_PLAN_CODE },
        { status: 400 },
      );
    }

    const priceId = customPlan
      ? await customPlanPrice(getStripeClient(), customPlan)
      : billingPlan.priceIds[interval];
    if (!priceId) {
      const fallbackUrl =
        !stripeAccountsEnabled() && billingPlan.id === "pro" && interval === "month"
          ? process.env[`${stripePriceEnvPrefix()}CHECKOUT_URL`]
          : null;
      if (!fallbackUrl) {
        return NextResponse.json(
          {
            error: `Stripe ${interval}ly price is not configured for ${billingPlan.id}`,
          },
          { status: 500 },
        );
      }
      trackCheckout("payment_link");
      return NextResponse.json({ url: fallbackUrl });
    }

    const checkoutTax = await destinationCheckoutTax();
    const stripe = getStripeClient();
    const appUrl = process.env.NEXT_PUBLIC_APP_URL || "http://localhost:3107";

    // Existing subscribers change plans in place; a second Checkout would bill them twice.
    if (
      user?.stripe_customer_id &&
      user.stripe_subscription_id &&
      PAID_SUBSCRIPTION_STATUSES.has(user.subscription_status)
    ) {
      const planChange = await createPlanChangeSession(stripe, {
        customerId: user.stripe_customer_id,
        subscriptionId: user.stripe_subscription_id,
        priceId,
        appUrl,
        returnPath,
        plan: billingPlan.id,
        interval,
        customPlan,
      });
      if (planChange.ok) trackCheckout("plan_change");
      return planChange;
    }

    let customerId = user?.stripe_customer_id || null;
    if (!customerId) {
      const customer = await stripe.customers.create({
        email: session.user.email,
        name: session.user.name || undefined,
        metadata: { userId: session.user.id, app: "supoclip" },
      });
      customerId = customer.id;

      await prisma.user.update({
        where: { id: session.user.id },
        data: {
          stripe_customer_id: customerId,
          ...(stripeAccountContext()
            ? { stripe_account_id: stripeAccountContext()?.accountId }
            : {}),
        },
      });
    } else {
      // The DB plan can already say Free while Stripe is still retrying. A second
      // Checkout subscription on this customer would bill them twice if the old one recovers.
      const existing = await findBlockingSubscription(stripe, customerId);
      if (existing) {
        if (subscriptionNeedsPayment(existing.status)) {
          return NextResponse.json(
            {
              error: EXISTING_SUBSCRIPTION_NEEDS_PAYMENT_MESSAGE,
              code: EXISTING_SUBSCRIPTION_NEEDS_PAYMENT,
            },
            { status: 409 },
          );
        }
        const planChange = await createPlanChangeSession(stripe, {
          customerId,
          subscriptionId: existing.id,
          priceId,
          appUrl,
          returnPath,
          plan: billingPlan.id,
          interval,
          customPlan,
        });
        if (planChange.ok) trackCheckout("plan_change");
        return planChange;
      }
    }

    // A typed code must be valid; a code from the signup ?ref= link is applied when it matches one.
    let offer: CreatorOffer | null = null;
    if (enteredCode) {
      offer = await findCreatorOffer(prisma, enteredCode);
      if (!offer) {
        return NextResponse.json(
          { error: "That creator code isn't valid", code: INVALID_CREATOR_CODE },
          { status: 400 },
        );
      }
      if (offer.affiliateUserId === session.user.id) {
        return NextResponse.json(
          {
            error: "You can't use your own creator code",
            code: INVALID_CREATOR_CODE,
          },
          { status: 400 },
        );
      }
    } else {
      const acquisition = await prisma.userAcquisition.findUnique({
        where: { user_id: session.user.id },
        select: { ref: true },
      });
      if (acquisition?.ref) {
        offer = await findCreatorOffer(prisma, acquisition.ref);
        if (offer?.affiliateUserId === session.user.id) offer = null;
      }
    }

    // Tilly analytics attributes revenue to the visitor through this cookie.
    const tillyVisitorId = request.headers
      .get("cookie")
      ?.match(/(?:^|;\s*)tilly_visitor_id=([^;]+)/)?.[1];

    const paymentMethodOptions = await pixPaymentMethodOptions(stripe, priceId, interval);
    // A running sale beats a creator code on the intervals it covers (Checkout takes one
    // discount); the creator keeps the attribution.
    const sale = customPlan ? null : await checkoutSale(stripe, interval);
    // A custom plan costs what was agreed: no sale and no creator discount, but the creator who
    // brought the customer still earns their commission.
    const discounts = sale
      ? [{ coupon: sale.couponId }]
      : offer && !customPlan
        ? [{ promotion_code: offer.promotionCodeId }]
        : null;

    const checkoutSession = await stripe.checkout.sessions.create({
      mode: "subscription",
      ...checkoutTax,
      customer: customerId,
      metadata: {
        userId: session.user.id,
        app: "supoclip",
        plan: billingPlan.id,
        interval,
        ...(offer ? { creator_code: offer.code } : {}),
        ...(sale ? { sale: sale.id } : {}),
        ...(customPlan ? { custom_plan_id: customPlan.id } : {}),
        ...(tillyVisitorId
          ? { tilly_visitor_id: decodeURIComponent(tillyVisitorId).slice(0, 100) }
          : {}),
      },
      line_items: [{ price: priceId, quantity: 1 }],
      // Creator commission follows the subscription after the discount ends.
      ...(offer?.affiliateUserId
        ? { subscription_data: { metadata: { userId: session.user.id, creator_code: offer.code } } }
        : {}),
      branding_settings: CHECKOUT_BRANDING,
      ...(paymentMethodOptions ? { payment_method_options: paymentMethodOptions } : {}),
      ...(discounts ? { discounts } : {}),
      // An unfinished checkout (often a declined card) expires after an hour, and the
      // checkout.session.expired webhook emails its recovery link while the intent is fresh.
      expires_at: Math.floor(Date.now() / 1000) + CHECKOUT_EXPIRES_AFTER_SECONDS,
      // Not for a custom plan: a recovery link would outlive a revoked offer.
      ...(customPlan ? {} : { after_expiration: { recovery: { enabled: true } } }),
      success_url: `${appUrl}${withQuery(returnPath, "billing", customPlan ? "custom" : "success")}`,
      cancel_url: `${appUrl}${withQuery(returnPath, "billing", "cancelled")}`,
    });

    if (!checkoutSession.url) {
      return NextResponse.json(
        { error: "Unable to create checkout session" },
        { status: 500 },
      );
    }

    if (customPlan && !(await claimCustomPlanCheckout(stripe, customPlan, checkoutSession.id))) {
      return NextResponse.json(
        { error: "This code was just used or withdrawn. Refresh the page and try again." },
        { status: 409 },
      );
    }

    trackCheckout("checkout", Boolean(offer));
    return NextResponse.json({ url: checkoutSession.url });
  });
}

async function findBlockingSubscription(stripe: Stripe, customerId: string) {
  // Payment problems win over an active sub so we never open a second checkout
  // or a plan change while an invoice is still unpaid.
  const pages = await Promise.all(
    CHECKOUT_BLOCKING_STATUSES.map((status) =>
      stripe.subscriptions.list({ customer: customerId, status, limit: 1 }),
    ),
  );
  for (const page of pages) {
    if (page.data[0]) return page.data[0];
  }
  return null;
}

async function createPlanChangeSession(
  stripe: Stripe,
  {
    customerId,
    subscriptionId,
    priceId,
    appUrl,
    returnPath,
    plan,
    interval,
    customPlan,
  }: {
    customerId: string;
    subscriptionId: string;
    priceId: string;
    appUrl: string;
    returnPath: string;
    plan: string;
    interval: BillingInterval;
    customPlan: CustomPlan | null;
  }
) {
  const subscription = await stripe.subscriptions.retrieve(subscriptionId, { expand: ["discounts.source.coupon"] });
  const item = subscription.items.data[0];
  if (!item) {
    return NextResponse.json({ error: "Subscription has no items" }, { status: 500 });
  }
  if (item.price.id === priceId) {
    return NextResponse.json({ error: "You're already on this plan" }, { status: 409 });
  }
  // The portal keeps a subscription's discount across a plan change and can't drop it, which would
  // take a percentage off the agreed price.
  if (customPlan && (subscription.discounts ?? []).length > 0) {
    return NextResponse.json({ error: CUSTOM_PLAN_DISCOUNT_MESSAGE }, { status: 409 });
  }

  try {
    await releaseFinishedSubscriptionSchedule(stripe, subscription);
  } catch (error) {
    // The plain portal below still opens.
    console.error("Could not release the subscription schedule before a plan change", error);
  }

  // Pro subscribers moving to Creator during a sale get its coupon here, like a new checkout does.
  const sale = customPlan ? null : await planChangeSale(stripe, subscription, plan, interval);

  // Back to where the change started (an over-the-limit video on Home), Settings by default.
  const returnUrl = `${appUrl}${returnPath}`;
  const confirmChange = async (discounted: boolean) =>
    stripe.billingPortal.sessions.create({
      ...(customPlan ? await customPlanPortal(stripe, customPlan, priceId) : accountPortalConfiguration()),
      customer: customerId,
      return_url: returnUrl,
      flow_data: {
        type: "subscription_update_confirm",
        subscription_update_confirm: {
          subscription: subscriptionId,
          items: [{ id: item.id, price: priceId, quantity: 1 }],
          ...(sale && discounted ? { discounts: [{ coupon: sale.couponId }] } : {}),
        },
        after_completion: {
          type: "redirect",
          redirect: { return_url: `${appUrl}${withQuery(returnPath, "billing", customPlan ? "custom" : "upgraded")}` },
        },
      },
    });
  try {
    let portalSession;
    try {
      portalSession = await confirmChange(true);
    } catch (error) {
      if (!sale) throw error;
      // The change still goes through at the regular price (Stripe's confirmation page states it)
      // rather than dropping the customer into the plain portal.
      console.error("Failed to create plan change portal session with the sale coupon", error);
      portalSession = await confirmChange(false);
    }
    return NextResponse.json({ url: portalSession.url });
  } catch (error) {
    if (customPlan) {
      // The plain portal can't offer a custom plan, so opening it would strand them there.
      console.error("Failed to create the custom plan portal session", error);
      return NextResponse.json({ error: CUSTOM_PLAN_CHANGE_FAILED_MESSAGE }, { status: 502 });
    }
    // Portal configs without plan switching enabled reject the flow; the plain
    // portal still lets the customer manage their subscription.
    console.error("Failed to create plan change portal session", error);
    const portalSession = await stripe.billingPortal.sessions.create({
      ...accountPortalConfiguration(),
      customer: customerId,
      return_url: returnUrl,
    });
    return NextResponse.json({ url: portalSession.url });
  }
}

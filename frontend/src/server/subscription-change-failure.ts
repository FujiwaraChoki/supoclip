import Stripe from "stripe";
import { NextResponse } from "next/server";

/**
 * Answer a failed cancel or restart with JSON instead of an unhandled 500.
 * Stripe refusing the change (409) will not succeed on a retry; Stripe being
 * unreachable (502) or our own lookup or sync failing (503) may.
 */
export function subscriptionChangeFailure(
  error: unknown,
  action: "cancel" | "resume",
  message: string,
): Response {
  if (error instanceof Stripe.errors.StripeError) {
    // Stripe's message names the customer's objects, so log only its shape.
    console.error(`Stripe failed subscription ${action}`, {
      type: error.type,
      code: error.code,
      statusCode: error.statusCode,
      requestId: error.requestId,
    });
    const rejected =
      error instanceof Stripe.errors.StripeInvalidRequestError ||
      error instanceof Stripe.errors.StripeCardError ||
      error instanceof Stripe.errors.StripePermissionError;
    return NextResponse.json(
      rejected
        ? { error: message, code: "subscription_change_rejected" }
        : { error: message, code: "billing_unavailable", retryable: true },
      { status: rejected ? 409 : 502 },
    );
  }
  console.error(`Failed subscription ${action}`, error);
  return NextResponse.json(
    { error: message, code: "billing_retry", retryable: true },
    { status: 503 },
  );
}

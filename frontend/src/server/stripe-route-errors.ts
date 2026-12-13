import { NextResponse } from "next/server";
import Stripe from "stripe";

const FAILURE_MESSAGES = {
  cancel: "We couldn't cancel your subscription",
  resume: "Unable to restart subscription",
} as const;

/** Stripe refused this change; retrying the same request would fail again. */
const REJECTED = new Set([
  "StripeInvalidRequestError", "StripeCardError", "StripeIdempotencyError", "StripePermissionError",
]);

/**
 * A JSON answer for a failed subscription change instead of an unhandled 500.
 * Logs only the error's kind and Stripe request id: Stripe's messages name
 * the customer's objects.
 */
export function subscriptionChangeFailure(
  action: keyof typeof FAILURE_MESSAGES,
  error: unknown,
): Response {
  const failure = FAILURE_MESSAGES[action];
  if (!(error instanceof Stripe.errors.StripeError)) {
    console.error(`[billing/${action}] ${failure}`, error);
    return NextResponse.json({ error: failure }, { status: 500 });
  }
  const { type, code, statusCode, requestId } = error;
  console.error(`[billing/${action}] Stripe request failed`, {
    type, code, statusCode, requestId,
  });
  if (REJECTED.has(type))
    return NextResponse.json(
      {
        error: `${failure}. Please contact support if this keeps happening.`,
        code: "subscription_change_rejected",
      },
      { status: 409 },
    );
  return NextResponse.json(
    {
      error: "Billing is temporarily unavailable. Please try again in a few minutes.",
      code: "billing_unavailable",
    },
    { status: 502 },
  );
}

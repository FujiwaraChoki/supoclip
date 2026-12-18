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

const UNAVAILABLE_MESSAGE = "Billing is temporarily unavailable. Please try again in a few minutes.";

/**
 * The answer for a failed billing request, never a raw 500.
 *
 * - Stripe refused the request (an invalid request, including a schedule in
 *   the wrong state): 409, since the same request would fail again.
 * - Stripe was unreachable or failed (connection, API, rate limit): 502.
 * - Anything else (our database, a sync): 503 with ``retryable``.
 *
 * Logs only the error's kind and Stripe request id: Stripe's messages name
 * the customer's objects.
 */
export function billingFailureResponse(scope: string, failure: string, error: unknown): Response {
  if (!(error instanceof Stripe.errors.StripeError)) {
    console.error(`[billing/${scope}] ${failure}`, error);
    return NextResponse.json(
      { error: UNAVAILABLE_MESSAGE, code: "billing_retry", retryable: true },
      { status: 503, headers: { "Retry-After": "30" } },
    );
  }
  const { type, code, statusCode, requestId } = error;
  console.error(`[billing/${scope}] Stripe request failed`, {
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
    { error: UNAVAILABLE_MESSAGE, code: "billing_unavailable" },
    { status: 502 },
  );
}

/** A JSON answer for a failed subscription change instead of an unhandled 500. */
export function subscriptionChangeFailure(
  action: keyof typeof FAILURE_MESSAGES,
  error: unknown,
): Response {
  return billingFailureResponse(action, FAILURE_MESSAGES[action], error);
}

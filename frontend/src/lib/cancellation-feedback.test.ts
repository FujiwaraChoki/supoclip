import { describe, expect, it } from "vitest";

import { getPublicBillingPlans } from "@/lib/billing-plans";
import { cancellationDetails, cancellationUpdate, pickCancellationOffer } from "./cancellation-feedback";

const [pro, creator] = getPublicBillingPlans();

describe("pickCancellationOffer", () => {
  it("shows monthly Pro subscribers the yearly saving", () => {
    expect(pickCancellationOffer({ eligible: true, currentPlan: pro, nextPlan: creator, interval: "month", usagePct: 20 }))
      .toEqual({ kind: "annual", plan: pro, interval: "year", savings: 19.98 });
  });

  it("shows Creator to Pro subscribers using most of their minutes", () => {
    expect(pickCancellationOffer({ eligible: true, currentPlan: pro, nextPlan: creator, interval: "month", usagePct: 80 }))
      .toEqual({ kind: "upgrade", plan: creator, interval: "month" });
  });

  it("shows yearly Pro subscribers Creator on yearly billing", () => {
    expect(pickCancellationOffer({ eligible: true, currentPlan: pro, nextPlan: creator, interval: "year", usagePct: 10 }))
      .toEqual({ kind: "upgrade", plan: creator, interval: "year" });
  });

  it("lets a light Creator user review Pro without changing the billing interval", () => {
    expect(pickCancellationOffer({ eligible: true, currentPlan: creator, nextPlan: null, interval: "year", usagePct: 1 }))
      .toMatchObject({ kind: "smaller", plan: pro, interval: "year" });
  });

  it("shows monthly Creator subscribers their yearly saving", () => {
    expect(pickCancellationOffer({ eligible: true, currentPlan: creator, nextPlan: null, interval: "month", usagePct: 95 }))
      .toMatchObject({ kind: "annual", plan: creator, savings: 49.98 });
  });

  it("skips the offer when nothing relevant or the subscriber is ineligible", () => {
    expect(pickCancellationOffer({ eligible: true, currentPlan: creator, nextPlan: null, interval: "year", usagePct: 95 })).toBeNull();
    expect(pickCancellationOffer({ eligible: false, currentPlan: pro, nextPlan: creator, interval: "month", usagePct: 20 })).toBeNull();
    expect(pickCancellationOffer({ eligible: true, currentPlan: undefined, nextPlan: creator, interval: "month", usagePct: 20 })).toBeNull();
  });
});

describe("cancellationUpdate", () => {
  it("cancels at period end and attaches the written reason", () => {
    expect(cancellationUpdate("Project done")).toEqual({
      cancel_at_period_end: true,
      cancellation_details: { feedback: "other", comment: "Project done" },
    });
  });

  it("formats standalone cancellation details only when a reason is present", () => {
    expect(cancellationDetails("Too expensive")).toEqual({
      cancellation_details: { feedback: "other", comment: "Too expensive" },
    });
    expect(cancellationDetails()).toEqual({});
  });
});

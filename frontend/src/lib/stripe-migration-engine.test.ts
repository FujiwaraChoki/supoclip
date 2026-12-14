import type Stripe from "stripe";
import { describe, expect, it, vi } from "vitest";
import {
  cancelMigrationReplacement,
  requestMigrationCancellation,
  type MigrationEngineDependencies,
  type MigrationRecord,
} from "./stripe-migration-engine";

function baseRecord(overrides: Partial<MigrationRecord> = {}): MigrationRecord {
  return {
    operationId: "op_1",
    appUserId: "user_1",
    revision: 1,
    stage: "destination_staged",
    sourcePaidThrough: 1_800_000_000,
    sourceStoppedVerified: true,
    sourceResumedVerified: false,
    destinationDisabledVerified: false,
    destinationPaidInvoiceVerified: false,
    customerCancellationRequested: false,
    complimentary: false,
    livemode: false,
    recoveryRequired: false,
    source: {
      accountId: "acct_src",
      customerId: "cus_src",
      subscriptionId: "sub_src",
    },
    destination: {
      accountId: "acct_dst",
      customerId: "cus_dst",
      scheduleId: "sub_sched_dst",
    },
    ...overrides,
  };
}

function makeStore(record: MigrationRecord): MigrationEngineDependencies["store"] {
  return {
    byCustomer: vi.fn(async () => null),
    commit: vi.fn(async () => undefined),
    requestCancellation: vi.fn(async () => ({
      ...record,
      customerCancellationRequested: true,
    })),
    finishCancellation: vi.fn(async () => undefined),
  };
}

describe("migration cancellation feedback preservation", () => {
  it("attaches the written reason to an already period-end-stopped source subscription", async () => {
    const record = baseRecord();
    const sourceSub = {
      id: "sub_src",
      customer: "cus_src",
      status: "active",
      cancel_at_period_end: true,
      cancellation_details: { comment: null, feedback: null, reason: "cancellation_requested" },
    } as unknown as Stripe.Subscription;
    const schedule = {
      id: "sub_sched_dst",
      customer: "cus_dst",
      status: "not_started",
      subscription: null,
    } as unknown as Stripe.SubscriptionSchedule;

    const sourceUpdate = vi.fn(async () => sourceSub);
    const scheduleCancel = vi.fn(async () => {
      schedule.status = "canceled";
      return schedule;
    });
    const clients: Record<string, Stripe> = {
      acct_src: {
        subscriptions: {
          retrieve: vi.fn(async () => sourceSub),
          update: sourceUpdate,
        },
      } as unknown as Stripe,
      acct_dst: {
        subscriptionSchedules: {
          retrieve: vi.fn(async () => schedule),
          cancel: scheduleCancel,
        },
      } as unknown as Stripe,
    };

    await requestMigrationCancellation(
      record,
      { store: makeStore(record), client: async (id) => clients[id] },
      "Too expensive",
    );

    expect(scheduleCancel).toHaveBeenCalledOnce();
    expect(sourceUpdate).toHaveBeenCalledWith(
      "sub_src",
      { cancellation_details: { feedback: "other", comment: "Too expensive" } },
      { idempotencyKey: "migration:op_1:source-user-cancel-feedback" },
    );
  });

  it("does not overwrite an existing comment on the source subscription on retry", async () => {
    const record = baseRecord();
    const sourceSub = {
      id: "sub_src",
      customer: "cus_src",
      status: "active",
      cancel_at_period_end: true,
      cancellation_details: { comment: "Already recorded", feedback: "other", reason: "cancellation_requested" },
    } as unknown as Stripe.Subscription;
    const schedule = {
      id: "sub_sched_dst",
      customer: "cus_dst",
      status: "canceled",
      subscription: null,
    } as unknown as Stripe.SubscriptionSchedule;

    const sourceUpdate = vi.fn(async () => sourceSub);
    const clients: Record<string, Stripe> = {
      acct_src: {
        subscriptions: {
          retrieve: vi.fn(async () => sourceSub),
          update: sourceUpdate,
        },
      } as unknown as Stripe,
      acct_dst: {
        subscriptionSchedules: {
          retrieve: vi.fn(async () => schedule),
          cancel: vi.fn(),
        },
      } as unknown as Stripe,
    };

    await requestMigrationCancellation(
      record,
      { store: makeStore(record), client: async (id) => clients[id] },
      "Retry comment",
    );

    expect(sourceUpdate).not.toHaveBeenCalled();
  });

  it("records the written reason on a destination subscription cancelled via an active schedule", async () => {
    const record = baseRecord({
      destination: {
        accountId: "acct_dst",
        customerId: "cus_dst",
        scheduleId: "sub_sched_dst",
        subscriptionId: "sub_dst",
      },
    });
    const sourceSub = {
      id: "sub_src",
      customer: "cus_src",
      status: "canceled",
      cancel_at_period_end: true,
    } as unknown as Stripe.Subscription;
    const destSub = {
      id: "sub_dst",
      customer: "cus_dst",
      status: "past_due",
      cancellation_details: { comment: null, feedback: null, reason: null },
    } as unknown as Stripe.Subscription;
    const schedule = {
      id: "sub_sched_dst",
      customer: "cus_dst",
      status: "active",
      subscription: "sub_dst",
    } as unknown as Stripe.SubscriptionSchedule;

    const destUpdate = vi.fn(async () => destSub);
    const scheduleCancel = vi.fn(async () => {
      schedule.status = "canceled";
      destSub.status = "canceled";
      return schedule;
    });
    const clients: Record<string, Stripe> = {
      acct_src: {
        subscriptions: {
          retrieve: vi.fn(async () => sourceSub),
          update: vi.fn(),
        },
      } as unknown as Stripe,
      acct_dst: {
        subscriptionSchedules: {
          retrieve: vi.fn(async () => schedule),
          cancel: scheduleCancel,
        },
        subscriptions: {
          retrieve: vi.fn(async () => destSub),
          update: destUpdate,
        },
      } as unknown as Stripe,
    };

    await requestMigrationCancellation(
      record,
      { store: makeStore(record), client: async (id) => clients[id] },
      "Switched tools",
    );

    expect(scheduleCancel).toHaveBeenCalledOnce();
    expect(destUpdate).toHaveBeenCalledWith(
      "sub_dst",
      { cancellation_details: { feedback: "other", comment: "Switched tools" } },
      { idempotencyKey: "migration:op_1:customer-cancel:1:schedule-feedback" },
    );
  });

  it("passes cancellation_details when cancelling a pending destination subscription without a schedule", async () => {
    const record = baseRecord({
      destination: {
        accountId: "acct_dst",
        customerId: "cus_dst",
        subscriptionId: "sub_dst",
      },
    });
    const destSub = {
      id: "sub_dst",
      customer: "cus_dst",
      status: "past_due",
    } as unknown as Stripe.Subscription;
    const destCancel = vi.fn(async () => ({ ...destSub, status: "canceled" }));
    const client = {
      subscriptions: {
        retrieve: vi.fn(async () => destSub),
        cancel: destCancel,
      },
    } as unknown as Stripe;

    await cancelMigrationReplacement(
      record,
      { store: makeStore(record), client: async () => client },
      "Not enough time",
    );

    expect(destCancel).toHaveBeenCalledWith(
      "sub_dst",
      {
        invoice_now: false,
        prorate: false,
        cancellation_details: { feedback: "other", comment: "Not enough time" },
      },
      { idempotencyKey: "migration:op_1:customer-cancel:1:pending" },
    );
  });

  it("passes cancellation_details when stopping a destination_active subscription", async () => {
    const record = baseRecord({
      stage: "destination_active",
      destination: {
        accountId: "acct_dst",
        customerId: "cus_dst",
        subscriptionId: "sub_dst",
      },
    });
    const destSub = {
      id: "sub_dst",
      customer: "cus_dst",
      status: "active",
      cancel_at_period_end: false,
    } as unknown as Stripe.Subscription;
    const destUpdate = vi.fn(async () => ({ ...destSub, cancel_at_period_end: true }));
    const client = {
      subscriptions: {
        retrieve: vi.fn(async () => destSub),
        update: destUpdate,
      },
    } as unknown as Stripe;

    await cancelMigrationReplacement(
      record,
      { store: makeStore(record), client: async () => client },
      "Finished project",
    );

    expect(destUpdate).toHaveBeenCalledWith(
      "sub_dst",
      {
        cancel_at_period_end: true,
        cancellation_details: { feedback: "other", comment: "Finished project" },
      },
      { idempotencyKey: "migration:op_1:customer-cancel:1:subscription" },
    );
  });
});

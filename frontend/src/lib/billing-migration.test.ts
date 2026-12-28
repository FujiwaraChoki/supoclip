import { describe, expect, test } from "vitest";
import {
  parseBillingMigration, resolveMigrationBillingRoute,
  type BillingMigration,
} from "./billing-migration";

const source = { accountId: "acct_source", customerId: "cus_old", subscriptionId: "sub_old" };
const destination = { accountId: "acct_destination", customerId: "cus_new", subscriptionId: "sub_new" };
const base: BillingMigration = {
  operationId: "migration_123", appUserId: "user_123", source, destination, stage: "prepared", sourcePaidThrough: 1800000000,
  sourceStoppedVerified: false, destinationPaidInvoiceVerified: false, sourceResumedVerified: false, destinationDisabledVerified: false,
  customerCancellationRequested: false, complimentary: false, livemode: true,
};
describe("account migration policy", () => {
  test("uses the source until a migration is activated", () => {
    expect(resolveMigrationBillingRoute(parseBillingMigration(base))).toEqual({ kind: "account", reference: source });
    expect(resolveMigrationBillingRoute({ ...base, stage: "rollback_verified", sourceResumedVerified: true, destinationDisabledVerified: true })).toEqual({ kind: "account", reference: source });
  });
  test("does not resume or upgrade a source subscription while the destination is staged", () => {
    expect(resolveMigrationBillingRoute({ ...base, stage: "destination_staged", sourceStoppedVerified: true })).toEqual({ kind: "hold", reason: "transition" });
  });
  test("requires paid invoice and source-stop proofs before routing to destination", () => {
    expect(() => parseBillingMigration({ ...base, stage: "destination_active" })).toThrow();
    expect(() => parseBillingMigration({ ...base, stage: "destination_active", sourceStoppedVerified: true })).toThrow();
    const active = parseBillingMigration({ ...base, stage: "destination_active", sourceStoppedVerified: true, destinationPaidInvoiceVerified: true });
    expect(resolveMigrationBillingRoute(active)).toEqual({ kind: "account", reference: destination });
  });
  test("holds billing when the customer requests cancellation", () => {
    expect(resolveMigrationBillingRoute({ ...base, customerCancellationRequested: true })).toEqual({ kind: "hold", reason: "customer_cancellation" });
  });
  test("rejects corrupt or incomplete stored ledgers", () => {
    for (const value of [null, [], {}, { ...base, stage: "unknown" }, { ...base, sourcePaidThrough: NaN },
      { ...base, sourceStoppedVerified: "yes" }, { ...base, sourcePaidThrough: 1800000000000 }, { ...base, stage: "source_stopped" }, { ...base, source: { ...source, accountId: "bad" } },
      { ...base, destination: { ...destination, accountId: source.accountId } }, { ...base, stage: "destination_staged" },
      { ...base, stage: "rollback_verified", sourceResumedVerified: true }]) {
      expect(() => parseBillingMigration(value)).toThrow();
    }
  });
  test("rejects an invalid ledger even when a caller bypasses the parser", () => {
    expect(() => resolveMigrationBillingRoute({ ...base, stage: "destination_active" })).toThrow();
  });
});

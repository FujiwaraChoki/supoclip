# Stripe account routing and migration rehearsal

This release prepares account-aware billing behind `STRIPE_ACCOUNT_MIGRATION_ENABLED`. The initial production configuration keeps that flag disabled and checkout on the Swiss source. Deployment does not populate the migration ledger, move subscriptions, or create customer charges. The customer/payment-method copy is a separate operator action.


## Runtime behavior

Request-scoped SDKs verify their account identity before use. Authenticated portal, cancellation, resume and payment recovery select the user's stored account. New checkout opens in `STRIPE_CHECKOUT_ACCOUNT_ID` (the source while it is empty); see "Checkout for people with an old customer" below. Missing configuration/context fails closed. Matching email never merges customers in the shared US account.

### Checkout for people with an old customer

Having a customer in the source account does not keep a user there. When a user without a migration row starts a checkout, `server/stripe-checkout-account.ts` reads their subscriptions on the source account:

- **One is in `CHECKOUT_BLOCKING_STATUSES`** (also `past_due`, or set to cancel at the period end): they stay on the source for the plan change, portal, cancellation and payment recovery.
- **None is:** the checkout opens in the checkout account. A creator code is checked first. Then open source sessions are expired, the subscriptions are read again, a customer is created, and the stored customer is replaced if the row still names what was read. If the row still granted a plan from the ended subscription, that plan ends in the same transaction, which also gives an approved creator their free Pro back.
- **The source can't be read, before or during the checkout:** 503 "Billing account is temporarily unavailable". The user's customer, plan and account stay as they were. Source sessions that were already expired stay closed.
- **The subscription that kept them on the source ends during the checkout:** the same 503. No new session is created on the source; the next click opens the checkout account.

All subscriptions are listed and their statuses compared in the app. One query per status can miss a subscription that changes status between two of them.

Users with a migration row, and holds, are routed by the ledger as before. Opening the portal never moves anyone. Teams keep their stored account: team billing has only ever sold on the checkout account.

Two checkouts started at the same moment charge the same stored customer (a second new customer can stay behind unused), but both sessions can be paid. That was so before, and is not solved here.

After the move the row no longer names the source customer. Late source events (deletions, invoices, refunds, disputes) find no user and change nothing; creator commission is still reversed, because it is found by charge. The source customer keeps the app's user ID in its metadata, so it can be found in Stripe. The portal shows only the new account's invoices, and a later email change no longer updates the old customer.

A recovery link of an expired source session reopens Checkout there for up to 30 days. The app no longer emails such links. If one is paid after the user moved, the webhook changes no subscription, customer or plan, also when the app doesn't know the price. It records the payment and reports a `RetiredCheckoutPaidError` to error tracking, once per session however many events Stripe sends. Someone has to settle it in Stripe: refund and cancel it, or agree something else with the customer. It keeps renewing until then. If one is paid by someone who has not moved, it becomes their subscription on the source, as before.

The record is a row in `stripe_webhook_events`. It is written before the report and kept if the report fails, so this lists every such payment, also those error tracking never got:

```sql
SELECT id, created_at FROM stripe_webhook_events
WHERE type = 'retired_checkout_paid' ORDER BY created_at DESC;
```

The ID is `retired_checkout_paid:<account>:<checkout session>`; the session in Stripe names the user in its metadata. The row says that it happened, not whether it was settled: check the subscription in Stripe. If the row can't be written, the webhook fails and Stripe sends the event again.

The database stores account ownership and a revisioned migration ledger. Entitlement updates check expected ownership transactionally. Activation requires a paid invoice, the original source paid-through time, and fresh proof that the source cannot renew. Current-account events use the existing billing policy. Old source events cannot overwrite a migrated subscription. Cancellation intent is durable across API outages; the replacement must be stopped and read back before a staging hold is released. Failed payment/SCA exposes only the authenticated staged subscription’s current unpaid Stripe-hosted invoice, where the customer can complete authentication or pay. It does not activate the import or open another Checkout. Paid invoices wait for reconciliation; mismatched references fail closed. Verified full refunds/disputes/fraud warnings on the operation’s exact invoice-linked subscription hold the operation and stop a staged replacement for review. Partial refunds, unrelated charges and old subscription charges cannot cancel the current subscription. Top-ups keep independent revocation. Migration-owned events bypass ordinary notifications.

Source root webhook and explicit account endpoints use separate signing secrets, with account/mode checks before database writes. Event receipts include account + mode + event ID, a retryable lease and fenced completion. Existing successful live source receipts are recognized during rollout. Alternate entitlement grants and already-paid access are preserved. Account deletion selects the correct account and holds while a replacement could still bill.

## Future release configuration

Keep `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` for the Swiss source. Configure `STRIPE_SOURCE_ACCOUNT_ID`, `STRIPE_DESTINATION_ACCOUNT_ID`, `STRIPE_DESTINATION_SECRET_KEY` and `STRIPE_DESTINATION_WEBHOOK_SECRET` through the secrets system. The approved destination is `acct_1TcXIA6djMaoJqpX`. Customers, catalog aliases, signing secrets and portal configurations remain app-specific even though the US account is shared. Do not globally replace the source key.

SupoClip source: `acct_1T70qFPB539K703a`. The SDK API version is `2026-02-25.clover`; future webhook delivery must explicitly use the reviewed version.

The source price variables keep their names; destination equivalents use `STRIPE_DESTINATION_` with `PRO_PRICE_ID`, `PRO_ANNUAL_PRICE_ID`, `SCALE_PRICE_ID`, `SCALE_ANNUAL_PRICE_ID`, `PRO_LEGACY_PRICE_IDS` and `SCALE_LEGACY_PRICE_IDS`. Preserve the destination counterpart of legacy HD price `price_1T70xUPB539K703aa7eVBiuG`; do not collapse the two $9.99 contracts. Aliases must come from verified Stripe prices.

US portals require `STRIPE_DESTINATION_CUSTOMER_PORTAL_CONFIGURATION_ID`, separate from Shiori. Creator checkout requires `STRIPE_DESTINATION_CREATOR_COUPON_ID` and JSON `STRIPE_DESTINATION_PROMOTION_CODE_MAP` mapping source promotion IDs to verified destination equivalents. Missing mappings hold checkout instead of dropping a discount. Existing affiliate administration remains on the source account. The creator-code check (`/api/affiliates/offer`) uses the account the signed-in user's checkout will open in. Anonymous referrals use the account new checkouts open in (`STRIPE_CHECKOUT_ACCOUNT_ID`, else the source). House codes must exist on the selected account's creator coupon; missing destination promotion mappings return a recoverable billing hold instead of confirming an unusable code.

Root source webhook is `/api/billing/webhook`; the explicit endpoint is `/api/billing/webhook/[accountId]`. `/api/billing/cancel` allows authenticated cancellation during staging without also running the legacy cancellation. Settings exposes this action when a transfer holds the portal. Current-account paid upgrades keep the prior tier until payment succeeds. HD and App Store/affiliate grants remain intact; RevenueCat stays independent.

## Verification

Signed SDK webhooks run against a disposable application database: real Postgres transactions for SupoClip and real in-memory Convex transactions for Shiori. Stripe transport resources are synthetic and unexpected network requests fail. Tests cover activation, unsafe source renewal, failed payment/SCA, old events, wrong account/signature, duplicate delivery, stale revisions/leases, cancellation failure and retry, refund holds, and alternate grants. SDK tests cover credential identity and concurrent request isolation. Existing billing and account-deletion regressions also run. Production TypeScript and scoped ESLint pass. Evidence is in the private local migration review pack outside the repositories.

Use pnpm in `frontend`. `vitest.billing-migration.config.ts` requires the dedicated localhost test database. The SQL upgrade was applied over the previous schema and `prisma migrate diff --exit-code` reports no difference. Existing checkout/portal/resume/webhook/subscription-sync, cancellation/settings, deletion and translation tests pass.

## Still separate from engineering preparation

Before live rollout, review destination prices/discounts/tax/wallet/portal settings, deploy the additive schema and gated code, configure exact-version webhook delivery, refresh source contracts, and inspect the actual returned customer/payment-method mappings after a separately authorized copy. Nothing here authorizes a live copy or cutover.

Keep the account-aware integration enabled once account bindings or ledgers are in use. Turning its deployment flag off does not roll back Stripe or database ownership; rollback requires verified stop/resume proofs and a reviewed data transition.

No automated bulk live cutover executor is introduced. Populate the ledger only from verified account-qualified records. Freeze billing changes while arming an operation; re-read the contract immediately before stopping renewal or staging a replacement. Verify source stop before a replacement may charge; retain the original paid-through time. Reconcile timeouts by read-back rather than creating another replacement. Operator proof flags cannot replace those reads.

Keep ambiguous users, unsupported wallets, complimentary/retention contracts and already-ending subscriptions in their reviewed hold cohorts. Refund/dispute review and rollback require fresh Stripe read-back and explicit proofs. Preserve source invoice records: a destination portal does not merge historic invoices from another account.

## Destination checkout readiness (local preparation, 6 November)

The destination uses exclusive base prices: applicable tax is added on top. New destination Checkout Sessions collect a full billing address, update the customer address/name and offer tax-ID collection. Stripe dynamically selects eligible payment methods; no Swiss PayPal allowlist is passed to a US Checkout. Legacy source tax behavior is retained by the deployment gate; this is not a historical tax repair.

Before destination sales, configure `STRIPE_DESTINATION_REQUIRED_TAX_REGISTRATION_IDS` with confirmed active Stripe Tax registration IDs (maximum ten). The request reads back active Tax Settings, the exclusive default and every required registration. For this EU-serving business, those registrations must include an active Irish Non-Union OSS registration. An unrelated domestic registration cannot unlock EU checkout. Missing/scheduled/expired registrations or API failures hold checkout. Government approval/effective dates must be verified before configuring Stripe; submitting the OSS application is not proof of approval. Do not create another application.

Source and destination webhooks retain their own exact reviewed API versions and signing secrets. Ordinary new-US refund/dispute/fraud handling resolves the signed account’s charge through Invoice Payments to the precise subscription and rechecks database ownership before revocation. Independent Apple/Google/affiliate grants remain protected. These paths are tested using synthetic Stripe transport and real isolated application databases; no live billing action is used for verification.

The private preparation pack has typed offline drafts for missing catalog items, app-specific saved portals, exact-version webhooks and a product-restricted creator coupon. Its runtime templates are inactive, secret-free review files with unresolved references. The generator has no Stripe client, network code or apply mode. Do not source the templates, blindly retry object creation, or replace source credentials globally. Reconcile existing objects and timeouts by identity, lookup keys, metadata and exact contract before any separately authorized configuration writes.

The public Pro/Creator portal permits only this app’s public monthly/annual prices. Keep the legacy HD import price separate from public choices, on the Pro product; its exact ID is the legacy entitlement alias. Unmapped creator offers and special migration contracts stay on hold rather than losing discounts. A live PR has not been created for this local preparation; replace the draft changelog link with its real PR before merge.

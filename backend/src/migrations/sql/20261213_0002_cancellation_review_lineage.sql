-- Cancellation reviews (docs/cancellation-reviews.md): one report per cancellation, not per Stripe account.
--   moved_subscription_id  the other side of the customer's move between Stripe accounts (source stop <->
--                          destination subscription), kept on the review because the migration row is
--                          deleted with the account. Only reviews linked this way are the same cancellation.
--   merged_into            the review a merged one was folded into; later Stripe feedback on the merged
--                          subscription is carried onto it.
-- Undo: ALTER TABLE cancellation_reviews DROP COLUMN moved_subscription_id, DROP COLUMN merged_into;
ALTER TABLE cancellation_reviews
    ADD COLUMN IF NOT EXISTS moved_subscription_id VARCHAR(255),
    ADD COLUMN IF NOT EXISTS merged_into VARCHAR(36);

CREATE INDEX IF NOT EXISTS idx_cancellation_reviews_moved_subscription
    ON cancellation_reviews (moved_subscription_id) WHERE moved_subscription_id IS NOT NULL;

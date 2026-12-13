-- What a rejected source attempt ran into, kept at the moment it happened, so a later
-- reader (the cancellation review, docs/cancellation-reviews.md) need not guess it from
-- today's plan. All NULL for attempts recorded before this, or when a rejection says nothing
-- about length (an unsupported link, a validation error).
--   code            the rejection's code (VIDEO_TOO_LONG, SUBSCRIPTION_REQUIRED, ...)
--   source_seconds  the source's length, when the API measured it
--   limit_seconds   the plan's per-video limit it was checked against
--   plan            the account's plan then
-- Undo: ALTER TABLE rejected_source_attempts DROP COLUMN code, DROP COLUMN source_seconds,
--       DROP COLUMN limit_seconds, DROP COLUMN plan;
ALTER TABLE rejected_source_attempts
    ADD COLUMN IF NOT EXISTS code VARCHAR(64),
    ADD COLUMN IF NOT EXISTS source_seconds DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS limit_seconds DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS plan VARCHAR(20);

CREATE INDEX IF NOT EXISTS ix_rejected_source_attempts_user_created
    ON rejected_source_attempts (user_id, created_at DESC);

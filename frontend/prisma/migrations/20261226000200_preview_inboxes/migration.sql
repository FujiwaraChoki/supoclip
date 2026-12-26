-- Inboxes that have had their free preview, kept for a year even if the account is deleted.
-- A keyed hash only: no address and no link to an account (onboarding/preview_inbox.py).
CREATE TABLE IF NOT EXISTS preview_inboxes (
    inbox_hash VARCHAR(64) PRIMARY KEY,
    used_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS preview_inboxes_used_at_idx ON preview_inboxes (used_at);
-- The same hash for the account's latest preview; copied to preview_inboxes when its clip is saved.
ALTER TABLE users ADD COLUMN IF NOT EXISTS preview_inbox VARCHAR(64);

-- Custom plans: an admin's private offer to one account (docs/custom-plans.md).
CREATE TABLE IF NOT EXISTS custom_plans (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code VARCHAR(20) NOT NULL UNIQUE,
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    minute_limit INTEGER NOT NULL CHECK (minute_limit > 0),
    stripe_account_id VARCHAR(255),
    stripe_price_id VARCHAR(255) UNIQUE,
    stripe_portal_configuration_id VARCHAR(255),
    stripe_checkout_session_id VARCHAR(255),
    created_by VARCHAR(36) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    redeemed_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS custom_plans_user_id_created_at_idx ON custom_plans (user_id, created_at);
-- One open offer per account.
CREATE UNIQUE INDEX IF NOT EXISTS custom_plans_one_open_offer_idx
    ON custom_plans (user_id) WHERE redeemed_at IS NULL AND revoked_at IS NULL;
-- The custom plan's monthly minutes, written together with `plan`. NULL is the plan's standard allowance.
ALTER TABLE users ADD COLUMN IF NOT EXISTS custom_minute_limit INTEGER;

-- Catch-up for databases created from an older init.sql (or before the table existed).
-- Idempotent: safe on a fresh install and on an existing one. init.sql ends with this
-- exact block; frontend/src/lib/schema-drift.test.ts keeps the two identical and keeps
-- init.sql in step with frontend/prisma/schema.prisma.
-- On an existing install: docker compose exec -T postgres psql -U supoclip -d supoclip < scripts/selfhost-schema-repair.sql

ALTER TABLE users ADD COLUMN IF NOT EXISTS stripe_account_id VARCHAR(255);

ALTER TABLE stripe_webhook_events ADD COLUMN IF NOT EXISTS claim_token VARCHAR(255);
ALTER TABLE stripe_webhook_events ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE stripe_webhook_events ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'processed';

CREATE TABLE IF NOT EXISTS ai_edit_usage_events (
    job_id VARCHAR(32) PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    refunded_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS ix_ai_edit_usage_events_user_created ON ai_edit_usage_events (user_id, created_at);

CREATE TABLE IF NOT EXISTS email_deliveries (
    message_id VARCHAR(255) PRIMARY KEY,
    recipient VARCHAR(255) NOT NULL,
    subject TEXT NOT NULL,
    region VARCHAR(64) NOT NULL,
    sent_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_email_deliveries_recipient ON email_deliveries (recipient);

CREATE TABLE IF NOT EXISTS minute_usage_events (
    id VARCHAR(36) PRIMARY KEY,
    user_id TEXT NOT NULL,
    task_id TEXT,
    minutes INTEGER NOT NULL,
    source_duration_seconds INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    refunded_at TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS ix_minute_usage_events_user_created ON minute_usage_events (user_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS minute_usage_events_task_id_key ON minute_usage_events (task_id);

CREATE TABLE IF NOT EXISTS service_statuses (
    id VARCHAR(80) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    status VARCHAR(20) NOT NULL,
    headline VARCHAR(120) NOT NULL,
    description VARCHAR(2000) NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stripe_account_migrations (
    id VARCHAR(255) PRIMARY KEY,
    user_id VARCHAR(255) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_account VARCHAR(255) NOT NULL,
    source_customer VARCHAR(255) NOT NULL,
    source_subscription VARCHAR(255) NOT NULL,
    destination_account VARCHAR(255) NOT NULL,
    destination_customer VARCHAR(255) NOT NULL,
    destination_subscription VARCHAR(255),
    destination_schedule VARCHAR(255),
    stage VARCHAR(32) NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    paid_through TIMESTAMP WITH TIME ZONE NOT NULL,
    source_stopped_verified BOOLEAN NOT NULL DEFAULT false,
    source_resumed_verified BOOLEAN NOT NULL DEFAULT false,
    destination_disabled_verified BOOLEAN NOT NULL DEFAULT false,
    destination_paid_invoice VARCHAR(255),
    cancellation_requested BOOLEAN NOT NULL DEFAULT false,
    recovery_required BOOLEAN NOT NULL DEFAULT false,
    review_reason TEXT,
    livemode BOOLEAN NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS stripe_account_migrations_user_id_key ON stripe_account_migrations (user_id);
CREATE UNIQUE INDEX IF NOT EXISTS stripe_account_migrations_source_account_source_customer_key
    ON stripe_account_migrations (source_account, source_customer);
CREATE UNIQUE INDEX IF NOT EXISTS stripe_account_migrations_destination_account_destination_c_key
    ON stripe_account_migrations (destination_account, destination_customer);

CREATE TABLE IF NOT EXISTS social_accounts (
    id VARCHAR(36) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    user_id VARCHAR(36) REFERENCES users(id) ON DELETE CASCADE,
    provider VARCHAR(20) NOT NULL,
    external_account_id VARCHAR(255) NOT NULL,
    display_name VARCHAR(255),
    username VARCHAR(255),
    avatar_url TEXT,
    access_token_encrypted TEXT NOT NULL,
    refresh_token_encrypted TEXT,
    token_expires_at TIMESTAMP WITH TIME ZONE,
    scopes TEXT,
    metadata JSONB NOT NULL DEFAULT '{}',
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    last_error TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    revoked_at TIMESTAMP WITH TIME ZONE
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_social_accounts_unique_account
    ON social_accounts (user_id, provider, external_account_id);
CREATE INDEX IF NOT EXISTS idx_social_accounts_user_id ON social_accounts (user_id);

CREATE TABLE IF NOT EXISTS social_oauth_states (
    state VARCHAR(128) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider VARCHAR(20) NOT NULL,
    code_verifier VARCHAR(255),
    redirect_uri TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_oauth_states_expires_at ON social_oauth_states (expires_at);

CREATE TABLE IF NOT EXISTS social_posts (
    id VARCHAR(36) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id VARCHAR(36) REFERENCES tasks(id) ON DELETE SET NULL,
    clip_id VARCHAR(36),
    social_account_id VARCHAR(36) REFERENCES social_accounts(id) ON DELETE SET NULL,
    provider VARCHAR(20) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'queued',
    scheduled_for TIMESTAMP WITH TIME ZONE,
    title VARCHAR(255),
    caption TEXT,
    hashtags TEXT[] DEFAULT ARRAY[]::TEXT[],
    privacy_level VARCHAR(40) NOT NULL DEFAULT 'public',
    media_token VARCHAR(64) UNIQUE,
    media_token_expires_at TIMESTAMP WITH TIME ZONE,
    source_file_path TEXT,
    pending_handle VARCHAR(255),
    external_post_id VARCHAR(255),
    external_url TEXT,
    error_message TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    claimed_at TIMESTAMP WITH TIME ZONE,
    hook_type VARCHAR(50),
    hook_title VARCHAR(255),
    virality_score INTEGER,
    hook_score INTEGER,
    engagement_score INTEGER,
    value_score INTEGER,
    shareability_score INTEGER,
    clip_duration DOUBLE PRECISION,
    published_at TIMESTAMP WITH TIME ZONE,
    publish_notification_sent_at TIMESTAMP WITH TIME ZONE,
    last_metrics_at TIMESTAMP WITH TIME ZONE,
    metrics JSONB,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_social_posts_clip_id ON social_posts (clip_id);
CREATE INDEX IF NOT EXISTS idx_social_posts_status_scheduled ON social_posts (status, scheduled_for);
CREATE INDEX IF NOT EXISTS idx_social_posts_task_id ON social_posts (task_id);
CREATE INDEX IF NOT EXISTS idx_social_posts_user_id ON social_posts (user_id);
ALTER TABLE social_posts ADD COLUMN IF NOT EXISTS publish_notification_sent_at TIMESTAMP WITH TIME ZONE;

CREATE TABLE IF NOT EXISTS social_post_metrics (
    id VARCHAR(36) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    post_id VARCHAR(36) NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
    captured_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    views BIGINT,
    likes BIGINT,
    comments BIGINT,
    shares BIGINT,
    saves BIGINT,
    raw JSONB
);
CREATE INDEX IF NOT EXISTS idx_social_post_metrics_post_id ON social_post_metrics (post_id, captured_at DESC);
ALTER TABLE social_accounts ADD COLUMN IF NOT EXISTS last_refreshed_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE social_accounts ADD COLUMN IF NOT EXISTS api_data_purged_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE social_posts ADD COLUMN IF NOT EXISTS api_data_purged_at TIMESTAMP WITH TIME ZONE;
CREATE INDEX IF NOT EXISTS idx_social_post_metrics_captured_at ON social_post_metrics (captured_at);

CREATE TABLE IF NOT EXISTS teams (
    id VARCHAR(36) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    name VARCHAR(120) NOT NULL,
    slug VARCHAR(80) NOT NULL UNIQUE,
    owner_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plan VARCHAR(20) NOT NULL DEFAULT 'free',
    subscription_status VARCHAR(20) NOT NULL DEFAULT 'inactive',
    subscription_provider VARCHAR(20),
    stripe_customer_id VARCHAR(255) UNIQUE,
    stripe_account_id VARCHAR(255),
    stripe_subscription_id VARCHAR(255) UNIQUE,
    seat_limit INTEGER NOT NULL DEFAULT 3 CHECK (seat_limit >= 1),
    billing_period_start TIMESTAMP WITH TIME ZONE,
    billing_period_end TIMESTAMP WITH TIME ZONE,
    subscription_cancel_at TIMESTAMP WITH TIME ZONE,
    pending_plan VARCHAR(20),
    pending_plan_invoice_id VARCHAR(255),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_teams_owner_id ON teams (owner_id);

CREATE TABLE IF NOT EXISTS team_members (
    team_id VARCHAR(36) NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role VARCHAR(20) NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'member')),
    monthly_minute_limit INTEGER CHECK (monthly_minute_limit IS NULL OR monthly_minute_limit >= 0),
    monthly_ai_edit_limit INTEGER CHECK (monthly_ai_edit_limit IS NULL OR monthly_ai_edit_limit >= 0),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (team_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_team_members_user_id ON team_members (user_id);

CREATE TABLE IF NOT EXISTS team_invitations (
    id VARCHAR(36) PRIMARY KEY DEFAULT uuid_generate_v4()::text,
    team_id VARCHAR(36) NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    email VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    invited_by VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    accepted_at TIMESTAMP WITH TIME ZONE,
    revoked_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_team_invitations_team_email ON team_invitations (team_id, email);
CREATE INDEX IF NOT EXISTS ix_team_invitations_email ON team_invitations (email);

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_tasks_team_id ON tasks (team_id);

ALTER TABLE minute_usage_events ADD COLUMN IF NOT EXISTS team_id VARCHAR(36);
-- Keep the original rounded charge and billing window intact after completion.
ALTER TABLE minute_usage_events ADD COLUMN IF NOT EXISTS credited_minutes INTEGER NOT NULL DEFAULT 0
    CHECK (credited_minutes >= 0 AND credited_minutes <= minutes);
-- Seconds of clips a completed task first rendered. NULL: not completed, or not known.
ALTER TABLE minute_usage_events ADD COLUMN IF NOT EXISTS generated_seconds DOUBLE PRECISION;
CREATE INDEX IF NOT EXISTS ix_minute_usage_events_team_created ON minute_usage_events (team_id, created_at);

ALTER TABLE ai_edit_usage_events ADD COLUMN IF NOT EXISTS team_id VARCHAR(36);
CREATE INDEX IF NOT EXISTS ix_ai_edit_usage_events_team_created ON ai_edit_usage_events (team_id, created_at);

ALTER TABLE social_accounts ADD COLUMN IF NOT EXISTS team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_social_accounts_team_id ON social_accounts (team_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_social_accounts_team_unique ON social_accounts (team_id, provider, external_account_id) WHERE team_id IS NOT NULL;
ALTER TABLE social_accounts ALTER COLUMN user_id DROP NOT NULL;

ALTER TABLE social_oauth_states ADD COLUMN IF NOT EXISTS team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE;

ALTER TABLE social_posts ADD COLUMN IF NOT EXISTS team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_social_posts_team_id ON social_posts (team_id);

ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_api_keys_team_id ON api_keys (team_id);

-- What the home screen opened on before the agent became the Chat tab ('agent', 'manual', NULL). Nothing writes it
-- anymore; it says who to tell about the move (backend/src/agent/access.py).
ALTER TABLE users ADD COLUMN IF NOT EXISTS home_mode VARCHAR(10);

-- Pebble onboarding (A/B group, answers, finished) and the one free preview clip (docs/onboarding.md).
ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_variant VARCHAR(16);
ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_answers JSONB;
ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS preview_used_at TIMESTAMPTZ;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS preview JSONB;
CREATE INDEX IF NOT EXISTS ix_tasks_preview_created ON tasks (created_at) WHERE preview IS NOT NULL;

-- Creator commissions (affiliate_referrals, affiliate_commissions, affiliate_payouts) and Connect payout columns.
ALTER TABLE "affiliates" ADD COLUMN IF NOT EXISTS "stripe_connect_account_id" VARCHAR(255);
ALTER TABLE "affiliates" ADD COLUMN IF NOT EXISTS "stripe_connect_platform_id" VARCHAR(255);
ALTER TABLE "affiliates" ADD COLUMN IF NOT EXISTS "payout_country" VARCHAR(2);
ALTER TABLE "affiliates" ADD COLUMN IF NOT EXISTS "payouts_enabled" BOOLEAN NOT NULL DEFAULT false;
-- Where the creator lives: commission is only earned where Stripe can pay it ("ZZ" = elsewhere).
ALTER TABLE "affiliates" ADD COLUMN IF NOT EXISTS "country" VARCHAR(2);
ALTER TABLE "affiliates" ADD COLUMN IF NOT EXISTS "business_country" VARCHAR(2);

CREATE TABLE IF NOT EXISTS "affiliate_referrals" (
    "id" VARCHAR(36) PRIMARY KEY,
    "affiliate_user_id" VARCHAR(36) NOT NULL,
    "customer_user_id" VARCHAR(36),
    "stripe_account_id" VARCHAR(255) NOT NULL,
    "stripe_subscription_id" VARCHAR(255) NOT NULL,
    "code" VARCHAR(20) NOT NULL,
    "first_paid_at" TIMESTAMPTZ NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "affiliate_referrals_affiliate_user_id_fkey"
        FOREIGN KEY ("affiliate_user_id") REFERENCES "users"("id")
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT "affiliate_referrals_customer_user_id_fkey"
        FOREIGN KEY ("customer_user_id") REFERENCES "users"("id")
        ON DELETE SET NULL ON UPDATE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS "affiliate_referrals_stripe_subscription_id_key"
    ON "affiliate_referrals"("stripe_subscription_id");
CREATE INDEX IF NOT EXISTS "affiliate_referrals_affiliate_user_id_idx"
    ON "affiliate_referrals"("affiliate_user_id");

CREATE TABLE IF NOT EXISTS "affiliate_payouts" (
    "id" VARCHAR(36) PRIMARY KEY,
    "affiliate_user_id" VARCHAR(36) NOT NULL,
    "currency" VARCHAR(3) NOT NULL,
    "amount" INTEGER NOT NULL CHECK ("amount" > 0),
    "stripe_platform_id" VARCHAR(255) NOT NULL,
    "stripe_connect_account_id" VARCHAR(255) NOT NULL,
    "stripe_transfer_id" VARCHAR(255),
    "status" VARCHAR(20) NOT NULL DEFAULT 'pending',
    "failure_reason" VARCHAR(500),
    "created_by" VARCHAR(36),
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "affiliate_payouts_affiliate_user_id_fkey"
        FOREIGN KEY ("affiliate_user_id") REFERENCES "users"("id")
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT "affiliate_payouts_created_by_fkey"
        FOREIGN KEY ("created_by") REFERENCES "users"("id")
        ON DELETE SET NULL ON UPDATE CASCADE
);

CREATE INDEX IF NOT EXISTS "affiliate_payouts_affiliate_user_id_created_at_idx"
    ON "affiliate_payouts"("affiliate_user_id", "created_at");
CREATE INDEX IF NOT EXISTS "affiliate_payouts_status_idx" ON "affiliate_payouts"("status");

CREATE TABLE IF NOT EXISTS "affiliate_commissions" (
    "id" VARCHAR(36) PRIMARY KEY,
    "idempotency_key" VARCHAR(255) NOT NULL,
    "affiliate_user_id" VARCHAR(36) NOT NULL,
    "referral_id" VARCHAR(36) NOT NULL,
    "kind" VARCHAR(20) NOT NULL,
    "stripe_account_id" VARCHAR(255) NOT NULL,
    "stripe_invoice_id" VARCHAR(255),
    "stripe_charge_id" VARCHAR(255),
    "currency" VARCHAR(3) NOT NULL,
    "base_amount" INTEGER NOT NULL,
    "amount" INTEGER NOT NULL,
    "rate_bps" INTEGER NOT NULL,
    "occurred_at" TIMESTAMPTZ NOT NULL,
    "available_at" TIMESTAMPTZ NOT NULL,
    "payout_id" VARCHAR(36),
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "affiliate_commissions_affiliate_user_id_fkey"
        FOREIGN KEY ("affiliate_user_id") REFERENCES "users"("id")
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT "affiliate_commissions_referral_id_fkey"
        FOREIGN KEY ("referral_id") REFERENCES "affiliate_referrals"("id")
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT "affiliate_commissions_payout_id_fkey"
        FOREIGN KEY ("payout_id") REFERENCES "affiliate_payouts"("id")
        ON DELETE SET NULL ON UPDATE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS "affiliate_commissions_idempotency_key_key"
    ON "affiliate_commissions"("idempotency_key");
CREATE INDEX IF NOT EXISTS "affiliate_commissions_affiliate_user_id_payout_id_idx"
    ON "affiliate_commissions"("affiliate_user_id", "payout_id");
CREATE INDEX IF NOT EXISTS "affiliate_commissions_stripe_charge_id_idx"
    ON "affiliate_commissions"("stripe_charge_id");

CREATE TABLE IF NOT EXISTS maintenance_windows (
    id TEXT PRIMARY KEY,
    title VARCHAR(120) NOT NULL,
    description VARCHAR(2000) NOT NULL,
    starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
    ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
    is_published BOOLEAN NOT NULL DEFAULT false,
    hosted_only BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT maintenance_windows_ends_after_start CHECK (ends_at > starts_at)
);
CREATE INDEX IF NOT EXISTS maintenance_windows_is_published_ends_at_idx ON maintenance_windows (is_published, ends_at);

-- Temporary plan access is independent of subscriptions.
ALTER TABLE users ADD COLUMN IF NOT EXISTS grant_plan VARCHAR(20);
ALTER TABLE users ADD COLUMN IF NOT EXISTS grant_start TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS grant_end TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS grant_by VARCHAR(36);
ALTER TABLE teams ADD COLUMN IF NOT EXISTS grant_plan VARCHAR(20);
ALTER TABLE teams ADD COLUMN IF NOT EXISTS grant_start TIMESTAMPTZ;
ALTER TABLE teams ADD COLUMN IF NOT EXISTS grant_end TIMESTAMPTZ;
ALTER TABLE teams ADD COLUMN IF NOT EXISTS grant_by VARCHAR(36);

CREATE TABLE IF NOT EXISTS plan_grant_events (
    id BIGSERIAL PRIMARY KEY,
    actor_id VARCHAR(36) NOT NULL,
    owner_id VARCHAR(36) NOT NULL,
    team_id VARCHAR(36),
    action VARCHAR(10) NOT NULL,
    plan VARCHAR(20) NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Suspended accounts can't sign in or use API keys; nothing they made is deleted.
ALTER TABLE users ADD COLUMN IF NOT EXISTS suspended_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS suspended_by VARCHAR(36);
ALTER TABLE users ADD COLUMN IF NOT EXISTS suspension_reason VARCHAR(500);
ALTER TABLE users ADD COLUMN IF NOT EXISTS suspension_notified_at TIMESTAMPTZ;

-- Accounts an admin gave Fleece, the engine for graphics and story cuts. NULL is the standard renderer.
ALTER TABLE users ADD COLUMN IF NOT EXISTS fleece_enabled_at TIMESTAMPTZ;

-- Inboxes that have had their free preview, kept for a year even if the account is deleted.
-- A keyed hash only: no address and no link to an account (onboarding/preview_inbox.py).
CREATE TABLE IF NOT EXISTS preview_inboxes (
    inbox_hash VARCHAR(64) PRIMARY KEY,
    used_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS preview_inboxes_used_at_idx ON preview_inboxes (used_at);
-- The same hash for the account's latest preview; copied to preview_inboxes when its clip is saved.
ALTER TABLE users ADD COLUMN IF NOT EXISTS preview_inbox VARCHAR(64);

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

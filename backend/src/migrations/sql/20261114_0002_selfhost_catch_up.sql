-- Schema that shipped between March and October 2026 only as Prisma migrations, which self-hosted
-- databases created by init.sql never run. Repeats that DDL with IF NOT EXISTS, so it is a no-op on
-- hosted and newer databases. Sorts before 20261115_0001_cancellation_reviews, which reads these
-- users columns: without them, updating an older self-hosted database fails there.

-- ALTER TABLE takes ACCESS EXCLUSIVE; give up rather than queue behind a long transaction.
SET LOCAL lock_timeout = '5s';

ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE users ADD COLUMN IF NOT EXISTS notify_on_completion BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS completion_notification_sent_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_provider VARCHAR(20);
ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_cancel_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS revenuecat_webhook_events (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_acquisition (
    user_id VARCHAR(36) PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE ON UPDATE CASCADE,
    utm_source VARCHAR(100),
    utm_medium VARCHAR(100),
    utm_campaign VARCHAR(100),
    utm_content VARCHAR(100),
    utm_term VARCHAR(100),
    ref VARCHAR(100),
    referrer_host VARCHAR(255),
    landing_path VARCHAR(512),
    first_seen_at TIMESTAMPTZ,
    first_clip_exported_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS user_acquisition_utm_source_utm_campaign_idx
    ON user_acquisition (utm_source, utm_campaign);

-- The table itself comes from 20261124_0000_affiliates_base when it is missing.
ALTER TABLE IF EXISTS affiliates ADD COLUMN IF NOT EXISTS app_store_code_added_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS announcements (
    id TEXT NOT NULL PRIMARY KEY,
    title VARCHAR(120) NOT NULL,
    description VARCHAR(2000) NOT NULL,
    href VARCHAR(500) NOT NULL,
    action VARCHAR(80) NOT NULL,
    is_published BOOLEAN NOT NULL DEFAULT false,
    published_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS announcements_is_published_published_at_idx
    ON announcements (is_published, published_at);

SET LOCAL lock_timeout = DEFAULT;

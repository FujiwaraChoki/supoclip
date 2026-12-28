-- Scheduled maintenance windows: the app shows a banner from 48 hours before a published
-- window until it ends, and /status lists it. Admins manage them at /admin/maintenance.
-- hosted_only windows describe supoclip.com and are hidden on self-hosted installs.
-- Undo: DROP TABLE maintenance_windows;

CREATE TABLE IF NOT EXISTS "maintenance_windows" (
    "id" TEXT NOT NULL PRIMARY KEY,
    "title" VARCHAR(120) NOT NULL,
    "description" VARCHAR(2000) NOT NULL,
    "starts_at" TIMESTAMPTZ NOT NULL,
    "ends_at" TIMESTAMPTZ NOT NULL,
    "is_published" BOOLEAN NOT NULL DEFAULT false,
    "hosted_only" BOOLEAN NOT NULL DEFAULT false,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "maintenance_windows_ends_after_start" CHECK ("ends_at" > "starts_at")
);

CREATE INDEX IF NOT EXISTS "maintenance_windows_is_published_ends_at_idx"
    ON "maintenance_windows" ("is_published", "ends_at");

-- Server updates on Sunday 6 December 2026, 16:00-17:00 Zurich time (15:00-16:00 UTC).
INSERT INTO "maintenance_windows" ("id", "title", "description", "starts_at", "ends_at", "is_published", "hosted_only")
VALUES (
    'server-updates-2026-12-06',
    'Scheduled maintenance: server updates',
    'SupoClip will be briefly unavailable while we update our servers. Clips that are already rendering finish first. Videos you submit during the window may take longer than usual to start.',
    '2026-12-06T15:00:00Z',
    '2026-12-06T16:00:00Z',
    true,
    true
)
ON CONFLICT ("id") DO NOTHING;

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

ALTER TABLE "users" ADD COLUMN IF NOT EXISTS "studio_settings" JSONB NOT NULL DEFAULT '{}'::jsonb;

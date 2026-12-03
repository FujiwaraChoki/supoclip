-- Mirrors backend/src/migrations/sql/20261203_0001_tiktok_clip_length.sql.
ALTER TABLE "users" DROP CONSTRAINT IF EXISTS "users_default_clip_length_check";
ALTER TABLE "users" ADD CONSTRAINT "users_default_clip_length_check"
CHECK ("default_clip_length" IN ('auto', 'short', 'medium', 'long', 'tiktok'));

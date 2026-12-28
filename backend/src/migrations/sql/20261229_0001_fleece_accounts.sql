-- Fleece per account: admins give it to people one by one in /admin (docs/dynamic-edits.md, "Fleece").
-- NULL is the standard renderer. The `fleece` flag still opens it to everybody on a platform.
-- Undo: ALTER TABLE users DROP COLUMN fleece_enabled_at;
ALTER TABLE users ADD COLUMN IF NOT EXISTS fleece_enabled_at TIMESTAMPTZ;

-- "Save to clip" records an editor job of kind 'apply', but editor_jobs was created
-- allowing only 'export' and 'combine', so every save failed on the kind check.
-- Replace the check with one that also allows 'apply'; any other kind is still rejected.
-- The table is small; the lock timeout keeps a busy table from queueing every query behind this.
-- Undo: the same with CHECK (kind IN ('export', 'combine')) once no 'apply' rows remain.
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
ALTER TABLE editor_jobs DROP CONSTRAINT IF EXISTS editor_jobs_kind_check;
ALTER TABLE editor_jobs ADD CONSTRAINT editor_jobs_kind_check
    CHECK (kind IN ('export', 'combine', 'apply'));
SET LOCAL lock_timeout = DEFAULT;
SET LOCAL statement_timeout = DEFAULT;

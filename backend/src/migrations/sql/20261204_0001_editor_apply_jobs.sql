-- "Save to clip" records an editor job of kind 'apply', but editor_jobs was created
-- allowing only 'export' and 'combine', so every save failed on the kind check.
-- Replace the check with one that also allows 'apply'; any other kind is still rejected.
-- The table is small; the lock timeout keeps a busy table from queueing every query behind this.
-- Undo: DROP INDEX editor_jobs_one_active_apply_idx, then the same check without 'apply'
-- once no 'apply' rows remain.
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
ALTER TABLE editor_jobs DROP CONSTRAINT IF EXISTS editor_jobs_kind_check;
ALTER TABLE editor_jobs ADD CONSTRAINT editor_jobs_kind_check
    CHECK (kind IN ('export', 'combine', 'apply'));
-- One save of an export at a time: a retried request reuses the job in progress, and this
-- index keeps two concurrent ones from both inserting. No 'apply' row can exist before this file.
CREATE UNIQUE INDEX IF NOT EXISTS editor_jobs_one_active_apply_idx
    ON editor_jobs (session_id, (request->>'source_job_id'))
    WHERE kind = 'apply' AND status IN ('queued', 'rendering');
SET LOCAL lock_timeout = DEFAULT;
SET LOCAL statement_timeout = DEFAULT;

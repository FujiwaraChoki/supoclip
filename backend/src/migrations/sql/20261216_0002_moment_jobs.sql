SET LOCAL lock_timeout = '5s';
-- A new moment belongs to the project until its first clip and Studio
-- session are ready. Use the same queue claims and heartbeats as Studio.
ALTER TABLE editor_jobs ADD COLUMN IF NOT EXISTS moment_task_id VARCHAR(36) REFERENCES tasks(id) ON DELETE CASCADE;
ALTER TABLE editor_jobs ALTER COLUMN session_id DROP NOT NULL;
ALTER TABLE editor_jobs DROP CONSTRAINT IF EXISTS editor_jobs_kind_check;
ALTER TABLE editor_jobs ADD CONSTRAINT editor_jobs_kind_check CHECK (
    (kind IN ('combine', 'export', 'apply') AND session_id IS NOT NULL AND moment_task_id IS NULL)
    OR (kind = 'moment' AND session_id IS NULL AND moment_task_id IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_moment ON editor_jobs(moment_task_id)
    WHERE moment_task_id IS NOT NULL AND status IN ('queued', 'rendering');
CREATE INDEX IF NOT EXISTS moment_jobs_task ON editor_jobs(moment_task_id, created_at DESC)
    WHERE moment_task_id IS NOT NULL;
SET LOCAL lock_timeout = DEFAULT;

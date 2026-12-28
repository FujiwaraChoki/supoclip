-- Rounding a whole recording once can leave a small part with zero net minutes.
-- Replace only the earlier highlight credit check. Either migration runner may run first.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'minute_usage_events'::regclass AND conname = 'minute_usage_events_check'
          AND pg_get_constraintdef(oid) LIKE '%credited_minutes < minutes%'
    ) THEN
        ALTER TABLE minute_usage_events DROP CONSTRAINT minute_usage_events_check,
            ADD CONSTRAINT minute_usage_events_credit_check
                CHECK (credited_minutes >= 0 AND credited_minutes <= minutes);
    END IF;
END $$;

-- Seconds of clips a completed task first rendered. NULL: not completed, or not known.
ALTER TABLE minute_usage_events ADD COLUMN IF NOT EXISTS generated_seconds DOUBLE PRECISION;
-- The task a part was billed as. Unlike task_id it survives deleting the task, so a whole
-- video clipped in parts can still be credited once, across all of them.
ALTER TABLE live_session_parts ADD COLUMN IF NOT EXISTS billed_task_id VARCHAR(36);
UPDATE live_session_parts SET billed_task_id = task_id WHERE billed_task_id IS NULL;

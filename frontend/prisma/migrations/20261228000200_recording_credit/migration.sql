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

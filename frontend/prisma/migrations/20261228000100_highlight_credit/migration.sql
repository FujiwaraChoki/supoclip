-- Keep the original rounded charge and billing window intact after completion.
ALTER TABLE minute_usage_events ADD COLUMN IF NOT EXISTS credited_minutes INTEGER NOT NULL DEFAULT 0
    CHECK (credited_minutes >= 0 AND credited_minutes < minutes);

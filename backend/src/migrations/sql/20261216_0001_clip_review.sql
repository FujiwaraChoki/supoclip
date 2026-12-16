SET LOCAL lock_timeout = '5s';
ALTER TABLE generated_clips ADD COLUMN IF NOT EXISTS review_status VARCHAR(8)
    CHECK (review_status IN ('kept', 'skipped'));

-- Selection links are immutable. A later review or a new clip must never
-- change which clips the holder can see. Saves still update the same clip.
CREATE TABLE IF NOT EXISTS clip_selections (
    token VARCHAR(64) PRIMARY KEY,
    task_id VARCHAR(36) NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    digest VARCHAR(64) NOT NULL,
    clip_ids VARCHAR(36)[] NOT NULL CHECK (cardinality(clip_ids) > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (task_id, digest)
);
SET LOCAL lock_timeout = DEFAULT;

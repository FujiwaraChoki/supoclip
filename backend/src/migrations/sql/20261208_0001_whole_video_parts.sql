-- Clip a whole long video in parts (docs/whole-video-parts.md).
--
-- A video over the plan's per-video limit can be clipped whole: part 1 is created at
-- once, and the cron step that follows live streams (advance_live_sessions) adds the
-- other parts. Such a session is a live_sessions row with kind = 'recording'.
-- Undo: ALTER TABLE live_sessions DROP COLUMN kind, DROP COLUMN recording_seconds,
--       DROP COLUMN part_seconds; DELETE FROM feature_flags WHERE key = 'whole_video_parts';

ALTER TABLE live_sessions
    ADD COLUMN IF NOT EXISTS kind VARCHAR(16) NOT NULL DEFAULT 'live'
        CHECK (kind IN ('live', 'recording')),
    -- kind = 'recording': the finished video's length and the planned part length.
    ADD COLUMN IF NOT EXISTS recording_seconds DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS part_seconds DOUBLE PRECISION;

-- Off on web and iOS until it has run on real streams; admins bypass it.
INSERT INTO feature_flags (key, description, web_enabled, ios_enabled, admins_bypass)
VALUES (
    'whole_video_parts',
    'Creator plan: clip a video longer than the per-video limit whole, as parts of about an hour each.',
    false,
    false,
    true
)
ON CONFLICT (key) DO NOTHING;

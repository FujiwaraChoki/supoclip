-- Clip a whole long upload in parts (docs/whole-video-parts.md).
--
-- A recording session (live_sessions, kind = 'recording') may now cut an uploaded file:
-- platform = 'upload', recording_url = its upload:// reference.
-- Undo: DELETE FROM live_sessions WHERE platform = 'upload'; then restore the check below without 'upload'.

ALTER TABLE live_sessions DROP CONSTRAINT IF EXISTS live_sessions_platform_check;
ALTER TABLE live_sessions ADD CONSTRAINT live_sessions_platform_check
    CHECK (platform IN ('youtube', 'twitch', 'kick', 'upload'));

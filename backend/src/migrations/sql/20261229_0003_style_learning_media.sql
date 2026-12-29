-- A learning clip's file goes with its row, however the row goes: taken out, the run discarded, or the account or
-- the team deleted. The path is handed to the deletion outbox in the same transaction.
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

CREATE OR REPLACE FUNCTION queue_style_learning_media() RETURNS trigger
LANGUAGE plpgsql AS $media$
BEGIN
    INSERT INTO media_deletions (file_path) VALUES (OLD.reference) ON CONFLICT (file_path) DO NOTHING;
    RETURN NULL;
END;
$media$;
DROP TRIGGER IF EXISTS style_learning_clip_media ON style_learning_clips;
CREATE TRIGGER style_learning_clip_media
AFTER DELETE ON style_learning_clips
FOR EACH ROW WHEN (OLD.reference IS NOT NULL) EXECUTE FUNCTION queue_style_learning_media();

SET LOCAL lock_timeout = DEFAULT;
SET LOCAL statement_timeout = DEFAULT

-- Whose render jobs go to the canary worker (docs/render-worker.md). Admins first; does nothing until CANARY_QUEUE is set.
-- Undo: DELETE FROM feature_flags WHERE key = 'canary_worker';
INSERT INTO feature_flags (key, description, web_enabled, ios_enabled, admins_bypass)
VALUES (
    'canary_worker',
    'Render these accounts'' clips on the canary worker while one is running (needs CANARY_QUEUE). The web switch covers every client.',
    false,
    false,
    true
)
ON CONFLICT (key) DO NOTHING;

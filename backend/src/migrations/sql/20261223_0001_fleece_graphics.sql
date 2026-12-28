-- Animated graphics drawn by Fleece on clips with dynamic edits (docs/dynamic-edits.md, "Animated graphics").
--
-- The choice itself is a key of tasks.edit_style, so only the flag is new.
-- Off on web and iOS until it has run on real clips; admins bypass it.
-- Undo: DELETE FROM feature_flags WHERE key = 'fleece';
INSERT INTO feature_flags (key, description, web_enabled, ios_enabled, admins_bypass)
VALUES (
    'fleece',
    'Animated graphics, titles and captions on clips with dynamic edits. The workers need an image with Fleece in it.',
    false,
    false,
    true
)
ON CONFLICT (key) DO NOTHING;

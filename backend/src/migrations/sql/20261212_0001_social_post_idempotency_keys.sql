-- Idempotency keys that resolved to a post made by another request.
--
-- A publish request's key picks its post id, so a replay finds that post by
-- primary key. When the key's request was answered with an identical post made
-- moments earlier (the duplicate window), no row carries that key: this table
-- remembers which post it got, so replaying it later returns the same post.
-- Undo: DROP TABLE social_post_idempotency_keys;

CREATE TABLE IF NOT EXISTS social_post_idempotency_keys (
    -- The post id the key would have created (uuid5 of user and key).
    key_id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    post_id VARCHAR(36) NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_social_post_idempotency_keys_post_id
    ON social_post_idempotency_keys (post_id);

-- YouTube API data retention (docs/youtube-data-retention.md).
--
-- social_accounts.last_refreshed_at: when the channel profile was last read from YouTube.
-- *.api_data_purged_at: when YouTube API data was deleted from the row (disconnect, revoked
-- grant, deleted video, or not refreshed within 30 days). The row keeps only our own fields.
-- No data is changed here; the retention job does that.
-- Undo: DROP INDEX IF EXISTS idx_social_post_metrics_captured_at;
--       ALTER TABLE social_posts DROP COLUMN IF EXISTS api_data_purged_at;
--       ALTER TABLE social_accounts DROP COLUMN IF EXISTS api_data_purged_at;
--       ALTER TABLE social_accounts DROP COLUMN IF EXISTS last_refreshed_at;
--       DELETE FROM schema_migrations WHERE version = '20261204_0001_youtube_data_retention.sql';
ALTER TABLE social_accounts ADD COLUMN IF NOT EXISTS last_refreshed_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE social_accounts ADD COLUMN IF NOT EXISTS api_data_purged_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE social_posts ADD COLUMN IF NOT EXISTS api_data_purged_at TIMESTAMP WITH TIME ZONE;
-- The retention job deletes metric snapshots by age.
CREATE INDEX IF NOT EXISTS idx_social_post_metrics_captured_at ON social_post_metrics (captured_at);

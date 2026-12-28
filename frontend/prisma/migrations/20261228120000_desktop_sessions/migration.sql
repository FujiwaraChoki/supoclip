-- Computers signed in to the desktop app through its own OAuth client
-- (api/routes/desktop_oauth.py). Only hashes of the tokens are stored; signing out deletes the row.
CREATE TABLE IF NOT EXISTS desktop_sessions (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device VARCHAR(40) NOT NULL,
    access_hash VARCHAR(64) NOT NULL UNIQUE,
    access_expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    refresh_hash VARCHAR(64) NOT NULL UNIQUE,
    -- The refresh token before the current one: seeing it again means it was copied.
    previous_refresh_hash VARCHAR(64),
    refreshed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_used_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_desktop_sessions_user_id ON desktop_sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_desktop_sessions_previous_refresh_hash ON desktop_sessions (previous_refresh_hash);

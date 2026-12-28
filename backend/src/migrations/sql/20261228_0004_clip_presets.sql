-- Reusable clip presets and the show logos they put on clips. The logo's pixels live in the
-- database: they are small, every render worker can reach them, and they go with their account.
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

CREATE TABLE IF NOT EXISTS brand_logos (
    id VARCHAR(36) PRIMARY KEY,
    -- The workspace that owns it: exactly one of the two.
    user_id VARCHAR(36) REFERENCES users(id) ON DELETE CASCADE,
    team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE,
    sha256 VARCHAR(64) NOT NULL,
    width INTEGER NOT NULL CHECK (width BETWEEN 1 AND 2048),
    height INTEGER NOT NULL CHECK (height BETWEEN 1 AND 2048),
    data BYTEA NOT NULL CHECK (octet_length(data) <= 6291456),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT brand_logos_owner_check CHECK ((user_id IS NULL) <> (team_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_brand_logos_user_sha ON brand_logos (user_id, sha256) WHERE user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_brand_logos_team_sha ON brand_logos (team_id, sha256) WHERE team_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS clip_presets (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) REFERENCES users(id) ON DELETE CASCADE,
    team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    -- The create-task fields it fills in, as the API spells them.
    settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- {id, x, y, size, opacity, enabled}. NULL = no logo.
    logo JSONB,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT clip_presets_owner_check CHECK ((user_id IS NULL) <> (team_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_clip_presets_user_name ON clip_presets (user_id, lower(name)) WHERE user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_clip_presets_team_name ON clip_presets (team_id, lower(name)) WHERE team_id IS NOT NULL;

-- A clip whose logo was changed or switched off in the studio. NULL = the project's logo.
ALTER TABLE generated_clips ADD COLUMN IF NOT EXISTS logo JSONB;

SET LOCAL lock_timeout = DEFAULT;
SET LOCAL statement_timeout = DEFAULT

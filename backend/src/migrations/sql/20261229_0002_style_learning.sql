-- Learn from your clips (docs/learn-from-clips.md): a run, its clips, the styles found and the agent's keys.
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

CREATE TABLE IF NOT EXISTS style_learning_runs (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    -- The workspace its presets are saved to. NULL = the person's own.
    team_id VARCHAR(36) REFERENCES teams(id) ON DELETE CASCADE,
    status VARCHAR(20) NOT NULL DEFAULT 'adding'
        CHECK (status IN ('adding', 'learning', 'ready', 'failed', 'saved', 'cancelled')),
    locale VARCHAR(10) NOT NULL DEFAULT 'en',
    -- What the person told their agent about their clips.
    agent_notes TEXT NOT NULL DEFAULT '' CHECK (char_length(agent_notes) <= 4000),
    agent_done BOOLEAN NOT NULL DEFAULT false,
    error_code VARCHAR(50),
    attempts INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    -- Written while a worker is on it. An old one means the worker is gone.
    heartbeat_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    emailed_at TIMESTAMPTZ,
    -- When the uploaded clips go. The styles and presets stay.
    media_expires_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP + INTERVAL '30 days',
    media_deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- One run at a time: the page and the sidebar always mean the same one.
CREATE UNIQUE INDEX IF NOT EXISTS uq_style_learning_runs_open
    ON style_learning_runs (user_id) WHERE status IN ('adding', 'learning', 'ready', 'failed');
CREATE INDEX IF NOT EXISTS style_learning_runs_working_idx
    ON style_learning_runs (heartbeat_at) WHERE status = 'learning';
CREATE INDEX IF NOT EXISTS style_learning_runs_media_idx
    ON style_learning_runs (media_expires_at) WHERE media_deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS learned_styles (
    id VARCHAR(36) PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL REFERENCES style_learning_runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name VARCHAR(80) NOT NULL,
    -- As clip_presets.settings, with the look in edit_style.look.
    settings JSONB NOT NULL,
    -- As clip_presets.logo: the show's logo somebody added before saving.
    logo JSONB,
    -- What these clips do that a preset can't, in the run's language.
    limits JSONB NOT NULL DEFAULT '[]'::jsonb,
    kept BOOLEAN NOT NULL DEFAULT true,
    preset_id VARCHAR(36) REFERENCES clip_presets(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (run_id, position)
);

CREATE TABLE IF NOT EXISTS style_learning_clips (
    id VARCHAR(36) PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL REFERENCES style_learning_runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    filename VARCHAR(200) NOT NULL,
    added_by VARCHAR(10) NOT NULL DEFAULT 'person' CHECK (added_by IN ('person', 'agent')),
    sha256 VARCHAR(64) NOT NULL,
    -- s3:// reference, or a path under TEMP_DIR with local storage. NULL once deleted.
    reference TEXT,
    size_bytes BIGINT NOT NULL,
    duration_seconds DOUBLE PRECISION NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    poster BYTEA CHECK (octet_length(poster) <= 262144),
    status VARCHAR(10) NOT NULL DEFAULT 'added' CHECK (status IN ('added', 'looking', 'learned', 'failed')),
    -- The sentence shown while learning, its mood and the group the clip was put in then.
    note VARCHAR(200),
    mood VARCHAR(10) CHECK (mood IN ('look', 'found', 'odd')),
    group_index INTEGER,
    -- What was measured and seen. Kept so a restarted job does not pay for a clip twice.
    observation JSONB,
    style_id VARCHAR(36) REFERENCES learned_styles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (run_id, sha256)
);
CREATE INDEX IF NOT EXISTS style_learning_clips_run_idx ON style_learning_clips (run_id, position);

-- Keys for a person's own AI agent. They can add clips and notes to one run and nothing else.
CREATE TABLE IF NOT EXISTS style_learning_keys (
    key_hash VARCHAR(64) PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL REFERENCES style_learning_runs(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL,
    last_used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS style_learning_keys_run_idx ON style_learning_keys (run_id);

INSERT INTO feature_flags (key, description, web_enabled, ios_enabled, admins_bypass)
VALUES ('learn_from_clips', 'Learn from your clips: presets made from clips somebody already has. Only for accounts that also have Fleece.', false, false, true)
ON CONFLICT (key) DO NOTHING;

SET LOCAL lock_timeout = DEFAULT;
SET LOCAL statement_timeout = DEFAULT

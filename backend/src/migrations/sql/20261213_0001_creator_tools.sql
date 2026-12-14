-- Personal workspaces only. Keep the monthly meter when a channel is removed.
CREATE TABLE IF NOT EXISTS creator_preferences (
    user_id varchar(36) PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    reminders_since timestamptz,
    channel varchar(24),
    automatic boolean NOT NULL DEFAULT false,
    budget integer NOT NULL DEFAULT 60 CHECK (budget BETWEEN 1 AND 10000),
    clip_limit integer NOT NULL DEFAULT 3 CHECK (clip_limit BETWEEN 1 AND 10),
    style jsonb NOT NULL DEFAULT '{}',
    following_since timestamptz,
    next_poll timestamptz,
    feed_error boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS creator_due ON creator_preferences(next_poll) WHERE channel IS NOT NULL;

CREATE TABLE IF NOT EXISTS creator_uploads (
    id varchar(36) PRIMARY KEY,
    user_id varchar(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    video varchar(11) NOT NULL,
    title text NOT NULL,
    discovered_at timestamptz NOT NULL DEFAULT now(),
    state text NOT NULL CHECK (state IN ('review','auto','skipped','created')),
    task_id varchar(36),
    minutes integer,
    charged_at timestamptz,
    UNIQUE (user_id, video)
);
CREATE INDEX IF NOT EXISTS creator_spending ON creator_uploads(user_id, charged_at);
CREATE TABLE IF NOT EXISTS creator_reminders (
    user_id varchar(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    step integer NOT NULL,
    claimed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, step)
);
CREATE TABLE IF NOT EXISTS creator_actions (
    user_id varchar(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id varchar(36) NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    action text NOT NULL CHECK (action IN ('download','discard')),
    PRIMARY KEY (user_id, task_id, action)
);

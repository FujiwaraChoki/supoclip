-- The agent is the Chat tab, not a home screen (docs/creator-agent.md). Only the flag's description changes;
-- users.home_mode stays as it is, to tell the people who had the agent as home where it went.
UPDATE feature_flags
SET description = 'The Chat tab for Creator plans: an agent that makes, edits, schedules and publishes clips. Off hides the tab for everyone.'
WHERE key = 'creator_agent';

# Creator agent and posting calendar

The agent, in the **Chat** tab (`/agent`), lets a Creator-plan user (Pro accounts get a few free messages) say what they want ("clip this and post the best three this
week", "tighten clip 2", "how are my clips doing?") and have it done. The posting calendar shows every
scheduled, publishing, published and failed post on one month or week grid.

## Who gets it

- **Hosted, full access:** Creator (`scale`) and Team plans while paid (the plans that may schedule posts), plus
  admins. Checked on every message, not only when home loads (`agent/access.py`).
- **Pro trial:** paid Pro accounts get `AGENT_TRIAL_MESSAGES` (default 5) messages they start, counted over the
  account's lifetime (`agent_runs` with `trigger = 'user'`). Follow-ups never count, and approving an action on
  the last free turn still works. After that, `reason` is `trial_used` and sending answers 402
  `AGENT_TRIAL_USED`.
- **Free, or Pro after the trial:** no turns (`reason: plan` or `trial_used`, 402 `AGENT_PLAN` / `AGENT_TRIAL_USED`).
  Someone with chats from before keeps the tab: old chats stay readable, the composer is disabled and offers Creator
  (the upgrade dialog's `agent` reason). Free accounts that never used it don't see the tab at all.
- **Self-hosted:** everyone (monetization off).
- **Feature flag `creator_agent`:** seeded on for web, off for iOS. Off hides the tab for everyone, and `/agent` goes to the create screen.
- **Needs** `ANTHROPIC_API_KEY` (env or the admin runtime settings). `AGENT_MODEL` (default `claude-sonnet-5-5`),
  `AGENT_DAILY_TURN_LIMIT` (default 150 person-started turns per rolling 24 hours).

`GET /agent/status` returns `available`, `reason`, `access` (`full` | `trial`), `trial` (`{limit, used}`),
`plan`, `has_chats` (in this workspace), `chat_opened` and `chat_move`.

## The Chat tab

Home is the create form for everyone. The agent has its own place: `/agent` lists chats and starts new ones,
`/agent/{id}` is one chat. Chat is in the sidebar, the ⌘K palette, and on phones in the header (the tab bar is full).
`chatVisible` in `frontend/src/lib/agent.ts` decides who sees it. Settings → Chat shows what the agent remembers.

### Telling people where the agent went

Until December 2026 the agent was a home screen people could choose (`users.home_mode`, which nothing writes anymore).
People who had it there, or who have chats, are shown the way:

1. **Once, on the create screen** (`components/agent/chat-moved.tsx`): Agent appears in the middle of the page, where it
   used to be, travels to Chat in the navigation, and a card there says what changed and lists their latest two chats.
   With reduced motion only the card shows. It waits while they're making a clip, closes when they start, and counts as
   that day's feature tour.
2. **Then a quiet line** under the composer ("Looking for your agent? It's in Chat now") until they open Chat.

`chat_move` in the status says which: `new`, `seen` or `null`. It comes from two rows in `user_feature_tours`:
`chat-moved` (the card was shown, and how it ended) and `chat-opened` (written the first time someone opens Chat, so
people who find it themselves, and everyone who starts using the agent later, are never told). `/?mode=agent`, the old
address, goes to Chat.

## How a turn runs

```
browser ── POST /agent/conversations/{id}/messages ──▶ API: append user turn, create agent_runs row
                                                         └─ asyncio task in the API process (agent/runtime.py)
                                                              Claude Sonnet 5.5, streamed (agent/loop.py)
                                                              tools call the API in-process as the user
browser ◀── SSE /agent/conversations/{id}/events ──── Redis stream agent:conversation:{id}:events
```

- **Tools are API calls.** `agent/api_client.py` calls SupoClip's own routes through `httpx.ASGITransport`,
  signed like the web app. Billing, plan limits, feature flags, team scopes and validation all apply; the agent
  can't do anything the person couldn't. Only `find_clips`, the create defaults and the memory notes read or
  write SQL directly, scoped the same way as the task list.
- **Transcript:** `agent_messages` is append-only and stores every content block as Claude returned it
  (thinking and fallback blocks included) because the next request must send them back unchanged. `display`
  holds what the page shows (the person's own words, each tool's card). Varying context (time and timezone,
  first name, remembered notes, attachments) goes into a `<context>` block at the start of each user turn so the
  system prompt and tools stay cached.
- **Requests:** adaptive thinking, effort `medium`, top-level `cache_control`, and server-side refusal fallback
  (`server-side-fallback-2026-07-01`, `fallbacks: "default"`). Text Claude writes between tool calls arrives as
  hidden progress notes, so `show_options` doesn't end the turn: the agent writes its reply after it and the
  page puts the options under the reply.
- **Approvals:** `publish_now` and `delete_project` stop the turn (`awaiting_approval`, `agent_runs.pending`)
  until the person approves or declines in the chat. Sending a new message instead declines them.
- **One turn per chat** (`create_run` refuses while one is open). A heartbeat every 15 s keeps a turn alive; a
  turn silent for 90 s (API restart) is marked `interrupted` by the poller. Stop cancels it from any process.

## Closing the tab

A turn runs on the server (an asyncio task in the API, tracked by `agent_runs` with a heartbeat), not in the
browser, so closing the tab changes nothing: tools keep running, background studio edits and follow-ups are
`agent_jobs` stepped by the poller, and everything said is saved to `agent_messages` as it happens.
Reopening a chat loads the transcript and listens to the conversation's Redis stream from where it left off.
A reply being written at that moment is kept in Redis (`agent:conversation:{id}:partial`, with the stream id it
reached) and returned as `partial` by `GET /agent/conversations/{id}`, so the chat shows it and continues live
from exactly that event. If the API process itself stops mid-turn, the run is marked interrupted within 90
seconds and the next message continues with what was saved.

## Attachments

The composer takes files from the attach button, paste (screenshots straight from the clipboard) and
drag-and-drop anywhere on the page (a full-page drop target appears). Up to six per message.

- **Videos** upload to storage first (`upload://…`) and are listed in the context block, so the agent can
  start a project from them.
- **Images** are shrunk in the browser (longest side 1,600 px) and sent as image blocks; Claude sees them.
- **PDFs** (up to 10 MB) and **text files** (`.txt`, `.md`, `.csv`, `.srt`, `.json`…, up to 500 KB) are sent
  as document blocks.

They travel inside the message (at most 18 MB inline) and are stored with it in `agent_messages`, because
the next request must send the transcript back unchanged. The chat shows only names, sizes and a small image
preview. Validation and the block shapes: `agent/attachments.py`; browser side: `lib/agent-attachments.ts`.

## Background work (`agent_jobs`)

Stepped by a poller in every API process, claimed with `FOR UPDATE SKIP LOCKED`:

- **`clip_edit`:** prepare the studio session if needed → `POST .../editor/ai` with the instruction → save the
  edited draft (revision compare-and-swap; a conflict redoes it on the newer draft) → optionally render an
  export → done. The result is a studio draft plus a download. It does **not** replace the generated clip that
  publishing uses; `trim_clip` and `restyle_project` do. AI edits count against the AI edit allowance.
- **`followup`:** waits for a project to finish, then wakes the agent in the chat with a notice
  ("when it's done, schedule the best clip tomorrow at 6pm"). Expires after 12 hours.

## Generative UI

`show_options` renders tappable UI: `chips` (quick replies), `cards` (icon, label, description, recommended;
workflow icons draw the workflow picker's glyphs), `clips` (real thumbnails), `slots` (posting times). A tap
sends the option's `reply` as the person's next message. Other tools return cards too: clip strips, project
progress, calendar agendas, posts, studio edits with live steps, performance. Shapes live in `agent/tools.py`
and `frontend/src/lib/agent.ts`.

## Agent, the character

Agent (just "Agent", no persona name) is a small dark pebble with a face (`components/agent/agent-mark.tsx`).
Its outline slowly shifts as if breathing. It blinks every few seconds and glances around when idle, leans in
and looks down while you type (`listening`), and a thought bubble with three dots pops up above its head while a
turn runs (`thinking`); then an eyebrow comes in, its mouth goes wavy, and it ponders through three poses
(one brow up, a frown, the other brow) every 1.6 s. Every change of mood squashes and settles the body and
squints the eyes into their new shape; mouths are all two-curve paths so they morph into each other. It hops with smiling eyes when a turn finishes (`happy`) and shows flat eyes on an error
(`sad`). The big Agent on the Chat page follows the pointer. Sizes are in `em`, so
one font size scales the body and its bubble; reduced motion keeps it still.

## Posting calendar

`/calendar` (in the nav when social publishing is on): month and week grids, platform filter, mobile agenda,
drag a scheduled post to another day to move it, a side sheet to change its time or caption, cancel or retry.
Backed by `GET /social/posts?starts_at=&ends_at=` (at most 100 days, calendar order) and
`PATCH /social/posts/{id}` (scheduled posts only; time, title, caption, hashtags; conditional on
`status = 'scheduled'` so the dispatcher's claim wins cleanly). "Plan with the agent" starts a chat that fills
the gaps.

## Data

`agent_conversations`, `agent_messages`, `agent_runs`, `agent_jobs`, `agent_memories`
(`backend/src/migrations/sql/20261123_0001_creator_agent.sql`). Conversations are private to the person who
started them, also in a team workspace, and listed per workspace. Memories are short notes the agent keeps
only when asked; Settings shows and deletes them.

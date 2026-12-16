# API Reference

This is a practical reference for the API surface used by SupoClip. It combines the frontend proxy routes and the backend routes they rely on.

For exact schemas and interactive testing, also use FastAPI docs at `http://localhost:8000/docs`.

## Authenticating with API keys

Agents and scripts authenticate with a personal API key. Create one in the app under **Agents & API** (`/settings/api-keys`); the plaintext `sk_...` key is shown exactly once, and only its SHA-256 hash is stored.

Creating a key requires a verified email address. Use **Send verification email**
on that page, follow the one-hour link, then refresh your verification status.
The backend returns `403` before minting a key or sending its notification if
the database user is unverified. Existing keys, listing, revocation and ordinary
sign-in continue to work. Self-hosted installations also need SES configured to
deliver verification links; existing users are not automatically marked verified.

Send it to the backend (hosted: `https://api.supoclip.com`, self-hosted: your backend URL) with either header:

```bash
curl https://api.supoclip.com/tasks/ \
  -H "Authorization: Bearer sk_..."

curl https://api.supoclip.com/tasks/ \
  -H "x-api-key: sk_..."
```

API keys authenticate `/tasks/*`, `/fonts` and `/upload`. Revoking a key in the app takes effect immediately. For AI agents (Claude, Cursor and other MCP clients), use the [SupoClip MCP server](../mcp/README.md), which wraps this API. The hosted server is at `https://mcp.supoclip.com/mcp` with the same key as a header:

```bash
claude mcp add --transport http supoclip https://mcp.supoclip.com/mcp --header "Authorization: Bearer sk_..."
```

## API Layers

SupoClip has two relevant layers:

- Frontend API routes in `frontend/src/app/api`
  - These are what the browser usually calls
- Backend FastAPI routes in `backend/src/api/routes`
  - These perform the real work

## Frontend API Routes

These routes generally attach session context and then proxy or orchestrate backend access.

### Authentication

- `GET/POST /api/auth/[...all]`
  - Better Auth handler

### Tasks

- `GET /api/tasks`
  - Fetch current user tasks
- `GET /api/tasks/billing-summary`
  - Fetch billing and usage summary
- `POST /api/tasks/create`
  - Create a task
- `GET|POST|PATCH|DELETE /api/tasks/[...path]`
  - Catch-all proxy for task operations such as clips, exports, resume, cancel, and settings

### Uploads and media

- `POST /api/upload`
  - Upload a source video
- `GET /api/fonts`
  - Fetch available fonts
- `GET /api/fonts/[fontName]`
  - Fetch an individual font file
- `POST /api/fonts/upload`
  - Upload a custom font
- `GET /api/fx/[...path]`
  - Dynamic edits asset manifest and files (sounds, music beds, emoji atlas), streamed from the backend `/fx/assets`

### User preferences and feedback

- `GET/PATCH /api/preferences`
  - Read and update default subtitle styling and clip length preferences (`clipLength`: `auto`, `short`, `medium`, `long`)
- `POST /api/feedback`
  - Submit product feedback

### Billing

- `POST /api/billing/checkout`
  - Open Stripe checkout
- `POST /api/billing/portal`
  - Open Stripe customer portal
- `POST /api/billing/webhook`
  - Stripe webhook receiver

### Social publishing

- `GET /api/social/connect/[provider]`
  - Starts the OAuth handshake and redirects the browser to the platform
- `GET /api/social/callback/[provider]`
  - OAuth redirect target; completes the connection and returns to `/settings/social`
- `GET /api/social/media/[token]`
  - Public, token-gated clip stream used by Instagram to fetch a video
- `GET|POST|DELETE /api/social/[...path]`
  - Authenticated proxy for the backend `/social/*` routes

### Admin

- `GET /admin`
  - Admin dashboard page

## Backend Route Groups

## Task Routes

Source file:

- `backend/src/api/routes/tasks.py`

### Task lifecycle

- `GET /`
  - List tasks
- `POST /`
  - Create task
- `GET /billing/summary`
  - Billing summary for current user
- `GET /workflows`
  - What the current user can make (see [Workflows](#workflows))
- `GET /edit-styles`
  - Whether dynamic edits are on for the caller, and the choices (see [Dynamic edits](#dynamic-edits))
- `GET /{task_id}`
  - Task detail
- `GET /{task_id}/progress`
  - Server-Sent Events progress stream
- `PATCH /{task_id}`
  - Update task metadata
- `DELETE /{task_id}`
  - Delete a task
- `POST /{task_id}/cancel`
  - Cancel an active task
- `POST /{task_id}/resume`
  - Resume a cancelled or errored task

Task creation accepts an optional `clip_length`: `auto` (default, 15–60 seconds),
`short` (15–30), `medium` (30–60), or `long` (60–120). Invalid values return 422
before a task is created or minutes are charged. Example body:

```json
{"source": {"url": "https://www.youtube.com/watch?v=VIDEO_ID"}, "clip_length": "long"}
```

The optional `caption_position` is the vertical center of a caption as a
fraction of frame height, from `0.1` to `0.9`. Set it to `0.5` to center
captions. Omit it for the template's placement.

The preset controls AI selection and the render cap, and is kept for resume and
styling regeneration. Pause and filler removal may shorten the result; a source
shorter than the requested duration can only produce a shorter clip. Existing
clients that omit the field keep Auto behavior. The web app passes the account's
saved default explicitly; API and MCP callers should set their preferred preset.

Deploy the `default_clip_length` user migration (through either migration runner)
before the frontend. Ship the API and worker together so the worker accepts the
new optional job argument. No new environment variables are required.

### Part of a long video

A source longer than the plan's per-video limit is rejected with 422
`VIDEO_TOO_LONG`. The detail always carries `duration_seconds`,
`max_duration_seconds`, `range_allowed: true` and `min_range_seconds`, for
YouTube, Twitch, Kick and uploads alike. A video whose length can't be read
fails with `VIDEO_DURATION_UNAVAILABLE` instead (no range can be picked without
a length).

A stream that is still live is clipped as described under "Live streams"
below. When live clipping is off for the caller, streams that aren't a finished
recording yet get their own 422 before any task or charge, with `message`,
`platform` and `live_status`:

- `SOURCE_IS_LIVE`: the metadata says the stream is on air (`live_status:
  "is_live"`) or hasn't started (`"is_upcoming"`), including a Twitch or Kick VOD
  of a broadcast that is still running. A bare Twitch or Kick channel link (which
  plays the live stream) also gets this code, with `channel` and `videos_url`
  (the channel's past broadcasts).
- `SOURCE_PROCESSING`: a YouTube stream that ended but whose recording YouTube
  is still processing (`live_status: "post_live"`) and has no length yet. Once
  it has one it is clipped like any video (through its DVR, see
  `docs/live-clipping.md`).

With live clipping on, a live YouTube video and a Twitch or Kick VOD that is
still recording answer `LIVE_STREAM_DETECTED` instead (the VOD through its
channel). A stream that hasn't started, or isn't live after all, keeps the codes
above.

#### Checking a link first

`POST /tasks/source-check` with `{"url": "..."}` measures a YouTube, Twitch or
Kick link without creating or charging anything, so a client can offer a part,
a bigger plan or the live options before the user submits. Same authentication
as `POST /tasks/` (session headers, API key, iOS); the `live_clipping` flag is
read for the caller's platform (`x-supoclip-client`). Uploads aren't checked
here; measure the file on the device.

**200**: the link is a finished video.

```json
{"source_type": "youtube", "title": "...", "duration_seconds": 10020.0,
 "max_duration_seconds": 7200, "fits": false, "min_range_seconds": 60}
```

| Field | Meaning |
| --- | --- |
| `source_type` | `youtube`, `twitch` or `kick` |
| `title` | Video title, or `null` |
| `duration_seconds` | The whole video's length |
| `max_duration_seconds` | The caller's per-video limit; `null` when there is none (self-hosted) |
| `fits` | `true` when the plan takes the whole video. When `false`, offer a part (`source.start_seconds`/`end_seconds`, at most `max_duration_seconds` and at least `min_range_seconds` long) or a plan whose limit covers `duration_seconds` |
| `min_range_seconds` | Shortest part that can be picked |

**Errors**: the same codes task creation answers, before anything is charged:

| Status / `detail.code` | When |
| --- | --- |
| 422 `LIVE_STREAM_DETECTED` | Live clipping is on for the caller and the link is live: a channel page, a YouTube `/live` page, a live YouTube video, or a Twitch/Kick VOD still recording (offered through its channel). Same detail as task creation (`live`, `can_clip_live`, `max_window_seconds`, `default_window_seconds`, `follow_interval_seconds`); `can_clip_live: false` is the place to offer Creator. |
| 422 `SOURCE_IS_LIVE` | Live clipping is off, or the stream hasn't started (`live_status: "is_upcoming"`). A channel link also carries `channel` and `videos_url` (its past broadcasts). |
| 422 `SOURCE_PROCESSING` | A YouTube recording still processing, with no length yet. |
| 422 `STREAM_NOT_LIVE`, `LIVE_NO_RECORDING`, `LIVE_TOO_SHORT`, `LIVE_PLATFORM_UNAVAILABLE`; 503 `LIVE_UNAVAILABLE` | Live clipping on, but the live link can't be clipped (`docs/live-clipping.md`). |
| 422 `VIDEO_DURATION_UNAVAILABLE`, `VIDEO_UNAVAILABLE`, `YOUTUBE_GEO_RESTRICTED`, `YOUTUBE_AGE_RESTRICTED` | As for task creation. |
| 503 `VIDEO_METADATA_UNAVAILABLE` / `VIDEO_METADATA_TIMEOUT` | The platform didn't answer; treat as "unknown" and let Generate check again. |
| 429 `TOO_MANY_SOURCE_CHECKS` | About 30 new links a minute per account. Skip the check; Generate still works. |

Every refusal carries a user-facing `message`. Lengths of finished videos are
cached for 10 minutes per link (the plan fields are read per call, so the same
link answers `fits: true` right after an upgrade). Creating the task checks
everything again.

**Plan limits**: `GET /tasks/billing/summary` also carries
`plan_max_duration_seconds`, each paid plan's per-video limit in seconds
(`{"pro": 7200, "scale": 10800}`), so an upgrade offer can say whether the next
plan takes the whole video. Absent on self-hosted installs; treat it as optional.

**Compatibility with existing clients**: everything above is additive (a new
route, a new summary field, new codes). `VIDEO_TOO_LONG` and
`VIDEO_DURATION_UNAVAILABLE` keep their fields. Codes a client doesn't know
should be shown by their `message`. One change: with live clipping off, a Twitch
or Kick channel link used to get a plain-string `detail`; it is now an object
(`SOURCE_IS_LIVE`) whose `message` explains it. The 402 `LIVE_REQUIRES_CREATOR`
and `LIVE_STREAM_DETECTED` contracts are unchanged from live clipping. The
prorated price on the web (`/api/billing/upgrade-preview`) is Stripe-only; App
Store subscribers see Apple's own price sheet.

Pick one part with `source.start_seconds` and `source.end_seconds` (seconds into
the video). Either may be left out: start defaults to 0, end to the video's end.

```json
{"source": {"url": "https://www.twitch.tv/videos/123", "start_seconds": 3600, "end_seconds": 10800}}
```

- Checked on the server once the real duration is known: `0 <= start < end <=
  duration` (an end up to 2 s past the probed length is clamped), at least
  `min_range_seconds` (60) long, and at most the plan's per-video limit. The
  start is rounded to a whole second. Otherwise 422 `INVALID_SOURCE_RANGE` with
  `message`, `duration_seconds`, `max_duration_seconds` and `min_range_seconds`,
  before any task or charge.
- Highlights only (any `instructions` are fine). Another `workflow` with a range
  is a 422 `INVALID_SOURCE_RANGE`.
- Minutes charged (`source_duration_seconds`) are the part's length; a failed
  task refunds the same amount and a resume charges it again.
- A range that covers the whole video is treated as no range.
- `GET /tasks/{id}` returns `source_start_seconds` and `source_end_seconds`
  (both `null` for a whole video). Clip `start_time`/`end_time` stay on the
  full video's timeline, so a clip 1:02:10 into a stream reads `62:10`; links
  into the source need no offset.
- Only the part is downloaded where the source allows it (see
  `docs/youtube-download.md`), transcribed and analysed. Each part has its own
  transcript cache entry; the whole video's cache keys are unchanged.

### Live streams (Creator plan)

With the `live_clipping` feature flag on, a stream that is live right now can be
clipped while it lasts (design: `docs/live-clipping.md`). Live links: a Twitch or
Kick channel (`twitch.tv/<channel>`, `kick.com/<channel>`), a YouTube channel's
`/live` page, or a YouTube video that is live.

- Without `source.live`, a live link is refused with 422 `LIVE_STREAM_DETECTED`:
  `live` (`platform`, `channel`, `title`, `elapsed_seconds`, `started_at`),
  `can_clip_live`, `max_window_seconds`, `default_window_seconds` and
  `follow_interval_seconds`. Nothing is charged.
- `source.live` clips the newest part:

  ```json
  {"source": {"url": "https://www.twitch.tv/somestreamer", "live": {"window_seconds": 1800, "follow": false}}}
  ```

  `window_seconds` is 60–21600 (capped at the plan's per-video limit), `true`
  means the default 30 minutes. It can't be combined with `start_seconds` /
  `end_seconds`. The response adds `live` (the stream and the part's
  `start_seconds`/`end_seconds` on its recording). Without Creator or Team: 402
  `LIVE_REQUIRES_CREATOR`. Other refusals: `STREAM_NOT_LIVE`, `LIVE_NO_RECORDING`,
  `LIVE_TOO_SHORT`, `LIVE_PLATFORM_UNAVAILABLE` (422) and `LIVE_UNAVAILABLE` (503).
- `"follow": true` also keeps clipping: a new task every 30 minutes while the
  stream is live and one after it ends, each billed for its new minutes. The
  response adds `live_session_id`. Following a stream that is already followed
  returns that session (`already_following: true`) and its latest task.
- `GET /tasks/{id}` of a live part returns `live` (`platform`, `channel`,
  `session_id`, `part_number`, ...) and, for a followed stream, `live_session`
  with every part so far.
- `GET /live-sessions/` lists the workspace's sessions; `GET /live-sessions/{id}`
  returns one with its `parts` (`task_id`, `start_seconds`, `end_seconds`,
  `task_status`, `clips_count`); `POST /live-sessions/{id}/stop` stops adding
  parts (parts already made keep their clips). `status` is `active`, `ended`,
  `stopped` or `failed`, with a `stop_reason` (`user`, `ended`, `minutes`,
  `max_hours`, `plan`, `errors`, `error`, `disabled`).

### Workflows

A task makes one of five things. Omit `workflow` (or send `"highlights"`) for
the original behavior: without instructions, highlights are selected and
rendered exactly as before workflows existed.

| `workflow` | Makes | `clip_length` means |
|---|---|---|
| `highlights` | The best standalone clips | Each clip (15–60 s on auto) |
| `series` | Part 1..N of one story, in order, cut on shared boundaries | Each part: auto 45–150 s, short 30–60, medium 45–90, long 90–175 |
| `topic` | Every strong standalone moment about `workflow_options.topic` | Each clip, as for highlights |
| `recap` | One clip covering the main points in order | Total: auto scales with the video (45–120 s), short ~45, medium ~75, long ~120 |
| `trailer` | One short teaser that never reveals the payoff | Total: auto ~30, short ~20, medium ~40, long ~60 |

New optional fields on `POST /tasks/`:

- `workflow`: one of the five ids. Any other value is rejected, never coerced.
- `workflow_options`: an object. `topic` (topic only): what to look for, 2–120
  characters with at least one letter or digit; a single Han, kana or Hangul
  character is a whole word and is accepted. `part_count` (series only):
  `"auto"`, `null` or 2–10. Options that do not apply to the workflow are
  dropped. `workflow_options.instructions` is also accepted.
- `instructions`: free-text editorial guidance for any workflow, highlights
  included, up to 500 characters. It wins over `workflow_options.instructions`
  when both are set.

Topic and instructions are normalized before they are measured or stored: line
breaks unified, control characters, lone surrogates and invisible characters
(soft hyphen, zero-width space, word joiner, BOM, bidi controls) removed,
spaces collapsed. Topics are one line; instructions keep at most one blank line.

```jsonc
{"source": {"url": "https://youtu.be/VIDEO_ID"}, "workflow": "series", "workflow_options": {"part_count": "auto"}, "clip_length": "medium"}
{"source": {"url": "https://youtu.be/VIDEO_ID"}, "workflow": "topic", "workflow_options": {"topic": "pricing"}}
{"source": {"url": "https://youtu.be/VIDEO_ID"}, "workflow": "recap", "clip_length": "short", "instructions": "Focus on the money advice"}
{"source": {"url": "https://youtu.be/VIDEO_ID"}, "workflow": "trailer"}
{"source": {"url": "https://youtu.be/VIDEO_ID"}, "instructions": "Skip the sponsor read"}
```

Rejections happen before a task exists or minutes are charged. `detail` is
`{"code", "message"}` plus the fields listed:

| Status | `code` | When |
|---|---|---|
| 422 | `INVALID_WORKFLOW` | `workflow` is not one of the five ids |
| 422 | `INVALID_WORKFLOW_OPTIONS` | `workflow_options` is not an object |
| 422 | `TOPIC_REQUIRED` | topic workflow without a usable topic (empty, punctuation only, or one non-CJK character) |
| 422 | `TOPIC_TOO_LONG` | topic over 120 characters |
| 422 | `INVALID_PART_COUNT` | series `part_count` other than `"auto"`, `null` or 2–10 |
| 422 | `INSTRUCTIONS_TOO_LONG` | instructions over 500 characters after normalization |
| 403 | `WORKFLOW_NOT_AVAILABLE` | a workflow other than highlights, or instructions, outside the `WORKFLOWS_ACCESS` gate |
| 422 | `SOURCE_TOO_SHORT_FOR_SERIES` | source under 2 minutes; `min_source_seconds`. With an explicit part count that fits fewer than two parts of the chosen length, `min_source_seconds` is what two parts need (225 for long parts) |
| 422 | `TOO_MANY_PARTS` | the explicit part count does not fit; `max_parts` is the most that does |
| 422 | `SOURCE_TOO_SHORT_FOR_RECAP` | source under 3 minutes; `min_source_seconds` |
| 422 | `SOURCE_TOO_SHORT_FOR_TRAILER` | source under 3 minutes; `min_source_seconds` |
| 422 | `SOURCE_TOO_SHORT_FOR_TOPIC` | source under 1 minute; `min_source_seconds` |

`GET /tasks/workflows` reports the gate and limits for the caller:

```json
{"enabled": true,
 "workflows": [
   {"id": "highlights", "available": true, "min_source_seconds": 0},
   {"id": "series", "available": true, "min_source_seconds": 120, "part_count": {"min": 2, "max": 10},
    "lengths": {"auto": [45, 150], "short": [30, 60], "medium": [45, 90], "long": [90, 175]}},
   {"id": "topic", "available": true, "min_source_seconds": 60},
   {"id": "recap", "available": true, "min_source_seconds": 180, "lengths": {"auto": null, "short": 45, "medium": 75, "long": 120}},
   {"id": "trailer", "available": true, "min_source_seconds": 180, "lengths": {"auto": 30, "short": 20, "medium": 40, "long": 60}}],
 "topic_max_chars": 120, "instructions_max_chars": 500}
```

`enabled: false` means only highlights without instructions.

Responses:

- `GET /tasks/{id}` adds `workflow`, `workflow_options` (normalized, including
  `instructions`), `workflow_plan` (the stored plan: title, parts, points,
  beats, topic coverage, notes, and `error` after a workflow failure),
  `source_duration_seconds` and `share_enabled`. `error_code` holds the
  worker code below when a workflow fails.
- Clips (`GET /tasks/{id}`, `GET /tasks/{id}/clips` and the SSE `clip_ready`
  event) add `workflow_role` (`part`, `topic`, `recap`, `trailer`, or null for
  highlights), `part_number` (series) and `workflow_meta` (`{}` for
  highlights; planned ranges plus the part's title, ending and post caption,
  the topic relevance and why, or a recap's points and a trailer's beats with
  their offsets into the clip).
- `GET /tasks/` adds `workflow`, `workflow_title` and `part_count`. Series,
  recap and trailer covers are their first clip.
- Shared results (`GET /tasks/shared/{share_token}`) add `workflow`, a public
  `workflow_plan` (`version`, `workflow`, `title`, `parts[].{part_number,title}`,
  `points[].label`, `beats[].role`, `topic.{query,canonical,coverage,found}`,
  `notes[].{code,params}`) and, per clip, `part_number`, `workflow_role` and
  `workflow_meta.{title, ends_on, points, beats}`. Options, instructions,
  ranges, captions and errors are never shared.

A workflow that cannot produce what it promised fails the task loudly instead
of returning filler. The task ends `error` with no clips (so the minutes are
refunded automatically), `progress_message` explains it in English, and
`error_code` is one of:

| `error_code` | Meaning | Suggested next step |
|---|---|---|
| `topic_not_found` | The topic is only mentioned in passing. `workflow_plan.error.details` has `suggested_topics` and `mentions` (MM:SS) | Retry with a suggested topic, or highlights |
| `source_too_short` | Not enough story for two parts | Highlights |
| `no_story` | No storyline runs long enough for a series | Recap |
| `recap_unsupported` | Not enough distinct points | Highlights |
| `trailer_unbuildable` | Every trailer would give away the ending | Recap |
| `analysis_incomplete` | Part of the long-video analysis failed | Resume |
| `plan_failed` | Planning failed or exceeded `WORKFLOW_PLAN_TIMEOUT_SECONDS` | Resume |
| `render_incomplete` | A required part, recap or trailer failed to render | Resume |
| `transcript_untimed` | The transcript has no timings to cut on | Upload the file instead |

A cancelled series keeps the parts already rendered; resuming re-renders from
the cached plan. Resume needs no extra fields for any workflow: the worker reads
`workflow` and `workflow_options` from the task.

### Dynamic edits

Optional effects on top of any workflow: animated caption styles, sound effects,
music, zooms, transitions, speed ramps and freezes, grades and retention overlays.
What each does: [dynamic-edits.md](dynamic-edits.md). Gated by the `dynamic_edits`
feature flag.

`GET /tasks/edit-styles` (declared before `/{task_id}`; the web reaches it through
the task catch-all proxy):

```json
{
  "enabled": true,
  "intensities": ["off", "subtle", "bold", "max"],
  "defaults": {"sfx": true, "music": true, "music_mood": "auto", "zooms": true, "shake": true,
               "transitions": true, "speed": true, "censor": "bleep_bar", "grade": "auto", "grain": false,
               "progress_bar": false, "loop_ending": false, "wait_for_it": true, "reactions": false},
  "settings": [{"key": "sfx", "type": "bool", "default": true}, "…"],
  "music_moods": ["hype", "chill", "dramatic", "funny", "inspiring", "dark", "aggressive"],
  "grades": ["none", "punchy", "warm", "teal_orange", "noir", "vhs", "dream"],
  "templates": ["emoji_drop", "behind_head", "highlighter_swipe"],
  "reactions_available": false
}
```

`enabled` is the flag evaluated for the caller and platform. Clients show the
choices, and ask `GET /caption-templates?include=fx`, only when it is `true`.

**Create** (`POST /tasks/`) takes an optional `edit_style`. Send it only when
`intensity` is not `off`; keys you leave out take the defaults above:

```json
{"source": {"url": "https://www.youtube.com/watch?v=VIDEO_ID"},
 "caption_template": "highlighter_swipe",
 "edit_style": {"intensity": "bold", "music_mood": "hype", "progress_bar": true}}
```

- `censor`: `off`, `bleep`, `bleep_bar` (bleep and a bar over the mouth) or `bleep_pixelate`.
- An animated `caption_template` with no `edit_style` is "style only": animated captions, nothing else.
- `templates` lists the offered animated styles. The older ids (`marker_circle`, `slam`, `stat_counter`,
  `kinetic_stack`, `decode_glitch`, `face_doodles`) are no longer listed anywhere but stay valid:
  stored tasks and drafts that use them keep rendering with their own look, and the API still accepts them.
- 422 `INVALID_EDIT_STYLE` for unknown keys or values, before any charge.
- 403 `DYNAMIC_EDITS_NOT_AVAILABLE` when the request turns effects on (an active
  intensity or an animated template) and the flag is off for the caller's platform,
  before any charge.
- A source already queued or processing is reused only when its stored `edit_style`
  and template match.
- `GET /tasks/{id}` returns the stored `edit_style` (`null` when off). Clips with
  effects carry `fx_meta: {fx_level, timing, intensity, template}`; other clips omit it.

**Settings** (`POST /tasks/{task_id}/settings`) takes `edit_style` too. Omitted or
`null` keeps the stored style; `{}` or `{"intensity": "off"}` turns it off. An
omitted `caption_template` keeps a stored animated template. Turning effects off,
or leaving them as stored, is always allowed; turning them on needs the flag. With
`apply_to_existing` and any clip with effects (or effects as the new state), the
route stores the settings and answers **202**:

```json
{"status": "queued", "job_id": "3f2c…", "kind": "settings"}
```

The re-render runs as `fx_clip_job` on the video worker. 503 `QUEUE_UNAVAILABLE`
means the settings were saved but the job could not be queued: try again. Trims,
splits, merges and caption edits of clips with effects answer the same 202 shape
(`kind` `trim`, `split`, `merge` or `captions`); classic clips keep the synchronous
answers. A task runs one such job at a time: while one is queued or running, these
routes answer **409** `{"detail": {"code": "CLIP_JOB_IN_PROGRESS", "job_id", "kind",
"message"}}` and change nothing; poll that job, then try again.

`GET /tasks/{task_id}/clip-jobs/{job_id}` (owner only; poll every 2 s):

```json
{"status": "queued|running|done|failed", "kind": "settings", "progress": 0.4,
 "result": {"…": "the body the synchronous route returns, when done"},
 "error": {"code": "WORKER_UNAVAILABLE", "message": "…"}}
```

A job still queued after 15 minutes reports `failed` with `WORKER_UNAVAILABLE`. A running job whose worker stopped sending heartbeats for 2 minutes, or any job older than its
render budget, reports `failed` with `WORKER_STOPPED`; the clip is unchanged and the edit can be retried.
Unknown or foreign jobs are 404; 503 when Redis is unavailable. Records expire
after 24 hours.

Clip studio routes for effects are listed in [editor.md](editor.md#api).

### Clip operations

- `GET /{task_id}/clips`
  - List generated clips
- `PATCH /{task_id}/clips/{clip_id}/review`
  - Send `{"status":"kept"}`, `{"status":"skipped"}` or `{"status":null}` to clear the choice. Only the owner can review completed clips. The private `review_status` persists across edits.
- `GET /{task_id}/clips/zip/preflight` and `GET /{task_id}/clips/zip`
  - Check file availability and then stream the ZIP. Pass the same comma-separated `selection` of clip IDs to both requests to download a subset. An unavailable selection fails instead of downloading the full project.
- `DELETE /{task_id}/clips/{clip_id}`
  - Delete a clip
- `PATCH /{task_id}/clips/{clip_id}`
  - Edit a clip
- `POST /{task_id}/clips/{clip_id}/split`
  - Split a clip
- `POST /{task_id}/clips/merge`
  - Merge clips
- `PATCH /{task_id}/clips/{clip_id}/captions`
  - Update caption text or related settings
- `GET /{task_id}/clip-jobs/{job_id}`
  - State of a background re-render of clips with dynamic edits (see [Dynamic edits](#dynamic-edits))
- `POST /{task_id}/clips/{clip_id}/regenerate`
  - Re-render a clip
- `GET /{task_id}/clips/{clip_id}/export`
  - Export using a platform preset. The response waits until ffmpeg finishes. Older clients, including current iOS builds, keep using this route.
- `POST /{task_id}/clips/{clip_id}/exports`
  - Queue the same preset export and return immediately. Body `{"preset": "tiktok"|"reels"|"shorts"}` or query `preset` (default `tiktok`). Same clip, preset, and source file reuses a queued, running, or succeeded job. A queued job stays queued while it waits behind other work. It is failed if its worker job disappears, or after 60 minutes. A running job is failed when the worker stops heartbeating for 3 minutes.
- `GET /{task_id}/clips/{clip_id}/exports/{export_id}`
  - Job state: `queued`, `running`, `succeeded`, or `failed`, plus `progress`, `error`, and `download_url` when the file is ready.
- `GET /{task_id}/clips/{clip_id}/exports/{export_id}/file`
  - Download a finished export. Redirects to a presigned S3 URL when object storage is on.

The queued export routes need the `clip_exports` table (created when the API process runs its startup migrations) and a worker restarted afterwards so it registers `export_clip_preset`. Ship the worker with the API, then the frontend. The synchronous GET route does not need the new table.

### Create a clip from a passage

These owner-only routes use the original recording's clock and retained footage.
They never request new footage from a video provider or send audio for transcription.

1. `GET /{task_id}/moments` returns `duration`, timed `words` or a plain
   `transcript`, `available` intervals in seconds, length limits and any
   `active` job. Each cut must fit inside one interval. Intervals may
   overlap when they come from separate editing copies. An empty list means
   no retained passage meets the minimum clip length.
2. `POST /{task_id}/moments` accepts `start` and `end` in seconds, plus a
   `request_id` of 8–80 letters, digits, underscores or hyphens. Choose 1–180
   seconds inside one available interval. Reuse the same ID and times when
   retrying. A different selection with the same ID or unavailable footage
   returns 409. Only one creation can be in progress per task (429).
3. Poll `GET /{task_id}/moments/{job_id}` for `status` and `progress`. A
   completed job includes the new `clip_id`. Its Studio session is ready.
   The task detail endpoint returns `active_moment` while a job is running,
   so you can resume polling without downloading the transcript.
   Source times on the clip preserve fractional seconds when needed.

### Studio saves

These routes require the clip owner. The [Studio guide](./editor.md) describes
the difference between a private draft, a saved video and an exported copy.

1. `GET /{task_id}/clips/{clip_id}/editor` returns the editing state, including
   the clip's `basis`, current draft, applied revision and latest `videoSave`.
2. `PATCH /{task_id}/clips/{clip_id}/editor` takes `basis`, `revision` and
   `document`. It saves the private draft and returns its new revision.
3. `POST /{task_id}/clips/{clip_id}/editor/save` takes `basis` and the returned
   `revision`. A 202 response reports an existing or newly queued job, or
   immediate completion if the video already matches. A stale draft returns
   409. A conflicting render returns 429.
4. Poll `GET /{task_id}/clips/{clip_id}/editor/exports/{job_id}` while the
   job is queued or rendering. After completion the regular clip file URL
   serves the saved video. Refresh the clip list for the new `media_version`.
   A failed or cancelled save keeps the previous video available.

Use `GET /{task_id}/clips/{clip_id}/editor/versions` to list up to 50 recent
successful saves for the current editing copy. For newer saves the optional
`summary` includes `duration` in seconds, `opening` from the edited transcript,
`aspect` and `wordsPerLine` (zero for hidden captions). Fetch a snapshot with
`GET /{task_id}/clips/{clip_id}/editor/versions/{revision}`. Check the
`basis` and `mediaVersion` against the current editor state before applying its
`document` to a new draft. Use the current draft revision for the update.
Loading history alone leaves the published video unchanged.

### Restyle captions

`POST /{task_id}/restyle` accepts 1–100 unique `clip_ids` and either
`caption_template` with optional `font_family`, `font_size`, `font_color` and
`caption_position`, or Studio `captions` with optional `placement`. The 202
response separates
`queued` and `skipped` clip IDs. Refresh the clip list for `editor_status`.
Studio edits and drafts are protected, including edits made while rendering.
A failed render keeps the previous video.

### Sharing

- `POST /{task_id}/share`
  - Create or reuse the read-only link for a completed project, including future clips.
- `POST /{task_id}/share/selection`
  - Send `clip_ids` for a fixed selection without scoring notes or a workflow plan. Both share routes return `share_path` and `share_token`. New clips and changes to review choices leave the selection unchanged. Both links follow the latest successful save for each included clip.
- `DELETE /{task_id}/share`
  - Revoke all project and selection links.
- `GET /shared/{share_token}`
  - Public task and clip subset (see [Workflows](#workflows) for the workflow fields)
- `GET /shared/{share_token}/clips/{clip_id}/file`
  - Public clip file

### Task-wide settings and diagnostics

- `POST /{task_id}/settings`
  - Apply project-wide task settings such as fonts, caption template or `edit_style`; may answer 202 (see [Dynamic edits](#dynamic-edits))
- `GET /metrics/performance`
  - View aggregate performance metrics
- `GET /dead-letter/list`
  - Inspect dead-letter items or failed job artifacts

## Media Routes

Source file:

- `backend/src/api/routes/media.py`

### Fonts

- `GET /fonts`
  - List available fonts
- `GET /fonts/{font_name}`
  - Download or stream a font file
- `POST /fonts/upload`
  - Upload a font

### Other media assets

- `GET /transitions`
  - List available transitions
- `GET /caption-templates`
  - Use `?include=studio` to include `studio_style` and `studio_look` for caption previews. Both options can be combined with `?include=fx,studio`.
  - List available subtitle template definitions. `?include=fx` appends the animated styles, each with `fx: true` and `requires` (`["face"]`, `["matte"]` or `[]`); clients ask for them only when `GET /tasks/edit-styles` says `enabled`
- `GET /broll/status`
  - Whether B-roll integration is configured
- `POST /upload`
  - Upload a source video

### Dynamic edits assets

Source file: `backend/src/api/routes/fx.py`. Same auth as fonts.

- `GET /fx/assets`
  - The asset manifest: built-in sounds, music beds and the emoji atlas plus this machine's drop-ins (`custom: true`), with content-addressed URLs and no paths
- `GET /fx/assets/{sha256}.{ext}`
  - One asset, `Cache-Control: public, max-age=31536000, immutable`. Only hashes in the manifest are served

## Admin Routes

Source file:

- `backend/src/api/routes/admin.py`

Routes:

- `GET /health`
  - Verify admin access and backend reachability

## Billing Routes

Source file:

- `backend/src/api/routes/billing.py`

Routes:

- `POST /subscription-email`
  - Send or trigger subscription-related email behavior
  - Events: `subscribed`, `unsubscribed`, `cancellation_scheduled`. Scheduled
    cancellation mail reads the user's current Stripe state and access end date
    from the database, and skips if the cancellation is no longer scheduled.

## Feedback Routes

Source file:

- `backend/src/api/routes/feedback.py`

Routes:

- `POST /feedback`
  - Submit a feedback item, optionally routing it to configured webhook destinations

## Social Publishing Routes

Source files:

- `backend/src/api/routes/social.py`
- `backend/src/services/social_service.py`
- `backend/src/social/` (YouTube, TikTok and Instagram providers)

Connecting and disconnecting accounts requires signed session headers. Posting
and performance routes also accept API keys.

Connections:

- `GET /social/providers`
  - Which platforms are configured on this server, their supported privacy levels and
    `default_privacy_level` (TikTok: `public`/`private`, default `private`)
- `GET /social/connections`
  - The user's connected accounts (never includes tokens)
- `POST /social/connections/{provider}/authorize`
  - Create a CSRF state and return the platform's `authorize_url`
- `POST /social/connections/{provider}/callback`
  - Body `{code, state}`; exchanges the code and stores encrypted tokens
- `DELETE /social/connections/{account_id}`
  - Disconnect an account, cancel its scheduled posts and revoke the grant at the platform
    (best effort; Instagram has no revocation endpoint)
- `DELETE /social/connections`
  - Disconnect every account (called when a user deletes their SupoClip account)

Posts:

- `GET /social/posts?task_id=&clip_id=&status=`
  - List posts with their latest metrics
- `POST /social/posts`
  - Body `{task_id, clip_id, social_account_id, title?, caption?, hashtags?, privacy_level?, scheduled_for?}`.
    Without `scheduled_for` the post is queued immediately; with an ISO timestamp it is scheduled.
- `GET /social/posts/{post_id}`
  - One post including its metrics history
- `POST /social/posts/{post_id}/cancel`
  - Cancel a scheduled or queued post
- `POST /social/posts/{post_id}/retry`
  - Re-queue a failed or cancelled post. An upload the platform already accepted is only
    checked again, never uploaded twice
- `POST /social/posts/{post_id}/refresh-metrics`
  - Pull fresh metrics from the platform now
- `DELETE /social/posts/{post_id}`
  - Remove the post record (the platform post is untouched); not while queued or publishing

Performance loop:

- `GET /social/performance`
  - Views, likes, comments and shares aggregated by hook type, platform and clip length, plus top clips.
    The same aggregation is injected into the AI selection prompt once
    `SOCIAL_PERFORMANCE_MIN_POSTS` posts have metrics.

Public:

- `GET /social/media/{media_token}`
  - Streams a clip for a platform fetch while the token is valid (a few hours around publishing).
    With `MEDIA_STORAGE=s3` it redirects to a presigned URL instead

Post status flow: `scheduled → queued → publishing → published | failed | cancelled`.
A worker claims a queued post atomically before uploading, and always publishes
the clip's current render. Deleting a clip or task cancels its scheduled and
queued posts. The worker runs a cron every minute to promote due scheduled
posts, poll asynchronous publishes and fail posts stuck in `publishing` for two
hours, and hourly to refresh metrics. When the platform may already have the
post (a timeout after the upload was sent, or a lost worker) the post fails with
"Upload outcome unknown" and is never uploaded again automatically.

## Auth and Identity Model

### Browser to frontend

The browser talks to Next.js route handlers on the frontend domain.

### Frontend to backend

Frontend server routes:

- read the Better Auth session
- determine the current user
- attach auth headers or internal credentials
- proxy requests to the FastAPI backend

### Admin access

Admin-only pages and routes rely on the `is_admin` field stored on the user record.

## Streaming Behavior

The progress endpoint uses Server-Sent Events rather than WebSockets.

Important implications:

- The frontend subscribes with `EventSource`
- The response stays open while the task is active
- Redis-backed progress updates can appear live without repeated polling

## Billing and Hosted Mode Notes

Billing-specific endpoints only matter if you are running with:

```env
SELF_HOST=false
```

In self-host mode, you may still see some route files, but the effective product behavior is much simpler.

## Practical Debugging Tips

If a route seems broken:

1. Confirm the frontend proxy route exists.
2. Confirm the backend route exists.
3. Confirm the user session is valid.
4. Confirm the backend auth secret and origin configuration match your environment.
5. Check browser network logs and backend container logs together.

## Related Reading

- [Architecture](./architecture.md)
- [Development](./development.md)
- [Troubleshooting](./troubleshooting.md)

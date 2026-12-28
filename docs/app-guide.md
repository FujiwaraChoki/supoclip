# App Guide

This guide explains the visible parts of SupoClip and the main user flows.

## Product Summary

SupoClip turns long-form videos into short clips. Users can:

- Submit a YouTube, Twitch, or Kick URL
- Upload a video file
- Customize subtitles and styling
- Track processing progress in real time
- Review and edit generated clips
- Download clips for publishing

Depending on configuration, users may also see hosted billing, usage limits, or admin tooling.

## Main Screens

### Home: `/`

The homepage is the main task creation screen.

Core behaviors:

- Accepts a YouTube, Twitch, or Kick URL, or an uploaded file
- Shows the matching source icon for a recognised URL, and a YouTube thumbnail preview when a YouTube URL can be parsed
- Lets users set clip styling defaults before submission
- Starts the job and transitions the user into task tracking

Available creation options on this screen include:

- Source type
  - YouTube, Twitch, or Kick link
  - Upload
- Clip length: Auto (15–60s), Short (15–30s), Medium (30–60s), or Long (1–2 min). The choice is saved to your account as the default for new videos. These are target lengths before removing pauses and filler words.
- Font family
- Font size
- Font color
- Caption template, including the animated styles when dynamic edits are on
- Edit intensity: Off, Subtle, Bold or Max, with switches for sound effects, music,
  zooms, shake, transitions, speed ramps and freezes, swearing, and retention
  overlays (when dynamic edits are on; see [Dynamic edits](#dynamic-edits))
- Include B-roll
- Output format
  - `vertical`
  - `original`
- Subtitle toggle

Additional behavior:

- Loads available fonts from the backend
- Loads caption templates from the backend
- Checks whether B-roll is configured
- Loads the latest task for the signed-in user
- Loads billing summary when monetization is enabled

If landing-only mode is enabled, the homepage can act more like a marketing shell than the full product workspace.

### Task List: `/list`

The task list is the user’s history and control center.

Users can:

- View all tasks
- See status at a glance
- Select multiple tasks
- Cancel active tasks
- Resume errored or cancelled tasks
- Delete tasks in bulk

Status states used across the UI include:

- `queued`
- `processing`
- `completed`
- `error`
- `cancelled`

### Task Detail: `/tasks/[id]`

This is the main post-submission workspace.

When a task is still running:

- The page connects to Server-Sent Events on `GET /tasks/{id}/progress`
- Progress updates appear in real time
- The page refreshes when processing completes

When a task is completed:

- Generated clips are displayed
- Users can preview videos
- Virality scores and reasoning are visible
- Users can edit, split, merge, regenerate, and export clips

Editing actions exposed in the UI map to backend operations:

- Rename or update task metadata
- Delete a clip
- Trim a clip
- Split a clip at a chosen timestamp
- Merge selected clips
- Update captions
- Regenerate a clip
- Apply project-wide style settings to a task
- Export with a platform preset such as TikTok

### Clip Studio: `/tasks/[id]/edit`

The clip studio provides a live canvas preview, thumbnail/audio timeline, reversible
segment editing, timed caption corrections, crop and aspect controls, audio gain,
and video effects. Drafts autosave without replacing generated originals.
Background and browser exports are available, along with batch export and combining
drafts into a new clip. See [Clip studio](./editor.md) for shortcuts, persistence,
export compatibility, and deployment details.

### Settings: `/settings`

The settings page stores user defaults and exposes billing actions when monetization is enabled.

Users can:

- Set default font family
- Set default font size
- Set default font color
- Open checkout or billing portal flows
- Sign out

The page also loads billing summary data so the user can see plan and usage information.

### Social Accounts: `/settings/social`

Users connect their own YouTube, TikTok and Instagram accounts here. The page
shows which platforms the server has configured, the connected accounts (with a
reconnect prompt when a token stops working), and the performance loop:
views, likes, comments and shares per platform, per hook type and per clip
length, plus the top-performing clips. Once enough posts have metrics, clip
selection for new tasks is personalized with that history.

### Auth Screens

- `/sign-in`
- `/sign-up`

SupoClip uses Better Auth with an email and password flow backed by PostgreSQL through Prisma.

If `DISABLE_SIGN_UP=true`, sign-up is disabled for new users.

### Admin Dashboard: `/admin`

The admin area is available to users with `is_admin=true`.

It includes:

- User counts and platform metrics
- Active task visibility
- Recent generations
- Per-user generation stats
- Admin status toggles for users
- YouTube auth management tools
- Temporary access for hosted workspaces

In **Users**, choose **Temporary access** for the person or team owner. Select Pro or Creator for a personal workspace, or select an existing team for Team access with the included seats. Enter 1–365 days and optionally a start time in your local time zone. Leave the start blank to begin immediately.

Only free workspaces without pending payments qualify. A workspace can have one active or scheduled grant. You can revoke it early from the same screen. Grant and revoke actions record the acting admin, workspace, plan and window together with the change. A subscription takes precedence. A failed first checkout does not end a personal evaluation. Grants require no card, never renew and leave checkout prices unchanged. Short evaluations use a single allowance even across a calendar month boundary. Longer grants use the plan’s monthly usage windows.

### Feedback

The app includes feedback submission plumbing via frontend API routes and backend handling. This can be wired to Discord webhooks when configured.

### Desktop app (alpha)

The [desktop app](../desktop/README.md) covers the everyday loop outside the browser. `/downloads` offers it for the visitor's
system first, and both landing pages link there:

- **New project:** paste a link or drop in a video, then choose the kind of clips, their length, format and caption style
- **Library:** every project in the account, with its status
- **Project:** progress, then the clips to play, save or drag into another app
- **Settings:** the account and server, light or dark, sign-out, and the app's version

The clip studio, publishing, the calendar and billing open on the web. The app [updates itself](../desktop/README.md#updates).

Every computer signed in to the app is listed under **Agents & API** (`/settings/api-keys`), where it can be signed out. Resetting the
password or changing the sign-in email signs them all out.

## Core User Workflows

### 1. Create a task

1. Sign in.
2. Open `/`.
3. Paste a YouTube, Twitch, or Kick link, or attach a file.
4. Configure caption and styling preferences.
5. Submit the task.

The frontend sends the request through its authenticated API routes, and the backend creates a task record plus a queued background job.

### 2. Monitor progress

1. Open the task page.
2. Watch live progress from the backend SSE stream.
3. Wait for the status to move from `queued` to `processing` to `completed`.

### 3. Review clips

Once completed, the task page shows:

- Clip duration
- Transcript excerpt
- AI reasoning
- Virality scoring
- Video preview and download access

### 4. Edit clips

Users can refine clips after generation:

- Trim start or end offsets
- Split long clips into smaller ones
- Merge multiple clips
- Rewrite captions
- Reapply task-wide subtitle styling
- Export platform-specific versions

### 5. Manage billing

If monetization is enabled:

- Free and paid-plan limits can affect whether task creation is allowed
- The homepage and settings page surface billing state
- Users can open checkout or the customer portal from the frontend

### 6. Publish clips

On a completed task, every clip has a **Publish** button. The publish sheet lets
the user pick a connected account, edit the title, caption and hashtags, choose
visibility, and either post immediately or schedule a time. Posts appear under
the clip with their status, a link to the live post, and metrics once they are
pulled back (hourly, or on demand with the refresh button). Failed posts can be
retried; scheduled ones can be cancelled.

## Supported Inputs

### YouTube

The app can accept standard YouTube URLs, including:

- `youtube.com/watch?v=...`
- `youtu.be/...`
- Embed-style YouTube links

The system attempts to extract the video ID on the frontend for previews and on the backend for downloading.

### Twitch and Kick

The app accepts Twitch VODs (`twitch.tv/videos/...`) and clips (`clips.twitch.tv/...` or `twitch.tv/<channel>/clip/...`), and Kick VODs (`kick.com/<channel>/videos/...` or `kick.com/video/...`) and clips (`kick.com/<channel>/clips/clip_...` or `kick.com/<channel>?clip=clip_...`). Live channel pages are rejected with a hint to use a VOD or clip instead.

The backend tries the proxy, then a direct `yt-dlp` download, then optional Apify fallbacks. See [Twitch and Kick imports](./configuration.md#twitch-and-kick-imports) for the provider settings.

### File upload

Users can upload local video files through the frontend upload API. The backend stores the upload in the temporary working area before processing.

## Customization Features

### Fonts

Available fonts come from backend-managed files. The frontend fetches the list from `/api/fonts`.

Custom font upload is also supported through the media API. In monetized setups, access rules may differ from self-host mode.

### Caption templates

Caption templates are exposed by the backend and loaded into the frontend task creation and editing flows.

### Dynamic edits

When the `dynamic_edits` feature flag is on for the account, the composer's
Settings menu gains an **Edits** tab, and the caption style grid gains the animated styles:

- **Edit intensity** decides how much happens on the moments the AI tags. Subtle
  adds a few zooms and soft sounds, Bold adds punch-ins, whooshes, transitions,
  a music bed and the occasional freeze before a payoff, and Max adds everything,
  more often. Off leaves clips as before.
- **Animated caption styles** (Marker Circle, Emoji Drop, Slam, Behind Head, Stat
  Counter, Kinetic Stack, Decode Glitch, Highlighter Swipe, Face
  Doodles) are drawn frame by frame. They also work with intensity Off.
- The results page's settings sheet changes intensity for existing clips; the
  re-render runs in the background and the clips show "Rendering edits…".
- The clip studio has an **Edits** tab and an FX lane on the timeline to change
  or remove single effects.

Swear words are bleeped by default (with a bar over the mouth); choose "Leave as
is" to keep them. Details, budgets and operator settings:
[dynamic-edits.md](./dynamic-edits.md).

### B-roll

B-roll uses Pexels by default. Self-hosted installations can set `BROLL_PROVIDER=pixabay` and `PIXABAY_API_KEY` instead. Keep the previous key available for older projects. The composer only shows the **B-roll** toggle when `GET /broll/status` reports it as configured.

With B-roll on, each rendered clip gets its own plan (`backend/src/broll.py`):

1. The LLM reads the clip's word-timed transcript and picks up to one cutaway per ~12 seconds, only where the speaker names something filmable. It never covers the first 3 seconds, the last second, or a moment where the speaker points at the screen ("like this").
2. SupoClip aligns each cutaway with the spoken word and looks for unused footage from the selected provider. It prefers the clip's orientation and picks the smallest size that covers the frame. If Pixabay has no suitable portrait match, SupoClip can crop a landscape video to fill the vertical frame.
3. The renderer dissolves the footage over the framed picture in the same ffmpeg pass that burns captions, so captions and the hook title stay on top (`media/broll_overlay.py`).

Placements are stored on the clip's `.source_map.json` sidecar (`broll`, in clip seconds). Caption edits and "apply settings" regenerations re-use them; trims, splits and merges shift them. Recomputed pause/filler cleanup re-plans. Footage is cached under `{TEMP_DIR}/broll_cache` (unused for 24 hours or over 2 GB is pruned, and is re-downloaded on demand). If planning, a provider search or a download fails, the clip renders without B-roll.

### Clip studio

The clip studio (`/tasks/{id}/edit`) is a full-screen editor laid out like a classic NLE: a clip picker (and clip combining) in the header, the
preview in the middle, the Captions / Framing / B-roll / Audio / Effects tools on the right, and a full-width timeline
underneath with Video, B-roll, Captions and Audio tracks. Drag a clip's edges on the Video track to trim it. Every change is a draft;
generated clips are never overwritten.

- **B-roll** has its own track in the timeline (drag to move, drag an edge to resize) and a tab with AI auto-fill and
  stock footage search. It follows cuts like captions and is included in both browser and server exports.
- **AI editing:** Pro includes 10 AI edits per month and Creator includes 100, shared across clips. The editor shows how many remain and when they reset. Failed requests restore the allowance; completed requests count even if nothing changes. To edit, type a request in the "AI edit" field under the preview (or press ⌘J), e.g. "remove the filler words", "make it under
  30 seconds", "bigger yellow captions", "add B-roll where he talks about biking". The AI worker asks Claude Sonnet 5.5
  for edit operations, applies them to the draft, and the change arrives as one step you can undo. Requests it can't
  do (music, voiceover, transitions) are explained instead. Defaults to Sonnet with `ANTHROPIC_API_KEY`;
  for local editing set `AI_EDIT_MODEL=ollama:qwen3.8:27b` on the API and AI worker, using the existing
  `OLLAMA_BASE_URL` setting. Local requests do not fall back to a hosted model. Both modes are limited by `AI_EDIT_DAILY_LIMIT`.
- **Dynamic edits:** an **Edits** tab (intensity, switches, beats, "Plan edits") and an FX lane on the timeline, when the
  feature is on. See [editor.md](./editor.md#dynamic-edits).

### Output format

The home screen exposes at least:

- Vertical output
- Original-aspect output

The rendering path then uses backend processing rules to produce the final clip file.

## Hosted Versus Self-Hosted Behavior

### Self-host mode

When `SELF_HOST=true`:

- Monetization is disabled
- Billing-related friction is minimized
- The app runs on your own infrastructure under the SupoClip Noncommercial Source License (noncommercial use, and monetized use by individual creators)

### Hosted mode

When `SELF_HOST=false`:

- Billing summary endpoints matter
- Usage limits can block new task creation
- Stripe checkout and portal flows are active
- Subscription emails can be sent via Amazon SES

## User Roles

### Standard user

Can:

- Sign in
- Create and manage their own tasks
- Edit and export their own clips
- Save personal style defaults

### Admin user

Can also:

- Access `/admin`
- Promote or demote admin status for other users
- Monitor global task activity

## Announcements

The landing-page badge and the app's "What's new" button open the same announcement panel. In the app, the button is in the desktop sidebar and the mobile header. Opening the panel clears its unread badge; the updates remain available afterward.

Admins manage announcements at `/admin/announcements`, linked from the admin dashboard. Create a draft, edit its title, description, destination path and link label, then publish it or choose a future publication date to schedule it. Hide an announcement to remove it from both surfaces. Announcements live in the PostgreSQL `announcements` table; publishing does not require a code change or deployment. Active pages refresh announcements each minute and when the tab regains focus.

Deploy the Prisma migration `20261011140000_add_announcements` before deploying the frontend. It creates the table and seeds the existing creator-program announcement with the same ID, preserving read status. `init.sql` also includes the table for new installations.

Read status is stored in the browser, separately for anonymous visitors and each signed-in account. It does not sync between devices. If storage is blocked, read status lasts for the current visit.

## Practical Support Notes

If a user says:

- "My clips never show up"
  - Check worker health, Redis, and task status
- "I can’t see my fonts"
  - Check `/api/fonts`, mounted font files, and auth mode
- "I can’t create new tasks"
  - Check billing summary, plan limits, and API keys

## Related Reading

- [Setup](./setup.md)
- [Architecture](./architecture.md)
- [API Reference](./api-reference.md)
- [Troubleshooting](./troubleshooting.md)

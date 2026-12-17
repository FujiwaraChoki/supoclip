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
- Clip length can be Auto (15–60s), Short (15–30s), Medium (30–60s), or Long (1–2 min). These are target lengths before removing pauses and filler words.
- Font family
- Font size
- Font color
- Caption template and placement, including the animated styles when dynamic edits are on
- Edit intensity: Off, Subtle, Bold or Max, with switches for sound effects, music,
  zooms, shake, transitions, speed ramps and freezes, swearing, and retention
  overlays (when dynamic edits are on; see [Dynamic edits](#dynamic-edits))
- B-roll under **More tools** or **Edits**, depending on the available tools
- Output format
  - `vertical`
  - `original`
- Subtitle toggle

### Creator presets

Open **Settings** on the creation screen. Set the clip length, captions, framing
and cleanup. In **Captions → Customize**, choose **Auto**, **Top**, **Middle**
or **Bottom** to place your captions. Look for B-roll in **Edits** or **More tools**.
Available tools depend on the selected workflow and configured providers.

In **Presets**, name your settings and choose **Save preset**. Select the name
to apply them to this video. Star a preset to start every new video with it.
You can still make changes for one video. To update the preset, enter its name
again and choose **Update**. Unstar it to return to the last settings you used.

The preset leaves out your source, topic, instructions and number of parts.
Your saved presets follow your account across devices.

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

### Review and share

On a completed project with several clips, tap the heart on a thumbnail to
select it. Tap again to deselect it. **Selected** shows just those clips and
**All clips** brings the rest back. **Preview clips** opens the first visible
video. The arrows move between clips without changing your selection. Use
**Select** in the preview to add a clip and **Selected** to remove it.

Scored clips show their virality score out of 100 directly on the results page.
Select the score to see the available breakdown. The score also explains why a
moment was chosen when notes are available. Choose **Timeline** to see the clips in the order they appear
in the source, including moments you created later.

- Choose **Edit** on a specific clip or **Resume draft** to continue editing.
  On narrow cards, open the preview to find **Delete**.
- **Download selected** makes a ZIP of your selection. **Download all** includes
  the entire project. For highlights, look under **More actions** while you have a selection.
- **Share selected** creates a link to the clips selected at that moment. Changing
  the hearts later leaves the link's selection intact. The selection leaves out
  scores and explanations of why a clip was chosen. Saving an edit to one
  of those clips updates the video that viewers see.
- A full-project link includes future clips too. When you have a selection,
  find **Copy link to all clips** under **More actions**. **Disable all share
  links** revokes both full-project and selection links.

### Find a moment

Choose **Find a moment** in results. Search the transcript for a phrase and
step through matches. Select a match, drag across words or tap the first and
last word. Use **Add sentence before** or **Add sentence after** to include
context. For exact boundaries, type seconds or a time like `1:23.450`. If you
processed only a selected part, use the timestamps from the original video.
The clip and any extra footage for trimming stay within that part.

Choose **Create clip** to add a new 1–180 second clip. You can return to results
while it renders. Reopening the project shows the current progress. **Edit
new clip** opens the new clip in Studio. Existing clips stay intact. Anyone
with a full-project link can see the new clip.

If rendering fails with the picker open, **Try again** keeps your search
and times. If footage has expired, choose **Reload** to see what is still
available and adjust the selection.

**View available footage** lists saved passages. The start and end of a clip
must fit in one passage. When your selection crosses a boundary, choose one
of the suggested shorter cuts to keep the available part of your selection.
You can adjust the times again before choosing **Create clip**.
You can search a transcript even when word timings are missing. In that
case enter start and end times directly. If the footage is gone, upload the
original as a new project. The new clip uses the project’s framing mode.
You can still recover the full picture and reframe it in Studio.

### Restyle captions

In **More actions → Restyle**, select the clips you want to update. The sheet
starts with eligible selected clips, or the only clip in a single-clip project.
Choose a named style or customize the template, font, color, size and
placement. Auto keeps captions at the split on layouts with two speakers.
Check the lettering sample, then apply the changes. Clips without retained
footage are skipped. A failed style change alone leaves Rebuild all clips available.

Clips with Studio edits, drafts or active saves are protected. Open them in
Studio to change their style. Restyling uses available footage and updates
each saved clip only after its render succeeds. Failed clips keep the
previous video. The sample previews lettering on an example background.
Use **Saved video** in Studio to check the finished MP4.

**More actions → Rebuild all clips** also changes cleanup and effects across
the project. It keeps the project’s caption position and uses your current
saved spellings. This option disappears once you edit or select
clips, share a selection or start rendering a new moment.

### Clip Studio: `/tasks/[id]/edit`

Choose **Edit** to correct captions, cut spoken words or drag the picture to
reframe a shot. Choose **Collapse timeline** for a larger preview. You can
still scrub through the video. **Expand timeline** restores the tracks.
**Save video** replaces the clip used for playback, downloads
and share links. Autosaved drafts stay private. Use **More → Export a copy** to
make another version, or **Download all** in results to get the saved clips in a
ZIP. See [Clip studio](./editor.md) for shortcuts, combining clips and restoring
the original edit.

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

### Feedback

Open your account menu and choose **Send Feedback**. On a phone, tap your avatar at the top of the screen.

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

[Select clips](#review-and-share), share your selection or
[create a clip from the transcript](#find-a-moment).

### 4. Edit clips

Open **Edit** on the clip, correct its words or timing, check the preview and
choose **Save video**. To change the look of several unedited clips, use
[Restyle](#restyle-captions).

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

B-roll is optional and depends on `PEXELS_API_KEY`. The composer only shows the **B-roll** toggle when `GET /broll/status` reports it as configured.

With B-roll on, each rendered clip gets its own plan (`backend/src/broll.py`):

1. The LLM reads the clip's word-timed transcript and picks up to one cutaway per ~12 seconds, only where the speaker names something filmable. It never covers the first 3 seconds, the last second, or a moment where the speaker points at the screen ("like this").
2. Each cue is snapped to the spoken word, then sourced from Pexels (portrait for vertical clips) at the smallest rendition that covers the clip's resolution, without reusing footage within a task.
3. The renderer dissolves the footage over the framed picture in the same ffmpeg pass that burns captions, so captions and the hook title stay on top (`media/broll_overlay.py`).

When generating a new clip, SupoClip can finish without B-roll if planning,
Pexels or a download fails. When you choose **Save video** in Studio, the
worker needs every cutaway visible in your edit. If a cutaway is unavailable,
the previous video stays in place and you can retry from the draft.

The clip's `.source_map.json` sidecar stores placements under `broll` in clip
seconds. Caption edits and restyles reuse them. Trims, splits and merges shift
them. Recomputing pause or filler removal creates a new plan. The worker
caches footage in `{TEMP_DIR}/broll_cache`, prunes files unused for 24 hours
or over the 2 GB cache limit, and downloads missing footage as needed.

### Clip studio

Open **Edit** on a clip to correct subtitles in **Words → Correct text**,
trim in **Words → Cut video**, or drag the picture to reframe a shot. Use the
timeline for precise cuts. Undo works across these changes.

Studio autosaves a private draft. **Save video** updates the clip in results,
downloads, and existing share links once rendering succeeds. To finish later,
choose **Keep as draft** and use **Resume draft** on the results page.
Switch between **Draft** and **Saved video** to compare them. **More → Version
history** lets you try a previous save in your draft. **More → Restore original**
brings back the initial edit.
**More → Export a copy** creates an extra MP4. See the [Studio guide](editor.md).

- **B-roll** has its own track in the timeline (drag to move, drag an edge to resize) and a tab with AI auto-fill and
  Pexels search. It follows cuts like captions and is included in both browser and server exports.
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

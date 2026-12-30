# Clipping a whole long video in parts

A video longer than the plan's per-video limit (Pro 120 min, Creator 180 min) used to be clipped one picked
part at a time. On Creator and Team, the "video too long" panel now also offers to clip **all of it**, as a row of
parts of about an hour. An 8-hour Twitch VOD becomes 9 parts that start one after another.

Gated by the `whole_video_parts` feature flag (seeded off on web and iOS, admins bypass) and the same plans as
live clipping (`can_clip_live`: Creator, Team, admins, self-hosting). For YouTube, Twitch and Kick links, and for
uploaded files.

## How it works

1. The paste check (`POST /tasks/source-check`) adds `parts_offer` `{parts, part_seconds, minutes, allowed}` when a
   link is over the limit and the flag is on. `allowed` is false on other plans, so the form can say Creator takes
   it whole. A file is asked about before it is uploaded: the browser reads its length and sends
   `{"duration_seconds": n}` instead of a link. The form also compares the minutes with what is left, so nobody
   uploads hours of video to be refused. An `upload://` path is measured by the server.
2. `POST /tasks/` with `source.parts = "all"` (`_create_whole_video` in `api/routes/tasks.py`):
   - refuses a picked range, `source.live`, a preview and other workflows (422), a closed flag
     (403 `WHOLE_VIDEO_NOT_AVAILABLE`) and other plans (403 `WHOLE_VIDEO_REQUIRES_CREATOR`);
   - makes an ordinary task when the plan takes the video whole;
   - checks the **whole video's minutes** up front (402 before anything is created), so a video never stops
     halfway for lack of minutes that were already short;
   - creates part 1 through the normal path (a picked range `0..3600`), then a `live_sessions` row with
     `kind = 'recording'`, `recording_seconds` and `part_seconds`;
   - answers with part 1's `task_id` and `parts: {session_id, count, part_seconds, minutes}`. Asking again while it
     runs returns the same session (`already_clipping`), and so does repeating the request for an upload or link whose
     part 1 belongs to a finished session, instead of charging the parts again.
3. The cron step that follows live streams (`advance_live_sessions`, every minute) creates the other parts, four
   per step, each through `_create_task` with an idempotency key per part, and ends the session (`ended`,
   `complete`) with the last one. Stopping the session (`POST /live-sessions/{id}/stop`) keeps the parts already made
   and adds no more.

The task page shows the session panel on every part (`live-session-panel.tsx`, `kind: "recording"`): progress,
links to the other parts, and "Stop adding parts".

## Parts and billing

`recording_parts.py` plans the parts. It is pure, and the API and every cron step compute the same parts from the
stored `recording_seconds` and `part_seconds`.

- About `WHOLE_VIDEO_PART_MINUTES` (default 60) each, never over the plan's limit.
- Each part starts `LIVE_FOLLOW_OVERLAP_SECONDS` (rounded up to whole minutes) before the previous one ended, so a
  moment at a boundary isn't cut in half. `fresh_after` drops moments the previous part already had.
- Only the new seconds are billed, so the parts add up to the video's own length in minutes (8 hours = 480).
- A tail under 10 minutes joins the part before it. At most 24 parts.
- For Highlights, the allowance credit is calculated once across the full recording. If it runs over an hour and
  the original clips total less than 10% of its duration, the final charge is 75% of the recording, rounded up to a
  whole minute. For example, a qualifying four-hour recording uses 180 minutes.
- `credit_short_recording` applies the credit once all parts have been recorded and completed. Each part keeps its
  original billing window. Stopping early or leaving a failed or refunded part prevents the credit until all parts
  complete successfully.

Each part is an ordinary task over a picked part of the video (`source_range.py`): only its audio is transcribed,
only the clip sections are downloaded, and clips, edits, refunds and publishing work as for any task. Parts queue
behind the account's render slots like any other tasks.

## Uploads

An uploaded file follows the same path as a link, with `live_sessions.platform = 'upload'`.

- **Limits.** The plan's upload limit (`max_upload_duration_seconds`) decides whether the file is too long, and the
  same 24 parts are the most it can become. The file size limit of the plan still applies.
- **Length.** The file is measured once, when the session is made. The cron passes the stored length on, because the
  machine it runs on may not have the file (`RecordingPart.upload_seconds`).
- **The file stays** until the session has added its last part, even if part 1 was deleted or the upload is old
  (`workers/media_cleanup.py`). After that the parts' own tasks keep it, as for any upload.
- **Render workers on other machines** don't download the whole file for every part. `media/upload_section.py` reads
  the part (and 10 seconds on each side) from the bucket through a signed URL, without encoding, and writes a
  `.timeline.json` that maps it back to the whole video. A part of a 13-hour file is an hour of data, not thirteen.
  Edits and the clip studio read just the clip's footage the same way.
- **When the whole file is used instead:** it is already on this machine's disk, storage is local, the part is more
  than three quarters of the video, the container has no index to seek by (MPEG-TS, AVI and others; MP4, MOV, M4V,
  MKV and WebM work), or the section doesn't hold the whole part. A log line `upload_section_fetched` shows each
  section's size.

## Not yet

- Choosing which hours matter first (chat replay or audio hot spots), and billing only those.
- The agent in Chat doesn't offer it yet. MCP clients pass `whole_video`; API callers send `source.parts = "all"`.

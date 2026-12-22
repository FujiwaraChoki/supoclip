# Clip studio

Open **Edit** on any generated clip. In a project with several clips, use the
clip picker to switch between them.

## Save your video

Studio automatically saves your work as a private draft. **Save video** or
**Ctrl/Cmd+S** renders your changes and replaces the clip in your results.
Downloads, the project ZIP and existing share links will use the updated video.
A scheduled post uses the saved clip when publishing starts. Anything already
downloading, publishing or posted stays as it was.

- While your draft differs from the saved video, switch between **Draft** and
  **Saved video** to compare them at the same playback position. After **Video
  saved**, choose **Download**.
- While the video is saving, the previous version stays available. If saving
  fails, your draft is still there. Choose **Save video** to try again.
- You can keep editing during a save. Later changes stay in a draft until
  you save the video again.
- Once the render is queued you can go back and choose **Continue in background**.
  Results show when the save finishes. If you see **Save failed**, choose
  **Open draft to retry**. Your downloads still use the previous video.
- To come back later, choose **Keep as draft** when switching clips or
  returning to results. Use **Resume draft** to pick up where you left off.
- In **More → Version history**, choose **Use as draft** beside an earlier
  edit. The list includes up to 50 recent saves made with the same source
  media. Check the length, opening words, framing and caption settings to
  tell similar versions apart. **More → Restore original** restores the starting edit. You can
  undo either action. Compare the draft and choose **Save video** when ready.

## Around the studio

- The preview opens large, with the timeline collapsed to a playhead you can
  drag. **Timeline** expands it, and so do **M**, **S**, **I**, **O** and
  selecting B-roll or an effect. If you open it yourself it stays open for your
  next clip.
- **Preview options** beside the playback controls holds looping, the safe
  area, playback speed and the output size.
- **More → Keyboard shortcuts**, or **?**, lists every shortcut.

## Editing

- In **Captions → Fix captions**, change the **Opening title**, fix one word or
  choose **Edit script** for a longer correction. Your video and audio stay
  intact. The word you select, or the one being spoken, shows its times. They
  refer to playback, including any cuts you've made.
- Open **… → Find and replace** for a recurring typo or a name. Check the number
  of matches, then **Replace all** to fix the current draft in one undoable
  step. **Remember** saves a spelling to your account for captions on future
  videos. Open **Saved spellings** to remove a correction or apply your list
  to the current draft. The original transcript stays searchable as recorded.
- In **Captions → Cut video**, select a word or the first and last words of a phrase.
  **Cut out** removes that section of video and audio. **Keep only** keeps
  the selection. You can also pause and choose **Start here** or **End here**.
- When neighboring footage is available, **Extend this clip** lets you add
  up to five seconds on either side, one second at a time. The editor uses
  only footage already present during preparation. Extra speech appears
  when a timed transcript is available. **Previous sentence** and **Next
  sentence** use that speech to extend the cut. For a longer passage, use
  [Find a moment](./app-guide.md#find-a-moment) in results.
- Drag the trim handles on the timeline, or choose **Trim** and enter precise **In** and **Out**
  times and press Enter. Zero is the original opening frame. Negative values
  include earlier footage. Escape cancels a number you are typing.
  Split, duplicate, remove and reorder segments as needed.
- Choose **Select part** or press **M**, then move the playhead in either direction.
  The blue area can cross several cuts. Choose **Remove part** to close the gap
  or **Keep only this part** to discard everything outside it. Press **Escape** to
  cancel. You can undo either edit in one step. Each segment must be at least
  0.04 seconds long, and a draft can contain up to 100 segments.
- Under **Style**, choose how many words to show together. Pause on a
  caption and drag it to move that group. **This group** and **All groups**
  control which captions you resize or reposition. **Reset this group**
  returns it to the overall placement. Drag the title to move it separately.
- In **Style → My styles**, name and save the overall look and placement
  to reuse it on another clip or in **Change caption style**. Separately positioned
  groups keep their individual adjustments.
- Drag the picture to reframe the current segment. Split first to change
  framing partway through a shot. In **Framing**, **Center frame** keeps
  your zoom. **Reset crop** returns to the starting framing. You can apply
  one crop to every shot. Aspect ratio applies to the whole clip.
- **Audio** adjusts the volume and mute setting. Playback speed affects
  the preview only. **Effects** change the picture underneath subtitles.
- Select multiple clips to combine their saved cuts and words into a **new** clip.
  Selection order controls sequence. The first clip supplies caption, framing,
  effect, and audio settings for the combined draft. Input clips stay intact.

Outside text fields and dialogs, press Space to play or pause. Left and right
step one frame, or one second with Shift. Up and Down jump between cuts.
Home and End jump to the beginning and end of the edit. I and O set boundaries
and S splits at the playhead.
Ctrl/Cmd+Z undoes, Ctrl/Cmd+Shift+Z redoes, and Ctrl/Cmd+S saves the video.

## Dynamic edits

When dynamic edits are on for the account ([dynamic-edits.md](dynamic-edits.md)),
a clip's draft carries its effects in `document.fx`: the style, the beats, the
cues (S time) and what you removed. Clips generated with effects open with them.

- **Edits** tab: intensity (Off, Subtle, Bold, Max), the switches, music mood,
  bed volume and duck depth, retention options and reactions. Changing them
  re-resolves on the server (`/fx/resolve`, pure and fast) and lands as one
  undoable change. A clip without beats offers **Plan edits**, which asks the AI
  worker for them (counts against `EDIT_PLAN_DAILY_LIMIT`); **Re-plan with AI**
  asks again. The beat list seeks, deletes and re-kinds beats. **Remove all
  edits** clears the effects. **Analyse face** appears when face-anchored effects
  need a face track the clip doesn't have yet (combined clips, for example).
- **Effects** tab: grade and grain, next to brightness, contrast and saturation.
- The template picker in **Style** includes Highlighter, Emoji Drop and Behind Head.
  A draft that already uses an older animated style keeps it.
- **Timeline**: the FX lane shows each effect, coloured by family (sound,
  picture, overlay, time). Click selects, drag moves (the effect becomes yours and
  survives a re-resolve), double-click opens it, Delete removes it (an automatic
  one is remembered as removed), and double-clicking an empty spot adds a sound.
  The Music lane shows the duck envelope. Durations show the final length after
  speed ramps and freezes.

The preview draws effects with the same renderer the server uses, through the
time warp, with sound. Safari and Firefox measure text slightly differently from
the server, so the preview is approximate there.

## Export a copy

Open **More → Export a copy** to make an additional MP4 while leaving the
clip in your results unchanged. The export dialog shows dimensions, edited duration, audio state, and approximate
file size. TikTok, Reels, and Shorts presets set target bitrates. The selected
framing controls the output aspect ratio.

**Background export** uses the worker and produces H.264/AAC MP4. Jobs keep running
when the editor closes and reappear in the export queue. Progress, cancellation,
failures, and completed downloads are available there. To download the saved
versions of multiple clips together, use **Download all** on the results page.

**On this device** checks browser encoder support before starting. The canvas
renderer is shared by preview and browser export. Browsers without AAC encoding
use Opus in MP4 and show a compatibility notice. Background
export is the most compatible choice. Keep the editor open for a browser export.

Save video and background exports use FFmpeg/libass with the same caption renderer as clip generation,
while browser export uses canvas/WebCodecs. Both consume the same cut, word, style,
framing, audio, and effects document. Font rasterization and color filtering can
differ slightly between rendering engines, and power-word emphasis and emojis are
drawn by the server renderer.

With dynamic edits, the background export renders `document.fx` through the
same three-process chain as generation (ffmpeg, the deno compositor, ffmpeg).
The browser export draws effects too, but refuses documents with a time warp,
reactions or behind-the-head accents (the export panel says why); those need the
background export. The browser export has no loudness stage or 720p cap.

## Persistence and operation

After the database migrations, update the video and cron workers before the
API and frontend. The cron worker checks for lost background saves each minute.
Restyle jobs share the account’s video render limit. Restart idle workers to
register `restyle_editor`, `prepare_editor`, `export_editor`, `render_moment`, and
`combine_editor` (and, for dynamic edits, `editor_fx_analysis` on the video
worker and `edit_fx_plan_job` on the AI worker).

PostgreSQL stores one editor session per task, clip and clip filename.

- `editor_sessions` stores preparation state, media metadata, the original
  edit and the current draft with its revision number.
- `editor_jobs` records saves, restyles, exports, combinations and custom clips.
  A new moment belongs to a task until its video and editing session are ready.
  Version history uses the saved document snapshots for the current media.
- `users.studio_settings` stores creator presets, styles and spelling
  corrections. Concurrent updates check a revision to protect other tabs.

An explicit save uses the prepared source and a snapshot of the draft.
The worker checks the new file and persists its timing metadata before updating
the clip and marking the job complete in one database transaction. The clip ID,
download name and editor session stay the same. Old renditions go through the
media cleanup queue. The initial editing document remains available for restore.

`clean.mp4`, the generated layout, thumbnails and extra export MP4s are stored
under `media/editor/<session>/` in the bucket when object storage is on, and
under `TEMP_DIR/editor/<session>/` otherwise. With object storage that directory
is only a cache on whichever machine rendered last, so the API and workers do
not need to share it. With local storage they must share `TEMP_DIR`, on one
machine.

Database backups cover drafts. When you first open a clip from an earlier
release, Studio imports its session files (`draft.json`, `original.json`,
`asset.json`, `job-*.json`). Subsequent visits read the draft from PostgreSQL.
Drafts and named styles follow you across devices. Undo history stays in
the browser. A changed original filename starts a new editing session so old
cuts cannot land on unrelated frames.

Preparation may redownload a YouTube source that generation cleanup removed.
Browsing results, selecting a passage, creating a custom clip, batch restyling
and saving edits do not request source footage from a video provider. They read
retained media from local storage or the media bucket. Missing sections stay
unavailable. An explicit initial Studio preparation or rebuild can still use
the existing source acquisition path.
If a source is unavailable, Studio offers a retry. This avoids adding a second
set of captions to a clip. Preparation, saving the video and exporting in the
background require a working ARQ worker and Redis connection.

## API

These routes require ownership of the task and any referenced clips.

| Route suffix under `/tasks/{task}` | Method | Purpose |
| --- | --- | --- |
| `/clips/{clip}/review` | PATCH | Set `status` to `kept`, `skipped` or `null` |
| `/share/selection` | POST | Create a selection link from `clip_ids` |
| `/share` | DELETE | Revoke full and selection links |
| `/clips/zip/preflight`, `/clips/zip` | GET | Check and download the same optional comma-separated `selection` |
| `/moments` | GET | Original transcript, timed words, available intervals in seconds and current job |
| `/moments` | POST | Queue one interval using `start`, `end` and a stable `request_id` for retries |
| `/moments/{job}` | GET | Read progress and the resulting clip ID |
| `/restyle` | POST | Apply a caption style to eligible `clip_ids` and return queued and skipped clips |

| Route suffix under `/tasks/{task}/clips/{clip}/editor` | Method | Purpose |
| --- | --- | --- |
| `/` (without trailing slash) | GET | Preparation state, original, draft, applied revision, current save, media metadata and recent exports |
| `/prepare` | POST | Queue source preparation |
| `/` (without trailing slash) | PATCH | Autosave a draft with `{basis, revision, document}`. Stale writes return 409 |
| `/save` | POST | Render the current `{basis, revision}` into the existing clip. Repeating the request reuses the job or the saved video |
| `/versions` | GET | Recent saved versions compatible with the current media |
| `/versions/{revision}` | GET | Retrieve an edit to restore as a private draft |
| `/media/clean.mp4` | GET | Private preview with byte-range support |
| `/media/thumbnails.jpg` | GET | Timeline thumbnail strip |
| `/exports` | POST | Queue an immutable `{basis, preset, document}` snapshot |
| `/exports/{job}` | GET / DELETE | Poll or cancel a video save or export |
| `/exports/{job}/file` | GET | Download a completed export |
| `/fx/resolve` | POST | `{document, style}` → `{document}`: re-resolve effects (sync, no media work). 409 `NEEDS_PLAN` when the clip has no beats |
| `/fx/plan` | POST | Queue beat tagging on the AI worker → `{job_id}` (202) |
| `/fx/plan/{job}` | GET | `{status, beats?, error?}`; a request with no answer after 3 × `EDIT_PLAN_TIMEOUT_SECONDS` reports `WORKER_UNAVAILABLE` and is refunded |
| `/fx/analysis` | POST | Queue face tracking and the person matte for the session (202) |
| `/media/matte.mp4` | GET | The person matte for behind-the-head previews |
| `/fx/reaction/{cue}` | GET | A reaction GIF clip for the preview; 404 when unavailable |

Effects routes need the `dynamic_edits` flag only when they turn effects on.

`POST /tasks/{task}/editor/combine` takes ordered `clip_ids` and returns a background
job ID plus its anchor clip ID. Completion includes the new `clip_id`.

Legacy committed trim/split/merge/caption APIs remain available to API/MCP clients.

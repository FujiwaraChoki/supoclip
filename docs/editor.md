# Clip studio

Open **Edit** on any generated clip. In a project with several clips, use the
clip picker to switch between them.

## Save your video

Studio automatically saves your work as a private draft. **Save video** or
**Ctrl/Cmd+S** renders your changes and replaces the clip in your results.
Downloads, the project ZIP and existing share links will use the updated video.
A scheduled post uses the saved clip when publishing starts. Anything already
downloading, publishing or posted stays as it was.

- Wait for **Video saved**, then choose **Download** for the saved MP4.
- While the video is saving, the previous version stays available. If saving
  fails, your draft is still there. Choose **Save video** to try again.
- You can keep editing during a save. Later changes stay in a draft until
  you save the video again.
- Once the render is queued you can go back and choose **Continue in background**.
  Results show when the save finishes. If you see **Save failed**, choose
  **Open draft to retry**. Your downloads still use the previous video.
- To come back later, choose **Keep as draft** when switching clips or
  returning to results. Use **Resume draft** to pick up where you left off.
- **More → Restore original** puts the starting edit back in your draft.
  Review it, then choose **Save video** to replace the current video.
  You can undo the restore.

## Editing

- In **Captions → Text**, correct a word or choose **Edit script** for a
  longer correction. These changes affect the subtitles only. Each word's
  times refer to playback, including any cuts you've made.
- In **Cut**, select one word or the first and last words of a phrase.
  **Cut out** removes that section of video and audio. **Keep only** keeps
  the selection. You can also pause and choose **Start here** or **End here**.
- When neighboring footage is available, **Extend this clip** lets you add
  up to five seconds on either side, one second at a time. The editor uses
  only footage already present during preparation. Extra speech appears
  when a timed transcript is available.
- Drag the trim handles on the timeline, or enter precise **In** and **Out**
  times and press Enter. Zero is the original opening frame. Negative values
  include earlier footage. Escape cancels a number you are typing.
  Split, duplicate, remove and reorder segments as needed.
- Choose **Mark range** or press **M**, then move the playhead in either direction.
  The blue area can cross several cuts. Choose **Remove range** to close the gap
  or **Keep only range** to discard everything outside it. Press **Escape** to
  cancel. You can undo either edit in one step. Each segment must be at least
  0.04 seconds long, and a draft can contain up to 100 segments.
- Use **Captions → Caption style** to change the look, size and position of
  subtitles. Drag a caption or title in the preview to move it. Save a style
  on this device to load it on another clip.
- Drag the picture to reframe the current segment. Split first to change
  framing partway through a shot. Use **Framing** to zoom, reset the layout
  or apply one framing to all segments. The aspect ratio applies to the
  whole clip.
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
- **Captions** tab: the three animated styles (Highlighter, Emoji Drop, Behind Head) appear in the template
  picker; a draft that already uses an older animated style keeps it.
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

No additional service is required. Deploy the frontend, API, and worker together
and restart the worker so it registers `prepare_editor`, `export_editor`, and
`combine_editor` (and, for dynamic edits, `editor_fx_analysis` on the video
worker and `edit_fx_plan_job` on the AI worker).

PostgreSQL stores one editor session per task, clip and clip filename.

- `editor_sessions` stores preparation state, media metadata, the original
  edit and the current draft with its revision number.
- `editor_jobs` records saves, exports and combine jobs with the document they render, their
  status, progress, and cancel request.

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
The draft follows you across devices. Undo history and saved caption presets
stay in the browser. A changed original filename starts a new editing session
so old cuts cannot land on unrelated frames.

Preparation may redownload a YouTube source that generation cleanup removed.
Opening results and saving an edit never trigger a new source download.
If a source is unavailable, Studio offers a retry. This avoids adding a second
set of captions to a clip. Preparation, saving the video and exporting in the
background require a working ARQ worker and Redis connection.

## API

All routes require ownership of both the task and clip.

| Route suffix under `/tasks/{task}/clips/{clip}/editor` | Method | Purpose |
| --- | --- | --- |
| `/` (without trailing slash) | GET | Preparation state, original, draft, applied revision, current save, media metadata and recent exports |
| `/prepare` | POST | Queue source preparation |
| `/` (without trailing slash) | PATCH | Autosave a draft with `{basis, revision, document}`. Stale writes return 409 |
| `/save` | POST | Render the current `{basis, revision}` into the existing clip. Repeating the request reuses the job or the saved video |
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

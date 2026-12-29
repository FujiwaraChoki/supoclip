# Learn from your clips

SupoClip looks at clips somebody already made, finds the styles in them and makes a preset for each one.
For accounts with Fleece only: the `learn_from_clips` flag **and** Fleece on the account **and** an
`ANTHROPIC_API_KEY` (`style_learning/access.py`). The flag is seeded off (admins bypass): switch it on in `/admin` once every part is deployed. Everybody else sees
nothing of it.

## The way through

1. **Create → Presets → Learn from your clips** opens `/learn`. The page follows the run's status, so every tab and
   device shows the same step, and it makes a run when there is none (`components/style-learning/learn-page.tsx`).
2. **Add clips**, two ways that end in the same tray: files or a folder dropped on the page (three at a time, each with
   its own progress, retry and reason when it can't be used; they go on while somebody is elsewhere in the app), or a prompt for the person's own AI agent. The prompt
   carries a key that can only add clips and a note to this one run and stops working after 24 hours. It is made when the
   prompt is first copied or shown, kept in the tab, and is not on the page while it is blurred. The agent reads
   `/learn.md` (`agent-guide.ts`), and its clips appear as they arrive. It asks for two things only: the clips, and
   what the person would like to be different from now on. How many styles there are is for the learner to find out.
3. **Start learning** (3 to 20 clips). A job on the AI worker looks at them. The screen shows its remarks as they
   come. Nobody has to stay: the sidebar shows the progress on every page, and an email goes out when it is done.
   Whoever watched sees the finale first; whoever comes back later gets the results at once.
4. **Results**: every style with the person's clip beside a preview of the preset, and its settings in words. Rename,
   remove, put back, or say what is wrong and Claude corrects it, with Undo. Each change is stored as it is made and put
   back when that fails (`use-style-edits.ts`). **Save** makes the presets, with a burst of confetti, and opens the
   presets menu on Create.

Every preset, learned or not, can be edited from that menu (`preset-dialog.tsx`): name, framing, cuts and length, and
for a learned look its captions and title too. Only what is touched changes. **Tell AI what to change** is there for
people who have learning.

A person has one open run (`adding`, `learning`, `ready` or `failed`) at a time.

```
adding ──start──▶ learning ──▶ ready ──save──▶ saved
   │                 │  └────▶ failed ──start──▶ learning
   └── discard ──────┴── discard (any open state) ──▶ cancelled
```

## A learned look

`edit_style.look` (`edit_fx/own_look.py`, `lib/own-look.ts`): captions (font, letters, size, colours, highlighted
word, box, outline, position, words per line), title and pace. It is part of `edit_style`, so presets, projects,
parts, retries and re-renders carry it with no other plumbing. It is left out of everything when it isn't set.

- **Only Fleece draws it**, from a caption and a title template that `media/own_templates.py` writes for the clip and
  passes in the project's own `templates`. Released templates (`fleece/templates`, `templates.lock.json`) don't change.
  Numbers, `#RRGGBB` colours and names from fixed lists are all that gets into them: never CSS, URLs or a word somebody
  or a model wrote. `fleece/tests/fixtures/looks/looks.json` holds a few of them; the engine's tests check that it takes
  them, the web app's that the preview has the same rules (`UPDATE_LOOKS=1 pytest tests/unit/test_own_templates.py`).
- **The preview** (`components/style-learning/look-preview.tsx`) follows `lib/own-look-layout.ts`, the mirror of
  `own_templates.py`: change both. In a clip the engine also divides at the ends of phrases, keeps captions with
  `position: "auto"` off faces, and the planner chooses the marked words.
- **What is adjusted.** Text shrinks when it doesn't fit (two lines of captions, three of a title). Text that couldn't be
  read on its box turns black or white, and a key word whose colour can't be read on a card gets that colour behind it.
- **Pace** is how often the picture changes (slow `calm`, normal `bold`, fast `max`), nothing else. Emojis, sounds and
  inserted pictures follow the captions: plain ones (no highlight, no capitals, no heavy edge) get no emojis or sounds,
  and no pictures at a slow pace. A grave subject keeps its calm, a game its free picture. `notes` go to the planner
  as a quoted wish.
- **The title** stands at the look's place, also over a face, and is always set, whether or not the plan has one. The kept plan
  never knows about the look, so another look, or none, needs no new plan and brings nothing old back.
- Every other renderer uses the `caption_template`, `font_options` and `output_format` stored next to it, which are
  the closest standard ones. A title that is off (`title.show: false`) is off there and in the studio as well.
- A project settings change, or a create request with a preset, that says nothing about the look keeps it;
  `"look": null` drops it. When only the caption style, font, size or colour changes, `template_captions: true` is set:
  the captions are the picked ones, title and pace stay. The create form does the same with `withPickedCaptions`.

## API

All under `/style-learning`, proxied at `/api/style-learning`. Sessions and the person's own API key (`sk_`, which
the MCP server uses) work; desktop tokens and learn keys get 401. 404 `NOT_AVAILABLE` for accounts without the feature, 404 for anybody else's run. Errors are
`{detail: {code, message}}`.

| Call | Answer |
|---|---|
| `GET /style-learning` | `{enabled, run: Run \| null, after}`; `enabled: false` for accounts without it, never an error |
| `POST /runs {locale}` | 200 `{run, after}`: a new run or the open one. Its presets go to the workspace that is active now |
| `GET /runs/{id}` | `{run, after}` |
| `DELETE /runs/{id}` | 204; discards it, stops the job, deletes clips and keys |
| `POST /runs/{id}/key` | 201 `{key, expires_at}`; shown once, only its hash is stored, the newest 5 work; only while adding |
| `POST /runs/{id}/clips` | multipart `file` → 201 `{clip}`; 409 `DUPLICATE_CLIP`, `RUN_FULL`; 413 `CLIP_TOO_LARGE`; 422 `NOT_A_VIDEO`, `CLIP_LENGTH`; 503 `STORAGE_UNAVAILABLE` |
| `DELETE /runs/{id}/clips/{clip}` | 204, only while adding |
| `GET /runs/{id}/clips/{clip}/poster` · `/video` | JPEG · the clip, for a `<video>` (ranges) |
| `POST /runs/{id}/notes {notes}` | `{ok}`; what the person would like to be different, as `POST /learn/notes` below |
| `POST /runs/{id}/start` | 202 `{run}`, also for a second click; 422 `NOT_ENOUGH_CLIPS`; 429 `DAILY_LIMIT`; 503 `LEARNER_UNAVAILABLE` when it can't be queued: the run is as it was |
| `GET /runs/{id}/events?after=` | SSE, see below |
| `POST /runs/{id}/watching {watcher, gone?}` | 204; somebody sees this run now, see below. `watcher` is a random id per tab or device, 8 to 64 of `A-Za-z0-9-`; `gone: true` takes it back. 422 `INVALID_WATCHER` |
| `PATCH /runs/{id}/styles/{style}` | `{name?, settings?, logo?, kept?}` → `{style}`, only while ready; 422 `INVALID_PRESET`: the presets' own checks |
| `POST /runs/{id}/save` | `{presets}`: one per kept style, all or none; a taken name gets a number; saving again answers the same presets; 422 `NOTHING_KEPT`, 409 `LIMIT_REACHED` |
| `POST /correct {settings, instruction, locale}` | `{settings, reply}`; stores nothing; 422 `NOT_POSSIBLE` (`message` says why), 429 `DAILY_LIMIT`, 503 `LEARNER_UNAVAILABLE` |

`after` is the id to start listening from. It is read before the run, so nothing falls between the two.

Everywhere: 409 `RUN_MOVED_ON` when the run is past the point where a call makes sense (another tab saved it), and
429 `TOO_MANY_REQUESTS` for the generous daily counts per person on new runs, uploads, keys and the agent's messages
(`style_learning/limits.py`, Redis). A run that failed can start again; that isn't another one of the 3 a day.

The routes are in `api/routes/style_learning.py`. A run is its person's, whatever workspace is active. Somebody who has
left the team by the time they save gets the presets as their own.

**Uploads** (`style_learning/media.py`) stream to disk up to the limit, and hold no database connection. A file is never
trusted: its name is only shown, ffprobe and ffmpeg may open nothing but the file itself and only as one of the listed
containers (a playlist can't make them read something else), with a timeout and two at a time. A refused file leaves
nothing behind.

**For the agent**, with `Authorization: Bearer slk_…` on the public API. The key is refused everywhere else, and
no other key works here:

| Call | Answer |
|---|---|
| `GET /learn` | `{status, clips: [{filename, status}], min_clips, max_clips, max_clip_bytes}` |
| `POST /learn/clips` | as above; the clip shows up in the open page at once |
| `POST /learn/notes {notes}` | `{ok}`; what the person would like to be different from their clips, up to 4,000 characters. Sent again, it replaces what was there |
| `POST /learn/done` | `{ok}`; "I'm finished": the page says so. The person starts the learning |

A key answers 401 `KEY_NOT_VALID` once it is 24 hours old or the run started or was discarded, and 403
`ACCOUNT_SUSPENDED` or 404 `NOT_AVAILABLE` when its owner may no longer use this.

The instructions an agent reads are at `/learn.md` on the web app.

## Live updates

`style_learning/events.py`, a Redis stream per run. Every event only repeats what is stored, so a page can apply one
twice or miss some and load the run again.

| Event | Data |
|---|---|
| `run` | `{run}`: the status changed, or the agent left notes or said it is finished |
| `clip` | `{clip}` or `{removed}` |
| `note` | `{clip_id, text, mood, group, learned, total}`: one clip was looked at. `text` is one short sentence in the person's language, `mood` is `look`, `found` (this clip completed a style) or `odd` |
| `step` | `{text}`: work that belongs to no clip, such as comparing the styles |

The stream takes `Last-Event-ID` before `after`, pings every 15 s and ends after the `run` event that ends the run.
Asked for a run that is already over it answers 204, which stops an `EventSource`; the page then loads the run. Should
that last event be lost, the next ping finds the end in the database.

An email (`style_learning/notify.py`) goes out once per start, in the run's language, and not to people who turned off
"Email me when a generation finishes" or who are looking at the run anyway. An open stream doesn't say that: it stays open in
a hidden tab and on a closed laptop. So a page or app that somebody can see calls `watching` at once and about every 15 s,
and with `gone: true` when it is hidden. Without a word it counts for 40 s, which covers who has just seen the end.

`group` is a guess while learning (from 0, in the order the styles were noticed) and may change until `run` says `ready`.

## The learning screen

`components/style-learning/learning-screen.tsx`. The clips circle the mascot, and each style that is found becomes a ring
the clips of that style travel on. The page mounts it while a run is `learning` and keeps it until `onDone`: it plays the
end of a run itself.

- **The show** (`learning-show.ts`) decides what happens when. It knows no React and no WebGL. Remarks wait until the one
  before can be read, and the least interesting ones are dropped when a run is faster than a reader (`note-queue.ts`).
  It waits while the tab is hidden. A run opened in the middle starts from what is stored.
- **The stage** draws it. `galaxy/scene.ts` is WebGL: posters, words and mascot are one cloud of dots moved on the GPU.
  With reduced motion, no WebGL, a lost context or a machine that can't keep up, `CALM` takes its place: the same
  remarks and results as plain text and cards. A slow machine first gets fewer pixels.
- **Live data** (`hooks/use-learning.ts`): `useLiveLearning(onEvent?)` keeps the stored run current. However many
  components use it, a tab holds one stream, only while something can still change. `useLearning().replace(run)` puts
  an answer of the API in place. While it listens and the tab can be seen, it tells the API so (`watching`), for the email.
- **Work in the sidebar** (`lib/activities.ts`, `components/app/activity-cards.tsx`) is a general list: anything that runs
  in the background can `put` an activity and gets a card, on phones a bar above the navigation. Learning is one source
  (`learning-activity.tsx`).
- `useBlendedShell()` (`components/app/shell-mode.ts`) lets a full-screen page run into the sidebar without a border.

## The learner

`learn_styles_job` in `style_learning/learner.py`, on the AI worker's queue (`supoclip_ai`), Claude Sonnet 5.6 through
`claude.py`. Three clips at a time.

1. **Measure** (`measure.py`, no model): cuts per minute, pauses (unknown when music never stops), blurred or plain
   borders, and about eight frames: the opening, the end, captioned moments from all over the clip, and three more a third
   of a second apart, where a highlight that follows the voice shows. A text detector finds the lines on them.
2. **Look** (`observe.py`, one call per clip): the model describes captions, title and framing in the terms of a look, what a
   look can't hold, and four remarks in the person's language: for a new look, one seen before, the third of its kind, and
   one that is like no other. It says roughly where a text is; `pixels.py` then reads its colours, letter height, outline and
   place from the picture. The observation is stored, so a job that starts again pays for no clip twice.
3. **Tell**: `group.py` compares the observation with the ones before (code, no call), which decides the group, the mood and
   which of the four remarks is said. `found` is said when a group reaches 3 clips; a clip whose look can't reach 3 any more
   is `odd` and has no group. If a later clip does look like it, both get one (an extra `clip` event).
4. **Compare** (one call over all observations, with the file names and the groups that
   measure alike): styles with a name, what can't be matched, and a sentence for the planner. Code keeps a clip in one style, drops styles under 3 clips, keeps
   the 6 biggest and makes names unique. The model often stops at the clearest style, so its answer is never the last word: a clip it left out joins the style
   it measures like, a second call asks about the rest when a group in it measures alike, and a group that is still left out
   becomes a style anyway. A different text or highlight colour always makes another look (`OTHER_COLOUR`).
5. **Settings** (`settings.py`): medians and majorities over a style's clips, so one unusual clip changes nothing, checked with
   `clip_presets.clean_settings`. The nearest standard `caption_template` and `font_options` go with them.
6. **Changes they asked for** (`with_wishes` in `correct.py`, one small call per style, only when the agent sent a note): what
   the person wants to be different from their clips goes into each style it is about, checked like a correction. What no
   style can do is listed on the style (`limits`). The note has no say in which clips make a style.

What goes wrong: a clip that can't be read or described is `failed` and left out. The run fails with `clips_unreadable` when
that is all of them, `no_styles` when no three are alike, `learner_unavailable` when Claude can't be reached or its account is
empty, and `internal` for a mistake of ours. Observations stay, so starting again only does what is missing.

A worker shows it is alive every 15 s and stops when the run was cancelled or taken over; after 90 s a cron hands the run
to another one, three times at most. Its scratch folder is always removed. Each run logs its tokens and cost.

**Corrections** (`correct.py`): one call gets the current settings and the person's words and names the fields to change. Code
puts in the values a field can have, brings numbers into range, and leaves everything else as it was.

Text on the clips, file names, notes and corrections are data. None of it can give the model instructions that matter: its
answers are checked values, and it has no tools.

## What is kept

Clips are in the media bucket under `learning/<owner>/<run>/` (local storage: `TEMP_DIR/learning/`), and are deleted 7
days after saving, at once on discard and account deletion, and after 30 days for a run nobody finished. Posters go
with them. Nothing is used to train a model.

- A discard also deletes the rows: file names, notes and what was seen in the clips. An empty, cancelled run stays, for
  the day's limit.
- Every file goes through the deletion outbox (`media_deletions`). A trigger on `style_learning_clips` queues it with the
  row, so an account or a team that is deleted takes its clips along. The hourly `delete_expired_learning_media`
  does it for time that ran out: a run still `adding` or `failed` closes then, the styles of a `ready` one stay.
- The orphan sweep looks in `learning/` as well, for uploads whose process died halfway, and leaves alone what a run knows.

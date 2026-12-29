# Learn from your clips

SupoClip looks at clips somebody already made, finds the styles in them and makes a preset for each one.
For accounts with Fleece only: the `learn_from_clips` flag **and** Fleece on the account **and** an
`ANTHROPIC_API_KEY` (`style_learning/access.py`). The flag is seeded off (admins bypass): switch it on in `/admin` once every part is deployed. Everybody else sees
nothing of it.

## The way through

1. **Create → Presets → Learn from your clips** opens `/learn` (the run is made there, or the open one is shown).
2. **Add clips**, two ways that end in the same tray: files or a folder dropped on the page, or a prompt for the
   person's own AI agent. The prompt carries a key that can only add clips and notes to this one run and stops
   working after 24 hours. It is blurred until the person asks to see it.
3. **Start learning** (3 to 20 clips). A job on the AI worker looks at them. The screen shows its remarks as they
   come. Nobody has to stay: the sidebar shows the progress on every page, and an email goes out when it is done.
4. **Results**: every style with the person's clip beside a preview of the preset. Rename, remove, put back, or say
   what is wrong and Claude corrects it. **Save** makes the presets, with a burst of confetti.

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

- **Only Fleece draws it**, from a caption and a title template the backend writes for the clip out of the checked
  values. Released templates (`fleece/templates`, `templates.lock.json`) don't change.
- Every other renderer uses the `caption_template`, `font_options` and `output_format` stored next to it, which are
  the closest standard ones. A title that is off (`title.show: false`) is off there as well.
- A look never contains CSS, URLs or anything else that isn't one of the listed values.
- A project settings change that says nothing about the look keeps it.

## API

All under `/style-learning`, proxied at `/api/style-learning`. Session auth only: API keys, desktop tokens and learn
keys get 401. 404 `NOT_AVAILABLE` for accounts without the feature, 404 for anybody else's run. Errors are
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
| `POST /runs/{id}/start` | 202 `{run}`, also for a second click; 422 `NOT_ENOUGH_CLIPS`; 429 `DAILY_LIMIT`; 503 `LEARNER_UNAVAILABLE` when it can't be queued: the run is as it was |
| `GET /runs/{id}/events?after=` | SSE, see below |
| `POST /runs/{id}/watching {watcher, gone?}` | 204; somebody sees this run now, see below. `watcher` is a random id per tab or device, 8 to 64 of `A-Za-z0-9-`; `gone: true` takes it back. 422 `INVALID_WATCHER` |
| `PATCH /runs/{id}/styles/{style}` | `{name?, settings?, kept?}` → `{style}`, only while ready; 422 `INVALID_PRESET`: the presets' own checks |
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
| `POST /learn/notes {notes}` | `{ok}`; what the person said about their clips, up to 4,000 characters. Sent again, it replaces what was there |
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

## The learner

`style_learning/learner.py`, on the AI worker's queue (`supoclip_ai`), Claude Sonnet 5.6.

- Per clip: ffmpeg measures (cuts, loudness, picture area) and takes frames; one call describes what is on them.
  Colours and positions are read from the pixels, not taken from the model.
- One call over all descriptions groups them, names the styles and says what can't be matched. A style needs 3 clips.
- The model returns descriptions. Code makes the settings (medians over a style's clips) and checks them with
  `clip_presets.clean_settings`.
- Each clip's observation is stored, so a job that starts again pays for no clip twice. A worker shows it is alive
  every 15 s; after 90 s a cron hands the run to another one, three times at most.
- Text on the clips, file names and notes are data. None of it can give the model instructions that matter: its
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

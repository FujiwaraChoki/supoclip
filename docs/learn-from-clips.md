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

All under `/style-learning`, proxied at `/api/style-learning`. Session auth only: API keys, desktop tokens and learn
keys get 401. 404 `NOT_AVAILABLE` for accounts without the feature, 404 for anybody else's run. Errors are
`{detail: {code, message}}`.

| Call | Answer |
|---|---|
| `GET /style-learning` | `{enabled, run: Run \| null, after}`; `enabled: false` for accounts without it, never an error |
| `POST /runs {locale}` | 200 `{run, after}`: a new run or the open one |
| `GET /runs/{id}` | `{run, after}` |
| `DELETE /runs/{id}` | 204; discards it, stops the job, deletes clips and keys |
| `POST /runs/{id}/key` | 201 `{key, expires_at}`; shown once, only its hash is stored, the newest 5 work |
| `POST /runs/{id}/clips` | multipart `file` → 201 `{clip}`; 409 `DUPLICATE_CLIP`, `RUN_FULL`; 413 `CLIP_TOO_LARGE`; 422 `NOT_A_VIDEO`, `CLIP_LENGTH` |
| `DELETE /runs/{id}/clips/{clip}` | 204, only while adding |
| `GET /runs/{id}/clips/{clip}/poster` · `/video` | JPEG · the clip, for a `<video>` (ranges) |
| `POST /runs/{id}/start` | 202 `{run}`; 422 `NOT_ENOUGH_CLIPS`, 429 `DAILY_LIMIT` |
| `GET /runs/{id}/events?after=` | SSE, see below |
| `PATCH /runs/{id}/styles/{style}` | `{name?, settings?, kept?}` → `{style}`, only while ready |
| `POST /runs/{id}/save` | `{presets}`: one per kept style, all or none; a taken name gets a number; 422 `NOTHING_KEPT` |
| `POST /correct {settings, instruction, locale}` | `{settings, reply}`; stores nothing; 429 `DAILY_LIMIT`, 503 `LEARNER_UNAVAILABLE` |

`after` is the id to start listening from. It is read before the run, so nothing falls between the two.

**For the agent**, with `Authorization: Bearer slk_…` on the public API. The key is refused everywhere else, and
no other key works here:

| Call | Answer |
|---|---|
| `GET /learn` | `{status, clips: [{filename, status}], min_clips, max_clips, max_clip_bytes}` |
| `POST /learn/clips` | as above; the clip shows up in the open page at once |
| `POST /learn/notes {notes}` | what the person said about their clips, up to 4,000 characters |
| `POST /learn/done` | "I'm finished": the page says so. The person starts the learning |

The instructions an agent reads are at `/learn.md` on the web app.

## Live updates

`style_learning/events.py`, a Redis stream per run. Every event only repeats what is stored, so a page can apply one
twice or miss some and load the run again.

| Event | Data |
|---|---|
| `run` | `{run}`: the status changed |
| `clip` | `{clip}` or `{removed}` |
| `note` | `{clip_id, text, mood, group, learned, total}`: one clip was looked at. `text` is one short sentence in the person's language, `mood` is `look`, `found` (this clip completed a style) or `odd` |
| `step` | `{text}`: work that belongs to no clip, such as comparing the styles |

`group` is a guess while learning (from 0, in the order the styles were noticed) and may change until `run` says `ready`.

## The learner

`style_learning/learner.py`, on the AI worker's queue (`supoclip_ai`), Claude Sonnet 5.5.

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

Clips are in the media bucket under `learning/<owner>/<run>/`, and are deleted 7 days after saving, at once on
discard and account deletion, and after 30 days for a run nobody finished. Posters go with them. Nothing is used to
train a model.

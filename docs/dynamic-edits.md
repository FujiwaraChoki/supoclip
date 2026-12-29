# Dynamic edits

Dynamic edits make a clip look cut by a short-form editor: animated captions, hard reframes and short pushes, sound
effects on cuts and graphics, a steady music bed, the odd flash at a cut, colour grades and retention overlays, each
placed on a moment that matters. An LLM finds the moments ("beats"); deterministic code decides what happens on them;
one TypeScript renderer draws every frame, in the browser and on the worker. Every timing, size and level below comes
from a frame-level study of reference edits ([Reference edits](#reference-edits)).

The feature is behind the `dynamic_edits` feature flag. With intensity **Off** and a classic caption template,
no effects code runs: cache keys, job arguments and the render path are the legacy ones (pinned by
`backend/tests/unit/test_dynamic_edits_legacy_pins.py` and the existing legacy pins). Three changes that shipped
with it do reach every clip, flag or not, so output is not byte-identical to before:

- **Hook title text:** the selection prompt gained two lines (sentence case, keep a number's sign), and
  `sanitize_hook_title` restores a dropped sign and brings a Title Case title to sentence case
  ([Title text](#hook-title)). A capitalised word is lowered only when the transcript has it in lower case, or does
  not have it at all in a Title Case title.
- **Audio:** every render path fades the last 25 ms of a clip's audio.
- **Clip end:** a settings re-render no longer extends a clip into the sentence that follows straight on.

Contents: [For users](#for-users) · [Caption styles](#animated-caption-styles) · [Hook title](#hook-title) ·
[Reference edits](#reference-edits) · [Effects](#effects) ·
[Intensity budgets](#intensity-and-budgets) · [Configuration](#configuration) · [Architecture](#architecture) ·
[Fleece](#fleece) · [Assets and drop-ins](#assets-and-self-hoster-drop-ins) · [Rollout](#rollout) · [Fallbacks](#fallbacks) ·
[Known gaps](#known-gaps) · [Troubleshooting](#troubleshooting)

## For users

### On the create screen

Open **Settings** in the composer:

- **Edits** tab: **Edit intensity** is Off, Subtle, Bold or Max.
  - **Subtle** (podcast clippers): outlined subtitles a phrase at a time, a reframe now and then, a constant music
    bed 11 dB under the voice, almost no sound effects.
  - **Bold** (Hormozi): captions on a dark pill, revealed word by word, the key word in a box or colour; punch-ins
    that hold until the next one (about 2.5 framing changes per 10 s), short 11-frame pushes on emphasis words, a
    short hit on half of the reframes, a quiet bed (−19 dB).
  - **Max** (MrBeast and clipper channels): heavy outlined caps, word by word; reframes on almost every line (about
    5.5 per 10 s, 20–35 %), louder hits, a loud bed (−6 dB) that rises in pauses, the odd 3-frame flash or 6-frame
    light leak at a real cut.
  - At every intensity zooms are reframes that hold, transitions happen only at real cuts, sound effects land only
    on visual events, the music is a steady bed and the clip ends at −14 LUFS ([Effects](#effects)).
  - Once it's on, **Fine-tune** (closed until you open it; a number on it counts what you changed) holds the
    switches that turn off what you don't want: sound effects, music (and its mood: Auto lets the AI pick
    one of seven, or pick aggressive, hype, chill, dramatic, inspiring, funny or dark yourself), zooms, transitions,
    the swearing treatment (leave, bleep, bleep and cover the mouth with a bar, bleep and pixelate the mouth; the
    captions show a bleeped word as `f***`), a progress bar, a loop ending, and GIF reactions where the server
    offers them. Camera shake, speed ramps and
    freezes and the "Wait for it" sticker are never placed automatically (no reference edit uses them); their stored
    settings stay valid and hand-made cues of those kinds still render.
  - [Fleece](#fleece) is not a choice here: it is the engine behind the edits of accounts that have it. For
    them there is no Off: every clip is made with it, at Bold unless they choose Subtle or Max.
  - B-roll, where the server offers it, is a switch under the intensity cards and works at any intensity, Off included.
- **Captions** tab: one grid of preview tiles, the classic styles first and then the
  [three animated styles](#animated-caption-styles). An animated tile is the real renderer drawing the Bold look
  over a demo scene; a classic tile is a still in the style's own font and colours. Font, size and colour sit
  behind **Customize**. An animated style works with intensity Off too ("style
  only"): the captions are drawn with the Bold look and nothing else changes.

The create screen remembers the choice on your account. If dynamic edits aren't available to you (flag off,
older backend), the request drops `edit_style` and swaps an animated caption style for its closest classic one.

### On the results page

The task's settings sheet has the same intensity and switches. Applying them to existing clips re-renders them
in the background: the clips show "Rendering edits…" until they're done. Trims, splits, merges and caption edits
of clips with dynamic edits also re-render in the background. A clip may show:

- "This video had no word timing, so captions and effects follow approximate timing." (`fx_meta.timing != "word"`)
- "Some effects were simplified for this clip." (`fx_meta.fx_level != "full"`, see [Fallbacks](#fallbacks))

### In the clip studio

The **Edits** tab in the inspector changes the clip's intensity and switches, lists the beats (click to seek,
delete one, change its kind), and edits the selected effect. "Plan edits" asks the AI for beats when a clip has
none; "Re-plan with AI" asks again. "Remove all edits" clears everything. **Grade** and **grain** live in the
**Effects** tab. The timeline gains an **FX lane** (drag to move, double-click to edit, Delete to remove,
double-click an empty spot to add a sound) and a **Music lane** showing how the bed ducks under the voice. Every
change is one undoable step. See [editor.md](editor.md#dynamic-edits).

The studio's **AI edit** field can change the same settings ("make it calmer", "no music"): it sets the `fx.*`
settings (intensity, switches, mood, censoring, grade) and can switch the captions to one of the three listed styles.

### Through the API, MCP and iOS

`POST /tasks/` takes `edit_style` ([API reference](api-reference.md#dynamic-edits)). The MCP tool
`supoclip_create_clip_task` takes `intensity` and an `edit_style` passthrough (`auto`, the default, is Bold for accounts
with Fleece and no edits for others); `supoclip_list_edit_styles` lists
the choices, and `supoclip_list_caption_templates` includes the animated styles when they are enabled. The iOS app
offers the same choices once `ios_enabled` is on for the `dynamic_edits` flag; clips rendered on the server carry
their effects for every client.

### On the homepage

The landing page has a **Dynamic edits** section (`frontend/src/components/landing/dynamic-edits-section.tsx`) that
plays one real demo clip at Off, Subtle, Bold and Max (switch while it plays), plus a Max clip with b-roll.

## Animated caption styles

Template ids live in `FX_CAPTION_TEMPLATES_DICT` (`backend/src/caption_templates.py`), separate from the seven
classic templates. Each names the classic template whose libass captions replace it when a clip renders without
the drawing stage (`ass_fallback`). Three are offered (`LISTED_FX_CAPTION_TEMPLATES`):

| Id | Name | What it does | Classic fallback | Needs |
|---|---|---|---|---|
| `highlighter_swipe` | Highlighter | The key word of a caption group in CAPS, black on an opaque rounded box (green at Bold, yellow at Subtle and Max), there on the word's first frame and gone with its group. | `minimal` | – |
| `emoji_drop` | Emoji Drop | An emoji (only one the model picked because it depicts a thing the words name: 💰, 🚗, 📈) under the caption, 0.26 W, 2 frames in, held until the caption group changes. Never a face emoji, never on a sad moment. | `tiktok` | – |
| `behind_head` | Behind Head | One giant lowercase word (Archivo Black, 0.70 W, at most 0.16 H) behind the speaker: the person is cut out (matte) and drawn over it. On a wide shot it sits at chin/neck height; on a close-up (face at least 12 % of the height) it goes across the top of the head, so the head covers only the foot of its middle letters. It hard-cuts in on a reframe and out on the next; the captions step aside while it shows. Without a person in frame the word goes in front; on an interview's stacked two-shots it is dropped. | `minimal` | face, matte |

**Unlisted styles.** `marker_circle`, `slam`, `stat_counter`, `kinetic_stack`, `decode_glitch` and
`face_doodles` (`hidden: True`) are no longer offered anywhere: not in `GET /caption-templates?include=fx`, the
`templates` of `GET /tasks/edit-styles`, the create screen, the studio picker, the AI editor's choices or MCP. They stay
valid ids, so a stored task, a draft or an API caller that uses one keeps rendering with that template's own drawers
and motion (`look: "template"`), with the fx-v2 plans for everything else. This is the safest fallback: nothing
re-renders differently from what the user picked, and no stored id becomes an error. The AI editor never switches a
draft to one.

### Intensity looks

The listed styles draw captions with the look of the clip's intensity (`FxCaptionStyle.look`, chosen by
`contracts.caption_look_for`: Off ("style only") draws Bold, a serious clip draws Subtle). Python
(`edit_fx/caption_style.py`, `LOOKS`) resolves font, size, case, outline, pill and keyword colour; fx-core
(`captions/looks.ts`, `captions/groups.ts`) groups, times and draws:

| | Subtle | Bold | Max |
|---|---|---|---|
| Font, size at 1080 wide | TikTok Sans Bold, 52 px (4.8 % W) | Poppins ExtraBold, 72 px (6.7 % W) | THE BOLD FONT, 84 px (7.8 % W), ALL CAPS |
| Group | phrase, up to 4 words, shown whole | phrase, up to 3 words, word by word | phrase, up to 3 words, word by word |
| Display time | first word − 2 frames | each word − 1 frame | each word − 1 frame |
| Entrance | none | none (the line re-centres) | 2 frames: 0.85 scale at 60 %, then 1.0 |
| Edge | black outline 0.07 em, soft shadow | dark pill (`#170904`, 85 %) behind the line, every listed style | black outline 0.09 em, hard shadow |
| Keyword | box (highlighter) or gold | CAPS, green box (highlighter) or yellow | box (highlighter) or yellow |
| Keyword rate (per 10 s, min gap) | 1.25, 4 s | 4, 1.2 s | 5.5, 0.8 s |
| Row (no layout preference) | 0.68 H | 0.55 H | 0.56 H |

Phrase groups break at sentence or clause punctuation, at a pause of 0.25 s, before "and/but/so/because…" once a group
holds two words, at a segment boundary and when full; a group stays up until the next (gaps under 0.3 s bridged), at
least 0.4 s. Bold and Max strip edge punctuation. A layout's caption row (a stacked layout's seam, the band under a
letterboxed picture) wins over the look's row. The display time is calibrated against the references with the study's
own scripts: transcript word starts sit one to three frames after the heard onset, so −1 frame shows a word about one
frame after it is heard, like Hormozi.

**Interview and mixed clips get a row per shot** (`edit_fx/caption_rows.py`, `FxCaptionStyle.rows`). The
`interview` layout composes each camera shot on its own, and one caption height can't suit them all. A `compositor`
layout that switches between frame-filling crops (or covers) and fitted graphics reports its shots the same way
(`describe_vertical_layout`, `interview_segments`: a crop or cover is `single`, a fitted shot `fit`), so its captions
sit at mid-chest on the speaker and below the picture of a graph instead of across it:

- **Two-shot (`pair`):** 0.50, on the seam between the stacked panels.
- **Close-up (`single`):** 0.65, mid-chest under the chin.
- **Graphic or b-roll (`fit`):** 0.76, on the blurred fill under the picture. It goes lower when the picture is taller
  than 16:9, so it always clears the picture by 1.5 % H.

The rows follow these rules:

- **Short shots:** a shot under 1 s (a flash or a quick reaction) keeps the previous shot's row. A clip that opens on
  one takes the next shot's row.
- **A camera cut ends the caption group on screen** (a row change; `phrase_groups(cuts=...)` /
  `phraseGroups(..., cuts)`). Words starting before the cut − 0.15 s (`CUT_LEAD`) stay in the old group, which leaves
  exactly at the cut. The rest start the next shot's groups, grouped as usual from there, and show from the cut on the
  new row. A word starting within 0.15 s before the cut goes with the next shot, so no stub flashes up for a few frames.
  Captions therefore switch exactly at cuts, never move inside a group, and never sit on another shot's row.
- **The look emoji** leaves with its group at a cut.
- **Burned-in source captions:** they push each row clear.
- **Hook title:** rows never move for it, and it never moves for them: it sits at the top, or clear of a head it would
  cover ([Hook title](#hook-title)).
- **Overlays:** the look emoji, standalone keywords, the decode accent and sticker obstacles read the row in effect
  (`PreparedScene.captionYAt`).
- **The user's position wins:** a caption edit's position pins the captions with no rows.
- **Where rows apply:** only the intensity looks, on interview layouts and on compositor layouts that mix crops and
  fitted shots. Other layouts, the hidden templates and legacy ASS captions keep one row.
- **Stacked two-shots:** automatic reframes and behind-the-head words are dropped while an interview shows its two
  speakers stacked (`panel_windows` in `video_utils._fx_ladder_setup`); a zoom would cross the seam and the panel
  edge would cut the word. Single-person shots keep theirs.

In the studio, the stored `vertical_layout` keeps the shots (`segments`) and the burned-in `caption_band`. Preparing a
session then seeds `EditDocument.captionRows` on the source clock: `{y, rows}`, where `y` is the automatic caption
position the rows replace. Server export and browser draw both map the rows through the draft's segments
(`studio_caption_rows` / `studioCaptionRows`, pinned by `shared/fx/fixtures/{rows,scene}`).

Rows stop applying as soon as the user places the captions: `captions.y` changes, the caption layer moves vertically,
or the frame is no longer the full vertical picture. A caption's own transform pins that caption, and dragging starts
from where its row drew it. Combining drafts rebases each part's rows. Sessions prepared before rows existed have no
`captionRows` and keep one row.

Studio: the draft seeds font, size, case, words per line, accent and the pill switch from the look
(`editor_service._look_caption_seed`), and the user can change them; the motion and outline follow the look of the
draft's intensity. The studio's caption timeline still lists fixed word groups; the preview and export draw phrase
groups (a per-caption move made from the timeline applies when its first word starts a phrase group).

Sizes are in units of `min(W, H) / 1080`, so styles survive the 720p cap. Non-Latin text falls back to the system
Noto fonts on both renderers. The server canvas never searches for a font itself: a script missing from
`FONT_FALLBACK` (`layout.ts`) is drawn as empty boxes. Scripts with joined letters (Arabic, Hindi, Tamil, ...) get no
letter spacing and are never drawn letter by letter, and right-to-left lines start on the right (`script.ts`).

## Hook title

The hook title is the AI-written headline shown for the first seconds of a clip (`hook_title`, 0.12 s to about 4 s). On
a Dynamic edits clip it is drawn by fx-core (`frontend/src/lib/fx/core/hook.ts`, scene field `FxScene.hook`, an
`FxHookTitle`), in the browser and on the worker from the same code. Python resolves the text, font, accent, look,
caption template and window (`backend/src/edit_fx/hook_title.py`); fx-core picks the style from the template, lays the
title out, sizes and places it. Every clip that goes through the Dynamic edits render gets this title, also one whose plan
only adds sound. Classic clips (intensity Off with a classic template) keep the libass title exactly as before.

The style follows the caption template (`HOOK_VARIANTS`), so the title belongs to the captions under it:

| Style | Templates | Look |
|---|---|---|
| Stack | TikTok, Minimal, Podcast, Behind Head, Emoji Drop, Highlighter, Stat Counter, and any template not listed | a white label that hugs every line, drawn as one shape (corner radius 0.34 em, also where two lines differ in width; lines closer than 0.5 em in half-width share an edge); near-black type `#0B0B0F`, 80u (7.4 % W), one label 1.4 em tall per line, 0.42 em of label beside the text; soft shadow. Key words get a marker box in the accent |
| Outline | Default, Marker Circle, Face Doodles, Slam, Kinetic Stack, Hormozi, MrBeast, Neon, Decode Glitch | type straight on the picture, 92u (8.5 % W; Slam and Kinetic Stack 98u), lines 1.14 em apart, outline 0.1 em with round joins, soft shadow; every outline is drawn before any fill. Key words take the accent as their colour (Hormozi: a green box). Own colours: MrBeast yellow with red key words, Neon cyan with a magenta glow, Decode Glitch a magenta offset shadow |

| | |
|---|---|
| Type | Poppins ExtraBold for the listed styles (a font the user picked instead wins), other templates their caption font, never a regular weight (TikTok Sans Regular becomes Bold); sentence case as written (an unlisted all-caps template keeps capitals) |
| Lines | balanced; one line under 62 % of the text width, else two or three (see Size); at most 0.88 W; never under the style's floor (58u stack, 64u outline) unless one word is wider than the frame. Text without spaces (Chinese, Japanese, Korean) breaks between characters |
| Key words | numbers first, then power words (never, secret, million, …), at most two; a marker box covers the word, not its comma. The accent is the captions' keyword colour; one too pale or too dark becomes `#FFE45C`, and a template with its own accent keeps it |
| Motion | in over 260 ms (0.86 → 1.035 → 1, fade over the first 120 ms), marker boxes wipe in left to right from 200 ms (180 ms each, the second 80 ms later), out over the last 200 ms (fade, 1 → 0.96). Subtle is 10 % smaller with no overshoot; Max tilts the title −2° |
| Clock | edit time, so a speed ramp or freeze moves it like the captions |

**Size** follows the title (`hookBlock`): a few words that fit one line grow up to 1.2 times the style's size; most
titles take two lines, a little larger when they are short and down to 85 % for a long one; only then a third line,
which shrinks to the style's floor.

**Placement** (`placeHook`): the title's home is the top of the frame, top edge at 11 % of the height, centred, on
every clip. It leaves home in one case only: it would cover a head there, in at least a quarter of the window's face
samples. A face at least 5 % H tall counts as covered when the title hides more than 18 % of its box, 30 % of its eyes
or of its nose and mouth, or lies mostly between its brow and chin; at home, hiding 22 % of the head with its hair
counts too (or a last shot, after a camera cut, covers one throughout: it leaves at that cut). Then it sits right beneath that head, 2 % H under the
lowest chin, if there is room: clear of the captions fx-core draws, of any other head, and ending no lower than
64 % H. When that only holds until a camera cut (a caption row change, or the main head jumping in the face track),
the title is judged on its opening shot and leaves at the cut, as long as it showed for 2.2 s. Without room it
takes the place between 11 % and 80 % H that hides least of any face (hair and chest before eyes and mouth), also below
the captions, at 80 % of its size when only that clears a face, or it leaves at the cut that brings the face; it stays
at home when nowhere is clearly better. A title moved or resized by hand keeps where it was standing: the drag
saves `textTransforms.hook.anchor` (`top`, the automatic `scale`, and `end` when it left early), the offset starts there,
and later face or caption changes no longer place it. An offset without an anchor is older (or was made on a classic
title) and keeps the first rule: only the 18 % test, only beneath the head, otherwise home. `hook.avoid` names rows of text fx-core does not draw (libass captions, lines
burned into the source); the title keeps off them. Captions, letterbox bands and stickers never move it (a placed sticker keeps off it), and the studio's
offset adds to wherever it sits. A title needs the face track, so a render with a title runs the face analysis even
when no cue needs it.

Classic clips use the same rule (`media/caption_placement.py`), in every output format: `heads_in_composed_picture`
runs the layout's own graph over the title's seconds, at 8 frames a second, and detects faces in the result.

**Without the drawing stage** (`FX_RUNTIME=off`, the safe and none levels) libass burns
the title (`build_hook_title_ass(heavy=True)`): Poppins ExtraBold in white, about 6 % W, black outline and a soft dark
halo, numbers and power words in the template's accent, no boxes; top of the frame, or on the seam of a stacked
opening.

**Studio.** The hook title is its own layer over the preview: `drawEditorTextLayer` draws the same title with
`hookOps`, and the selection box is the title (`hookBounds`). The draft's hook transform is an offset from the title's
position and a scale; its font and accent are the draft's caption font and accent (`studioHook` ==
`editor_fx_render.studio_hook`, pinned by `shared/fx/fixtures/scene`).

**Title text.** `ai.sanitize_hook_title(raw, source_text=…)` gives a bare number back the sign the speaker used
("90 of guests" → "90% of guests", only when every mention in the clip's transcript carries it) and brings a Title
Case headline to sentence case, so one task's titles read alike. A capitalised word is lowered only when the
transcript has it in lower case (or, in a Title Case title, does not have it at all); names the transcript
capitalises in mid-sentence, and words it never shows in lower case, keep their capital. The prompt asks for both.

## Reference edits

The behaviour above and below follows a frame-level study of 26 reference clips (Alex Hormozi current and classic,
MrBeast, Diary of a CEO, Modern Wisdom, Flagrant clips, Iman Gadzhi; 30 fps frame strips, cut and zoom tracking,
caption events against energy onsets, demucs-separated sound). The rules that matter most:

1. Nothing animates slowly: captions, boxes and emoji land in 0–2 frames.
2. A zoom is a reframe that holds until the next one, alternating in and out; it never bounces back on a timer.
3. Transitions are rare; 98–100 % of cuts are hard.
4. Sounds follow visual events (cuts, graphics), not words; mostly short low hits, booms and pops.
5. Music is a steady bed 6–19 dB under the voice, not a −30 dB whisper that pumps.

The sample renders and their measurements against the references are kept outside the repository (see the PR).

## Effects

What the resolver can place (cue kinds in `backend/src/edit_fx/contracts.py`, drawers in
`frontend/src/lib/fx/core/`):

- **Accents**: the caption style's mark: a keyword box or colour (at most one per caption group), an emoji, a
  behind-the-head word. Unlisted styles keep their own (circle, slam, counter, sticker, …).
- **Reframes** (`zoom` mode `punch`): a hard step to 110–115 % (Subtle), 112–120 % (Bold) or 120–135 % (Max) about the
  face, held until the next reframe ("out", back to the base framing) or the next real cut. Placed on beat key words
  and sentence starts one frame early, at least 1.2 s (Bold) / 0.8 s (Max) apart; never across a stacked layout's
  panels (`reaction`, `stack`, `overlap` and `gaming` layouts get none, and an interview's stacked two-shots drop
  theirs).
- **Nudges** (`zoom` mode `nudge`): +6–10 % over 11 frames, nearly linear with a soft landing, held; between two
  reframes they alternate with an 11-frame ease back out (`pull`), so they never stack. Slow baseline pushes
  (`kb<n>`) only at Subtle and style-only.
- **Transitions** at real cuts only: a 3-frame white flash (0.6, 0.95, 0.3) or a 6-frame warm light leak. Bold
  places at most one per 40 s and only on passage breaks; Max one per 20 s. Whip, spin, zoom-through and glitch
  transitions stay available by hand in the studio, never automatically.
- **Not automatic**: camera shake, flash/glitch/desaturate hits, speed ramps, slow-motion tails, freezes, emoji
  bursts, risers and the "Wait for it" sticker. Hand-made cues of those kinds still render (time warp needs
  `FX_WARP=on`).
- **Sound effects** on visual events only: a short low hit or boom one frame before half of the Bold reframes and
  60 % of the Max ones, a pop with every third emoji, a boom with a behind-the-head word, a short whoosh two frames
  before a flash. Plain talking gets none. The sound ids (whoosh, impact, pop, riser, record scratch, boom, cash
  register, ticker, slap, stamp, glitch, tape stop) are unchanged; unlisted styles keep their own sounds.
- **Bleeps**: a 1 kHz tone over every swear, optionally with a black bar or pixelation over the mouth (from face
  landmarks). Bleeps ignore budgets. No bleeps with approximate timing, and none with intensity Off. The captions
  mask every word a bleep covers by at least 30 ms: the first letter stays and every later letter becomes a star
  (`fuck` → `f***`, `edit_fx/censor.py`, mirrored by fx-core `censor.ts`). Bold and Max strip edge punctuation but
  keep the stars.
- **Music bed**: one of 53 curated CC0 beds in seven moods (hype, chill, dramatic, funny, inspiring, dark,
  aggressive; Auto follows the beat model, which keeps aggressive for heated rants, call-outs and roasts and never gives it to a sincere moment),
  looped as a steady bed: about 11 dB under the voice at Subtle and 19 dB at Bold, constant; 6 dB under it at Max,
  rising about 7 dB in pauses (slow 0.25/0.6 s ramps, joined across short gaps, so it never pumps). Each mood has
  7–8 curated beds and the plan picks one by seed. Aggressive beds sit 4 dB and hype beds 2 dB above those levels
  (`MOOD_MUSIC_TRIM_DB` in `resolver.py`): a drill beat under a rant should be felt, not whispered.
- **Grades**: punchy, warm, teal & orange, noir, VHS, dream; Auto picks punchy at Max and none otherwise. **Grain**
  is optional.
- **Retention**: a progress bar along the bottom, a loop ending (the last 0.4 s crossfades into the first frame,
  music seam included), and a "Wait for it…" sticker before a payoff.
- **Reactions**: an optional GIF picture-in-picture on the funniest moments, with "via GIPHY" attribution. Off
  unless the server has `REACTIONS_PROVIDER=giphy` and a key, and the user switches it on.

**Serious mode**: when the beat model marks a clip as serious (grief, illness, violence, tragedy), it gets Subtle
budgets and the Subtle caption look whatever the intensity, no comedic sounds, emoji, doodles or reactions, and an
"inspiring" bed. Bleeps stay. Independently, a clip whose words mark a vulnerable moment (crying, died, funeral, …)
never gets a punchline or a comic tone from the beat model (`beats._sincere_guard`), and no emoji lands on a sad beat.

## Intensity and budgets

Rates per 10 s of edited duration (`per10_cap`: round half up, at least one from 6 s), with the minimum gap. "Style
only" is a listed caption style with intensity Off. The source of truth is the tables at the top of
`backend/src/edit_fx/resolver.py`.

| Family | Style only | Subtle | Bold | Max |
|---|---|---|---|---|
| Reframe events (in + out) | – | 1.2 / 3.0 s | 2.6 / 1.2 s | 5.5 / 0.8 s |
| Reframe size | – | 110–115 % | 112–120 % | 120–135 % |
| Nudges (11 frames) | – | 0.5, +5–6 % | 2.5, +6–8 % | 4.5, +8–10 % |
| Keywords (one per caption group) | 4 / 1.2 s | 1.25 / 4 s | 4 / 1.2 s | 5.5 / 0.8 s |
| Emoji (emoji drop) | 1 / 3 s | 0.5 / 6 s | 1 / 3 s | 2.5 / 1.5 s |
| Behind-the-head words | 1 per 20 s | 1 per 30 s | 1 per 20 s | 1 per 12 s |
| Hits on reframes and cuts | – | – | 50 % | 60 % |
| Sound effects (cap / gap) | style sounds, 10 per min / 1.0 s | 6 per min / 2.5 s | 18 per min / 0.8 s | 36 per min / 0.35 s |
| Transitions at real cuts | – | – | 1 per 40 s, passage breaks | 1 per 20 s |
| Music bed under speech / duck (aggressive +4 dB, hype +2 dB) | – | about −11 dB / 0 | about −19 dB / 0 | about −6 dB / 7 dB |
| SFX bus gain | −16 dB | −20 dB | −16 dB | −10 dB |
| Grain (when on) | – | 0.15 | 0.20 | 0.30 |

Levels are calibrated on rendered clips measured with the study's own scripts: hits sit about 16 / 12 / 5 dB under the
separated voice peak and the bed about 11 / 19 / 6 dB under the voice during speech. Hidden templates' own accents
keep their old family budget (accents 10 / 20 / 40 per minute).

Global rules (in order): serious mode; bleeps; quiet zones (nothing starts in the first 0.25 s except caption marks,
nothing in the last 0.3 s unless the loop ending is on; a held reframe may run to the end); no zoom or transition
inside B-roll or reaction windows, no zoom starting within 0.4 s of a transition or holding across one; nothing in
the top 20 % while the hook title shows. Effects you add or delete in the studio survive a re-resolve: reframe,
nudge and cut-hit ids are frame numbers (`z<frame>.zoom`, `n<frame>.zoom`, `e<frame>.sfx`) and keyword ids word
numbers (`w<n>.kw`), so a deleted one stays deleted while its moment stays.

**Loudness.** Generation normalises the voice to −14 LUFS, then measures voice and bus together and moves the whole
mix back to −14 LUFS (`fx_audio.measure_mix_lufs`, ±12/+6 dB), before a −1.7 dBFS limiter, so the encoded clip reads
−14 LUFS ± 0.5 with a true peak at or under −1 dBTP.

## Configuration

`backend/src/edit_fx/env.py` is the only reader. Unknown values fall back to the default. Set them on the API, the
video worker, the AI worker and every [remote render worker](render-worker.md#dynamic-edits-renderer-deno);
`docker-compose.yml` passes them through the `&worker-environment` anchor.

| Variable | Default | Purpose |
|---|---|---|
| `EDIT_PLAN_LLM` | `LLM` | Model for beat tagging (`provider:model`) |
| `EDIT_PLAN_TIMEOUT_SECONDS` | `45` | One beat-tagging call; past it the clip uses heuristic beats |
| `EDIT_PLAN_DAILY_LIMIT` | `100` | Studio "Plan edits" requests per user per day (refunded on failure) |
| `FX_RUNTIME` | `deno` | `off` is the kill switch: no drawing stage, clips render at level safe (sound effects, music and bleeps stay). `legacy` is the operator brake: no FX chain at all, every FX render (generation, resume, re-renders, clip edits, studio export) takes the legacy render, level none |
| `FX_DENO_BIN` | `deno` | The deno binary |
| `FX_WARP` | `on` | `off` disables speed ramps and freezes everywhere |
| `FX_RENDER_TIMEOUT_SECONDS` | `max(900, 6 × clip seconds)` | Wall-clock limit for one FX render |
| `FX_LIBRARY_DIR` | `/app/fx_library` | Self-hoster drop-in sounds and music |
| `FX_LOUDNORM` | `static` | `static` (measured voice gain) or `dynamic` (the old one-pass loudnorm) |
| `FX_CHAIN_MODE` | `pipe` | `file` makes the drawing stage write a file instead of piping, if pipes prove flaky. The file is an intermediate in the render's scratch directory, about 11 GB per minute of clip at 1080×1920 with grain (measured), per render in flight |
| `FLEECE_RUNTIME` | `on` | `off` is the kill switch for [animated graphics](#fleece): every clip renders without them |
| `FLEECE_PLAN_MODEL` | `gpt-6-luna` | OpenAI model that picks and times the graphics (needs `OPENAI_API_KEY`) |
| `FLEECE_PLAN_EFFORT` | `medium` | Its reasoning effort |
| `FLEECE_PLAN_TIMEOUT_SECONDS` | `240` | The whole plan, one repair included |
| `FLEECE_RENDER_TIMEOUT_SECONDS` | `420` | Drawing and encoding one clip |
| `FLEECE_CONCURRENCY` | `2` | Chrome processes per clip |
| `FLEECE_THREADS` | `4` | Default thread budget up to 1080p, split 2:1:1 across decoding, filtering and encoding (rounded up). Per-stage cap above 1080p. |
| `FLEECE_PICTURES` | all | Where photos come from: a list of `pexels`, `wikimedia`, `openverse`, or `off` |
| `PICTURES_USER_AGENT` | empty | Who is asking, for Wikimedia: `Name/1.0 (contact)`. Empty: no searches there, only article look-ups |
| `OPENVERSE_CLIENT_ID`, `OPENVERSE_CLIENT_SECRET` | empty | Free registration with Openverse; without it about ten searches a day |
| `FLEECE_MAX_RENDERS` | `2` | Concurrent clips per process from analysis of the finished base through rendering. Other clips can still be in planning. |
| `FLEECE_BIN` | empty | Another way to start the engine; empty finds `fleece` on the path |
| `REACTIONS_PROVIDER` | `off` | `giphy` enables GIF reactions (hosted stays `off` until legal review) |
| `GIPHY_API_KEY` | empty | Needed with `REACTIONS_PROVIDER=giphy` |

## Architecture

Clocks: **S** is source-clip time (words, beats, stored cues), **E** is edit time after cuts, **F** is final output
time after the time warp. Generation is S == E.

1. **Beats** (`backend/src/edit_fx/beats_llm.py`): one pydantic-ai call per clip returns word ids, never
   timestamps: hook, emphasis, number, punchline, swear, emotional turn, payoff, build, with strength, tone, an
   emoji, a sticker label, the clip's mood and sensitivity. Code validates them (`beats.validate_llm_plan`), adds
   every listed swear (`edit_fx/swears.txt`, several languages), and caches them in Redis for 14 days and on the
   clip's sidecar. Beats don't depend on intensity, so changing intensity never calls the model again. Without a
   model, on timeout or error, `beats.heuristic_beats` runs and PostHog gets `edit_beats_fallback {reason}`.
2. **Resolver** (`edit_fx/resolver.py`): pure and deterministic (seeded by task and clip). Beats + intensity +
   style → a typed `FxPlan` of cues, with the budgets above. Reads only the committed asset manifest.
3. **Renderer** (`frontend/src/lib/fx/core`): one TypeScript library draws every cue on a canvas. The studio
   preview, browser export and Deno worker all import the same TypeScript source. The worker draws
   with `@napi-rs/canvas`.
4. **The render chain** (`backend/src/media/fx_chain.py`), three processes joined by pipes:
   - **P1** ffmpeg: the framing head and B-roll (and a reaction PiP and matte) → raw RGBA frames.
   - **P2** deno (`src/fx_runtime/main.ts`): draws each output frame through the warp, the hook title included.
   - **P3** ffmpeg: the ASS layer (classic captions, recap point labels), the audio mix (`media/fx_audio.py`: voice
     through the warp, bleeps, SFX and music bus, ducking, static loudness) and the encode.
   - Face tracking (YuNet with landmarks) and the person matte (PP-HumanSeg) run before P1 only when the plan
     or the hook title needs them (`media/fx_analysis.py`), from one decode at 6 fps.
   - The 720p cap still runs last.
5. **Storage**: `tasks.edit_style` holds the choice; `generated_clips.fx_meta`
   (`{fx_level, timing, intensity, template}`, and `graphics` where animated graphics were asked for) marks FX clips.
   A clip with graphics says `full` there, which apps from before them understand; the sidecar says `fleece`. The clip's `.source_map.json` sidecar holds
   `edit_style`, `edit_beats`, `edit_fx` (the plan, S time), `face_track`, `fx_level`, `edit_fx_warp` (the warp
   actually rendered) and `vertical_layout`. Re-renders reuse the plan when nothing changed, re-resolve on a
   style change, and re-anchor beats after a cleanup change without calling the model.
6. **Jobs**: generation renders FX clips in the video worker. Settings re-renders and FX clip edits run as
   `fx_clip_job` (the API answers 202 and the client polls `GET /tasks/{id}/clip-jobs/{job_id}`). One job per task
   at a time: while one is queued or running, another edit answers 409 `CLIP_JOB_IN_PROGRESS` with that job's
   `job_id` (Redis `fx_clip_job:task:{task_id}`, cleared when the job ends and ignored once the job is stale by
   the status route's rules). The job holds the task's row lock for the whole render, so its edit transaction
   turns `idle_in_transaction_session_timeout` off for itself (`SET LOCAL`); the job's own budget bounds it. The studio's
   "Plan edits" runs `edit_fx_plan_job` on the AI worker, its face/matte analysis `editor_fx_analysis` on the
   video worker, and its server export renders the document's `fx` through the same chain.

### The deno and napi canvas requirement

The worker image pins deno 2.9.8 (`ARG DENO_VERSION` in `backend/Dockerfile`) and bakes the `@napi-rs/canvas`
0.1.80 cache into `DENO_DIR` at build time; renders run `--cached-only --frozen` with narrow permissions and need
no network. A source checkout runs `cd backend/src/fx_runtime && deno install --frozen` once. Check a machine
with `cd backend/src/fx_runtime && deno task selftest` (one JSON line ending in `"ok":true`). Details:
[render-worker.md](render-worker.md#dynamic-edits-renderer-deno).

### Observability

- PostHog `fx_render {intensity, template, fx_level, cues, warp, duration_ms, p1_ms, p2_ms, p3_ms, analysis_ms,
  library_fingerprint}` for every FX render.
- PostHog `fx_render_failed {stage, level, error, template, intensity}` on each downgrade; `stage` is one of
  `p1`, `p2`, `p3`, `q`, `output`, `timeout`, `setup`, `analysis`, `av_check`.
- PostHog `edit_beats_fallback {reason}` when heuristic beats replace the model. No transcript text is sent.
- Logs (Axiom) carry `fx_render_failed level=… error=…` (generation) and `fx_render_failed surface=studio
  stage=…` (studio export), plus warnings that degrade one part of a render: `fx_bus_failed` (no SFX or music),
  `fx_analysis_failed` (no face or matte), `fx_atlas_unavailable` (no emoji). Render timings are in the
  `fx_render` event.

## Assets and self-hoster drop-ins

Built-in assets are committed in `backend/src/fx_assets/`, so nothing is downloaded at run time and everything is
licence-clean:

- `sfx/`: 74 sound effects, 4–8 takes per sound id, CC0 1.0. They are edited from Freesound.org uploads whose
  authors released them under CC0; each source's licence was checked on its Freesound page.
  `SOURCES-CC0.txt` lists every file with its Freesound URL, author, original title and the processing.
- `music/`: 53 curated, seamlessly looping beds, 7–8 per mood, CC0 1.0 (from Free Music Archive, Freesound and
  OpenGameArt tracks whose authors released them under CC0). `music/SOURCES-CC0.txt` lists every bed with its source
  page, author and original title; `music/beds.json` adds tempo, key and the date each licence was checked.
- `emoji/`: an atlas of Noto Color Emoji glyphs (`build_emoji_atlas.ts`, OFL-1.1).
- `manifest.json`: hashes, durations, levels and each sound's source (`write_manifest.py`).

The bleep is not a file; the mixer generates its 1 kHz tone.

**Sound files.** 48 kHz 16-bit PCM WAV, mono or stereo as recorded, sample peak −6 dBFS, at most 2.5 s, named
`sfx/<sound>-<name>.wav`. The mixer reads that format directly, without ffmpeg, and every browser decodes it. The
mix levels (`SFX_TRIM_DB`, the bus gain) assume the −6 dBFS peak, and each sound's takes are loudness-matched to each
other. All 74 files take 10.8 MB.

**Which take plays.** A cue's `variant` names one take: variant *v* is the *v*-th entry for that sound in
`write_manifest.py` `SFX_FILES`. The resolver sets it to `seed % takes` from the built-in manifest, and sounds added
in the studio or by the AI edit use variant 0, the most neutral take. The file therefore depends only on the
document, and the server mix, the studio preview and the browser export play the same one. Riser takes alternate
1.5 s and 2.5 s, so an even variant is a 1.5 s riser and an odd variant a 2.5 s one. A variant past the end falls back
to variant 0.

**Adding a sound.** Add a CC0 (or self-made) file under `sfx/` at the format above, with a row in `SOURCES-CC0.txt`.
Append its name to the sound's list in `SFX_FILES`; appending keeps every existing variant number. Then run
`cd backend && .venv/bin/python scripts/fx/write_manifest.py`. The tests check the hashes and levels, that every file
has a CC0 provenance row, and that the resolver fixtures use the manifest's take counts. When a count changes, also
update `SFX_VARIANTS` in `scripts/fx/gen_resolver_goldens.py` and `tests/fixtures/fx_resolver/builders.py`, then
regenerate the goldens with `gen_resolver_goldens.py --accept`; only the variant numbers in them change.
`scripts/fx/synth_sfx.py` keeps the older synthesised set as a code-only alternative that writes drop-ins.

**Music beds.** `music/<mood>-<name>.mp3`, ids like `aggressive-tlc` (the file name without `.mp3`): aggressive, chill,
funny and hype have 8 beds, dark, dramatic and inspiring 7. Each is one whole-bar loop cut from its track, its seam
crossfaded, set to −20 LUFS integrated (the level the mixer assumes for built-ins, `assets.BED_MEAN_DB`) and encoded as
MP3 128 kbit/s CBR, 48 kHz stereo, with its gapless header; the 53 files take 61 MB. An MP3 smears its first and last
milliseconds, so each file holds 100 ms of the loop's own audio before and after the loop: the manifest's `loop_start`
(0.1 s) says where the loop begins and `loop_seconds` how long it is (to the sample), and the server mix, the studio
preview and the browser export all tile `[loop_start, loop_start + loop_seconds)` and never play the padding. Plans
and documents saved before these beds name the old one-per-mood ids (`hype`, `chill`, …); those play the first
built-in bed of the bed's mood (`mix_bed_file`, `bedAsset`).

**Adding or changing a bed.** The beds are imported from a curated library kept outside the repo (`catalog.json` plus
48 kHz 16-bit stereo `masters/<id>.wav`): `cd backend && .venv/bin/python scripts/fx/import_music.py
/path/to/music-library` rewrites `music/` (the MP3s, `beds.json`, `SOURCES-CC0.txt`), then `write_manifest.py`
measures and hashes them (`make fx-assets MUSIC_LIBRARY=/path/to/music-library` runs both). Only CC0 tracks are
accepted. The resolver fixtures read the beds from the manifest, so regenerate the goldens with
`gen_resolver_goldens.py --accept`; only the music lines (bed id, level) and plan hashes may change.

`GET /fx/assets` serves the manifest with content-addressed URLs so the studio preview plays the same files.

To use your own sounds or music, drop files into `backend/fx_library/` (mounted at `FX_LIBRARY_DIR`), like fonts:

- `sfx/<sound>[-<name>].{wav,mp3,m4a,ogg}`, where `<sound>` is one of `whoosh impact pop riser record_scratch boom
  cash_register ticker slap stamp glitch tape_stop`.
- `music/<mood>-<name>.{m4a,mp3,wav}`, where `<mood>` is one of `hype chill dramatic funny inspiring dark aggressive`.
  A mood's drop-ins replace all of its built-in beds; a drop-in plays from its first sample (it has no `loop_start`)
  and loops with a short crossfade.

Drop-ins never change the plan. At mix time they replace the built-in files for that sound or mood (picked by
`seed % count` in file-name order) and are gain-normalised. Risers are first narrowed to the drop-ins closest in
length to the cue's built-in variant (1.5 s or 2.5 s), so give risers of both lengths. **Every render machine must mount the same library**, or previews and renders differ; each
render logs a `library_fingerprint`. Only add files you have the rights to publish.

## Performance

Budget (60 s clip at 1080×1920): stage-2 wall time with effects, **including face/matte analysis**, at most
**2.0×** the classic render; over **3.0×** blocks the release. Intensity off with a classic template runs no new code
(+0). The deno compositor's target is a mean of 35 ms per frame or less (p95 80 ms or less).

`backend/scripts/fx/bench_fx.py` renders a synthetic 60 s 1080×1920 clip (152 transcript words) through
`VideoService.create_single_clip` for each mode and reads the chain's own timings (`FxResult.timings`, the same
numbers the worker logs as `fx_chain … timings=`). Beats come from the heuristic, so the beat model's time (≤6 s,
concurrent with B-roll planning) is not included. The process is pinned to 4 cores, the per-chain budget.

```bash
cd backend && .venv/bin/python scripts/fx/bench_fx.py --runs 2 --json bench.json   # ffmpeg + deno 2.9.8 on PATH
```

Measured 2026-11-14 on the development laptop (x86_64, 32 cores, pinned to 4; ffmpeg n9.0.2, deno 2.9.8), median
of 2 runs:

| Mode | Template | Cues | Stage 2 (s) | × classic | FX chain (s) | Analysis (s) | P1‖P2‖P3 (s) | P2 draw (s) | P2 ms/frame |
|---|---|---|---|---|---|---|---|---|---|
| Classic (off) | default | – | 44.0 | 1.00 | – | – | – | – | – |
| Style only | marker_circle | 9 | 62.2 | 1.41 | 45.4 | 4.6 | 40.6 | 30.2 | 16.8 |
| Subtle | slam | 17 | 60.5 | 1.37 | 44.9 | 4.6 | 40.0 | 29.1 | 16.2 |
| Bold | slam | 44 | 77.4 | 1.76 | 61.5 | 4.6 | 56.6 | 45.5 | 25.3 |
| Max | slam | 74 | 70.0 | 1.59 | 55.2 | 4.5 | 50.4 | 40.5 | 22.5 |
| Bold, behind head | behind_head | 41 | 69.3 | 1.57 | 54.1 | 4.7 | 49.1 | 40.8 | 22.7 |

P1, P2 and P3 run as one pipe, so their times overlap; "P2 draw" is the compositor's own drawing time, which
dominates the pipeline. The audio bus and voice loudness pass take 0.1–0.2 s together. Every mode is within the
2.0× budget and none is near the 3.0× blocker. The compositor averages 16–25 ms per frame, inside the 35 ms target.

Caveats:
- These numbers predate the cut to three listed styles: the bench still renders the unlisted `marker_circle` and
  `slam` templates (`bench_fx.py`). Re-run it with the listed styles before quoting it for the rollout gate.
- The laptop was busy during the run: a Docker image build, a sample-render job and a pytest run shared the
  machine (load average 6–15). The first run was 15–35 % slower than the second (bold 93.8 s against 61.1 s,
  classic 47.1 s against 40.9 s); the second, quieter run gives 1.22–1.55×.
- The source is a lavfi test pattern, so there is no real face: analysis decodes and runs detection but finds
  nothing, and behind-head text has no matte windows. With a real speaker, analysis also builds the matte (budget
  ≤3 s).
- **Still owed for the rollout perf gate, before the flag opens beyond admins:** the same bench on sora (render worker) and on the
  prod host, a 10-clip FX settings re-render job, and the arm64 napi canvas load.

## Rollout

The migration `backend/src/migrations/sql/20261114_0001_dynamic_edits.sql` adds `tasks.edit_style`,
`generated_clips.fx_meta` and seeds the `dynamic_edits` flag off on web and iOS with admins bypassing.

1. Deploy order: migration → video workers, render workers and the AI worker (new image) → API → frontend.
   Roll back the other way, flag first.
2. Dark: admins only. Watch `fx_render`, `fx_render_failed`, `edit_beats_fallback`. If more than 1 % of renders
   fall back, set `FX_CHAIN_MODE=file`. Check the scratch disk first: the file is about 11 GB per minute of clip at
   1080×1920 with grain (measured), for every render in flight.
3. Open on web in `/admin` → Feature Flags (`web_enabled`). Set the tours' `releasedAt` in
   `frontend/src/lib/feature-tours.ts` to that day.
4. iOS: `ios_enabled` once an iOS build sends `edit_style`. Server-rendered clips already carry the effects for
   every client.

With the flag off, a request that turns effects on (an active intensity, or an animated template) returns 403
`DYNAMIC_EDITS_NOT_AVAILABLE` before any charge. Clips that already have effects keep working: re-renders, font
changes and studio exports. In the studio "already has effects" always means the saved draft, never the document a
request carries: saving, exporting, the AI edit, "Plan edits" and the face analysis all compare against it.

**Operator brake.** Turning the flag off stops new effects, but tasks that already store an edit style still render
through the FX chain on resume and re-render, and `FX_RUNTIME=off` only drops them to level safe. `FX_RUNTIME=legacy`
on the workers forces the legacy render for everything (level none: classic captions from the template's fallback,
the libass hook title, no sound effects, music or bleeps); clips show "Some effects were simplified". Stored styles
and plans are kept, so removing it and re-rendering brings the effects back. Feature tours: `dynamic-edits` (create screen) and `dynamic-edits-studio`, both
`requiresFlag: "dynamic_edits"`; the announcement loop is rendered by
`backend/scripts/fx/render_tour_media.py` through the real chain.

## Release checklist

Tick these in order before opening the flag on web (Phase 2). Items marked *done on the branch* were checked
when the feature branch was finished; repeat them if the code changes.

**Before merging**

- [ ] Full backend suite with PostgreSQL and Redis, `FX_CHAIN_REAL_DEPS=1 pytest tests/unit/fx_media` with
      deno 2.9.8 on the path, and the drift checks `scripts/fx/gen_fixtures.py --check`,
      `gen_resolver_goldens.py --check` and `gen_scene_fixtures.py --check` (*done on the branch*).
- [ ] Frontend `pnpm run lint`, `pnpm exec tsc --noEmit`, `FX_REQUIRE_FIXTURES=1 pnpm run test`, and the
      Playwright polish config including `e2e/editor-effects.spec.ts` and `e2e/fx-parity.spec.ts`
      (*done on the branch*).
- [ ] `cd backend/src/fx_runtime && deno task test` passes with the shared TypeScript source.
- [ ] `deno task test` and `deno task selftest` in `backend/src/fx_runtime`; MCP tests.
- [ ] Off stays legacy: `test_dynamic_edits_legacy_pins.py` and `test_dynamic_edits_off_is_legacy.py` green.
- [ ] The `fx-media-ffmpeg61` CI job green on GitHub (only emulated locally so far).

**Image and machines**

- [ ] The Docker image builds with deno 2.9.8 and the baked npm cache; `docker run --rm --network none <image>
      .venv/bin/python -m src.media.fx_selftest` passes on amd64 (and arm64 if a render host uses it).
- [ ] Bench on sora and on the prod host: `backend/scripts/fx/bench_fx.py` (see Performance). Stage 2 with
      effects over 3× the classic render blocks the release; over 2× needs a decision.
- [ ] One real generation at each intensity (Subtle, Bold, Max) plus a style-only clip, watched and listened to
      by a person: sound effects, music beds, ducking and bleeps.
- [ ] A real clip's colours compared with its classic render (no shift, BT.709 tags kept).

**Rollout**

- [ ] Deploy in the order under Rollout: migration, workers (video, render on sora, AI), API, frontend.
- [ ] Phase 0 (dark, admins): `fx_render_failed` and `edit_beats_fallback` under 1 % of `fx_render` for a few
      days; Axiom `fx_chain` timings within budget.
- [ ] Phase 1: studio and clip edits with effects, admins only. Clip jobs finish (no `WORKER_STOPPED` or
      `WORKER_UNAVAILABLE` in normal operation).
- [ ] Phase 2: `web_enabled` on in `/admin`, the tours' `releasedAt` set to that day, the CHANGELOG **New**
      entry. Reactions stay self-host only until the GIPHY legal review.
- [ ] iOS: `ios_enabled` only once an iOS build that sends `edit_style` is approved.
- [ ] Rollback drill known: flag off first, then the API, then workers; `FX_RUNTIME=off` is the kill switch
      (clips render at level safe) and `FX_RUNTIME=legacy` the brake (every clip takes the legacy render).

## Fleece

With `edit_style.graphics` (set by the server for accounts that have Fleece) a clip is edited the way a short-form editor would: hard cuts between wide and close on the
words that matter, films and photos of what is being talked about, a swoosh when one comes in, weak sentences and
pauses cut out, corrected light, small captions in one fixed place, a clean headline, and a comparison, list or chart
where the words need one (most clips have none). It is made by **Fleece**,
SupoClip's own video engine in `fleece/` (its own licence: use inside SupoClip only; design in `fleece/docs/design.md`).

**Who does what.** SupoClip still makes the picture: crop, stacked speakers, B-roll, grade, music and bleeps. Fleece
cuts between sizes of it (unless zooms are off or the user placed one), corrects the light of each shot, draws one
layer on top (captions, headline, graphics) and brings the sounds of its graphics. The accents, stickers and automatic
zooms of the plan are left out of that picture, so nothing happens twice; time is never warped.

**Pace.** `edit_fx/pacing.py` cuts pauses from 450 ms (Bold) or 350 ms (Max) at a clip's first render, unless the user
chose a threshold, turned pause cutting off, or turned zooms off, which hide the jumps. A clip about loss or fear keeps
pauses of about a second. In such a clip only a sound that is loud and lasts protects a gap (`active_gap_ranges(sustained=True)`).

**Tightening** (`backend/src/media/tighten.py`, `fleece tighten`). Before the first render at Bold or Max a small model
reads the clip in numbered pieces and names what a viewer would not miss: a slow start, a repeat, a detour. Code cuts only
what it is sure of, keeps at least 60 % of the clip and never less than 12 seconds, and leaves clips under 14 seconds,
workflow clips and clips with a user's own cuts alone. It follows the switch that cuts long pauses. If anything fails, every word stays.

**Kinds of footage.** Where somebody talks to the camera, pictures cover up to about 65 % of the clip and the speaker is back
after 6.5 seconds at the latest. Where the footage itself shows things (cooking, sport, travel, anything that cuts every few
seconds) it stays the picture, and a clip may have no insert at all. There, a library is only asked for people, places and products
with a name, and there are no numbered lists. Everywhere else a library picture needs a spoken word that names the thing in it (`names_word`):
nothing stands for an idea.

Where a voice goes through things that are not in view (the kitchen, while the front of the house stays in the picture), moments of the
same recording cover most of the clip, and nothing from a library is used. What belongs to the video itself is never shown with a library picture.
The planner seldom notices this by itself, so `media/tour.py` measures it: a stretch of six seconds or more without a cut and without a face, during
which somebody talks. Only then up to 140 moments of the recording go to the model with one question: what sort of view is this, and which moments
belong under which words? Pictures are laid over a view that stands still (a house, a car, a product), never over a match, hands at work or a slide.
Gaps are filled with the same place four or eight seconds further on. The headline may then stand on the first moment. The log says
`tour view=… kind=… needed=… pictures=chosen+filled`. A clip with such a view costs about 0.3 cents more, every other clip nothing.

**Streams.** Where a gaming layout has a camera panel, that camera fills the screen for a moment when the streamer
reacts.

**How a clip is made** (`backend/src/media/fleece.py`, step 0 of the ladder in `video_utils._render_fx_ladder`):

1. Two things run at once: the base render, and `fleece plan`, one call to a small model that picks the moments from
   the transcript and three pictures. The model answers with word numbers, never times, and code checks that what a
   graphic shows was said or seen.
   The same answer says which photos to look for, which words get an emoji and which a sound.
   Films and photos are then searched, moments of the user's own recording are offered beside them (`media/recording.py`), and
   `fleece pick`, a second small call, looks at what was found and takes the right one or none.
2. `fleece analyze` finds shots and faces in the finished base. Text burned into the footage counts as a face.
3. `fleece render` places everything clear of faces and of the apps' own buttons, draws it and encodes the clip.

Anything that goes wrong (no engine, no key, a timeout, a title that does not fit, a wrong length) ends in one
`fx_render_failed` event with `level: "fleece"`, and the clip renders exactly as it would without graphics. The task
page then says that some effects were simplified (`fx_meta.graphics: false`).

**Films and photos** (`backend/src/media/pictures.py`). A clip of somebody talking gets one about every two to four seconds where
fitting ones are found, for one to two and a half seconds, never over B-roll, a graphic or the punchline. Films come from Pexels only and are
cut to length without their sound. A stranger never plays the speaker or a person of the story. None in gaming clips, where the game is the picture, and none
in serious ones, which also go without emojis and sounds.

- *Sources:* Pexels, Wikimedia Commons (through Wikipedia articles) and Flickr (through Openverse). Only licences that
  allow commercial use and cropping are offered: Pexels, public domain, CC0 and CC BY. A CC BY photo carries its author's name
  in small letters. A free licence covers the photo, not the rights of a person or a brand in it.
- *What leaves the server:* two or three search words per photo, such as "graphics card", written by the model. Never the transcript.
- *People:* only publicly known ones who are named, never the speaker, and nobody in connection with a crime, an
  illness, a death or an accusation. Photos are cropped and moved, never altered.
- *Set-up:* `PEXELS_API_KEY` is the one that matters most: without it there are no films and few photos. With it, Openverse is
  asked only when it has its own registration. Openverse answers about ten searches a day without
  registration (`OPENVERSE_CLIENT_ID`, `OPENVERSE_CLIENT_SECRET`; free). Wikimedia lets a client search only when it says who runs it:
  put a name and a contact in `PICTURES_USER_AGENT`. Without that only its articles are looked up, slowly. A library that
  refuses is left alone for ten minutes or as long as it asks. No photo found means no photo, never a failed clip.
- *Later renders* fetch the same photo again from its address in the sidecar. Only the hosts in `_HOSTS` are ever opened.

**Edits.** The sidecar keeps the plan in source time (`fleece_plan`), so trims, splits, merges, caption edits and
settings re-renders place the same graphics again without a model call. A graphic, photo or emoji goes when a word it needs was cut or
rewritten. A new headline is planned again.

**Where it does not run:** the original format, clips without exact word times, recaps (their point labels), clips with
GIF reactions, and `FX_RUNTIME` other than `deno`.

**Caption style.** Highlighter uses the boxed captions, Minimal the plain ones, Podcast the typeset ones (small words
lead up to a large one; the only style with different sizes), Neon and Decode the neon theme. Everything else gets `caption-short`: one to
three small white words in capitals just below the middle, with the headline as a small white strip under them; at Max, `caption-pop`:
heavy coloured words, and emojis. The task's
colours carry over. Its font does not: graphics use Fleece's own typefaces. A gaming clip (`GAMING_LAYOUT`) gets
`caption-game` unless one of those three or Neon was picked: one or two whole words, yellow or the task's colour with a thick black edge, on
the line where the camera meets the game, with the headline in the same letters. Any other serious clip gets the plain captions,
fewer cuts and no sounds.

**Clip studio.** The studio does not show or export these graphics yet. It says so, and a clip saved from there has the
studio's captions and title. Later edits of it do not bring the graphics back.

**Cost.** In December 2026, model calls for clips of 21 to 38 seconds cost 0.13 to 1.1 US cents on top of beat tagging.
Comparing many pictures cost the most. For CPU and memory, see [the worker measurements](../fleece/docs/deploy.md#memory-and-threads).
Track CPU seconds per finished clip separately from elapsed time. Several cores work at once.

**Installing.** The engine is part of the worker image when it is built with `--build-arg FLEECE=on` (`FLEECE=on` in
the environment of `docker compose build`, linux/amd64 only, about 660 MB including the CPU text detector).
The worker runs the existing text model with OpenVINO on the CPU for portrait frames. OpenCV handles other frame
sizes and takes over if the runtime is unavailable. Build every render worker and the API with Fleece enabled.
The API offers the switch only when its own image has the engine and an OpenAI key.
`docker run --rm <image> fleece doctor` checks an image.

**Who gets it.** Admins give Fleece to accounts one by one: "Give Fleece" on a user in `/admin` (`users.fleece_enabled_at`; "With Fleece"
there lists them). It works on web, iOS and the API. The `fleece` feature flag, on top of `dynamic_edits`, opens it to everybody on a
platform; it is seeded off with the admin bypass. Nobody chooses an engine: Fleece replaces the older engine for the account:
the server sets `graphics` on every task when it is made (free previews too) and when its look is changed, and ignores what a request says about it. A request,
preset or older project without edits gets Bold (`_with_engine` in `api/routes/tasks.py`), and `intensities` in `GET /tasks/edit-styles` leaves out `off`. The studio
still draws its own edits, where they can be taken off. An account sees the [`fleece` tour](feature-tours.md) on its next visit.

**What it touches.** The engine is stored with the task. While a task or a clip edit runs, `edit_fx/env.start_job(graphics)` says whether
it is made with Fleece, and everything that is different for it asks `fleece_job()`, `story_enabled()` or `aim_enabled()`: story cuts,
framing, titles, loudness, cache keys. A clip without Fleece is cut, framed and titled as before, also beside one with it in the same worker.
Threads that render use `context_pool.ContextPool`, which carries it along.

**Rollout.**

1. Build with `FLEECE=on` and deploy: migration, workers (every render machine), API, frontend. Nothing changes for users.
2. Make clips as an admin and watch `fx_render` with `fx_level = fleece` against `fx_render_failed` with
   `level = fleece`. Its `graphics_cost_usd`, `fleece_plan_ms`, `fleece_base_ms` and `fleece_render_ms` show cost and time.
3. Give it to a few accounts in `/admin`, then to more. For everybody: switch the flag on.
4. To stop: take it away in `/admin` or switch the flag off (nothing new is made with it), or `FLEECE_RUNTIME=off` on the workers (every clip, at once).

Clips that were made with it keep it when it is taken away, until their edits are changed.

## Story cuts

`STORY_CUT` (default `auto`: for clips made with Fleece; `on` for every clip, `off` for none; needs `OPENAI_API_KEY`) changes how a clip with animated graphics is cut. It never
touches clips without them, clips a workflow planned, or edits made in the clip studio.

The analysis finds a moment from the words alone. `media/story.py` then shows a vision model the lines and pictures
around it, from about a minute before to a minute and a half after. The model names the lines that play, the silences
worth keeping (a crash, a goal, a finished plate) and the headline, so that a stranger can follow the clip and it stops
after its point. The cuts fall on quiet instants between words. Every line comes with its number and its second. Some models
answer with the seconds: the words quoted with the answer show which of the two is meant, and seconds are turned into lines
(log line `story_seconds_for_lines`). An answer that points nowhere is asked for once more, with the reason.
A cut that comes out longer than a clip may be is shortened: first the silences it keeps, then an inner line (log line
`story_over`). What opens it and the lines it ends on stay.

Before anything renders, a critic watches the cut (`media/critic.py`). The passages are put together as a small film (480 pixels wide, with
their sound), and a model that takes video (`STORY_CRITIC_MODEL`) gets that and the headline, nothing else. It lists the defects it saw and heard and rates hook, sense, payoff,
pace, ending and picture from 0 to 10 (`story_film`, about 0.4 cents). A short it gives 5 or less, or one without a payoff or an ending, goes back to the editor, twice at the most, with the
criticism, and the best version is used. A cut that changed after it was watched (a mended join, a foreign last shot taken off) is watched once more before it is compared
with the others (`story_seen_again`). Held against a careful viewer of 50 finished clips, its marks agree about twice as well
(rank correlation 0.5 to 0.6) as those of a model that reads the words next to a picture every two seconds (0.25). That one is still the fallback when the film cannot be
made or the model does not answer (`story_film_failed`), or without `STORY_CRITIC_MODEL`, which is the default; it gives higher marks, so its limit is 6, and marks of the two are never compared
with each other.
After a film was refused for lack of credit or rights (401, 402, 403), none is built or sent for ten minutes; the words and pictures have to do.

The shorts of one video know of each other (`media/story_board.py`). They are cut side by side while the first ones
render. A stretch that one short already tells is not told by another. Shorts are compared by one finer mark (`critic.mark`: the overall
mark three times, hook, pace and picture once, and 0.6 more for the stricter film critic). A short that is still at 5.5 or lower after
those tries is left out when at least three better ones remain (at 4.7 or lower, when one does, or when three others are at least better than it), so a video can give fewer clips than were planned. This is
logged as `story_left_out` with the reason `told` or `weak`; a moment in which the editor finds nothing to tell (`story_nothing`) counts as the weakest of all instead of
playing uncut. The task still completes, and the skipped position counts as
done when it is resumed. Workflows and free previews never leave a clip out.

**The finished clip.** The critic sees the wide recording. That the crop shows the top of a head, or that a banner lies over the thing,
shows only once the clip is drawn. `media/final_look.py` therefore gives the story model the finished picture, one every 0.75 seconds, with
the words that are heard (`final_look`, `FINAL_LOOK=off` to skip it). Held against a careful viewer of 69 finished clips its marks agree at
rank correlation 0.68; asked about the wide cut, the same question gives 0.33. 

A weak clip (5 or less) gets another take before anything else is decided, two at the most, and the best one stays (`final_look_retake`).
Where the crop hid what mattered for a quarter of the clip, a second question names the seconds and the thing ("3 to 9 s: the cards in his
hands"), and the same cut is drawn again with a wider window aimed at that (`media/reveal.py`, `revealed`). Where the promised result never
came, the editor cuts anew and is told what played, what a viewer waited for and what was missing; the search for a result elsewhere in the
recording runs then as well. A cut that comes out the same is not drawn twice.

A clip marked 4 or less waits until the others are done, and
a spare moment is rendered to take its place: one for every three clips is kept from the ranking (`spare` on the segment), and nothing is
rendered for it while no clip is poor. At 3 or less a clip is left out when any other was delivered, at 4 when three good ones were or when there are as many clips as
planned (`final_look_left_out`). The best of a poor lot is always delivered.

After the cut is chosen, three smaller steps look only at its words and its sound. `_landed` asks whether the punchline, the answer or
the second half of a sentence comes right after the last line, and adds it (at most 4 lines or 10 seconds). Slips of the tongue and
restarts are cut out, and so are clauses that only say once more what was just said (at most 45 words). `_by_ear` then sets the first and last instants by the sound: a start never lands inside a word, a stretched last word is kept whole, and
laughter or applause that answers the last line is kept for up to about two seconds. Where speech runs on without any pause, transcripts part two
words up to 0.3 s early; the cut then goes to the first clear dip behind that time (`word_gap.next_dip`). Before a number, a word that lasts longer than it can is searched for the number's first syllables ("four" of "470" was heard as the end of "there").
Last words that are said over the next scene go with it, up to the clause before the cut (`story_stray_words`). An ending that stays broken after
all tries is watched once without its last sentence, and that version is used when it is better (`story_sooner`). The critic also says what a short leaves
open (`unanswered`): a question without its answer goes back to the editor. And since it sees only the short, it notices a headline that is not
true of it ("nears a perfect break" over the moment after it) and writes another (`story_headline`).
A new headline with a number of two or more digits that nobody says in the short is not taken: a model that saw a sale once made up the profit.

**The end of a story is somewhere else.** The editor sees 75 seconds before and 90 after the chosen moment. "I bought this broken console for ninety
dollars" is in there; that it sold for $153 is said four minutes later. When a short is still weak after those tries (6 or less, 5 from the film
critic), `media/far.py` reads the whole transcript once and names the few lines, at most 25 seconds in up to two passages, that settle the very same thing. They are added to what
the editor sees, marked with `>`, and one more cut is made that may jump there: the set-up, then the outcome. It is used only when the critic
finds it better (`story_far`, `taken=True`). Passages that nobody is sure about (under 7 of 10) are not offered. Of a video that is downloaded in
sections there is no more than was asked for, so the search happens before the download for every short (`plan_reach`, stored on the segment as `story_far`), and those passages are
fetched too, with 6 seconds before and 8 after them.

**Shorter.** Viewers mark long shorts down for their pace. A short of 24 seconds or more is offered to the editor once more with the task to leave out
what it does not need, down to about 65% of its length and never under 16 seconds (`story._tight`, logged as `story_tight`). The shorter
version is used only when the critic gives it at least the same overall mark (`story_tighter`).

**The first three seconds.** The editor knows the whole video; a viewer does not. `media/opening.py` shows a model only the headline and the
first words, and asks what a stranger does not understand: who this is, what the thing on the table is, what is at stake. What is missing goes
into the headline, with as few changed words as possible (`story_opening` in the log, one small text call a clip). The new headline may not tell the ending, may name only people
and numbers that are in the video, stays in the same script and holds ten words at most. It can also propose to drop a wind-up of up to 35% of the
short; that happens only when the critic then gives a better hook and at least the same overall mark.

The headline then stands on the video from its first frame. It is left out only when the first words say the same thing (`saidAtOnce` in
`fleece/src/director/opening.ts`), which is counted, not asked: a model once left it out before "And she's like, do you want to go out on a boat?"

**Joins.** Lines are chosen by their numbers, and a long sentence is several lines. Where a passage stops or begins inside a sentence,
`story._mended` asks whether anybody could have said what is heard across the join ("aiming for his second" + "his opponent is"), and lets
the passage finish its sentence, or drops the broken part, by at most 7 more seconds (`story_join`). A join that is called broken but cannot be repaired gets
0.3 seconds of air when there is that much quiet beside it (`_breath`). A short word that the transcript leaves out or times wrongly ("so", "and") is
not cut in two: a passage begins in the dip before it (`_lead_in`). A short does not end on a question unless that is its punchline.

**Room at the end.** After the last word there is a moment of quiet, but no new voice: `story._room` looks for the instant where somebody else
begins to speak and ends before it (`story_room`). Where words run into each other, `word_gap.between` looks for the plain gap first, also up to 0.15 s before the time the transcript gives when a pause of 0.12 s or more is there: the next word has then begun already ("assembly. And"). It only takes the burst
after a stop ("t", "k") for the end of the word when that burst has no voice in it.

**Misheard names.** Before anything is cut, `media/misheard.py` reads the words of the stretch with the title of the video next to them and
puts right what the recogniser wrote for a name or a technical term it does not know ("ready out" is Radha Yadav, "try and accept" is
"try and except"). A name that the title of the video spells out is taken from there ("I Sullivan" is O'Sullivan). A correction counts only when the model is sure and it sounds like what was written; a name is replaced by another name only
when the two are close. Times stay as they are. It is logged as `misheard fixes=` and costs about 0.05 cents a clip. The headline is written from
the corrected words.

Before the first clip of a video is cut, one more question goes over every name in its whole transcript and gives each name one spelling
("Hellibach", "Halibar" and "Hellibuck" for Hellebuyck): `misheard.one_spelling`, logged as `misheard_names`, about 0.05 cents a video.

**The finished words, once more.** When the cut is chosen, the words that will play are read again on their own (`misheard.PROOF_SYSTEM`), sentence by
sentence: "honey crap" and "at Worlds" written "and world" are found there and not among three minutes of transcript. A correction has to sound nearly the
same (`PROOF_LIKE`). About 0.03 cents a clip.

**Another scene at the end.** The critic also names the second from which on a short shows something that no longer belongs to
it, after the last word: the next example of a compilation, an end card. The short then ends at the cut of the picture before it
(`story_stray` in the log), at the first cut after the last word when there are several. A cut in the time that the transcript gives the last word beyond what it needs counts as after it. A last word that seems to last longer than 1.2
seconds was not heard to its end; what plays over the rest of it is no reason to keep the other scene. A reaction or a last look at the same thing stays.

**Once more.** When the engine's render fails, for example because the machine is short of memory, it is tried a second time with one browser and half
the threads (`fleece_render_again`) before the clip falls back to the older look. A timeout is not tried again.

**Last sound.** A clip that stops in the middle of music, a crowd or a machine fades within its last 0.45 seconds, after the last word
(`fleece_faded_away`). A clip that ends on a word holds its last picture instead.

**Wind.** In a clip in which nobody speaks, the rumble of wind on the microphone is filtered out when it is louder than everything else
(`fleece_wind_removed`). Music keeps its bass: wind is loudest below 35 Hz. A machine that screeches for a good part of such a clip is turned down in
the same way (`fleece_screech_removed`); rain and a frying pan are as high, but no single note, and stay. Pieces that are much louder
or softer than the usual one are brought about two thirds of the way back to it (`_even`, `fleece_jumps_removed`), so a crash stays the loudest moment without making people reach for the volume.
All of this also holds for clips with up to 20 words a minute.

**No flashes.** Transcripts time words a little early, so a stretch could begin with the last frames of the shot before. Where
the picture changes within 0.7 s of an edge and nothing is said in between, the stretch begins (or ends) at that change (`story_flash`). When in
doubt the word stays. Where something is said over the other shot, `media/cut_picture.py` moves the cut of the picture instead: the next shot
is seen a moment before it is heard, or the one that is on goes on over the next words, as an editor would do it. Where the shot beside the cut
is too short for that, and at the two ends of the clip, the nearest frame stands still for up to half a second (`cut_picture` in the log). The sound
and every word keep their time.

**No end screens.** People go on talking over "watch more" and "subscribe", so by its words such a passage can be the best end of a short.
When a short comes near the last 45 seconds of a video, `media/outro.py` asks once per video where its end screen begins (`outro begins=`,
about 0.03 cents), and nothing after that second is played.

**Songs and amounts.** When the point of a short is a song, it plays as one unbroken run and its last note rings out (`story_sung`). "$26 million" is
written without the word "dollars" that is said: an ending on an amount waits for it.

**A performance and the talk about it.** Stretches of 8 seconds or more without a word that are about as loud as the voices (a drummer
playing, a race) are shown to the editor as P1, P2, ... It can play 4 to 15 seconds of one, the first or the last of it. The last seconds before somebody
says what they think of it make a good opening. The critic is told what is heard there. When a short uses none of it and stays under 8 (6.5 from the film critic), the
editor tries once more with a performance in it, and that version is used if it is at least as good. The log has it as `performed=`.

A voice whose loudness varies by more than 7 LU (a preacher, an old film) is levelled slowly before mastering (`fx_voice_levelled`).
A black-and-white film gets no inserted pictures (`fleece_colourless`): a photo of today looks like a mistake there. Films from a library that carry subtitles are not used.

**Several clips from a video without speech.** The analysis reads a transcript, so a video in which hardly anybody speaks gave one clip, of its busiest
stretch. With at most 20 words a minute and at least 100 seconds, `silent.moments` now looks through all of it (96 frames, about 0.1 cents) and names the moments that would each
make a short of their own: another trick, another machine, the finish and what happens after it (`silent_moments` in the log). One clip for every two minutes at the most, within the usual limit; each is cut from its own
stretch as described below, and they share the board with the others. With up to 60 words a minute (somebody chats while they work, or a narrator says a sentence now and then), the moments in which next to nothing is said are added to the spoken ones, best
score first. A long moment with a narrator in it counts too when at least a minute and half of it is without words: it is cut from what is seen between the
sentences (`silent.between_words`), so a dog that is washed goes from matted to clean. Of a YouTube video whose sound is
downloaded first, all of the picture is fetched when so little is said in it (up to 20 words a minute, or up to 40 in a video of at most 20 minutes).

A video in which nobody speaks is cut by what is seen (`media/silent.py`): the model looks through all of it and picks
the moments that tell it, usually how it was, the steps and the result. Such a clip gets a headline, and captions only when most of the
words that play in it belong to sentences that play whole (`silent.captioned`): the last word of a countdown says nothing. Something performed in one go, such as a song or a
trick, plays as one unbroken passage of 18 to 40 seconds. Otherwise every chosen piece is looked at once more, 0.6 seconds apart (`silent.closer`), so that it
begins sharp, when something starts to happen, and ends when it has happened. The headline is checked against those pictures.

**What no text may cover.** Faces are found by the engine. Writing in the finished picture, such as a speaker's name for three seconds, counts nearly as much as
a face, so the captions of the whole clip stand clear of it, or move once when the headline leaves (`ON_WRITING` in `fleece/src/layout/regions.ts`). Where there are none, and below a streamer's camera, the vision model names the one
thing that has to be seen (the road, the pieces, the hands) in up to 12 pictures of the finished base (`fleece._subjects`, about 0.05 cents a clip).
It also says whether what is under a camera is read from corner to corner, such as a chess board, a table or code (`read=`). Captions and headline
then stand on the camera picture, above the line between the two.
The headline and the captions weigh it like a face, at 0.4 of the price.

When a model call fails, or its answer would make a clip that is too short or too long, the clip keeps the cut it had.

**Hard cuts.** Passages of a story cut are joined by hard cuts with a 30 ms sound fade (`story.cut_hard`). The
0.15 s dissolve of other clean-ups shows a ghost of two heads.

**Sound across a cut.** Where the backgrounds of two moments differ by 5 dB or more, the louder one goes on under the other (`media/sound_joins.py`):
a crowd dies away for up to 0.8 seconds, or swells up during the 0.45 seconds before it is seen. It is taken from the source beside the cut, as loud as
it is on the clip, and only where the transcript has no word, so nobody is heard who was cut out. Under a word that plays it stays 10 dB below it. `fleece_joins` in the log says where.

**Captions the source burned in.** Where a crop would cut them, or ours would stand beside them, they are taken out of the clip letter by letter
(`media/letter_paint.py`): the letters, their outline and shadow are found in every frame by their hard edges and filled from the picture right beside
each stroke. Words on a plate go with the plate, and a picture as busy as the letters gets the soft box of `caption_paint.py` instead. A line may cross a
chin or a forehead that way; across eyes and mouth it stays.

**One song under a montage.** Where nobody speaks in a clip of three pieces or more and music plays under every one of them, one stretch of the
recording's own sound without a word in it plays under all of its pictures (`sound_joins.one_song`, logged as `fleece_song`).

**A cover and a voice.** A recording that shows one picture from start to end gets the cover as a card and the voice as
moving bars below the captions, in the cover's strongest colour (`fleece._wave`, the engine's `wave@1`). The bars step
aside for photos.

**Scripts without spaces.** Chinese, Japanese and Thai have no spaces, so words are counted with
`word_spacing.split_words`. Counting by spaces once left out every moment of such a video.

## Fallbacks

Each FX render steps down a ladder and records `fx_level` (`create_optimized_clip`, `editor_fx_render`):

0. **fleece**: only with [animated graphics](#fleece). When only the plan failed (the model gave no answer), the clip keeps its look
   and gets its title and captions without graphics (`fleece_plan_failed`), and the next render asks again. Any other failure continues with 1.
1. **full**: the three-process chain. If P1 failed with B-roll, retry once without B-roll. If the audio and video
   lengths disagree with a warp, retry without the warp.
2. **safe**: no drawing stage, no warp, no picture effects; animated captions are burned with their classic
   fallback and the hook title as heavy outlined type ([Hook title](#hook-title)); sound effects, music and bleeps
   stay. Also what `FX_RUNTIME=off` gives.
3. **none**: the classic render, exactly as before. Also what `FX_RUNTIME=legacy` gives, for every clip.

A planning error renders the clip without effects rather than losing it. Transcripts without word timing get
`timing="approx"` (no bleeps, fixed highlighter speed) or `"none"` (only music, grade, grain, progress bar, loop
ending and transitions).

## Known gaps

- Safari and Firefox measure text slightly differently from Skia, so the studio preview is approximate there.
- The studio's browser export refuses documents with a time warp, reactions or behind-the-head accents; use the
  background export.
- The browser export has no loudness stage or 720p cap.
- Settings re-renders and FX clip edits are asynchronous (202 and poll), where classic ones answer directly.
- Combined studio clips need "Analyse face" again before face-anchored effects are exact.
- Bleeps for non-English swearing are best effort (the word list plus the model; an English word the list does not
  confirm is never bleeped). Behind-the-head edges are soft.
- Drop-in libraries are not mirrored through the bucket yet.
- The studio's caption timeline lists fixed word groups while look captions draw phrase groups (see Intensity looks).
- The keyword per caption group and the emoji's end are planned on the resolver's copy of the phrase groups; a
  caption edit in the studio that changes the words is re-planned on the next re-resolve.
- Generation drops automatic zooms on panel layouts (`reaction`, `stack`, `overlap`, `gaming`); the studio does not know the
  layout kind yet, so a studio re-resolve of such a clip can add reframes across the panels (delete them, or turn
  Zooms off for that clip).
- The hook title card's Chinese, Japanese and Korean text uses the system Noto fonts at regular weight, lighter than
  the Latin type.
- In the studio, classic (libass) captions are not known to fx-core: a title moved off a head stays above 64 % H to
  clear them.
- A studio session without a face track draws the title at the top whatever is there, in the preview and the export
  alike; "Analyse face" in the Edits tab places it.
- There is no "editorial" flavour yet (the study's Iman Gadzhi look: text 5 frames early, blur-in, film-burn flashes).
- Caption rows follow the vertical layout when it has one: a clip that letterboxes throughout (mostly fitted
  content) puts captions under the picture, about 0.8 H, lower than the references' 0.50–0.57 H. B-roll, POV and
  handheld footage fill the frame instead (a full-height crop), so most clips no longer letterbox.

## Troubleshooting

| Symptom | Check |
|---|---|
| No Edits tab or animated caption styles | `GET /tasks/edit-styles` → `enabled`. The flag must be on for the platform (or the user an admin with bypass) |
| 403 `DYNAMIC_EDITS_NOT_AVAILABLE` | The flag is off for this platform and the request turns effects on |
| Clips render but say "simplified" | `fx_render_failed` in PostHog: its `stage` says where. `p2`/`setup` usually means deno or the napi cache: run `deno task selftest` on that machine |
| Every render falls to safe | `FX_RUNTIME=off`, deno missing, or the image was built without the baked `DENO_DIR` cache |
| Every render is level none | `FX_RUNTIME=legacy` is set on that worker |
| 409 `CLIP_JOB_IN_PROGRESS` | Another edit of the same task's clips is queued or rendering; poll the `job_id` in the response, then retry |
| Renders time out | `FX_RENDER_TIMEOUT_SECONDS`, CPU contention (each chain is three processes; `max_jobs` bounds them) |
| Effects ignore the moments you'd expect | `edit_beats_fallback`: the beat model failed or has no key, so heuristic beats ran |
| No speed ramps or freezes | Expected: they are never placed automatically. Hand-made ones need `FX_WARP=on` |
| An account's clips are made without Fleece | `GET /tasks/edit-styles` → `graphics_available`: the `fleece` flag, `FLEECE_RUNTIME`, an image built with `FLEECE=on`, `OPENAI_API_KEY` |
| Graphics missing on a clip | `fx_render_failed` with `level: "fleece"`: `stage` is `plan` (model or key), `base`, `analyze`, `render` or `check`. Run `fleece doctor` in that container |
| No bleeps | Approximate timing, intensity Off, or censor set to "Leave as is" |
| Preview sounds different from the render | Drop-in libraries differ between machines: compare `library_fingerprint` in `fx_render` |
| A clip shows an old animated style (slam, counter, …) | It was made with an unlisted style; it keeps rendering, but the style can't be picked anew |
| Behind-the-head text in front of the speaker | No person found in that window (the matte model found too little), or a studio clip without "Analyse face" |

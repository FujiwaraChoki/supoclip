# LongCut

Long 16:9 cuts from a long video, built on SupoClip's pipeline. Where SupoClip finds 15-120 s vertical
clips, LongCut finds self-contained stretches of 5 to 20 minutes and renders them as horizontal YouTube
videos, each with a title, a description with chapters, an `.srt`, and a thumbnail.

It reuses SupoClip's YouTube download chain, transcription (AssemblyAI, Soniox or Whisper, word-level, cached),
LLM configuration (`LLM` and its API key) and ffmpeg helpers. It runs on the `supoclip-backend` image and reads
the same `.env`. It needs no database, Redis or running SupoClip services.

## Setup

```bash
docker compose build backend                   # LongCut's image builds on this one
docker compose --profile longcut build longcut
```

## Web panel

```bash
docker compose --profile longcut up -d longcut-web   # then open http://localhost:8077
```

A local page with every CLI option: a YouTube link or a video file (upload it on the page, or drop it in
`longcut/input/`), how many cuts (or automatic), the length window, continuous or stitched, burned-in
subtitles, resolution, fill, instructions for the model, and under *Opções avançadas* the title language,
model, CRF, x264 preset and plan-only. Jobs run one at a time in a queue, with live progress and the log.
Each finished cut shows a preview, its score (0-100 with the four parts and a verdict), its title and description with copy buttons, and downloads for the
`.mp4`, `.srt`, thumbnail and `.txt`. Jobs keep their files in `longcut/output/jobs/<id>/` and stay listed
after a restart. The panel has no login, so it only listens on localhost (`LONGCUT_WEB_PORT` changes the port).

### Scoring cuts made earlier

Cuts made before scoring existed, or straight from the CLI, show up in the panel too (it looks for
`plan.json` under `longcut/output/`; *Procurar cortes antigos* looks again). *Avaliar cortes* scores every cut
without a score from its `.srt`, so the source video isn't needed; *Reavaliar* scores them all again. *Ocultar*
only hides them from the panel; the files stay. From the terminal:

```bash
docker compose --profile longcut run --rm --entrypoint /app/.venv/bin/python longcut \
  -m longcut.evaluate /out/<video>/            # add --force to score again
```

## Use

```bash
# A YouTube video, default: continuous cuts of 5-15 min, count chosen from the video's length
docker compose --profile longcut run --rm longcut "https://www.youtube.com/watch?v=VIDEO_ID"

# A file: put it in longcut/input/, then refer to it as /in/<name>
docker compose --profile longcut run --rm longcut /in/podcast.mp4 --min 8 --max 12 --count 3 --subtitles

# Stitched cuts: several ranges joined into one story, tangents and sponsor reads left out
docker compose --profile longcut run --rm longcut /in/stream.mp4 --mode stitched --max 20 \
  --instructions "Focus on the hardware review; skip the chat Q&A"

# See the plan without rendering
docker compose --profile longcut run --rm longcut /in/talk.mp4 --plan-only
```

Output lands in `longcut/output/<video-title>/`:

| File | What |
|---|---|
| `cut_01.mp4` | The cut, H.264/AAC, 16:9 (1080p by default) |
| `cut_01.txt` | Title and description with chapters, ready to paste into YouTube Studio |
| `cut_01.srt` | Subtitles, always written (upload them, or burn them in with `--subtitles`) |
| `cut_01.jpg` | 1280x720 thumbnail frame from the moment the model picked |
| `plan.json` | Every cut: source ranges, chapters, reasons |

## Options

| Option | Default | |
|---|---|---|
| `--min`, `--max` | 5, 15 | Length window in minutes; `--max` is at most 20 |
| `--count` | auto | Number of cuts; auto is about one per two maximum lengths of source, 1-5 |
| `--mode` | `continuous` | `continuous`: one unbroken stretch. `stitched`: up to 8 ranges joined |
| `--music` | `remove` | Third-party music: `remove`, `avoid` or `keep` (see below) |
| `--source-url`, `--channel` | | Original link and channel for files (YouTube fills both) |
| `--description-template`, `--socials` | | Description template file and your profiles |
| `--intro`, `--cards` | on, on | Opening card with the theme; a title card before each chapter |
| `--subtitles` | off | Burn subtitles in |
| `--resolution` | 1080 | 720, 1080, 1440 or 2160; never enlarges the source |
| `--fit` | `blur` | Sources that aren't 16:9: blurred fill, `pad` (black bars) or `crop` |
| `--instructions` | | Free-text guidance for picking cuts |
| `--language` | video's | Language for titles and descriptions |
| `--llm` | `LLM` | Model override, `provider:model` |
| `--fallback-llm` | `LONGCUT_FALLBACK_LLM` | Model to switch to when the main one stays busy |
| `--crf`, `--preset` | 20, medium | x264 quality and speed |

## How it picks

1. The transcript becomes numbered sentence units (`longcut/units.py`). The model only names unit ids,
   never timestamps.
2. One LLM call returns the cuts (`planner.py`). Code then repairs them (`plan.py`): ranges are ordered
   and merged, cuts never share a sentence, and edges move by whole sentences until each cut fits the
   length window. If the repaired plan still falls short, the model gets one more try with the problems
   listed. A cut that still doesn't fit is dropped.
3. Each kept range gets a little padding that never reaches into the neighbouring sentence
   (`timeline.py`). Stitched joins get a 40 ms audio fade.
4. The same call scores every cut as a standalone video: hook (first 30 s), retention, value and
   standalone, each 0-25, summed to 0-100 in code, plus a one-line verdict. Scores land in `plan.json`,
   the CLI log and the web panel, which can sort cuts by score. They judge the model's pick, before the
   edges are repaired.
5. Chapters are mapped to output time. YouTube needs at least 3, the first at 0:00, each 10 s or longer;
   with fewer, the description leaves them out.

## Opening and title cards

Each cut opens with a short sentence on screen presenting its theme (`--intro`, written by the model), and
every chapter starts with a title card, "1. O que é ética", "2. Vergonha na cara..." (`--cards`,
`--card-seconds`, 2.5 s by default). Cards show the footage that follows, blurred and darkened, with the title
centred and no sound. The description's chapters start on the cards and carry the same numbered titles, and the
`.srt` shows each title while its card is up (burned-in subtitles leave it out, since the card already shows it).
In stitched mode the model starts a chapter where a range opens a new part, so the curation is visible.

## Third-party music (Content ID)

`--music` (panel: *Música de terceiros*) keeps songs out of the cuts:

| Value | What happens |
|---|---|
| `remove` (default) | `avoid`, and after rendering Demucs splits each cut's audio and only the voice is kept, which also takes out music playing under speech. Slow on a CPU: about the cut's length. |
| `avoid` | Before planning, stretches that are music are found (words the transcript tags as music, and 8 s or more of loud audio with no speech) and the model keeps cuts out of them; a cut that still holds one gets another try, and the panel warns about it. |
| `keep` | The audio stays as it is. |

No method guarantees a cut will never be claimed: someone singing a song, or music the separator takes for
voice, can still match. The Demucs model is built into the image (`LONGCUT_MUSIC_MODEL`); without it, `remove`
falls back to `avoid` and says so.

## Descriptions

Each description fills a template (panel: *Modelo de descrição e minhas redes*; CLI: `--description-template`).
The default:

```
{resumo}

{selecao}

{credito}
🎥 Vídeo original: {link}
Canal: {canal}
Licença: {licenca}
{permissao}
{direitos}

{capitulos}

{redes}

{hashtags}
```

- `{resumo}`: the model's two-sentence summary.
- `{selecao}`: "Trechos selecionados e reorganizados por tema a partir do vídeo original." for stitched cuts,
  "Trecho selecionado a partir do vídeo original." for continuous ones.
- `{credito}`: one sentence the model writes from the original video's title, channel, date and description
  (read from YouTube) and the transcript, such as `Palestra "Ética e Vergonha na Cara", de Clóvis de Barros
  Filho, no Seminário de Pauta 2015 do SindpdSP.` or `Entrevista de Mario Sergio Cortella ao Flow Podcast.`
- `{link}`: the original video; `{link_trecho}`: the same, opening at the cut's start.
- `{canal}`: the original channel (from YouTube, or `--channel` / the panel's field).
- `{licenca}`: "Creative Commons Atribuição (CC BY)" when YouTube says the video is CC BY (`--license auto`,
  the default), or always (`--license cc`), or never (`--license none`). Other licenses are not stated.
- `{permissao}`: with `--permission` (panel: *Tenho permissão do dono do conteúdo*), "Corte publicado com
  permissão de <canal>." or your own sentence (`--permission "..."`).
- `{direitos}`: "Todos os direitos do conteúdo original pertencem a <canal>." when the video is not CC.
- `{capitulos}` the chapters, `{redes}` your profiles under "📲 Minhas redes:" (`--socials`, saved in the
  panel) and `{hashtags}` 3-5 hashtags from the model.

A line whose placeholder has nothing to fill it is left out, so a podcast without CC has no "Licença:" line. A
saved copy of the earlier default template counts as the default and gets this one.

## Transcripts shared with SupoClip

Transcribing is the slow, paid step, so a YouTube video is transcribed once for SupoClip and LongCut together.
Each job stores what it transcribed in the `shared_transcripts` volume (`SHARED_TRANSCRIPTS_DIR`, one file per
video id, on the original video's timeline), and the next job of the same video, in either app, takes it from
there. The order doesn't matter.

When the stored transcript covers only part of what a job needs (SupoClip clipped one part of a stream), only
the missing stretches are transcribed, with 2 s of audio either side, joined in and stored, before any cut is
chosen. LongCut also picks up SupoClip's own cache of a video it transcribed whole before this existed
(`uploads` volume, mounted read-only). Without `SHARED_TRANSCRIPTS_DIR` nothing is shared. Local files are
shared only when the panel's *Link do vídeo original* (or `--source-url`) points at the same YouTube video and
the lengths match.

## When the model is busy

A 429, 503 or similar answer, or a dropped connection, is retried after 10, 30, 60 and 120 seconds
(`LONGCUT_RETRY_DELAYS` changes them). If the model is still busy, LongCut moves to the fallback model when
one is set (`--fallback-llm`, `LONGCUT_FALLBACK_LLM`, or *Modelo reserva* in the panel's advanced options).
Other errors, such as a wrong key, stop at once. When scoring, a cut that still fails is left without a score
and the rest carry on; scoring again only redoes the missing ones. `google-gla:` model names are read as
`google:`, the spelling pydantic-ai now expects.

## Tests

```bash
docker compose --profile longcut run --rm --entrypoint /app/.venv/bin/python longcut -m pytest /app/longcut_tests   # CLI and web panel
```

Licensed under the SupoClip Noncommercial Source License, like the rest of this repository.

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
| `--subtitles` | off | Burn subtitles in |
| `--resolution` | 1080 | 720, 1080, 1440 or 2160; never enlarges the source |
| `--fit` | `blur` | Sources that aren't 16:9: blurred fill, `pad` (black bars) or `crop` |
| `--instructions` | | Free-text guidance for picking cuts |
| `--language` | video's | Language for titles and descriptions |
| `--llm` | `LLM` | Model override, `provider:model` |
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
4. Chapters are mapped to output time. YouTube needs at least 3, the first at 0:00, each 10 s or longer;
   with fewer, the description leaves them out.

## Tests

```bash
docker compose --profile longcut run --rm --entrypoint /app/.venv/bin/python longcut -m pytest /app/longcut_tests
```

Licensed under the SupoClip Noncommercial Source License, like the rest of this repository.

"""longcut: long 16:9 cuts from a long video.

    longcut SOURCE [--min 5] [--max 15] [--count N] [--mode continuous|stitched]
                   [--subtitles] [--resolution 1080] [--fit blur|pad|crop] ...

SOURCE is a YouTube link or a video file (inside the container: a path under /in).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Optional

from . import MAX_CUT_MINUTES

log = logging.getLogger("longcut")


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="longcut",
        description="Find long, self-contained 16:9 cuts in a long video and render them with "
        "a YouTube title, description, chapters and thumbnail.",
    )
    parser.add_argument("source", help="YouTube link or path to a video file")
    parser.add_argument("--min", dest="min_minutes", type=float, default=5.0, help="shortest cut, minutes (default 5)")
    parser.add_argument(
        "--max", dest="max_minutes", type=float, default=15.0,
        help=f"longest cut, minutes (default 15, at most {MAX_CUT_MINUTES:g})",
    )
    parser.add_argument("--count", type=int, default=0, help="how many cuts (default: from the video's length)")
    parser.add_argument(
        "--mode", choices=("continuous", "stitched"), default="continuous",
        help="continuous: one unbroken stretch per cut (default); stitched: several ranges joined, tangents removed",
    )
    parser.add_argument("--subtitles", action="store_true", help="burn subtitles into the video (an .srt is always written)")
    parser.add_argument("--resolution", type=int, choices=(720, 1080, 1440, 2160), default=1080, help="output height")
    parser.add_argument(
        "--fit", choices=("blur", "pad", "crop"), default="blur",
        help="for sources that aren't 16:9: blurred fill (default), black bars, or crop to fill",
    )
    parser.add_argument("--instructions", default=None, help="free-text guidance for picking cuts")
    parser.add_argument("--language", default=None, help="language for titles and descriptions (default: the video's)")
    parser.add_argument("--llm", default=None, help="model override, provider:model (default: SupoClip's LLM setting)")
    parser.add_argument("--out", default=os.getenv("LONGCUT_OUT", "/out"), help="output folder (default /out)")
    parser.add_argument("--crf", type=int, default=20, help="x264 quality, lower is better (default 20)")
    parser.add_argument("--preset", default="medium", help="x264 preset (default medium)")
    parser.add_argument("--plan-only", action="store_true", help="choose cuts and write plan.json, render nothing")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    if args.min_minutes <= 0 or args.max_minutes <= 0:
        parser.error("--min and --max must be positive")
    if args.max_minutes > MAX_CUT_MINUTES:
        parser.error(f"--max can be at most {MAX_CUT_MINUTES:g} minutes")
    if args.min_minutes >= args.max_minutes:
        parser.error("--min must be shorter than --max")
    if args.count < 0:
        parser.error("--count can't be negative")
    return args


def auto_count(source_seconds: float, min_seconds: float, max_seconds: float) -> int:
    """About one cut per two maximum lengths of source, 1 to 5."""
    by_length = int(source_seconds // (max_seconds * 2))
    by_room = int(source_seconds // min_seconds)
    return max(1, min(5, by_length or 1, by_room or 1))


def slugify(value: str, fallback: str = "video") -> str:
    slug = re.sub(r"[^\w\-]+", "-", value, flags=re.UNICODE).strip("-_").lower()
    return slug[:60] or fallback


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    log.propagate = False


def resolve_source(source: str) -> tuple[Path, Optional[str], Optional[str]]:
    """Local video path, source URL (if any) and title."""
    path = Path(source)
    if path.exists():
        return path, None, path.stem
    from src.youtube_utils import download_youtube_video, get_youtube_video_title, validate_youtube_url

    if not validate_youtube_url(source):
        raise SystemExit(f"Not a file and not a YouTube link: {source}")
    log.info("Downloading %s ...", source)
    title = None
    try:
        title = get_youtube_video_title(source)
    except Exception:  # noqa: BLE001 - the title is a nicety
        pass
    errors: list[str] = []
    downloaded = download_youtube_video(source, errors=errors)
    if not downloaded:
        raise SystemExit("Download failed: " + ("; ".join(errors) or "no provider succeeded"))
    return Path(downloaded), source, title


def load_transcript(video: Path, source_url: Optional[str]) -> dict:
    from src.media.transcription import get_video_transcript, load_cached_transcript_data

    data = load_cached_transcript_data(video)
    if data and data.get("words"):
        log.info("Using the cached transcript.")
        return data
    log.info("Transcribing (this takes a while for long videos) ...")
    get_video_transcript(video, source_url=source_url)
    data = load_cached_transcript_data(video)
    if not data or not data.get("words"):
        raise SystemExit(
            "The transcript has no word timings. Use TRANSCRIPTION_PROVIDER=assemblyai, soniox or whisper."
        )
    return data


def run(args: argparse.Namespace) -> int:
    # Downloads and transcript caches go to their own volume, not SupoClip's uploads.
    os.environ["TEMP_DIR"] = os.getenv("LONGCUT_CACHE", "/cache")
    Path(os.environ["TEMP_DIR"]).mkdir(parents=True, exist_ok=True)
    if args.llm:
        os.environ["LLM"] = args.llm

    from src.media.ffmpeg import ffprobe_duration, ffprobe_has_audio, ffprobe_video_size
    from src.workflows.language import is_no_space

    from . import metadata, render, subtitles
    from .plan import Window
    from .planner import plan_cuts
    from .timeline import segments_for, total_duration
    from .units import build_units, clock, words_from_transcript

    video, source_url, title = resolve_source(args.source)
    duration = ffprobe_duration(video)
    width, height = ffprobe_video_size(video)
    log.info("Source: %s (%s, %dx%d)", title or video.name, clock(duration), width, height)

    window = Window(args.min_minutes * 60, args.max_minutes * 60, args.mode)
    if duration < window.min_seconds:
        raise SystemExit(f"The video ({clock(duration)}) is shorter than --min ({args.min_minutes:g} min).")

    transcript = load_transcript(video, source_url)
    words = words_from_transcript(transcript)
    no_space = is_no_space(transcript.get("language_code"), " ".join(w.text for w in words[:200]))
    units = build_units(words, no_space=no_space)
    if not units:
        raise SystemExit("The transcript is empty: no speech found.")

    count = args.count or auto_count(duration, window.min_seconds, window.max_seconds)
    log.info("Choosing %d %s cut(s) of %g-%g min ...", count, args.mode, args.min_minutes, args.max_minutes)
    cuts, issues = asyncio.run(
        plan_cuts(
            units, window, count,
            source_title=title, instructions=args.instructions, language=args.language, model_name=args.llm,
        )
    )
    for issue in issues:
        log.info("note: %s", issue)
    if not cuts:
        raise SystemExit("No cut fits the requested length. Try a wider --min/--max window or --mode stitched.")

    out_dir = Path(args.out) / slugify(title or video.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    has_audio = ffprobe_has_audio(video)
    size = render.output_size(width, height, args.resolution, args.fit)
    fonts_dir = Path("/app/fonts") if Path("/app/fonts").is_dir() else None

    results = []
    for number, cut in enumerate(cuts, 1):
        stem = f"cut_{number:02d}"
        segments = segments_for(cut.ranges, units, duration)
        length = total_duration(segments)
        files = {"video": f"{stem}.mp4", "subtitles": f"{stem}.srt", "thumbnail": f"{stem}.jpg", "youtube": f"{stem}.txt"}
        info = metadata.summary(number, cut, units, segments, length, files)
        results.append(info)
        log.info("\n[%d/%d] %s  (%s)", number, len(cuts), info["title"], clock(length))
        for seg in info["source_ranges"]:
            log.info("   source %s - %s", seg["start_clock"], seg["end_clock"])
        if info["score"]:
            score = info["score"]
            log.info(
                "   score %d/100 (hook %d, retention %d, value %d, standalone %d)%s",
                score["total"], score["hook"], score["retention"], score["value"], score["standalone"],
                f": {score['verdict']}" if score["verdict"] else "",
            )
        if args.plan_only:
            continue

        cues = subtitles.build_cues(words, segments, no_space=no_space)
        (out_dir / files["subtitles"]).write_text(subtitles.to_srt(cues), encoding="utf-8")
        (out_dir / files["youtube"]).write_text(metadata.paste_text(info), encoding="utf-8")

        ass_path = None
        if args.subtitles:
            ass_path = out_dir / f"{stem}.ass"
            ass_path.write_text(subtitles.to_ass(cues, *size), encoding="utf-8")
        log.info("   rendering %dx%d%s ...", size[0], size[1], " with subtitles" if ass_path else "")
        render.render_cut(
            video, segments, out_dir / files["video"],
            source_size=(width, height), size=size, fit=args.fit, has_audio=has_audio,
            subtitles=ass_path, fonts_dir=fonts_dir, crf=args.crf, preset=args.preset,
        )
        if ass_path is not None:
            ass_path.unlink(missing_ok=True)

        thumb_unit = units[cut.thumbnail_unit - 1]
        at = (thumb_unit.start + thumb_unit.end) / 2
        segment = next((s for s in segments if s.start <= at <= s.end), segments[0])
        try:
            render.render_thumbnail(
                video, at, out_dir / files["thumbnail"],
                source_size=(width, height), window=(segment.start, segment.end), fit=args.fit,
            )
        except RuntimeError as error:
            log.info("   thumbnail skipped: %s", str(error).splitlines()[0])
        log.info("   done: %s", out_dir / files["video"])

    plan = {
        "source": args.source,
        "title": title,
        "duration_seconds": round(duration, 2),
        "mode": args.mode,
        "min_minutes": args.min_minutes,
        "max_minutes": args.max_minutes,
        "cuts": results,
    }
    (out_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("\nOutput: %s", out_dir)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    _setup_logging(args.verbose)
    try:
        return run(args)
    except KeyboardInterrupt:
        return 130
    except Exception as error:  # noqa: BLE001 - one readable line for model/provider failures
        if type(error).__name__ in {"ModelHTTPError", "UnexpectedModelBehavior", "ModelAPIError"}:
            status = getattr(error, "status_code", None)
            hint = " (quota or rate limit: try later or pass --llm provider:model)" if status == 429 else ""
            print(f"The model call failed{hint}: {str(error)[:300]}", file=sys.stderr)
            return 3
        raise

"""YouTube-ready title, description and chapters for a cut."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from .plan import SCORE_PARTS, Cut
from .timeline import Segment, to_output
from .units import Unit, clock

# YouTube shows chapters only with at least 3, the first at 0:00, each at least 10 s long.
MIN_CHAPTERS = 3
MIN_CHAPTER_SECONDS = 10.0
MAX_TITLE_CHARS = 100


def chapter_times(cut: Cut, units: Sequence[Unit], segments: Sequence[Segment], duration: float) -> list[tuple[float, str]]:
    placed: list[tuple[float, str]] = []
    for uid, title in cut.chapters:
        at = to_output(segments, units[uid - 1].start)
        if at is None:
            continue
        at = 0.0 if not placed else at
        if placed and (at - placed[-1][0] < MIN_CHAPTER_SECONDS or duration - at < MIN_CHAPTER_SECONDS):
            continue
        placed.append((at, title))
    return placed


def youtube_chapters(chapters: Sequence[tuple[float, str]]) -> Optional[str]:
    if len(chapters) < MIN_CHAPTERS:
        return None
    return "\n".join(f"{clock(at)} {title}" for at, title in chapters)


def title_for(cut: Cut) -> str:
    title = " ".join(cut.title.split())
    return title if len(title) <= MAX_TITLE_CHARS else title[: MAX_TITLE_CHARS - 1].rstrip() + "…"


def description_text(cut: Cut, chapters: Sequence[tuple[float, str]]) -> str:
    parts = [cut.description.strip()]
    block = youtube_chapters(chapters)
    if block:
        parts.append(block)
    return "\n\n".join(part for part in parts if part)


def summary(
    number: int,
    cut: Cut,
    units: Sequence[Unit],
    segments: Sequence[Segment],
    duration: float,
    files: dict[str, str],
) -> dict[str, Any]:
    chapters = chapter_times(cut, units, segments, duration)
    return {
        "number": number,
        "title": title_for(cut),
        "description": description_text(cut, chapters),
        "duration_seconds": round(duration, 2),
        "chapters": [{"at": round(at, 2), "clock": clock(at), "title": title} for at, title in chapters],
        "source_ranges": [
            {"start": s.start, "end": s.end, "start_clock": clock(s.start), "end_clock": clock(s.end)} for s in segments
        ],
        "units": [list(r) for r in cut.ranges],
        "reason": cut.reason,
        "score": score_summary(cut),
        "notes": cut.notes,
        "files": files,
    }


def score_summary(cut: Cut) -> Optional[dict[str, Any]]:
    if cut.total_score is None:
        return None
    return {"total": cut.total_score, **{part: cut.scores.get(part, 0) for part in SCORE_PARTS}, "verdict": cut.verdict}


def paste_text(info: dict[str, Any]) -> str:
    """A plain file to copy into YouTube Studio."""
    return f"TITLE\n{info['title']}\n\nDESCRIPTION\n{info['description']}\n"

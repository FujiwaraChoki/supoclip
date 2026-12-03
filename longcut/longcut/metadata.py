"""YouTube-ready title, description and chapters for a cut."""

from __future__ import annotations

import re
from typing import Any, Optional, Sequence

from . import describe
from .describe import chapter_clock
from .plan import SCORE_PARTS, Cut
from .timeline import Segment, to_output
from .units import Unit, clock

# YouTube shows chapters only with at least 3, the first at 0:00, each at least 10 s long.
MIN_CHAPTERS = 3
MIN_CHAPTER_SECONDS = 10.0
MAX_TITLE_CHARS = 100


def placed_chapters(
    cut: Cut, units: Sequence[Unit], segments: Sequence[Segment], duration: float
) -> list[tuple[float, str, int]]:
    """(output time, title, unit id) of the chapters YouTube will show. With title cards, a chapter starts on
    its card and carries the card's numbered title, so the description and the video say the same thing."""
    cards = {s.chapter_unit: s for s in segments if s.card is not None}
    placed: list[tuple[float, str, int]] = []
    for uid, title in cut.chapters:
        card = cards.get(uid)
        at = card.offset if card is not None else to_output(segments, units[uid - 1].start)
        if at is None:
            continue
        if card is not None:
            placed.append((at, card.card or title, uid))
            continue
        at = 0.0 if not placed else at
        if placed and (at - placed[-1][0] < MIN_CHAPTER_SECONDS or duration - at < MIN_CHAPTER_SECONDS):
            continue
        placed.append((at, title, uid))
    # YouTube wants the first chapter at 0:00; an opening card before it belongs to it.
    if placed and placed[0][0] > 0:
        placed[0] = (0.0, placed[0][1], placed[0][2])
    return placed


def chapter_times(cut: Cut, units: Sequence[Unit], segments: Sequence[Segment], duration: float) -> list[tuple[float, str]]:
    return [(at, title) for at, title, _ in placed_chapters(cut, units, segments, duration)]


def content_ranges(segments: Sequence[Segment]) -> list[tuple[float, float]]:
    """Source ranges shown, cards left out and pieces a card split apart joined again."""
    ranges: list[tuple[float, float]] = []
    for s in segments:
        if s.card is not None:
            continue
        if ranges and abs(s.start - ranges[-1][1]) < 0.01:
            ranges[-1] = (ranges[-1][0], s.end)
        else:
            ranges.append((s.start, s.end))
    return ranges


_YOUTUBE_ID = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|live/|shorts/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)
def timed_link(url: str, start_seconds: float) -> str:
    """The source link, opening at the cut's start when it is a YouTube video."""
    url = url.strip()
    match = _YOUTUBE_ID.search(url)
    if match:
        return f"https://www.youtube.com/watch?v={match.group(1)}&t={max(0, int(start_seconds))}s"
    return url


def youtube_chapters(chapters: Sequence[tuple[float, str]]) -> Optional[str]:
    if len(chapters) < MIN_CHAPTERS:
        return None
    return "\n".join(f"{chapter_clock(at)} {title}" for at, title in chapters)


def title_for(cut: Cut) -> str:
    title = " ".join(cut.title.split())
    return title if len(title) <= MAX_TITLE_CHARS else title[: MAX_TITLE_CHARS - 1].rstrip() + "…"


def description_text(
    cut: Cut,
    chapters: Sequence[tuple[float, str]],
    *,
    link: Optional[str] = None,
    timed: Optional[str] = None,
    channel: Optional[str] = None,
    template: Optional[str] = None,
    socials: Optional[str] = None,
    license: Optional[str] = None,
    permission: Optional[str] = None,
) -> str:
    return describe.render(
        template,
        summary=cut.description,
        channel=channel,
        link=link,
        timed_link=timed,
        chapters=youtube_chapters(chapters) or "",
        socials=socials,
        hashtags=cut.hashtags,
        selection=describe.SELECTION_STITCHED if len(cut.ranges) > 1 else describe.SELECTION_CONTINUOUS,
        credit=cut.credit,
        license=license,
        permission=permission,
    )


def summary(
    number: int,
    cut: Cut,
    units: Sequence[Unit],
    segments: Sequence[Segment],
    duration: float,
    files: dict[str, str],
    source_link: Optional[str] = None,
    *,
    channel: Optional[str] = None,
    template: Optional[str] = None,
    socials: Optional[str] = None,
    license: Optional[str] = None,
    permission: Optional[str] = None,
) -> dict[str, Any]:
    chapters = chapter_times(cut, units, segments, duration)
    shown = content_ranges(segments)
    link = timed_link(source_link, shown[0][0]) if source_link and shown else None
    return {
        "number": number,
        "title": title_for(cut),
        "summary": " ".join(cut.description.split()),
        "description": description_text(
            cut, chapters, link=source_link, timed=link, channel=channel, template=template, socials=socials,
            license=license, permission=permission,
        ),
        "hashtags": describe.hashtags_line(cut.hashtags).split(),
        "source_link": link,
        "original_link": source_link,
        "channel": channel,
        "credit": cut.credit or None,
        "license": license,
        "permission": describe.permission_line(permission, channel) or None,
        "duration_seconds": round(duration, 2),
        "chapters": [{"at": round(at, 2), "clock": chapter_clock(at), "title": title} for at, title in chapters],
        "source_ranges": [
            {"start": a, "end": b, "start_clock": clock(a), "end_clock": clock(b)} for a, b in shown
        ],
        "cards": [{"at": round(s.offset, 2), "text": s.card} for s in segments if s.card is not None],
        "intro": cut.intro or None,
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

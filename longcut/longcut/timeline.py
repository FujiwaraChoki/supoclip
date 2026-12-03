"""Source seconds for a cut's ranges, and the map from source time to output time."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from .units import Unit

# Breathing room around each kept range, never reaching into a neighbouring unit's speech.
LEAD_IN_SECONDS = 0.25
TAIL_SECONDS = 0.6


@dataclass(frozen=True)
class Segment:
    start: float  # source seconds
    end: float
    offset: float  # where it starts in the output
    # A title card: ``start``-``end`` is the footage shown blurred behind ``card``, with no sound and no speech.
    card: Optional[str] = None
    chapter_unit: Optional[int] = None  # the unit whose chapter this card opens

    @property
    def duration(self) -> float:
        return self.end - self.start


def segments_for(ranges: Sequence[tuple[int, int]], units: Sequence[Unit], source_duration: float) -> list[Segment]:
    segments: list[Segment] = []
    offset = 0.0
    for first, last in ranges:
        head, tail = units[first - 1], units[last - 1]
        floor = units[first - 2].end if first > 1 else 0.0
        ceiling = units[last].start if last < len(units) else source_duration
        start = max(floor, head.start - LEAD_IN_SECONDS, 0.0)
        end = min(ceiling, tail.end + TAIL_SECONDS, source_duration)
        # Keep the unit itself even if neighbours overlap it slightly.
        start = min(start, head.start)
        end = max(end, tail.end)
        if source_duration > 0:
            end = min(end, source_duration)
        segments.append(Segment(start=round(start, 3), end=round(end, 3), offset=round(offset, 3)))
        offset += end - start
    return segments


CARD_SECONDS = 2.5
INTRO_MIN_SECONDS, INTRO_MAX_SECONDS = 3.5, 6.0


def intro_seconds(text: str) -> float:
    """Long enough to read comfortably (about 15 characters a second)."""
    return round(min(INTRO_MAX_SECONDS, max(INTRO_MIN_SECONDS, len(text) / 15)), 2)


def card_text(number: int, title: str) -> str:
    return f"{number}. {' '.join(title.split())}"


def with_cards(
    segments: Sequence[Segment],
    units: Sequence[Unit],
    chapters: Sequence[tuple[int, str]],
    seconds: float = CARD_SECONDS,
    intro: Optional[str] = None,
) -> list[Segment]:
    """Insert a title card before each chapter ("1. Title"), splitting a range where a chapter starts inside it,
    and, with ``intro``, an opening card presenting the cut's theme (``chapter_unit`` None) before everything.

    ``chapters`` are (unit id, title) in order. The cut is cut just before the chapter's first sentence (with the
    usual lead-in, never into the previous sentence), so the card sits between two thoughts.
    """
    content = [s for s in segments if s.card is None]
    splits: dict[int, list[tuple[float, int, str]]] = {}
    for number, (uid, title) in enumerate(chapters, 1):
        unit = units[uid - 1]
        floor = units[uid - 2].end if uid > 1 else 0.0
        at = max(floor, unit.start - LEAD_IN_SECONDS)
        for index, segment in enumerate(content):
            if segment.start - 0.01 <= unit.start <= segment.end:
                at = min(max(at, segment.start), segment.end)
                splits.setdefault(index, []).append((at, uid, card_text(number, title)))
                break
    out: list[Segment] = []
    offset = 0.0

    def add(start: float, end: float, card: Optional[str] = None, uid: Optional[int] = None) -> None:
        nonlocal offset
        out.append(Segment(round(start, 3), round(end, 3), round(offset, 3), card, uid))
        offset += end - start

    intro = " ".join((intro or "").split())
    if intro and content:
        add(content[0].start, content[0].start + intro_seconds(intro), intro, None)
    for index, segment in enumerate(content):
        cursor = segment.start
        for at, uid, text in sorted(splits.get(index, [])):
            if at - cursor >= 0.05:
                add(cursor, at)
            cursor = at
            add(at, at + seconds, text, uid)
        if segment.end - cursor >= 0.05:
            add(cursor, segment.end)
    return out


def total_duration(segments: Sequence[Segment]) -> float:
    return sum(segment.duration for segment in segments)


def to_output(segments: Sequence[Segment], source_time: float) -> Optional[float]:
    """Output time for a source time inside a segment, else None."""
    for segment in segments:
        if segment.card is None and segment.start <= source_time <= segment.end:
            return segment.offset + (source_time - segment.start)
    return None

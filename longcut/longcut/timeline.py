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


def total_duration(segments: Sequence[Segment]) -> float:
    return sum(segment.duration for segment in segments)


def to_output(segments: Sequence[Segment], source_time: float) -> Optional[float]:
    """Output time for a source time inside a segment, else None."""
    for segment in segments:
        if segment.start <= source_time <= segment.end:
            return segment.offset + (source_time - segment.start)
    return None

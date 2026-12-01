"""Cut plans: what the model returns, and the code that makes it hold.

Lengths, order and overlap never depend on the model. ``repair`` moves edges
by whole sentence units until each cut fits the window; ``problems`` lists
whatever is still wrong so the model can be asked once more.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Sequence

from pydantic import BaseModel, Field

from .units import Unit, span_seconds

Mode = Literal["continuous", "stitched"]

# Stitched cuts: fewest seconds a kept range may last, and most ranges per cut.
MIN_STITCH_RANGE_SECONDS = 20.0
MAX_STITCH_RANGES = 8
# Cuts closer than this to the window are fine (seconds); padding moves edges slightly.
LENGTH_TOLERANCE_SECONDS = 2.0


# --- What the model returns. No optional fields: strict JSON schema output.


class RangeOut(BaseModel):
    first_unit: int = Field(description="Id of the first sentence unit kept in this range")
    last_unit: int = Field(description="Id of the last sentence unit kept in this range (inclusive)")


class ChapterOut(BaseModel):
    unit: int = Field(description="Id of the sentence unit where this chapter starts")
    title: str = Field(description="Short chapter title, 2-6 words")


class CutOut(BaseModel):
    title: str = Field(description="YouTube title for this cut, at most 70 characters")
    description: str = Field(description="YouTube description, 2-4 sentences, no hashtags")
    ranges: list[RangeOut] = Field(description="Kept ranges in chronological order")
    chapters: list[ChapterOut] = Field(description="3-8 chapters; the first starts at the cut's first unit")
    thumbnail_unit: int = Field(description="Id of a unit inside the cut that makes a strong thumbnail moment")
    reason: str = Field(description="One sentence on why this cut stands on its own")


class PlanOut(BaseModel):
    cuts: list[CutOut]


# --- Working plan.


@dataclass
class Cut:
    title: str
    description: str
    ranges: list[tuple[int, int]]  # (first unit id, last unit id), chronological
    chapters: list[tuple[int, str]]
    thumbnail_unit: int
    reason: str
    notes: list[str] = field(default_factory=list)

    def seconds(self, units: Sequence[Unit]) -> float:
        return sum(span_seconds(units, first, last) for first, last in self.ranges)

    def unit_ids(self) -> set[int]:
        return {uid for first, last in self.ranges for uid in range(first, last + 1)}


@dataclass(frozen=True)
class Window:
    min_seconds: float
    max_seconds: float
    mode: Mode


def from_model(output: PlanOut) -> list[Cut]:
    return [
        Cut(
            title=cut.title.strip(),
            description=cut.description.strip(),
            ranges=[(r.first_unit, r.last_unit) for r in cut.ranges],
            chapters=[(c.unit, c.title.strip()) for c in cut.chapters],
            thumbnail_unit=cut.thumbnail_unit,
            reason=cut.reason.strip(),
        )
        for cut in output.cuts
    ]


def _clean_ranges(ranges: list[tuple[int, int]], unit_count: int) -> list[tuple[int, int]]:
    """Clamp to real ids, order, and merge ranges that touch or overlap."""
    cleaned = []
    for first, last in ranges:
        first, last = sorted((first, last))
        first, last = max(1, first), min(unit_count, last)
        if first <= last:
            cleaned.append((first, last))
    cleaned.sort()
    merged: list[tuple[int, int]] = []
    for first, last in cleaned:
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def _shrink(cut: Cut, units: Sequence[Unit], window: Window) -> None:
    """Drop units from the end (then whole short ranges) until the cut fits the maximum."""
    while cut.ranges and cut.seconds(units) > window.max_seconds + LENGTH_TOLERANCE_SECONDS:
        first, last = cut.ranges[-1]
        if last > first:
            cut.ranges[-1] = (first, last - 1)
        else:
            cut.ranges.pop()


def _grow(cut: Cut, units: Sequence[Unit], window: Window, taken: set[int]) -> None:
    """Add units after the end, then before the start, until the cut reaches the minimum."""
    count = len(units)
    while cut.ranges and cut.seconds(units) < window.min_seconds - LENGTH_TOLERANCE_SECONDS:
        first, last = cut.ranges[-1]
        if last < count and (last + 1) not in taken:
            cut.ranges[-1] = (first, last + 1)
            continue
        first0, last0 = cut.ranges[0]
        if first0 > 1 and (first0 - 1) not in taken:
            cut.ranges[0] = (first0 - 1, last0)
            continue
        break
    _shrink(cut, units, window)


def repair(cuts: list[Cut], units: Sequence[Unit], window: Window) -> list[Cut]:
    """Make every cut valid where that only takes moving edges; earlier cuts win overlaps."""
    count = len(units)
    taken: set[int] = set()
    repaired: list[Cut] = []
    for cut in cuts:
        cut.ranges = _clean_ranges(cut.ranges, count)
        if not cut.ranges:
            continue
        if window.mode == "continuous" and len(cut.ranges) > 1:
            span = (cut.ranges[0][0], cut.ranges[-1][1])
            if span_seconds(units, *span) <= window.max_seconds + LENGTH_TOLERANCE_SECONDS:
                cut.ranges = [span]
                cut.notes.append("joined ranges into one continuous stretch")
            else:
                cut.ranges = [max(cut.ranges, key=lambda r: span_seconds(units, *r))]
                cut.notes.append("kept the longest range (continuous mode)")
        if window.mode == "stitched":
            kept = [r for r in cut.ranges if span_seconds(units, *r) >= MIN_STITCH_RANGE_SECONDS]
            cut.ranges = (kept or cut.ranges)[:MAX_STITCH_RANGES]
        # Units another cut already uses are removed from this one.
        if taken & cut.unit_ids():
            free = [uid for uid in sorted(cut.unit_ids()) if uid not in taken]
            runs: list[tuple[int, int]] = []
            for uid in free:
                if runs and uid == runs[-1][1] + 1:
                    runs[-1] = (runs[-1][0], uid)
                else:
                    runs.append((uid, uid))
            if window.mode == "continuous" and runs:
                runs = [max(runs, key=lambda r: span_seconds(units, *r))]
            cut.ranges = runs
            cut.notes.append("trimmed where it overlapped an earlier cut")
        _shrink(cut, units, window)
        _grow(cut, units, window, taken)
        if not cut.ranges:
            continue
        ids = cut.unit_ids()
        first_id = cut.ranges[0][0]
        chapters = sorted({uid: title for uid, title in cut.chapters if uid in ids and title}.items())
        if not chapters:
            chapters = [(first_id, "Intro")]
        elif chapters[0][0] != first_id:
            # The opening chapter starts where the cut starts.
            chapters[0] = (first_id, chapters[0][1])
        cut.chapters = chapters
        if cut.thumbnail_unit not in ids:
            middle = sorted(ids)[len(ids) // 2]
            cut.thumbnail_unit = middle
        taken |= ids
        repaired.append(cut)
    return repaired


def problems(cuts: Sequence[Cut], units: Sequence[Unit], window: Window, wanted: int) -> list[str]:
    found: list[str] = []
    if len(cuts) < wanted:
        found.append(f"Only {len(cuts)} valid cut(s); {wanted} were asked for.")
    for number, cut in enumerate(cuts, 1):
        seconds = cut.seconds(units)
        if seconds < window.min_seconds - LENGTH_TOLERANCE_SECONDS:
            found.append(
                f"Cut {number} lasts {seconds / 60:.1f} min, shorter than the {window.min_seconds / 60:.1f} min minimum."
            )
        if seconds > window.max_seconds + LENGTH_TOLERANCE_SECONDS:
            found.append(
                f"Cut {number} lasts {seconds / 60:.1f} min, longer than the {window.max_seconds / 60:.1f} min maximum."
            )
        if window.mode == "continuous" and len(cut.ranges) != 1:
            found.append(f"Cut {number} must be one continuous range.")
    return found


def describe(cuts: Sequence[Cut], units: Sequence[Unit]) -> str:
    """The repaired plan as the model should see it on a retry."""
    lines = []
    for number, cut in enumerate(cuts, 1):
        ranges = ", ".join(f"units {a}-{b}" for a, b in cut.ranges)
        lines.append(f"Cut {number} ({cut.seconds(units) / 60:.1f} min): {ranges}")
    return "\n".join(lines) or "(no valid cuts)"

"""Clip a whole long video in parts: a recording session (docs/whole-video-parts.md).

A video longer than the plan's per-video limit, linked or uploaded, can be clipped whole, as a row
of parts. ``POST /tasks/`` with ``source.parts = "all"`` creates part 1 at once
and a ``live_sessions`` row with ``kind = 'recording'``. The cron step that
follows live streams (``live_sessions.advance_live_sessions``) creates the rest
a few at a time, each through the same code as ``POST /tasks/``.

Each part is an ordinary task over a picked part of the video
(``source_range.py``): only its audio is transcribed, only the clip sections are
downloaded, and its clips, edits, refunds and publishing work as for any task.
Parts overlap the previous one by ``LIVE_FOLLOW_OVERLAP_SECONDS`` so a moment at
a boundary isn't cut in half; ``fresh_after`` drops moments the previous part
already had, and only the new seconds are billed. A whole video therefore costs
its own length in minutes, as if it were clipped in one go.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

from .source_range import MIN_SOURCE_RANGE_SECONDS

KIND_LIVE = "live"
KIND_RECORDING = "recording"
# ``source.parts`` on ``POST /tasks/``.
PARTS_ALL = "all"
# ``live_sessions.platform`` of a session over an uploaded file.
UPLOAD_PLATFORM = "upload"
# Links a recording session can follow; uploads are the other source (the ``live_sessions.platform`` check).
RECORDING_PLATFORMS = frozenset({"youtube", "twitch", "kick"})
# Parts one cron step creates for one session. Every part runs a metadata
# preflight, so a long video is spread over a few one-minute steps.
PARTS_PER_STEP = 4
# Seconds between cron steps of a recording session that still has parts to add.
NEXT_STEP_SECONDS = 60.0
# A tail shorter than this joins the part before it (when that stays within the limit).
MIN_TAIL_SECONDS = 600.0
# A longer video is refused, so one request never fans out into hundreds of tasks.
MAX_PARTS = 24


@dataclass(frozen=True)
class PlannedPart:
    """One part of the recording, in whole seconds from the start of the video."""

    number: int
    start: int
    end: float
    # Where new material begins; moments that end before it were the previous part's.
    fresh_after: Optional[float] = None

    @property
    def billed_seconds(self) -> float:
        return max(1.0, float(self.end) - float(self.fresh_after if self.fresh_after is not None else self.start))

    def public(self) -> dict[str, Any]:
        return {"part_number": self.number, "start_seconds": self.start, "end_seconds": self.end}


@dataclass(frozen=True)
class RecordingPart:
    """A part the cron is adding to a recording session. Never read from a request body."""

    session_id: str
    part: PlannedPart
    # An uploaded file's length, measured once when the session was made. Its bytes never change, and the
    # machine running the cron may not be able to read them, so no part measures the file again.
    upload_seconds: Optional[float] = None


def plan_parts(duration: float, part_seconds: float, max_seconds: float, overlap: float) -> list[PlannedPart]:
    """Split ``duration`` seconds into parts of about ``part_seconds``.

    Pure, so the API and every cron step compute the same parts from the same
    numbers. No part is longer than ``max_seconds`` (the plan's per-video
    limit), overlap included. A short tail joins the part before it when that
    still fits, so a 3h05 video is never a 3h part and a 5-minute part.
    """
    # Whole milliseconds, like every part's end: a file's 28800.0213 s must not leave a sliver for one more part.
    duration = round(float(duration), 3)
    if not math.isfinite(duration) or duration <= 0:
        return []
    max_seconds = float(max_seconds) if max_seconds and max_seconds > 0 else duration
    length = min(float(part_seconds), max_seconds)
    # Whole minutes, so each part bills whole minutes and the parts add up to the video's own.
    overlap = 60.0 * math.ceil(max(0.0, min(float(overlap), length / 4)) / 60.0)
    length = max(length, float(MIN_SOURCE_RANGE_SECONDS) + overlap)

    parts: list[PlannedPart] = []
    covered = 0.0
    while covered < duration:
        start = 0 if not parts else int(math.floor(max(0.0, covered - overlap)))
        end = min(duration, start + length)
        tail = duration - end
        if 0 < tail < MIN_TAIL_SECONDS and duration - start <= max_seconds:
            end = duration
        end = round(end, 3)
        parts.append(PlannedPart(len(parts) + 1, start, end, covered if parts else None))
        covered = end
    return parts


def part_length(limit: Optional[float], configured: float) -> float:
    """The part length for a plan: about ``configured``, leaving room under the limit for a merged tail."""
    if not limit or limit <= 0:
        return float(configured)
    return float(max(MIN_SOURCE_RANGE_SECONDS * 2, min(float(configured), float(limit) - MIN_TAIL_SECONDS)))


def plan_recording(duration: float, part_seconds: float, overlap: float) -> list[PlannedPart]:
    """A recording session's parts. The API and the cron both call this with the stored numbers."""
    return plan_parts(duration, part_seconds, float(part_seconds) + MIN_TAIL_SECONDS, overlap)


def recording_offer(duration: float, limit: Optional[float], configured: float, overlap: float) -> Optional[dict]:
    """What clipping the whole video in parts means, for the form; None when it doesn't apply."""
    if not limit or limit <= 0 or duration <= limit:
        return None
    seconds = part_length(limit, configured)
    parts = plan_recording(duration, seconds, overlap)
    if not parts or len(parts) > MAX_PARTS:
        return None
    return {
        "parts": len(parts),
        "part_seconds": int(seconds),
        # What the whole video costs: its own length, overlaps aren't billed.
        "minutes": int(math.ceil(duration / 60.0)),
    }

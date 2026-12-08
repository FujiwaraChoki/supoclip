"""Splitting a long video into parts (recording_parts.py)."""
from __future__ import annotations

import math

import pytest

from src.recording_parts import (
    MAX_PARTS, MIN_TAIL_SECONDS, part_length, plan_parts, plan_recording, recording_offer,
)

HOUR = 3600.0


def _billed_minutes(parts) -> int:
    return sum(math.ceil(part.billed_seconds / 60) for part in parts)


@pytest.mark.parametrize("duration", [3 * HOUR + 1, 3 * HOUR + 300, 4 * HOUR + 1234.5, 8 * HOUR, 10 * HOUR + 5])
def test_parts_cover_the_video_once_and_bill_its_own_minutes(duration):
    parts = plan_recording(duration, part_length(3 * HOUR, HOUR), 90)
    assert parts[0].start == 0 and parts[0].fresh_after is None
    assert parts[-1].end == pytest.approx(duration)
    for previous, part in zip(parts, parts[1:]):
        # Each part starts two whole minutes before the previous one ended (90 s rounded up),
        # and only what follows that end is new.
        assert part.fresh_after == previous.end
        assert previous.end - part.start == 120
        assert part.number == previous.number + 1
    assert all(part.end - part.start <= 3 * HOUR for part in parts)
    assert _billed_minutes(parts) == math.ceil(duration / 60)


def test_eight_hours_is_nine_parts_of_an_hour():
    parts = plan_recording(8 * HOUR, HOUR, 90)
    assert len(parts) == 9
    assert [(p.start, p.end) for p in parts[:2]] == [(0, 3600.0), (3480, 7080.0)]
    assert parts[1].billed_seconds == 3480


def test_a_short_tail_joins_the_part_before_it():
    parts = plan_recording(3 * HOUR + 300, HOUR, 90)
    assert len(parts) == 3
    assert parts[-1].end - parts[-1].start <= HOUR + MIN_TAIL_SECONDS


def test_no_part_is_longer_than_the_limit_even_with_a_merged_tail():
    seconds = part_length(2 * HOUR, 3 * HOUR)
    assert seconds == 2 * HOUR - MIN_TAIL_SECONDS
    for duration in (2 * HOUR + 60, 2 * HOUR + 599, 5 * HOUR + 30):
        assert all(p.end - p.start <= 2 * HOUR for p in plan_recording(duration, seconds, 90))


def test_nothing_to_plan_for_no_length():
    assert plan_parts(0, HOUR, HOUR, 90) == []
    assert plan_parts(float("nan"), HOUR, HOUR, 90) == []


def test_the_offer_says_parts_and_minutes_only_over_the_limit():
    assert recording_offer(8 * HOUR, 3 * HOUR, HOUR, 90) == {"parts": 9, "part_seconds": 3600, "minutes": 480}
    assert recording_offer(2 * HOUR, 3 * HOUR, HOUR, 90) is None
    assert recording_offer(8 * HOUR, None, HOUR, 90) is None


def test_a_video_needing_too_many_parts_gets_no_offer():
    assert recording_offer((MAX_PARTS + 2) * HOUR, 3 * HOUR, HOUR, 90) is None

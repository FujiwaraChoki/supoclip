"""The part of a screen somebody works on (``media/worked.py``)."""

from __future__ import annotations

import cv2
import numpy as np

from src.media import worked

LEVELS = (0.42, 0.5, 0.62)


def typed(line="print('That is not a valid number')", left=60, seconds=14, bar=False, moves=False):
    """An editor in which ``line`` is typed, one look a second."""
    looks = []
    for t in range(seconds):
        picture = np.full((270, 480, 3), 40, np.uint8)
        cv2.putText(picture, "File Edit View", (10, 12), 0, 0.35, (200, 200, 200), 1)
        cv2.putText(picture, "try:", (left, 60), 0, 0.4, (230, 230, 230), 1)
        cv2.putText(picture, line[:3 + 3 * t], (left, 90), 0, 0.4, (230, 230, 230), 1)
        cv2.putText(picture, f"{t}:{t * 3}", (440, 265), 0, 0.35, (200, 200, 200), 1)     # the status bar counts along
        if bar:
            cv2.putText(picture, ["And a little to the right you will find it now, over here"[t % 5:], ""][t % 2], (20, 200), 0, 0.45, (255, 255, 255), 1)
        looks.append(np.roll(picture, 25 * t, axis=1) if moves else picture)
    return looks


def test_the_lines_that_are_typed_are_shown_larger():
    level, left = worked.part(typed(), LEVELS)
    assert level <= 0.62 and left <= 60 / 480 and left + level >= 0.55


def test_work_on_the_other_side_is_found_there():
    level, left = worked.part(typed("x = 1 + 2 + 3", left=330), LEVELS)
    assert left > 0.4 and left + level <= 1.0


def test_nothing_is_cut_that_reaches_across():
    assert worked.part(typed(bar=True), LEVELS) is None
    assert worked.part(typed("print('That is not a valid number at all, not even close')"), (0.42,)) is None


def test_a_still_page_or_one_that_moves_tells_nothing():
    assert worked.part([typed()[0]] * 12, LEVELS) is None
    assert worked.part([np.random.default_rng(t).integers(0, 255, (270, 480, 3), np.uint8) for t in range(12)], LEVELS) is None


def test_the_black_bars_beside_a_recording_are_left_out():
    looks = [np.pad(look, ((0, 0), (24, 24), (0, 0))) for look in typed(left=20)]
    level, left = worked.part(looks, LEVELS)
    assert left >= 24 / 528 and left + level <= 1 - 24 / 528
    assert worked.between_bars(looks) == (24 / 528, 504 / 528) and worked.between_bars(typed()) == (0.0, 1.0)


def test_where_somebody_writes_is_told_without_a_size():
    left, right = worked.where(typed("x = 1 + 2 + 3", left=330))
    assert 0.65 < left < right < 1.0
    assert worked.where([typed()[0]] * 12) is None

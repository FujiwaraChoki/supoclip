"""A wide camera behind two seated viewers should still show the speakers."""

import re

import pytest

from src.media.interview_layout import plan_interview_layout
from src.media.scene_context import SceneEvidence


WIDTH, HEIGHT = 1600, 900
CLOSE = (700, 180, 190, 240)
LEFT = (530, 225, 70, 90)
RIGHT = (1010, 235, 70, 90)
NEAR_LEFT = (95, 430, 110, 150)
NEAR_RIGHT = (1370, 425, 110, 150)
TABLE = [NEAR_LEFT, LEFT, RIGHT, NEAR_RIGHT]


def plan(wide, *, close=CLOSE, missing=(), cuts=(4.0,)):
    samples = []
    for tick in range(30):
        t = tick / 3
        boxes = [close] if t < 4 else wide
        if tick in missing:
            boxes = [b for b in boxes if b != RIGHT]
        samples.append((t, boxes))
    return plan_interview_layout(
        WIDTH, HEIGHT, 10.0, cuts, samples, [SceneEvidence(t) for t, _ in samples]
    )


def test_two_visible_speakers_fill_both_panels_after_a_closeup():
    result = plan(TABLE)
    assert [s["reason"] for s in result["segments"]] == ["one_person", "roundtable"]
    crops = re.findall(r"crop=(\d+):(\d+):x=(\d+):y=(\d+)", result["video_filter"])
    assert len(crops) == 3
    for crop, speaker in zip(crops[1:], (LEFT, RIGHT)):
        w, h, x, y = map(int, crop)
        sx, sy, sw, sh = speaker
        assert x < sx and sx + sw < x + w and y < sy and sy + sh < y + h
        assert x >= NEAR_LEFT[0] + NEAR_LEFT[2] and x + w <= NEAR_RIGHT[0]
        assert sh / h > 0.18


@pytest.mark.parametrize("people", [
    [(100, 250, 100, 130), LEFT, RIGHT, (1370, 240, 100, 130)],
    [(100, 440, 75, 85), LEFT, RIGHT, (1370, 450, 75, 85)],
    [NEAR_LEFT, LEFT, (1050, 380, 70, 90), NEAR_RIGHT],
    [(275, 430, 110, 150), LEFT, RIGHT, NEAR_RIGHT],
    [(50, 145, 80, 110), (1400, 145, 80, 110), NEAR_LEFT, NEAR_RIGHT],
    TABLE + [(800, 380, 80, 100)],
])
def test_normal_rows_grids_and_crowds_keep_their_existing_layout(people):
    assert plan(people) is None


def test_a_wide_group_alone_is_not_an_interview():
    assert plan(TABLE, close=(700, 270, 100, 125)) is None
    assert plan(TABLE, cuts=()) is None


def test_dont_punch_in_on_an_empty_chair():
    assert plan(TABLE, missing=range(18, 22)) is None
    assert plan(TABLE, missing=(18,))["segments"][-1]["reason"] == "roundtable"

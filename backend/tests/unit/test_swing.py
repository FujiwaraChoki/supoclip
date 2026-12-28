"""The crop goes along when the camera swings (``media/swing.py``)."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from src.media import swing


def _film(offsets):
    """A wide wall, seen by a camera that stands ``offsets`` pixels (of 192) further to the right."""
    wall = cv2.GaussianBlur(np.random.default_rng(3).integers(0, 255, (108, 500)).astype(np.float32), (0, 0), 2)
    return np.stack([wall[:, int(o):int(o) + 192] for o in offsets])


SWING = [0] * 25 + [4 * i for i in range(1, 11)] + [40] * 30       # to the right: everything moves 40 pixels to the left


def test_the_way_of_the_camera_is_measured_and_a_cut_is_none():
    way = swing.went(_film(SWING))
    assert way[-1] == pytest.approx(-40 / 192, abs=0.01) and abs(way[24]) < 0.005
    other = np.random.default_rng(9).integers(0, 255, (30, 108, 192)).astype(np.float32)
    assert swing.went(np.concatenate([_film([0] * 20), other[:1].repeat(20, 0)])) is None


def test_the_crop_moves_while_the_camera_does(monkeypatch):
    monkeypatch.setattr(swing, "_pictures", lambda path, start, seconds: _film(SWING))
    plan = [{"kind": "cover", "start": 0.0, "end": 9.8, "x": 0.6}, {"kind": "cover", "start": 9.8, "end": 14.0, "x": 0.39}]
    one, other = swing.with_swings(Path("v"), plan, 1920, 606, lambda t: t)
    assert one["path"][0] == (0.0, pytest.approx(849)) and other["path"][-1] == (14.0, pytest.approx(445.8))
    keys = [*one["path"], *other["path"]]
    lefts = [np.interp(t, [k for k, _ in keys], [v for _, v in keys]) for t in np.arange(8, 12, 0.04)]
    assert max(abs(a - b) for a, b in zip(lefts, lefts[1:])) < 60                   # no jump
    assert one["path"][-1][1] == pytest.approx(other["path"][0][1])
    assert np.interp(9.45, [k for k, _ in keys], [v for _, v in keys]) == pytest.approx(849, abs=1)


@pytest.mark.parametrize("second, to_source, film", [
    (0.6, lambda t: t, SWING),                                      # goes the other way
    (0.2, lambda t: t if t < 10 else t + 5, SWING),                 # two stretches of the recording
    (0.2, lambda t: t, [0] * 60),                                   # the camera stands still: a change of place on purpose
])
def test_everything_else_stays_as_it_is(monkeypatch, second, to_source, film):
    monkeypatch.setattr(swing, "_pictures", lambda path, start, seconds: _film(film))
    plan = [{"kind": "cover", "start": 0.0, "end": 10.0, "x": 0.4}, {"kind": "cover", "start": 10.0, "end": 14.0, "x": second}]
    assert swing.with_swings(Path("v"), plan, 1920, 606, to_source) == plan

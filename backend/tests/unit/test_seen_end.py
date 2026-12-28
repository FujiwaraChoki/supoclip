"""A result that is seen after the last word (``media/seen_end.py``)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from src.media import seen_end


@pytest.fixture
def asked(monkeypatch):
    """``asked(answer)`` answers the question with it; ``asked.parts`` are what was asked, ``asked.looked`` what was read."""
    def run(**answer):
        monkeypatch.setattr(seen_end, "_pictures", lambda path, start, end: run.looked.append((start, end)) or np.zeros((int((end - start) / seen_end.EVERY), 8, seen_end.WIDTH, 3), np.uint8))
        monkeypatch.setattr(seen_end, "ask", lambda system, parts, *a, **k: run.parts.append(parts) or {"waits": "the table", "missing": True, "cost": 0.25, **answer})
        return run
    run.parts, run.looked = [], []
    return run


def _lands(until=60.0):
    return seen_end.lands(Path("v.mp4"), "Now select All Borders.", "A table", 40.0, until, "k", "m")


def test_it_plays_on_to_the_result_and_shows_it(asked):
    asked(begins=1.0, done=2.0, gone=9.0)
    stretches, cost = _lands()
    assert stretches == [(pytest.approx(39.95), pytest.approx(42.0 + seen_end.SEEN))] and cost == 0.25
    assert "All Borders" in json.dumps(asked.parts[0][0]) and asked.looked == [(40.0 - seen_end.BEFORE, 40.0 + seen_end.LONGEST)]


def test_a_long_wait_for_it_is_left_out(asked):
    asked(begins=6.0, done=7.0, gone=12.0)
    assert _lands()[0] == [(pytest.approx(46.0 - seen_end.AHEAD), pytest.approx(47.0 + seen_end.SEEN))]


def test_it_stops_before_the_next_scene_and_before_the_next_word(asked):
    asked(begins=1.0, done=2.0, gone=3.0)
    assert _lands()[0][0][1] == pytest.approx(42.75)
    asked(begins=1.0, done=2.0, gone=9.0)
    assert _lands(until=42.4)[0][0][1] == pytest.approx(42.4)


@pytest.mark.parametrize("answer", [{"missing": False, "begins": 1.0, "done": 2.0, "gone": 3.0}, {"begins": 0.0, "done": 0.0, "gone": 0.0},
                                    {"begins": 3.0, "done": 2.0, "gone": 5.0}, {"begins": 1.0, "done": 30.0, "gone": 31.0}])
def test_most_shorts_end_with_their_words(asked, answer):
    asked(**answer)
    assert _lands()[0] == []


def test_nobody_is_asked_where_the_next_word_follows(asked):
    asked(begins=0.2, done=0.4, gone=0.6)
    assert _lands(until=40.8) == ([], 0.0) and asked.parts == []


def test_a_short_without_speech_is_told_what_it_shows(asked):
    asked(begins=0.5, done=1.0, gone=9.0)
    stretches, _ = seen_end.finishes(Path("v.mp4"), ["the last stitch"], "A cut is closed", 40.0, 60.0, "k", "m")
    assert stretches == [(pytest.approx(39.95), pytest.approx(41.0 + seen_end.SEEN))] and "the last stitch" in asked.parts[0][0]


def test_a_glimpse_of_the_next_scene_is_no_result():
    same = seen_end._same_scene
    assert same([(39.9, 41.2)], 40.0, [40.1]) == []                       # the next play, for a second
    assert same([(39.9, 42.0)], 40.0, [41.0]) == [(39.9, pytest.approx(40.98))]      # what comes before it stays
    assert same([(39.9, 42.5)], 40.0, [40.1]) == [(39.9, 42.5)]           # shown long enough to be the result
    assert same([(39.9, 41.2)], 40.0, []) == [(39.9, 41.2)] and same([], 40.0, [40.1]) == []

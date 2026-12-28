from pathlib import Path

import numpy as np
import pytest

from src.media import readying


WORDS = [{"text": "Thousand", "start": 10.0, "end": 10.5}, {"text": "pounds.", "start": 10.6, "end": 11.0}, {"text": "Wow.", "start": 19.0, "end": 19.5}]


@pytest.fixture
def told(monkeypatch):
    monkeypatch.setattr(readying, "_pictures", lambda path, start, end: np.zeros((max(1, int((end - start) * 2)), 20, 30, 3), np.uint8))

    def tell(**item):
        asked = []
        monkeypatch.setattr(readying, "ask", lambda system, parts, *a, **k: asked.append(parts) or {
            "stretches": [{"stretch": 1, "seen": "he lifts", "readying": True, "begins": 5.0, **item}], "cost": 0.1})
        return asked
    return tell


def test_the_wait_before_a_lift_goes_and_a_breath_of_it_stays(told):
    asked = told()
    gone, cost = readying.before_it_begins(Path("a.mp4"), [(10.0, 19.5)], WORDS, "A thousand pounds", "k", "m")
    assert gone == [(11.0 + readying.BEAT, 11.0 + 5.0 - readying.AHEAD)] and cost == 0.1
    assert "pounds." in asked[0][1] and "Wow." in asked[0][1]


def test_a_short_that_opens_with_the_wait_opens_on_the_lift(told):
    told()
    gone, _ = readying.before_it_begins(Path("a.mp4"), [(2.0, 11.0)], WORDS, "", "k", "m")
    assert gone[0][0] < 2.0 and gone[0][1] == 2.0 + 5.0 - readying.AHEAD


@pytest.mark.parametrize("item", [{"readying": False}, {"begins": 0.0}, {"begins": 2.0}, {"begins": 50.0}, {"stretch": 2}])
def test_nothing_goes_where_it_is_under_way_or_begins_soon(told, item):
    told(**item)
    assert readying.before_it_begins(Path("a.mp4"), [(10.0, 19.5)], WORDS, "", "k", "m")[0] == []


def test_nobody_asks_where_somebody_speaks(told):
    asked = told()
    assert readying.before_it_begins(Path("a.mp4"), [(10.0, 12.0), (18.5, 19.5)], WORDS, "", "k", "m") == ([], 0.0)
    assert readying.wordless([(30.0, 60.0)], WORDS) == [], "a whole race is no wait"
    assert not asked

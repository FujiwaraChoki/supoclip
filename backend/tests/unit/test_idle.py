from pathlib import Path

import numpy as np
import pytest

from src.media import idle, timeline, vision


@pytest.fixture
def looks(monkeypatch):
    from src.edit_fx import env
    from src.media import fleece

    monkeypatch.setattr(env, "aim_enabled", lambda: True)
    monkeypatch.setattr(fleece, "model_key", lambda: "k")
    monkeypatch.setattr(idle, "_strip", lambda *_: np.zeros((20, 20, 3), np.uint8))
    monkeypatch.setattr(idle, "_known", {})
    asked = []

    def answer(system, parts, *_):
        asked.append([part for part in parts if isinstance(part, str)])
        return {"pauses": [{"pause": 1, "seen": "she thinks", "what": "waits"}, {"pause": 2, "seen": "he lifts it", "what": "happens"}]}

    monkeypatch.setattr(vision, "ask", answer)
    return asked


WORDS = [{"text": "Which", "start": 0.5, "end": 0.9}, {"text": "country?", "start": 1.0, "end": 1.5}, {"text": "Spain", "start": 5.5, "end": 6.0},
         {"text": "maybe.", "start": 6.1, "end": 6.5}, {"text": "Wow.", "start": 10.0, "end": 10.4}]


def test_only_long_pauses_are_looked_at_and_only_once(looks):
    pauses = [(1.5, 5.5), (6.5, 10.0), (20.0, 20.9)]
    assert idle.waits(Path("a.mp4"), pauses, WORDS) == [True, False, False]
    assert len(looks) == 1 and len(looks[0]) == 2 and "country?" in looks[0][0] and "Spain" in looks[0][0]
    assert idle.waits(Path("a.mp4"), pauses, WORDS) == [True, False, False] and len(looks) == 1


def test_a_pause_stays_when_nobody_can_look(looks, monkeypatch):
    monkeypatch.setattr(vision, "ask", lambda *_: 1 / 0)
    assert idle.waits(Path("a.mp4"), [(1.5, 5.5)], WORDS) == [False]


def test_a_beat_is_left_of_a_pause_in_which_somebody_thinks(monkeypatch):
    monkeypatch.setattr(timeline, "load_cached_transcript_data", lambda _: {"words": WORDS})
    monkeypatch.setattr(timeline, "get_absolute_words_in_range", lambda *_: WORDS)
    monkeypatch.setattr(timeline, "active_gap_ranges", lambda path, gaps, speech, **_: [[gap] for gap in gaps])      # a street: something always moves
    monkeypatch.setattr(idle, "waits", lambda path, pauses, words: [pause[0] == 1.5 for pause in pauses])
    tight = {"cut_long_pauses": True, "pause_threshold_ms": 500, "pause_edge_seconds": 0.12}
    assert timeline.build_clip_keep_ranges(Path("a.mp4"), 0.4, 10.5, tight) == [(0.4, pytest.approx(1.5 + idle.BEFORE)), (pytest.approx(5.5 - idle.AFTER), 10.5)]
    # Whoever did not ask for tight cuts keeps what the measure protects.
    del tight["pause_edge_seconds"]
    assert timeline.build_clip_keep_ranges(Path("a.mp4"), 0.4, 10.5, tight) == [(0.4, 10.5)]

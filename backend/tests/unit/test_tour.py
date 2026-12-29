"""Moments of the recording over a view that says nothing (``media/tour.py``)."""

from __future__ import annotations

import random

import cv2
import numpy as np
import pytest

from src.media import face_detection, tour
from src.media.recording import Look


def test_a_view_counts_when_it_is_long_and_nobody_is_seen():
    faces = [True] * 4 + [False] * 14 + [True] * 2
    assert tour.stretches(faces, [False] * 20) == [(2.0, 9.0)]
    cut = [False] * 20
    cut[11] = True
    assert tour.stretches(faces, cut) == [], "two short views are not one long one"
    assert tour.stretches([i % 3 == 0 for i in range(20)], [False] * 20) == [], "a face that is missed now and then is there"
    assert tour.stretches([False] * 14, [False] * 14) == [(0.0, 7.0)]


def picture(start, end, moment, shows="the kitchen"):
    return {"start_word": start, "end_word": end, "moment": moment, "shows": shows}


def test_pictures_follow_the_words_and_come_once():
    answer = {"kind": "standing", "needed": True, "pictures": [picture(20, 26, 3), picture(8, 14, 1), picture(12, 19, 2), picture(27, 60, 1), picture(27, 90, 9), picture(27, 90, 4), picture(5, 6, 5)]}
    found = tour.pictures_of(answer, 10, 45, 8)
    assert [(p["start_word"], p["end_word"], p["moments"]) for p in found] == [(10, 14, [1]), (15, 19, [2]), (20, 26, [3]), (27, 40, [4])]
    assert tour.pictures_of({**answer, "needed": False}, 10, 45, 8) == []
    assert tour.pictures_of({**answer, "kind": "event"}, 10, 45, 8) == [], "a match goes on under its commentary"


WORDS = [{"text": f"w{i}", "start": i * 0.5, "end": i * 0.5 + 0.4} for i in range(40)]


def look(at, level=90):
    rng = np.random.default_rng(int(at * 10))
    noise = cv2.resize(rng.integers(0, 255, (9, 16, 3), np.uint8), (160, 90), interpolation=cv2.INTER_NEAREST)
    return Look(at, cv2.imencode(".jpg", noise)[1].tobytes())


@pytest.fixture
def asked(monkeypatch):
    questions = []
    answer = {"kind": "standing", "needed": True, "pictures": [picture(18, 22, 2)], "others": [{"moment": 5, "shows": "the pool"}, {"moment": 2, "shows": "again"}], "cost": 0.002}
    monkeypatch.setattr(tour, "_looks", lambda footage: [np.zeros((90, 160, 3), np.uint8)] * 40)
    monkeypatch.setattr(tour, "long_views", lambda looks: [(8.0, 20.0)])
    monkeypatch.setattr(tour, "ask", lambda system, parts, *a, **k: questions.append(parts) or answer)
    return questions


def test_only_a_long_view_with_a_voice_costs_a_question(asked, monkeypatch, tmp_path):
    never = lambda: pytest.fail("nothing to look for")
    assert tour.beside(tmp_path, WORDS[:18], never, never, "k", "m") == ([], [], None), "music over the view"
    shouted = [{**word, "text": "wow oh"[i % 2 * 4:][:3]} for i, word in enumerate(WORDS)]
    assert tour.beside(tmp_path, shouted, never, never, "k", "m") == ([], [], None)
    assert tour.beside(tmp_path, WORDS, lambda: [look(10.0 * i) for i in range(4)], lambda at: None, "k", "m") == ([], [], None)
    monkeypatch.setattr(tour, "long_views", lambda looks: [])
    assert tour.beside(tmp_path, WORDS, never, never, "k", "m") == ([], [], None) and not asked


def test_the_same_place_from_a_step_further_fills_the_gaps(asked, tmp_path):
    grabbed = []
    found, looks, cost = tour.beside(tmp_path, WORDS, lambda: [look(30.0 * i) for i in range(6)], lambda at: grabbed.append(at) or look(at).jpeg, "k", "m")
    assert cost == 0.002 and any("[16] w16" in part and "[15]" not in part for part in asked[0] if isinstance(part, str))
    assert found[0] == {"start_word": 18, "end_word": 22, "shows": "the kitchen", "moments": [2]}
    assert [looks[p["moments"][0] - 1].at for p in found] == [30.0, 34.0, 120.0, 124.0], "two views of every room"
    assert found[-1]["end_word"] == 39 and all(b["start_word"] == a["end_word"] + 1 for a, b in zip(found, found[1:]))


def test_a_gap_nothing_fills_stays():
    chosen = [{"start_word": 10, "end_word": 14, "shows": "the fridge", "moments": [1]}, {"start_word": 17, "end_word": 20, "shows": "the oven", "moments": [2]}]
    assert tour.gaps_of(chosen, WORDS, range(8, 32)) == [(21, 26), (27, 31)], "a second or so of the view may stay"
    assert tour.filled(chosen, [], [(21, 26)], lambda moment, seconds: None) == chosen
    assert tour.filled([], [{"moment": 3, "shows": "x"}], [(21, 26)], lambda moment, seconds: 7) == []


def test_pruned_stretches_match_stretches_across_boundaries():
    # Coarse sampling (e.g. critic.py): faces just outside a short face-free run still bridge GONE, even across cuts.
    for cuts in ([False] * 5, [False, True, False, False, False], [False, False, False, False, True]):
        faces = [True, False, False, False, True]
        assert tour._stretches_pruned(faces.__getitem__, cuts, every=2.0) == tour.stretches(faces, cuts, every=2.0) == []
    faces_four = [True, False, False, False, False, True]
    assert tour._stretches_pruned(faces_four.__getitem__, [False] * 6, every=2.0) == [(2.0, 10.0)]
    assert tour._stretches_pruned([False, True, False, False, True].__getitem__, [False, False, True, False, False], every=3.0) == []

    # Exact length boundary and cut split at default every=0.5 (12 looks = 6.0s).
    cut_split = [False] * 23
    cut_split[11] = True
    assert tour._stretches_pruned(lambda i: False, cut_split, every=0.5) == [(5.5, 11.5)]
    assert tour._stretches_pruned(lambda i: False, [False] * 11, every=0.5) == []
    assert tour._stretches_pruned(lambda i: False, [False] * 12, every=0.5) == [(0.0, 6.0)]
    assert tour._stretches_pruned(lambda i: False, [False] * 20, every=0.0) == []

    # Exhaustive check across all 2^9 face patterns for fine and coarse steps.
    rng = random.Random(2026)
    for every in (0.5, 1.5, 2.0, 3.0, 6.0):
        for mask in range(1 << 9):
            faces = [bool((mask >> i) & 1) for i in range(9)]
            cuts = [False, *(rng.random() < 0.2 for _ in range(8))]
            queried: list[int] = []

            def probe(i: int, seq=faces, log=queried) -> bool:
                log.append(i)
                return seq[i]

            assert tour._stretches_pruned(probe, cuts, every=every) == tour.stretches(faces, cuts, every=every)
            assert len(queried) == len(set(queried)), "each look is queried at most once"

    # Longer randomized cases covering tricky float steps and sparse/dense face/cut patterns.
    for _ in range(300):
        n = rng.randint(0, 120)
        every = rng.choice((0.3, 0.5, 0.6, 0.7, 1.0, 2.0, 3.0, 6.0))
        p_face = rng.choice((0.0, 0.1, 0.5, 0.9, 1.0))
        p_cut = rng.choice((0.0, 0.05, 0.2))
        faces = [rng.random() < p_face for _ in range(n)]
        cuts = [False, *(rng.random() < p_cut for _ in range(n - 1))] if n else []
        assert tour._stretches_pruned(faces.__getitem__, cuts, every=every) == tour.stretches(faces, cuts, every=every)


def test_long_views_prunes_short_shots_and_probes_sparsely(monkeypatch):
    dark = np.zeros((100, 160, 3), np.uint8)
    bright = np.full((100, 160, 3), 255, np.uint8)

    # Short sequence or fast cuts: never even opens or invokes the face detector.
    monkeypatch.setattr(face_detection, "open_yunet_detector", lambda: pytest.fail("detector should not be opened"))
    assert tour.long_views([dark] * 11) == []
    assert tour.long_views([dark] * 20, every=0.0) == []
    fast_cuts = [dark if (i // 6) % 2 == 0 else bright for i in range(36)]
    assert tour.long_views(fast_cuts) == []

    # Candidate shot exists, but detector unavailable -> [].
    monkeypatch.setattr(face_detection, "open_yunet_detector", lambda: None)
    assert tour.long_views([dark] * 20) == []

    # Tag each look in pixel (0, 0, 0) (tiny change << CUT_LEVEL) so a stub detector knows its index.
    def tagged(index: int) -> np.ndarray:
        frame = np.zeros((100, 160, 3), np.uint8)
        frame[0, 0, 0] = index
        return frame

    class StubDetector:
        def __init__(self, boxes_by_index: dict[int, list[tuple[float, ...]]]):
            self.boxes_by_index = boxes_by_index
            self.calls: list[int] = []

        def detect(self, frame: np.ndarray):
            index = int(frame[0, 0, 0])
            self.calls.append(index)
            return self.boxes_by_index.get(index, [])

    # Continuous face-present 60-look shot: only 5 sparse probes instead of 60.
    frames = [tagged(i) for i in range(60)]
    big_face = [(10.0, 10.0, 20.0, 100 * tour.FACE, 0.99)]
    tiny_face = [(10.0, 10.0, 20.0, 100 * tour.FACE - 0.1, 0.99)]
    all_faces = StubDetector({i: big_face for i in range(60)})
    monkeypatch.setattr(face_detection, "open_yunet_detector", lambda: all_faces)
    assert tour.long_views(frames) == []
    assert len(all_faces.calls) == 5

    # Mixed shot: 24 face looks, 14 looks with only a too-small face box, 22 face looks.
    mixed = StubDetector({i: (tiny_face if 24 <= i < 38 else big_face) for i in range(60)})
    monkeypatch.setattr(face_detection, "open_yunet_detector", lambda: mixed)
    assert tour.long_views(frames) == [(12.0, 19.0)]
    assert len(mixed.calls) < 25 and len(mixed.calls) == len(set(mixed.calls))

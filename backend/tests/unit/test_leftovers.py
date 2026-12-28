"""The rest of a name plate that the upright crop cut through."""

import numpy as np
import pytest

from src.media import leftovers, near

FACE = (0.3, 0.2, 0.4, 0.3)


def _phone(count=40, begin=10, end=30, top=256):
    """A moving picture with a flat plate in the lower left corner from ``begin`` to ``end``."""
    noise = np.random.default_rng(1).integers(60, 110, (count, 320, 180, 3), np.uint8)
    noise[begin:end, top:300, :70] = 200
    return noise


def test_the_crop_ends_above_the_plate_and_holds_the_face():
    plate = (0.0, 0.5, 0.8, 0.95)
    level, x, y = leftovers.without(plate, "left", [[FACE]] * 3, 2.0)
    assert y + 1 / level <= 0.8 and x <= 0.3 and x + 1 / level >= 0.7 and y >= 0
    assert leftovers.without(plate, "left", [], 2.0)[0] == level
    assert leftovers.without(plate, "left", [[FACE]], 1.1) is None                          # not sharp enough
    assert leftovers.without(plate, "left", [[(0.3, 0.5, 0.4, 0.45)]], 2.0) is None         # the mouth would be gone
    assert leftovers.without(plate, "left", [[(0.0, 0.2, 0.4, 0.3), (0.6, 0.2, 0.4, 0.3)]], 2.0) is None      # two people
    assert leftovers.without((0.0, 0.5, 0.5, 0.7), "left", [], 2.0) is None                 # in the middle


def test_a_narrow_rest_goes_at_the_side_and_a_logo_at_the_top():
    level, x, y = leftovers.without((0.0, 0.06, 0.6, 0.7), "left", [[FACE]], 2.0)
    assert level == 1.12 and x >= 0.075 and x + 1 / level <= 1.0001
    level, x, y = leftovers.without((0.93, 1.0, 0.6, 0.7), "right", [[FACE]], 2.0)
    assert level == 1.12 and x + 1 / level <= 0.93
    level, x, y = leftovers.without((0.6, 1.0, 0.02, 0.08), "right", [[FACE]], 2.0)
    assert level == 1.12 and y >= 0.09
    assert leftovers.without((0.6, 1.0, 0.02, 0.3), "right", [[FACE]], 2.0) is None         # too much for a logo


def test_when_and_where_the_plate_stands_comes_from_the_pictures():
    phone = _phone()
    box = (0.0, 0.38, 0.83, 0.93)
    assert leftovers.stands(phone, (18, 22), box, 0, 39) == (10, 29)
    assert leftovers.begins(phone, box, 10, 29) == pytest.approx(0.8, abs=0.005)
    assert leftovers.begins(phone, box, 0, 5) < 0.83                            # no edge: some room
    assert leftovers.begins(phone, (0.0, 0.2, -0.05, 0.1), 10, 29) == 0.0


def _answer(**changes):
    return {"rests": [{"what": "half a plate", "kind": "other", "laid_over": True, "cut": "left", "from": 4, "to": 6, "x0": 0, "x1": 380, "y0": 820, "y1": 930, **changes}]}


def test_the_crop_goes_closer_while_the_plate_is_there(monkeypatch):
    asked = []
    monkeypatch.setattr(leftovers, "ask", lambda system, parts, *_: asked.append(len(parts)) or _answer())
    detect = lambda picture: [(FACE[0] * 180, FACE[1] * 320, FACE[2] * 180, FACE[3] * 320, 0.9)]  # noqa: E731
    found, over = leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, detect, key="k", model="m")
    assert over == [] and asked == [2] and [(shot.start, shot.end) for shot in found] == [(pytest.approx(1.9), pytest.approx(8.1))]
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer(kind="subtitle", **{"from": 2, "to": 8}))       # painted out, or shown whole, by another step
    assert leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, detect, key="k", model="m") == ([], [])
    assert leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, detect, key="k", model="m", said=False)[0], "nobody speaks: a line of text is a graphic"
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer(kind="subtitle"))
    assert leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, detect, key="k", model="m")[0], "lines now and then are titles"
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer(laid_over=False))
    assert leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, detect, key="k", model="m") == ([], [])
    assert leftovers.find(_phone(), 4.0, [], 1080, detect, key="k", model="m") == ([], [])


def test_a_subscribe_button_goes_also_when_it_can_be_read_whole(monkeypatch):
    whole = {"cut": "no", "x0": 100, "x1": 900, "y0": 820, "y1": 930}
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer(**whole))
    assert leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, lambda picture: [], key="k", model="m") == ([], [])
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer(kind="asks", **whole))
    (shot,), over = leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, lambda picture: [], key="k", model="m")
    assert over == [] and shot.y + 1 / shot.level <= 0.82


def test_only_shots_that_fill_the_phone_are_looked_at():
    rows = [{"start": 0, "end": 4, "kind": "face", "foreground_share": 1.0}, {"start": 4, "end": 6, "kind": "fit", "foreground_share": 0.5},
            {"start": 6, "end": 10, "kind": "cover", "foreground_share": 1.0}]
    assert leftovers.filled({"kind": "compositor", "foregrounds": rows}, [2.0], 10.0) == [(0.0, 2.0), (2.0, 4.0), (6.0, 10.0)]
    assert leftovers.filled({"kind": "interview", "interview_segments": [{"start": 0, "end": 5, "kind": "pair"}, {"start": 5, "end": 9, "kind": "single"}]},
                            [], 9.0) == [(5.0, 9.0)]
    assert leftovers.filled({"kind": "gaming"}, [], 9.0) == []


def test_two_closer_crops_in_one_graph_have_their_own_labels():
    shot = [near.Near(1.0, 3.0, 1.25, 0.1, 0.0)]
    graph, mode = near.with_near(*near.with_near("crop=608:1080:0:0", "vf", shot), shot, "lo")
    assert mode == "complex" and graph.count("[nr_v]") == 2 and graph.count("[lo_v]") == 2 and graph.count("[vout]") == 1


def test_under_a_face_that_fills_the_phone_the_picture_is_drawn_on(monkeypatch):
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer())
    large = lambda picture: [(20, 40, 140, 170, 0.9)]  # noqa: E731
    found, over = leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, large, key="k", model="m")
    assert found == [] and [(place.start, place.end, place.top) for place in over] == [(pytest.approx(1.9), pytest.approx(8.1), pytest.approx(0.8, abs=0.005))]
    graph, mode = leftovers.with_over("crop=608:1080:0:0", "vf", over)
    assert mode == "complex" and graph.count("[vout]") == 1 and "between" not in graph and "gte(t,1.9" in graph
    lower = lambda picture: [(20, 110, 140, 200, 0.9)]  # noqa: E731
    assert leftovers.find(_phone(), 4.0, [(0.0, 10.0)], 1080, lower, key="k", model="m") == ([], [])        # the mouth would be gone
    assert leftovers.with_over("x", "vf", []) == ("x", "vf")


def test_a_scoreboard_at_the_side_is_left_out_before_the_picture_is_drawn_on():
    board = (0.86, 1.0, 0.71, 1.0)
    assert leftovers.without(board, "right", [], 2.0) is None
    level, x, _ = leftovers.without(board, "right", [], 2.0, leftovers.LITTLE_AT_MOST)
    assert level <= leftovers.LITTLE_AT_MOST and x + 1 / level <= 0.86 - leftovers.BESIDE + 1e-3


def test_a_banner_that_was_named_in_one_shot_is_left_out_of_the_others_too(monkeypatch):
    noise = np.random.default_rng(2).integers(80, 90, (40, 320, 180, 3), np.uint8)
    noise[:30, 270:] = (150, 40, 20)                  # the banner stands under the first three shots, with other words in each
    noise[:10, 280:290, 20:60] = noise[10:20, 280:290, 90:150] = 240
    noise[30:, 290:] = (30, 40, 150)                  # something else, lower
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer(**{"cut": "both", "from": 3, "to": 3, "x0": 0, "x1": 1000, "y0": 850, "y1": 1000}))
    shots = [(0.0, 2.5), (2.5, 5.0), (5.0, 7.5), (7.5, 10.0)]
    found, over = leftovers.find(noise, 4.0, shots, 1080, lambda picture: [], key="k", model="m")
    assert over == [] and sorted((shot.start, shot.end) for shot in found) == shots[:3]
    assert all(shot.y + 1 / shot.level <= 270 / 320 for shot in found)
    monkeypatch.setattr(leftovers, "ask", lambda *_: _answer(**{"from": 3, "to": 3, "y0": 850, "y1": 1000}))
    assert len(leftovers.find(noise, 4.0, shots, 1080, lambda picture: [], key="k", model="m")[0]) == 1, "a plate in the corner is no banner"

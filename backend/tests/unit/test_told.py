import numpy as np

from src.media import caption_paint, told, vision


def lefts(found):
    return [left for _, left in found[1]]


def test_the_picture_goes_to_what_is_being_told():
    parts = [(1.0, .1, .3), (2.0, .12, .3), (3.0, .1, .28), (5.0, .7, .9), (6.0, .72, .9), (7.0, .7, .88)]
    level, keys = told.window(parts, 0, 0.0, 8.0, least=.32)
    assert level == .5 and keys[0][0] == 0.0 and keys[-1][0] == 8.0
    assert all(a[0] <= b[0] for a, b in zip(keys, keys[1:]))
    at = lambda t: float(np.interp(t, *zip(*keys)))
    assert at(3.0) <= .1 and at(3.0) + level >= .3
    assert at(5.0) <= .7 and at(5.0) + level >= .9
    # It rests at both places: all of the way is one short movement.
    assert at(0.5) == at(3.2) and at(5.0) == at(7.9)


def test_what_needs_both_ends_stays_whole():
    assert told.window([(1.0, .0, .9), (2.0, .1, .95)], 0, 0.0, 5.0, least=.32) is None
    assert told.window([(1.0, .1, .3), (2.0, .1, .3)], 2, 0.0, 5.0, least=.32) is None
    assert told.window([], 0, 0.0, 5.0, least=.32) is None


def test_a_glance_aside_does_not_move_the_picture():
    parts = [(1.0, .1, .3), (2.0, .1, .3), (3.0, .75, .95), (4.0, .1, .3), (5.0, .1, .3)]
    _, keys = told.window(parts, 0, 0.0, 6.0, least=.32)
    assert len({left for _, left in keys}) == 1


def test_a_larger_part_gets_the_wider_window():
    assert told.window([(1.0, .2, .75), (2.0, .2, .75)], 0, 0.0, 4.0, least=.32)[0] == .62


def test_the_window_gives_way_to_a_label_at_its_edge():
    lines = {1.0: [(.55, .4, .7, .46)]}
    level, keys = told.window([(1.0, .3, .5)], 0, 0.0, 4.0, least=.32, lines=lines)
    left = keys[0][1]
    assert left + level <= .555 or left + level >= .695
    assert left <= .28 and left + level >= .52


def test_only_long_drawn_shots_are_followed(monkeypatch):
    frames, times = [np.zeros((108, 192, 3), np.uint8)] * 20, [i / 2 for i in range(20)]
    shot = {"kind": "fit", "aimed": "Map", "window": (1.0, 0.0), "start": 0.0, "end": 6.0}
    filmed = {**shot, "start": 6.0, "end": 9.5}
    short, live = {**shot, "end": 2.0}, {**shot, "live": .62}
    asked = []

    def answer(system, parts, schema, key, model):
        asked.append([part for part in parts if isinstance(part, str) and part.startswith("Shot")])
        count = sum(isinstance(part, bytes) for part in parts)
        return {"shots": [{"shot": 1, "drawn": True}, {"shot": 2, "drawn": False}],
                "frames": [{"frame": i + 1, "part": "Spain", "x0": 100, "x1": 300, "whole": False} for i in range(count)]}

    monkeypatch.setattr(vision, "ask", answer)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [])
    words = [{"text": "Spain", "start": t, "end": t + .4} for t in range(9)]
    told.follow([shot, filmed, short, live], frames, times, words, 1920, 608, "k", "m")
    assert len(asked) == 1 and len(asked[0]) == 2
    assert shot["window"][0] == .5 and not isinstance(shot["window"][1], list) and shot["written"]
    assert filmed["window"] == short["window"] == live["window"] == (1.0, 0.0)
    told.follow([{**shot, "window": (1.0, 0.0)}], frames, times, [], 1920, 608, "k", "m")
    assert len(asked) == 1


def test_whoever_points_at_the_board_stays_with_it_when_both_fit():
    faces = [(1.0, [(700, 200, 100, 120, 0.9)]), (3.0, [(1700, 200, 100, 120, 0.9)])]
    near, far, alone = told._with_who_points([(1.0, .05, .2), (3.0, .05, .2), (9.0, .05, .2)], faces, 1920)
    assert near == (1.0, .05, 800 / 1920) and far == (3.0, .05, .2) and alone == (9.0, .05, .2)
    board = {"kind": "fit", "aimed": "a title across the picture", "reason": "titled_speaker", "start": 0.0, "end": 9.0}
    assert told._asks({**board, "window": (1.0, 0.0)}) and not told._asks({**board, "window": (.75, 0.0)})

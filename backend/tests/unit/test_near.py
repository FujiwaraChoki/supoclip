"""The closer crop for somebody who stands small in a wide shot."""

import numpy as np

from src.media import aim, near


def test_a_small_face_that_stays_gets_the_closest_crop_that_holds_it():
    face = (0.45, 0.3, 0.08, 0.04)
    level, x, y = near.closer([face] * 5, 2.0)
    assert level == 1.5
    assert abs(x + 0.5 / level - 0.49) < 0.01 and 0.2 < (0.32 - y) * level < 0.4
    assert near.closer([face] * 5, 1.3)[0] == 1.25                                  # not sharp enough for more
    assert near.closer([(0.3, 0.3, 0.2, 0.09)] * 5, 2.0) is None                    # close already
    assert near.closer([face, None, None, None, face], 2.0) is None                 # not found often enough
    assert near.closer([(0.02, 0.3, 0.08, 0.04), (0.9, 0.3, 0.08, 0.04)] * 2, 2.0) is None     # walks across
    assert near.closer([(0.0, 0.3, 0.08, 0.04)] * 4, 2.0) is None                   # at the very edge


def test_the_filter_goes_closer_while_the_shot_lasts():
    shots = [near.Near(1.0, 3.0, 1.5, 0.1, 0.0), near.Near(5.0, 6.0, 1.5, 0.3, 0.2), near.Near(7.0, 9.0, 1.25, 0.0, 0.1)]
    graph, mode = near.with_near("crop=608:1080:0:0,scale=1080:1920", "vf", shots)
    assert mode == "complex" and graph.startswith("[0:v]crop=608") and graph.count("[vout]") == 1 and graph.endswith("[vout]")
    assert "crop=720:1280:x='if(lt(t\\,3.000)\\,108\\,324)'" in graph and "gte(t,7.000)*lt(t,9.000)" in graph
    assert near.with_near("x", "vf", []) == ("x", "vf")


def test_a_small_thing_alone_in_the_sky_is_found_and_a_landscape_is_not():
    sky = np.full((960, 540, 3), 60, np.uint8)
    sky[:, :, 0] = np.linspace(60, 110, 960).astype(np.uint8)[:, None]
    assert near.alone(sky) is None
    rocket = sky.copy()
    rocket[260:310, 300:316] = 230
    rocket[900:920, 100:400] = 250                                                  # the clock of the broadcast
    x, y, w, h = near.alone(rocket)
    assert abs(x + w / 2 - 308 / 540) < 0.02 and abs(y + h / 2 - 285 / 960) < 0.02 and h < 0.08
    level, left, top = near.closer([(x, y, w, h)] * 5, near.THING_SHARP * 1080 / 1920, near.THING_LEVELS, near.THING_MOST[1])
    assert level == 2.0 and left < x < left + 0.5 and top < y < top + 0.5
    two = rocket.copy()
    two[500:550, 60:80] = 230
    assert near.alone(two) is None                                                  # which of them?
    field = np.random.default_rng(1).integers(0, 255, (960, 540, 3), dtype=np.uint8)
    assert near.alone(np.repeat(np.repeat(field[::24, ::24], 24, 0), 24, 1)) is None


def test_somebody_who_walks_is_followed_in_the_closer_crop():
    times = [float(t) for t in range(14)]
    faces = [(0.2 + 0.035 * t, 0.6, 0.08, 0.04) for t in times]
    assert near.closer(faces, 2.0) is None or near.closer(faces, 2.0)[0] < 1.5
    level, keys, y = near.along(times, faces, 0.0, 14.0, 2.0)
    assert level == 1.5 and keys[-1][1] - keys[0][1] > 0.2
    for t, (x, _, w, _) in zip(times, faces):
        left = np.interp(t, [k for k, _ in keys], [v for _, v in keys])
        assert left + 0.05 < x + w / 2 < left + 1 / level - 0.05
    assert near.along(times, [None] * 14, 0.0, 14.0, 2.0) is None
    graph, _ = near.with_near("crop=608:1080:0:0,scale=1080:1920", "vf", [near.Near(0.0, 14.0, level, keys, y), near.Near(20.0, 22.0, level, 0.1, 0.0)])
    assert "gte(t" in graph and "lt(t\\,14.000)" in graph


def _portraits(first=True, second=True):
    """The looks at a game whose messages show portraits: at the right, then at the left, larger and lower."""
    tower, right, left = (0.52, 0.078, 0.04, 0.024), (0.76, 0.15, 0.04, 0.023), (0.09, 0.2, 0.06, 0.037)
    return [None, tower if first else None, tower if second else None, None, right, right, right, left, left]


def test_faces_that_cannot_be_one_person_are_not_followed(monkeypatch):
    """Whether one of them is found more or less often: how a file was encoded must not decide on the picture."""
    from pathlib import Path

    times = [0.5 + 1.06 * i for i in range(9)]
    for first, second in ((False, False), (True, False), (True, True)):
        faces = _portraits(first, second)
        assert not near.one_person(times, faces) and near.along(times, faces, 0.0, 9.5, 2.0) is None
        shot = {"start": 0.0, "end": 9.5, "kind": "cover", "x": 0.52, "aimed": True}
        monkeypatch.setattr(near, "_looked", lambda path, shots, *rest: [[(t, 694, None, [f] if f else []) for t, f in zip(times, faces)] for _ in shots])
        assert near.centred(Path("x"), [shot], 1920, 1080, 606, lambda t: t) == [shot]
        assert near.find(Path("x"), [shot], 1920, 1080, 606, lambda t: t) == []
    # Two portraits of a size, slowly one after the other, and a tree that looks like a much larger face.
    trees = [None, None, *[(0.66, 0.21, 0.06, 0.041)] * 3, (0.18, 0.21, 0.06, 0.036), None, (0.86, 0.13, 0.12, 0.098)]
    assert near.one_person(times, trees[:6]) and not near.one_person(times, trees)
    assert near.along(times[:8], trees, 0.0, 8.5, 2.0) is None
    # Somebody who walks fast, and somebody who stands elsewhere after something was cut out, are one person.
    walk = [(0.05 + 0.09 * i, 0.3 + 0.004 * (i % 2), 0.08, 0.04 + 0.004 * (i % 2)) for i in range(9)]
    assert near.one_person(times, walk) and near.along(times, walk, 0.0, 9.5, 2.0)
    apart = [(0.1, 0.3, 0.08, 0.04)] * 5 + [(0.8, 0.31, 0.08, 0.043)] * 4
    assert near.one_person(times, apart) and near.along(times, apart, 0.0, 9.5, 2.0)


def test_a_picture_is_read_from_the_file_once(monkeypatch, tmp_path):
    import cv2

    asked, film = [], tmp_path / "film.mp4"
    film.write_bytes(b"one")
    jpeg = cv2.imencode(".jpg", np.full((16, 8, 3), 90, np.uint8))[1].tobytes()
    monkeypatch.setattr(near, "_grab", lambda path, at, crop: asked.append((at, crop)) or (jpeg if at < 9 else None))
    first, again = (near._look(film, 1.0, (0, 0, 8, 16)) for _ in range(2))
    assert first.shape == (16, 8, 3) and (first == again).all() and len(asked) == 1
    near._look(film, 1.0, (2, 0, 8, 16))
    near._look(film, 2.0, (0, 0, 8, 16))
    film.write_bytes(b"another")
    near._look(film, 1.0, (0, 0, 8, 16))
    assert len(asked) == 4, "another crop, another moment and another file"
    assert near._look(film, 9.0, (0, 0, 8, 16)) is None and near._look(film, 9.0, (0, 0, 8, 16)) is None and len(asked) == 6
    assert near._look(tmp_path / "gone.mp4", 1.0, (0, 0, 8, 16)) is None


def test_a_small_speaker_at_the_edge_of_a_still_crop_is_brought_in(monkeypatch):
    from pathlib import Path

    shot = {"start": 0.0, "end": 14.0, "kind": "cover", "x": 0.78, "aimed": True}
    where = lambda t: 1500 if t < 5 else 1230                                       # pixels of the source; the crop is 1194-1800

    def looked(faces):
        monkeypatch.setattr(near, "_looked", lambda path, shots, *rest: [
            [(t + 0.5, 1194, None, faces(t)) for t in range(14)] for _ in shots])
        return near.centred(Path("x"), [shot], 1920, 1080, 606, lambda t: t)[0]

    moved = looked(lambda t: [((where(t) - 1194) / 606 - 0.04, 0.6, 0.08, 0.05)])
    keys = moved["path"]
    for t in (1.0, 3.0, 8.0, 13.0):
        left = np.interp(t, [k for k, _ in keys], [v for _, v in keys])
        assert 0.15 < (where(t) - left) / 606 < 0.85
    assert looked(lambda t: [(0.46, 0.6, 0.08, 0.05)]) == shot                       # stands well
    assert looked(lambda t: [(0.02, 0.6, 0.08, 0.05), (0.8, 0.6, 0.08, 0.05)]) == shot      # two people
    assert looked(lambda t: [(0.02, 0.6, 0.3, 0.2)]) == shot                         # large: the plan has seen that face
    assert looked(lambda t: []) == shot


def _runner(speed=0.01, size=0.04, tall=0.2, jump=0.0):
    """Somebody in the middle of a 16:9 picture who runs to the right, looked at every 0.8 s."""
    return [(i * 0.8, 0.4 + i * speed + jump * (i % 2), 0.4, 0.4 + size + i * speed + jump * (i % 2), 0.4 + tall) for i in range(8)]


def _following(boxes):
    return {"kind": "cover", "start": 0.0, "end": 6.4, "x": 0.45, "acting": boxes,
            "path": [(t, (x0 + x1) / 2 * 1920 - 304) for t, x0, _, x1, _ in boxes]}


def test_the_crop_goes_in_on_people_who_act_far_away():
    level, x, y = near.acting(_following(_runner()), 1920, 608, 2.1)
    assert level == 2.0 and 0.2 < (x if isinstance(x, float) else x[0][1]) < 0.3 and 0.2 < y < 0.35
    assert near.acting({**_following(_runner()), "field": True}, 1920, 608, 2.1)[0] == 1.5
    assert near.acting(_following(_runner(tall=0.38)), 1920, 608, 2.1)[0] == 1.25       # large already
    assert near.acting(_following(_runner(tall=0.6)), 1920, 608, 2.1) is None
    assert near.acting(_following(_runner()), 1920, 608, 1.3)[0] == 1.25                 # not sharp enough for more
    # Someone who does not stay where the crop goes is not cut off.
    assert near.acting({**_following(_runner(jump=0.2)), "path": None}, 1920, 608, 2.1) is None
    assert near.acting({"kind": "cover", "start": 0.0, "end": 6.4, "x": 0.45}, 1920, 608, 2.1) is None


def test_a_race_is_followed_upright_and_a_ball_is_not():
    share = 608 / 1920
    assert aim._calm(_runner(), share, ())
    assert not aim._calm(_runner(jump=0.25), share, ())
    assert not aim._calm(_runner(size=0.3), share, ())
    assert aim._calm(_runner(size=0.36, tall=0.5), share, ()), "two who wrestle, large in the picture"
    assert not aim._calm(_runner(size=0.5, tall=0.5), share, ())
    # At a join another passage begins.
    apart = [(t, x0 + (0.3 if t > 3 else 0), y0, x1 + (0.3 if t > 3 else 0), y1) for t, x0, y0, x1, y1 in _runner()[:7]]
    assert aim._calm(apart, share, (3.0,))


def test_somebody_on_a_screen_in_a_studio_is_shown_without_the_sofa_below_it():
    face = (0.4, 0.15, 0.3, 0.14)
    assert near.closer([face] * 5, 3.0) is None, "a person in the room is large enough"
    level, _, top = near.closer([face] * 5, 3.0, near.SCREEN_LEVELS, near.SCREEN_SMALL, near.SCREEN_WANTED)
    assert level == 1.75 and top + 1 / level < 0.7

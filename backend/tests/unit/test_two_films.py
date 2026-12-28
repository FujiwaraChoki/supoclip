"""Two films next to each other in one picture (``media/two_films.py``)."""

import numpy as np

from src.media import aim, two_films


def _split(looks=9, bar=16, border=0, seed=3, still=False):
    """Two rooms with somebody who moves in each, and a grey bar between them."""
    rng = np.random.default_rng(seed)
    left, right = (np.repeat(np.repeat(rng.integers(60, 67, (27, 24, 3)), 10, 0), 10, 1).astype(np.uint8) for _ in range(2))
    frames = []
    for i in range(looks):
        frame = np.hstack([left, right])
        for x in (60, 320):
            at = 0 if still else 30 * (i % 3)
            frame[60 + at:180 + at, x:x + 110] = (200, 180, 160)
        frame[:, 240 - bar // 2:240 + bar // 2] = (150, 140, 230)
        if border:
            frame[:, :border] = frame[:, -border:] = (150, 140, 230)
        frames.append(frame)
    return frames


def test_two_films_are_found_by_the_bar_between_them():
    films = two_films.find(_split())
    assert films is not None
    assert 0.45 < films.left[2] < 0.485 and 0.515 < films.right[0] < 0.55 and films.left[0] == 0 and films.right[2] == 1
    bordered = two_films.find(_split(border=14))
    assert bordered.left[0] > 14 / 480 and bordered.right[2] < 1 - 14 / 480, "nothing of the border around them"


def test_what_is_no_split_screen_is_left_alone():
    assert two_films.find(_split(looks=2)) is None, "too short to be sure"
    assert two_films.find(_split(still=True)) is None, "a page or a menu"
    room = np.repeat(np.repeat(np.random.default_rng(1).integers(60, 67, (27, 48, 3)), 10, 0), 10, 1).astype(np.uint8)
    assert two_films.find([np.roll(room, 3 * i, axis=1) for i in range(8)]) is None
    aside = [np.roll(frame, 60, axis=1) for frame in _split()]
    assert two_films.find(aside) is None, "a post that does not stand in the middle"


def test_each_film_fills_half_the_phone_with_its_face_and_without_shared_writing():
    frames = _split()
    films = two_films.find(frames)
    faces = [(300, 60, 160, 200), (1400, 700, 160, 200)]
    (left, above, _), (right, below, _) = two_films.panels(films, frames, faces, [], 1920, 1080)
    assert above[:3] == (0, 0, 1080) and below[:3] == (0, above[3], 1080) and above[3] + below[3] == 1920
    assert all(abs(w / h - 1080 / place[3]) < 0.02 for (_, _, w, h), place in ((left, above), (right, below)))
    assert left[0] + left[2] <= films.left[2] * 1920 + 1 and right[0] >= films.right[0] * 1920 - 1
    assert left[1] <= 60 and right[1] + right[3] >= 900
    subtitle = (0.2, 0.88, 0.8, 0.95)
    (left, _, _), (right, _, _) = two_films.panels(films, frames, [], [subtitle], 1920, 1080)
    assert max(left[1] + left[3], right[1] + right[3]) <= 0.88 * 1080, "half a subtitle on either of them"
    # The fight from head to foot, and those who comment on it down to the chest: the fight gets the larger part.
    (left, above, _), (right, below, _) = two_films.panels(films, frames, [], [], 1920, 1080, [(0.02, 0.98), (0.3, 0.7)])
    assert above[3] > 1000 and above[3] + below[3] == 1920 and below[1] == above[3] and left[3] >= 0.8 * 1080
    assert right[1] <= 0.3 * 1080 and right[1] + right[3] >= 0.7 * 1080 and abs(right[2] / right[3] - 1080 / below[3]) < 0.02
    slim = two_films.Films((0.3, 0.0, 0.49, 1.0), (0.51, 0.0, 0.7, 1.0))
    assert two_films.panels(slim, frames, [], [], 1920, 1080) is None, "too much of them would go"


def test_the_one_look_in_which_a_lifter_stands_upright_is_shown_and_his_head_stays_in_the_picture():
    frames = _split(looks=12)
    films = two_films.find(frames)
    for i, frame in enumerate(frames):
        frame[:, 60:170], frame[:, 320:430] = 63, 63
        frame[150:260, 60:170] = frame[150:260, 320:430] = (200, 180, 160)       # both crouch
        if i == 7:
            frame[10:150, 320:430] = (200, 180, 160)                             # and one gets up
    assert two_films.highest(films, frames)[1] == 7
    crouched, upright = (150 / 270, 260 / 270), (10 / 270, 260 / 270)
    (left, _, _), (right, _, _) = two_films.panels(films, frames, [], [], 1920, 1080, [crouched, upright])
    assert right[1] <= 45 and left[1] + left[3] >= 1000


def _aimed(monkeypatch, films, empty="none"):
    import src.media.caption_paint as paint

    monkeypatch.setattr(paint, "detect_text_in_frame", lambda frame: [])
    monkeypatch.setattr(aim, "ask", lambda *a, **k: {"shots": [{"shot": 1, "films": films, "empty": empty, **{side: {"top": 100, "bottom": 900, "legs": True} for side in ("left", "right")}}]})
    frames = _split(24)
    plan = [{"kind": "cover", "aimed": "the lifter", "reason": "content", "x": 0.7, "path": [(0.0, 900.0)], "start": 0.0, "end": 3.0},
            {"kind": "fit", "aimed": "both", "reason": "wide_subject", "window": (0.75, 100.0), "start": 3.0, "end": 6.0}]
    aim._split_screens(plan, [], frames, [i * 0.25 for i in range(24)], [], 1920, "k", "m")
    return plan


def test_a_split_screen_is_stacked_whichever_of_the_two_was_followed(monkeypatch):
    one, two = _aimed(monkeypatch, True)
    assert one["stack"] == two["stack"] and one["kind"] == two["kind"] == "fit" and "x" not in one and "path" not in one
    assert all("stack" not in entry for entry in _aimed(monkeypatch, False)), "the menu of a game"
    one, two = _aimed(monkeypatch, True, empty="right")
    assert "stack" not in one and one["x"] == 0.7, "somebody was chosen already"
    assert "stack" not in two and two["kind"] == "cover" and 0.1 < two["x"] < 0.4 and "window" not in two, "half a phone for a bar nobody lifts"

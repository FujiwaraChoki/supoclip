"""A crop that stays on somebody while the camera swings (media/handheld.py)."""

import numpy as np
import pytest

from src.media import handheld

WIDTH, CROP = 1920, 608


def face(x, w=0.08):
    return (x * WIDTH - w * WIDTH / 2, 300.0, w * WIDTH, w * WIDTH, 0.9)


def swinging(speaker=0.5, listener=0.86, swing=0.35, seconds=8.0, fps=3.0):
    """Two people in front of a camera that turns to the left and back again between 3 and 4.6 seconds."""
    out, turned = [], {}
    for i in range(int(seconds * fps)):
        t = (i + 0.5) / fps
        turn = float(np.interp(t, [3.0, 3.8, 4.6], [0.0, swing, 0.0]))
        turned[t] = turn
        out.append((t, [face(x + turn, w) for x, w in ((listener, 0.11), (speaker, 0.08)) if 0 < x + turn < 1]))
    return out, turned


def edge(keys, t):
    return float(np.interp(t, [k[0] for k in keys], [k[1] for k in keys])) / WIDTH


def test_the_crop_turns_with_the_camera_and_not_to_the_larger_face():
    faces, turned = swinging()
    looks = [(t, 0.42, 0.58) for t in (0.5, 1.3, 2.1, 2.9, 4.8, 5.6, 6.4, 7.2)]        # none of them while it turned
    at = np.arange(96) / 12
    swung = handheld.Swings(at, np.interp(at, [3.0, 3.8, 4.6], [0.0, 0.35, 0.0]))
    keys = handheld.path(looks, faces, 0.0, 8.0, WIDTH, CROP, (), swung)
    for t, turn in turned.items():
        middle = edge(keys, t) + CROP / WIDTH / 2
        assert middle == pytest.approx(min(0.5 + turn, 1 - CROP / WIDTH / 2), abs=0.03), t
    assert keys[0][0] == 0.0 and keys[-1][0] == 8.0 and all(a[0] < b[0] for a, b in zip(keys, keys[1:]))


def test_it_goes_to_somebody_else_when_the_looks_do():
    faces = [((i + 0.5) / 3, [face(0.25), face(0.75)]) for i in range(24)]
    looks = [(t, 0.2, 0.3) if t < 4 else (t, 0.7, 0.8) for t in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5)]
    keys = handheld.path(looks, faces, 0.0, 8.0, WIDTH, CROP)
    share = CROP / WIDTH
    assert edge(keys, 3.5) == pytest.approx(0.25 - share / 2, abs=0.01) and edge(keys, 4.5) == pytest.approx(1 - share if 0.75 + share / 2 > 1 else 0.75 - share / 2, abs=0.01)
    assert min(b[0] - a[0] for a, b in zip(keys, keys[1:]) if abs(a[1] - b[1]) > 300) < 0.02, "a cut, not a pan"
    misread = [(t, 0.7, 0.8) if t == 3.5 else (t, 0.2, 0.3) for t in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5)]
    assert handheld.path(misread, faces, 0.0, 6.0, WIDTH, CROP) is None, "one look that disagrees; nobody moves"


def test_nobody_is_followed_over_a_join():
    faces = [(t, [face(0.3 if t < 4 else 0.6)]) for t in ((i + 0.5) / 3 for i in range(24))]
    looks = [(t, 0.25, 0.35) if t < 4 else (t, 0.55, 0.65) for t in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5)]
    keys = handheld.path(looks, faces, 0.0, 8.0, WIDTH, CROP, [4.0])
    assert [round(k[0], 2) for k in keys] == [0.0, 3.99, 4.0, 8.0]
    assert edge(keys, 3.98) == pytest.approx(0.3 - CROP / WIDTH / 2, abs=0.01) and edge(keys, 4.01) == pytest.approx(0.6 - CROP / WIDTH / 2, abs=0.01)


def test_without_faces_the_looks_stand():
    looks = [(t, 0.1 + t / 20, 0.2 + t / 20) for t in (0.5, 1.5, 2.5, 3.5)]
    assert handheld.path(looks, [], 0.0, 4.0, WIDTH, CROP) is None
    assert handheld.path(looks, [((i + 0.5) / 3, []) for i in range(12)], 0.0, 4.0, WIDTH, CROP) is None


def test_a_ball_stays_in_the_crop_while_the_camera_turns():
    at = np.arange(72) / 12
    swung = handheld.Swings(at, np.interp(at, [2.0, 2.6, 6.0], [0.0, -0.3, -0.3]))
    looks = [(t, *((x - 0.02, x + 0.02) for x in [0.7 + float(swung.at(t))]).__next__()) for t in (0.4, 1.2, 1.95, 2.9, 3.7, 4.5)]
    keys = handheld.path(looks, [], 0.0, 6.0, WIDTH, CROP, (), swung)
    for t in (1.0, 2.0, 2.3, 2.6, 4.0):
        assert edge(keys, t) + CROP / WIDTH / 2 == pytest.approx(0.7 + float(swung.at(t)), abs=0.02)


def test_the_turning_of_the_camera_is_measured_on_what_stands_still():
    room = np.random.default_rng(1).integers(0, 255, (45, 160), np.uint8)
    room = np.kron(room, np.ones((4, 4), np.uint8))
    frames = []
    for i in range(12):
        frame = room[:, 200 - 8 * i:520 - 8 * i].copy()
        frame[60:120, 40 + 3 * i:110 + 3 * i] = 128          # somebody walks through the picture
        frames.append(frame)
    swung = handheld.swings(frames, 12.0)
    assert float(swung.at(swung.times[-1])) == pytest.approx(11 * 8 / 320, abs=0.01)
    cut = handheld.swings([frames[0], np.random.default_rng(2).integers(0, 255, frames[0].shape, np.uint8)], 12.0)
    assert abs(float(cut.moved[-1])) < 0.02


def test_somebody_the_camera_follows_stays_where_they_are_in_the_picture():
    at = np.arange(72) / 12
    swung = handheld.Swings(at, np.interp(at, [1.0, 5.0], [0.0, -1.2]))
    keys = handheld.path([(t, 0.3, 0.4) if t < 3 else (t, 0.42, 0.52) for t in (0.4, 1.2, 2.0, 2.8, 3.6, 4.4, 5.2)], [], 0.0, 6.0, WIDTH, CROP, (), swung)
    for t in (0.5, 1.6, 2.4, 4.0, 5.0):
        assert 0.33 <= edge(keys, t) + CROP / WIDTH / 2 <= 0.49

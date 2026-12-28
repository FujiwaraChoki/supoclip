"""A film beside a panel with a question on it (``media/side_panel.py``)."""

import subprocess

import cv2
import numpy as np
import pytest

from src.media import side_panel

W, H = 640, 360


def _frames(panel=0.57, right=False, colour=(0, 0, 0), film=True, words=("WHO FOUGHT IN", "THE CIVIL WAR?"), logo=True, size=1.0):
    rng = np.random.default_rng(3)
    street = cv2.resize(rng.integers(0, 255, (12, 20, 3), np.uint8), (W, H), interpolation=cv2.INTER_CUBIC)
    out = []
    for i in range(12):
        frame = np.roll(street, 5 * i, axis=1) if film else np.full((H, W, 3), colour, np.uint8)
        seam = int(panel * W)
        x0, x1 = (W - seam, W) if right else (0, seam)
        frame = frame.copy()
        frame[:, x0:x1] = colour
        ink = (0, 0, 0) if sum(colour) > 380 else (255, 255, 255)
        for line, y in zip(words, (140, 220)):
            cv2.putText(frame, line, (x0 + 40, y), cv2.FONT_HERSHEY_DUPLEX, size, ink, 2, cv2.LINE_AA)
        if logo:
            cv2.putText(frame, "JOHN", (x0 + 10, 345), cv2.FONT_HERSHEY_DUPLEX, 0.8, ink, 1, cv2.LINE_AA)
        out.append(frame)
    return np.stack(out)


@pytest.mark.parametrize("right,colour", [(False, (0, 0, 0)), (True, (245, 245, 245))])
def test_the_panel_and_its_words_are_found(right, colour):
    found = side_panel.find(_frames(right=right, colour=colour))
    assert found is not None
    seam = found.film[1] if right else found.film[0]
    assert seam == pytest.approx(0.43 if right else 0.57, abs=0.012)
    assert 0.25 < found.words[1] < 0.4 and 0.58 < found.words[3] < 0.68       # both lines, without the name below them


def test_a_logo_is_not_the_words():
    # The question is written smaller than the name below it, but across the whole panel.
    found = side_panel.find(_frames(words=("IF YOU MAKE 5000 A MONTH", "HOW MUCH IS IT A YEAR?"), size=0.66))
    assert found is not None and found.words[3] < 0.7 and found.words[2] - found.words[0] > 0.3
    assert side_panel.find(_frames(words=())) is None                   # only the name: nothing to put on top


def test_other_pictures_have_no_such_panel():
    assert side_panel.find(_frames(film=False)) is None                 # a slide
    assert side_panel.find(_frames(panel=0.2)) is None                  # a narrow bar
    assert side_panel.find(_frames(panel=0.8)) is None                  # a small camera beside a slide
    assert side_panel.find(_frames(words=(), logo=False)) is None       # nothing to read
    assert side_panel.panel_beside(_frames()[:2]) is None


def test_the_words_stand_on_top_and_the_film_fills_the_rest(tmp_path):
    frames = _frames()
    plan = side_panel.layout(side_panel.find(frames), W, H)
    words, film = plan["crops"]
    assert side_panel.STRIP[0] <= plan["top"] <= side_panel.STRIP[1]
    assert film[0] >= 0.57 * W and film[0] + film[2] <= W and film[3] >= 0.95 * H
    assert film[2] / film[3] == pytest.approx(1080 / (1920 - plan["top"]), rel=0.02)
    source, out = tmp_path / "a.png", tmp_path / "b.png"
    cv2.imwrite(str(source), frames[0])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-filter_complex", plan["video_filter"], "-map", "[vout]", "-frames:v", "1", str(out)], check=True)
    picture = cv2.imread(str(out))
    assert picture.shape == (1920, 1080, 3)
    assert picture[4:40].max() < 20 and picture[60:plan["top"] - 40].max() > 200 and picture[plan["top"] + 20:].std() > 25


def test_nothing_changes_while_the_switch_is_off(monkeypatch):
    from src.edit_fx import env
    from src.media import reframing

    monkeypatch.setattr(env, "aim_enabled", lambda: False)
    monkeypatch.setattr(side_panel, "choose", lambda *a, **k: pytest.fail("looked"))
    assert reframing._words_beside_a_film("v.mp4", 1920, 1080, {}) is None

"""What the critic of a short gets to see (``media/critic.py``)."""
import subprocess
from types import SimpleNamespace

import pytest

from src.media import critic, recording
from src.media.vision import Film

MARKS = dict.fromkeys(("hook", "sense", "payoff", "pace", "end", "picture", "overall"), 6.0)
SEEN = {**MARKS, "about": "", "promise": "", "worst": "", "unanswered": "", "stray": -1, "title": ""}


@pytest.fixture(autouse=True)
def reads_only(monkeypatch):
    monkeypatch.setenv("STORY_CRITIC_MODEL", "off")


def test_it_sees_what_plays_and_nothing_else(monkeypatch, tmp_path):
    grabbed = []
    monkeypatch.setattr(recording, "_grab", lambda path, t: grabbed.append(t) or b"jpeg")
    words = [{"text": text, "start": at, "end": at + 0.5} for text, at in (("before", 9.0), ("one", 10.0), ("two", 12.0), ("cut", 15.0), ("three", 20.0), ("four", 23.0), ("after", 25.0))]
    parts = critic.as_seen(tmp_path / "v.mp4", words, [(9.9, 13.0), (19.9, 24.0)], "Count with me")
    text = " ".join(part for part in parts if isinstance(part, str))
    assert parts[0] == 'Headline: "Count with me". 7 seconds.'
    assert [word for word in ("before", "one", "two", "cut", "three", "four", "after") if word in text] == ["one", "two", "three", "four"]
    assert all(9.9 <= t <= 13.0 or 19.9 <= t <= 24.0 for t in grabbed) and grabbed[-1] > 23.5       # the last picture is the end


def test_it_is_told_what_can_be_heard_without_words(monkeypatch, tmp_path):
    monkeypatch.setattr(recording, "_grab", lambda path, t: b"jpeg")
    words = [{"text": "Listen.", "start": 10.0, "end": 10.5}]
    parts = critic.as_seen(tmp_path / "v.mp4", words, [(10.0, 20.0)], "", [(12.0, 20.0)])
    assert sum(critic.PLAYED in part for part in parts if isinstance(part, str)) >= 3
    assert not any(critic.PLAYED in part for part in critic.as_seen(tmp_path / "v.mp4", words, [(10.0, 20.0)], "") if isinstance(part, str))


def test_what_is_weak():
    good = dict.fromkeys(("hook", "sense", "payoff", "pace", "end", "picture", "overall"), 7)
    assert not critic.weak(good)
    assert critic.weak({**good, "overall": 6}) and critic.weak({**good, "payoff": 3}) and critic.weak({**good, "end": 4})
    assert not critic.weak({**good, "hook": 3})


def test_the_mark_tells_two_shorts_with_the_same_overall_apart():
    good = dict.fromkeys(("hook", "sense", "payoff", "pace", "end", "picture", "overall"), 7)
    assert critic.mark(good) == 7 and critic.mark({**good, "hook": 4}) == 6.5
    assert critic.mark({**good, "overall": 6}) == 6.5
    without = {name: value for name, value in good.items() if name != "picture"}
    assert critic.mark(without) == 7            # nobody looked at pictures


def test_a_question_left_open_sends_it_back(monkeypatch):
    marks = {"about": "", "promise": "", "worst": "", "hook": 7, "sense": 7, "payoff": 8, "pace": 7, "end": 8, "picture": 7, "overall": 7}
    monkeypatch.setattr(critic, "as_seen", lambda *a: [])
    monkeypatch.setattr(critic, "ask", lambda *a, **k: {**marks, "unanswered": "Who pays the salary?"})
    seen = critic.watch("v.mp4", [], [], "", "key", "model")
    assert critic.weak(seen) and "Who pays the salary?" in critic.in_words(seen)
    monkeypatch.setattr(critic, "ask", lambda *a, **k: {**marks, "unanswered": " "})
    assert not critic.weak(critic.watch("v.mp4", [], [], "", "key", "model"))


@pytest.fixture(scope="module")
def recordings(tmp_path_factory):
    folder = tmp_path_factory.mktemp("critic")
    picture = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=8"]
    subprocess.run([*picture, str(folder / "silent.mp4")], check=True)
    subprocess.run([*picture, "-f", "lavfi", "-i", "sine=d=8", "-shortest", str(folder / "heard.mp4")], check=True)
    return folder


@pytest.mark.parametrize("name,streams", [("silent", ["video"]), ("heard", ["audio", "video"])])
def test_the_film_holds_the_passages_and_their_sound(recordings, tmp_path, name, streams):
    film = tmp_path / "film.mp4"
    film.write_bytes(critic.as_film(recordings / f"{name}.mp4", [(1.0, 3.0), (5.0, 6.5)]))
    said = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of", "csv=p=0", str(film)], capture_output=True, text=True, check=True).stdout.split()
    assert sorted(said[:-1]) == streams and float(said[-1]) == pytest.approx(3.5 + critic.FILM_HOLD, abs=0.15)


def test_it_watches_the_film_and_reads_when_it_cannot(monkeypatch):
    asked = []
    monkeypatch.setenv("STORY_CRITIC_MODEL", "sees/films")
    monkeypatch.setattr(critic, "as_film", lambda *a: Film(b"mp4"))
    monkeypatch.setattr(critic, "_laid_over_later", lambda *a: [])
    monkeypatch.setattr(critic, "as_seen", lambda *a: ["words"])
    monkeypatch.setattr(critic, "ask", lambda system, parts, schema, key, model, **k: asked.append((model, type(parts[0]))) or {**SEEN, "defects": []})
    assert critic.watch("v.mp4", [], [(0, 9)], "", "key", "reads")["film"] is True
    assert asked == [("sees/films", Film)]

    def fails(*a):
        raise subprocess.CalledProcessError(1, "ffmpeg")
    monkeypatch.setattr(critic, "as_film", fails)
    assert "film" not in critic.watch("v.mp4", [], [(0, 9)], "", "key", "reads") and asked[-1] == ("reads", str)


def test_no_film_is_built_for_a_while_after_a_refusal(monkeypatch):
    built, status = [], [402]

    def refused(*a):
        built.append(1)
        error = RuntimeError("no")
        error.response = SimpleNamespace(status_code=status[0])
        raise error
    monkeypatch.setenv("STORY_CRITIC_MODEL", "sees/films")
    monkeypatch.setattr(critic, "_refused_until", 0.0)
    monkeypatch.setattr(critic, "_watched", refused)
    monkeypatch.setattr(critic, "as_seen", lambda *a: "")
    monkeypatch.setattr(critic, "ask", lambda *a, **k: dict(SEEN))
    for _ in range(3):
        assert "film" not in critic.watch("v.mp4", [], [(0, 9)], "", "key", "reads")
    assert len(built) == 1
    monkeypatch.setattr(critic, "_refused_until", 0.0)
    status[0] = 500      # a hiccup is no refusal
    for _ in range(2):
        critic.watch("v.mp4", [], [(0, 9)], "", "key", "reads")
    assert len(built) == 3


def test_the_marks_of_a_film_critic_are_read_on_their_own_scale():
    film = {**SEEN, "film": True}
    assert not critic.weak({**film, "overall": 5.5}) and critic.weak({**film, "overall": 5.0}) and critic.weak({**film, "end": 3.5}) and critic.weak({**film, "payoff": 4})
    assert critic.strong({**film, "overall": 6.5}) and not critic.strong({**SEEN, "overall": 7}) and critic.strong({**SEEN, "overall": 8})
    assert critic.mark(film) == 6.6 and critic.mark(SEEN) == 6
    assert critic.better({**film, "overall": 6.5}, film) and not critic.better(film, film) and not critic.better({**SEEN, "overall": 8}, film)


def test_a_short_that_stops_before_its_payoff_is_the_first_to_go():
    from src.media.story_board import HOPELESS

    fair = {**SEEN, "hook": 7, "pace": 7, "picture": 6, "overall": 5}
    assert critic.mark({**fair, "payoff": 3}) <= HOPELESS < critic.mark({**fair, "payoff": 4})
    assert critic.mark({**fair, "overall": 7, "payoff": 3}) > HOPELESS       # whoever liked it anyway was given something

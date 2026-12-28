"""The look at a finished clip (``media.final_look``)."""

import subprocess
from pathlib import Path

import pytest

from src.edit_fx.env import final_look_enabled
from src.media import final_look


@pytest.fixture(scope="module")
def clip(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("look") / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=270x480:r=30:d=6", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def test_the_sheets_go_with_the_words_that_are_heard_meanwhile(clip):
    words = [{"text": "first", "start": 0.2, "end": 0.5}, {"text": "second", "start": 4.6, "end": 4.9}]
    parts = final_look.as_sheets(clip, words)
    assert parts[0] == "6 seconds." and [type(part) for part in parts[1:]] == [str, bytes, str, bytes]
    assert '"first"' in parts[1] and '"second"' in parts[3]


def test_a_look_gives_the_mark(clip, monkeypatch):
    asked = []
    monkeypatch.setattr(final_look, "ask", lambda *args: asked.append(args) or {"overall": 3, "arrives": 0, "lost": 4, "worst": "no result"})
    assert final_look.look(clip, [], "key", "model")["overall"] == 3
    assert asked[0][3:] == ("key", "model")


def test_a_clip_is_only_spared_for_better_ones():
    assert final_look.poor(4) and not final_look.poor(5) and not final_look.poor(None)
    assert not final_look.spare(3, delivered=0, good=0, wanted=5) and final_look.spare(3, delivered=1, good=0, wanted=5)
    assert not final_look.spare(4, delivered=4, good=2, wanted=5) and final_look.spare(4, delivered=3, good=3, wanted=5)


def test_it_comes_with_story_cuts_and_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("STORY_CUT", "on")
    assert final_look_enabled()
    monkeypatch.setenv("FINAL_LOOK", "off")
    assert not final_look_enabled()
    monkeypatch.setenv("FINAL_LOOK", "on")
    monkeypatch.setenv("STORY_CUT", "off")
    assert not final_look_enabled()
    assert final_look.spare(4, delivered=2, good=2, wanted=2)
    assert [final_look.spares(n) for n in (1, 3, 5, 10)] == [1, 1, 2, 4]


def _info(path, overall, arrives=2, lost=0, hidden=()):
    path.write_bytes(b"clip")
    return {"path": str(path), "duration": 30.0, "text": "I bought it.", "keep_ranges": [[1.0, 31.0]],
            "look": {"overall": overall, "arrives": arrives, "lost": lost, "promise": "What it sells for", "result": "none", "worst": "No sale.",
                     **({"hidden": hidden} if hidden else {})}}


CARDS = [(3.0, 12.0, "the cards in his hands")]


@pytest.mark.parametrize("takes, how, chosen", [
    ([(7, 2, 0)], [None], 0),                                               # good enough
    ([(5, 2, 3)], [None], 0),                                               # average, but nothing that another take could be told
    ([(4, 0, 0), (7, 2, 0)], [None, "recut"], 1),
    ([(5, 1, 0), (5, 2, 0)], [None, "recut"], 1),                           # as good, but the result is there
    ([(3, 0, 0), None], [None, "recut"], 0),                                # there is no other cut
    ([(5, 2, 12, CARDS), (7, 2, 0)], [None, "reframe"], 1),
    ([(5, 2, 12, CARDS), (4, 2, 0)], [None, "reframe"], 0),
    ([(3, 1, 12, CARDS), (4, 1, 2), (6, 2, 0)], [None, "reframe", "recut"], 2),
    ([(3, 1, 12, CARDS), RuntimeError(), (2, 0, 0)], [None, "reframe", "recut"], 0),
])
async def test_a_weak_clip_gets_other_takes_and_the_best_one_stays(tmp_path, takes, how, chosen):
    asked, removed = [], []

    async def render(retake):
        asked.append(retake)
        marks = takes[len(asked) - 1]
        if isinstance(marks, Exception):
            raise marks
        return marks and _info(tmp_path / f"{len(asked) - 1}.mp4", *marks)

    async def remove(path):
        removed.append(int(path.stem))

    info = await final_look.best_of(render, remove)
    assert [retake and retake["how"] for retake in asked] == how and info["path"].endswith(f"{chosen}.mp4")
    assert sorted(removed) == [i for i, marks in enumerate(takes) if isinstance(marks, tuple) and i != chosen]


def test_the_editor_of_another_cut_hears_what_was_missed(tmp_path):
    first = {"how": final_look.RECUT, "text": "I bought it.", "look": _info(tmp_path / "0.mp4", 3, 1, 9)["look"]}
    [told] = final_look.remark({final_look.RETAKE_KEY: first})
    assert "What it sells for" in told and "No sale." in told and "I bought it." in told and "For 9 seconds" in told
    assert final_look.remark({}) == final_look.remark({final_look.RETAKE_KEY: {**first, "how": final_look.REFRAME}}) == []


def test_where_something_is_hidden_is_asked_when_much_of_it_is(clip, monkeypatch):
    marks = {"overall": 4, "arrives": 1, "lost": 3, "worst": "The cards are outside."}
    asked = []

    def ask(system, parts, schema, key, model):
        asked.append(parts[-1])
        return dict(marks) if schema is final_look.SCHEMA else {"hidden": [{"from": 1, "to": 3.5, "what": "the cards"}, {"from": 4, "to": 4, "what": "x"}, {"from": 3, "to": 6, "what": "the queen"}]}

    monkeypatch.setattr(final_look, "ask", ask)
    assert final_look.look(clip, [], "key", "model")["hidden"] == [(1.0, 6.0, "the cards; the queen")] and "cards are outside" in asked[1]
    marks["lost"] = 1
    assert "hidden" not in final_look.look(clip, [], "key", "model")


def test_the_hidden_seconds_get_a_wider_picture(monkeypatch):
    from src.media import reframing, reveal

    asked = []

    def aimed(spans, *_args, why):
        asked.append((spans, why))
        return [{"start": spans[0][0], "end": spans[0][1], "kind": "cover", "reason": "camera_absent", "x": 0.8, "fill_x": 0.5, "aimed": "cards"}]

    monkeypatch.setattr(reframing, "_aimed_spans", aimed)
    crop = {"kind": "crop", "video_filter": "crop=606:1080:0:0,scale=1080:1920", "mode": "vf"}
    assert reveal.revealed(crop, Path("v.mp4"), 1920, 1080, 20.0, [], {}) is crop, "nothing was hidden"
    token = reveal.HIDDEN.set(((3.0, 12.0, "the cards in his hands"), (19.5, 25.0, "too short")))
    try:
        seen = reveal.revealed(crop, Path("v.mp4"), 1920, 1080, 20.0, [], {})
        assert reveal.revealed(crop, Path("v.mp4"), 1080, 1920, 20.0, [], {}) is crop, "an upright video is shown whole"
    finally:
        reveal.HIDDEN.reset(token)
    [(spans, why)] = asked
    assert spans == [(3.0, 12.0)] and "the cards in his hands." in why
    assert seen["mode"] == "complex" and seen["interview_segments" if "interview_segments" in seen else "foregrounds"][0]["start"] == 3.0

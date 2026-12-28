"""Where a video is over and its end screen begins (media/outro.py)."""

from __future__ import annotations

import subprocess

import pytest

from src.media import outro, story


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=80", "-f", "lavfi", "-i", "color=c=0x202020:s=320x180:r=25:d=20",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-g", "250", str(path)], check=True)
    outro._known.clear()
    return path


def _answers(monkeypatch, first):
    asked = []

    def ask(system, parts, schema, key, model, **options):
        asked.append(sum(isinstance(part, bytes) for part in parts))
        return {"what": "a card", "first": first(asked[-1]) if callable(first) else first}

    monkeypatch.setattr(outro, "ask", ask)
    return asked


def test_the_end_screen_begins_where_the_picture_changes_to_it(video, monkeypatch):
    # Pictures 1.5 seconds apart, from second 55: the first one of the card is that of second 80.5.
    asked = _answers(monkeypatch, 18)
    assert outro.begins(video, 100.0, "k", "m") == pytest.approx(80.0, abs=0.1)
    assert outro.begins(video, 100.0, "k", "m") == pytest.approx(80.0, abs=0.1)
    assert len(asked) == 1 and 29 <= asked[0] <= 31, "asked once for all shorts of the video"


def test_an_end_screen_longer_than_the_first_look(video, monkeypatch):
    # All of the first look is the end of it; in the 45 seconds before that it begins with picture 14.
    asked = _answers(monkeypatch, lambda count: [1, 14][len(asked) - 1])
    begins = outro.begins(video, 100.0, "k", "m")
    assert len(asked) == 2 and 28.0 <= begins <= 36.0, "second 16 and thirteen pictures"
    outro._known.clear()
    asked = _answers(monkeypatch, lambda count: [2, 0][len(asked) - 1])
    assert outro.begins(video, 100.0, "k", "m") == pytest.approx(55.0, abs=1.6)


def test_a_video_without_an_end_screen(video, monkeypatch):
    _answers(monkeypatch, 0)
    assert outro.begins(video, 100.0, "k", "m") is None
    asked = _answers(monkeypatch, 5)
    assert outro.begins(video, 60.0, "k", "m") is None and not asked


def test_a_short_ends_before_the_end_screen(video, monkeypatch):
    words = [{"text": f"word{i}." if i % 6 == 5 else f"word{i}", "start": 50 + i * 0.5, "end": 50.4 + i * 0.5} for i in range(98)]
    seen = {}

    class Enough(Exception):
        pass

    def given(shown, *args, **options):
        seen["last"] = max(word["end"] for word in shown)
        raise Enough

    _answers(monkeypatch, 18)
    monkeypatch.setattr(story, "load_cached_transcript_data", lambda path: {"words": words})
    monkeypatch.setattr(story, "get_absolute_words_in_range", lambda transcript, low, high: [dict(w) for w in transcript["words"] if w["end"] > low and w["start"] < high])
    monkeypatch.setattr(story, "model_key", lambda: "k")
    monkeypatch.setattr(story.misheard, "once", lambda *args, **options: 0.0)
    monkeypatch.setattr(story.misheard, "correct", lambda *args, **options: (0, 0.0))
    monkeypatch.setattr(story, "lines_of", given)
    with pytest.raises(Enough):
        story.cut(video, {"start_time": "00:55", "end_time": "01:38", "text": ""}, None, 60.0)
    assert seen["last"] <= 80.5

"""An edited caption keeps the lines of the clip it was generated with.

Generated captions end a line at a pause and at the end of a sentence. Editing a caption on the task page
handed the words back as fixed groups of four: fixing one word regrouped every line of the clip, and a line
with a pause inside it stayed on screen for the whole pause with the highlight stuck on its last spoken word.
The word timings below are made up to that shape.
"""

import re
from pathlib import Path

import pytest

from src import clip_editor
from src.media import captions
from src.media.captions import build_assemblyai_ass_subtitles

_EVENT = re.compile(r"^Dialogue: \d+,(\d+):(\d\d):(\d\d\.\d\d),(\d+):(\d\d):(\d\d\.\d\d),Default,[^,]*,\d+,\d+,\d+,[^,]*,(.*)$")

# One short line, twenty seconds of play without a word, then a callout and an answer.
SPARSE = [
    {"text": text, "start": start, "end": end}
    for text, start, end in (
        ("Open", 0.5, 0.7), ("the", 0.7, 0.8), ("gate.", 0.8, 1.2),
        ("Left", 21.4, 21.7), ("side,", 21.7, 22.0), ("left", 22.0, 22.2), ("side.", 22.2, 22.6),
        ("Got", 23.1, 23.3), ("it.", 23.3, 23.6),
    )
]


@pytest.fixture(autouse=True)
def no_emoji(monkeypatch):
    monkeypatch.setattr(captions, "emoji_rendering_supported", lambda: False)


def _lines(path: Path) -> dict:
    """Caption text -> (first shown, last shown) in seconds."""
    shown: dict = {}
    for match in map(_EVENT.match, path.read_text(encoding="utf-8").splitlines()):
        if not match:
            continue
        hours, minutes, seconds, end_hours, end_minutes, end_seconds, body = match.groups()
        start = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        end = int(end_hours) * 3600 + int(end_minutes) * 60 + float(end_seconds)
        text = re.sub(r"\{[^}]*\}", "", body).strip().upper()
        first, last = shown.get(text, (start, end))
        shown[text] = (min(first, start), max(last, end))
    return shown


def test_edited_words_in_fixed_groups_stay_up_through_the_pause(tmp_path):
    """What the change is for: without it the first group holds the gate line and the callout's first word."""
    out = tmp_path / "fixed.ass"
    assert build_assemblyai_ass_subtitles(tmp_path / "clip.mp4", 0, 25, 1080, 1920, out, caption_words=SPARSE)
    lines = _lines(out)
    assert set(lines) == {"OPEN THE GATE. LEFT", "SIDE, LEFT SIDE. GOT", "IT."}
    start, end = lines["OPEN THE GATE. LEFT"]
    assert end - start > 20


def test_edited_words_that_follow_speech_end_their_line_at_the_pause(tmp_path):
    out = tmp_path / "spoken.ass"
    assert build_assemblyai_ass_subtitles(
        tmp_path / "clip.mp4", 0, 25, 1080, 1920, out, caption_words=SPARSE, follow_speech=True)
    lines = _lines(out)
    assert set(lines) == {"OPEN THE GATE.", "LEFT SIDE, LEFT SIDE.", "GOT IT."}
    # The line is gone soon after its last word; nothing is on screen while nobody speaks.
    assert lines["OPEN THE GATE."] == pytest.approx((0.5, 1.2))
    assert lines["LEFT SIDE, LEFT SIDE."][0] == pytest.approx(21.4)
    assert not any(start < 20.0 and end > 2.0 for start, end in lines.values())
    # A sentence does not share its line with the next one.
    assert lines["LEFT SIDE, LEFT SIDE."][1] <= lines["GOT IT."][0] + 1e-6


def test_placed_lines_keep_their_boundaries_but_clear_during_pauses(tmp_path):
    """The studio keys a line's placement by its group of ``wordsPerLine`` words: those are not regrouped."""
    out = tmp_path / "studio.ass"
    placements = [{"font_px": 60, "x": 540, "y": 1300}, None, None]
    assert build_assemblyai_ass_subtitles(
        tmp_path / "clip.mp4", 0, 25, 1080, 1920, out, caption_words=SPARSE, follow_speech=True,
        caption_placements=placements)
    lines = _lines(out)
    assert set(lines) == {"OPEN THE GATE.", "LEFT", "SIDE, LEFT SIDE. GOT", "IT."}
    assert lines["OPEN THE GATE."][1] < 2.0
    assert lines["LEFT"][0] > 21.0


def test_a_caption_edit_on_the_task_page_follows_speech(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    source = tmp_path / "source.mp4"
    words = ", ".join(
        f'{{"text": "{word["text"]}", "start": {int(word["start"] * 1000) + 60000}, '
        f'"end": {int(word["end"] * 1000) + 60000}, "confidence": 0.99}}'
        for word in SPARSE
    )
    source.with_suffix(".transcript_cache.json").write_text(
        f'{{"version": 2, "words": [{words}], "utterances": [], "text": ""}}', encoding="utf-8")
    written = {}
    build = clip_editor.build_assemblyai_ass_subtitles

    def capture(*args, **kwargs):
        result = build(*args, **kwargs)
        written["lines"] = _lines(Path(kwargs["output_ass_path"]))
        return result

    monkeypatch.setattr(clip_editor, "_ffprobe_size", lambda _path: (1080, 1920))
    monkeypatch.setattr(clip_editor, "_ffprobe_duration", lambda _path: 25.0)
    monkeypatch.setattr(clip_editor, "_run", lambda _command: None)
    monkeypatch.setattr(clip_editor, "build_assemblyai_ass_subtitles", capture)

    # One word corrected; every word keeps the time it was spoken at.
    clip_editor.overlay_custom_captions(
        clip, tmp_path / "out", "Open the gate. Left side, left side. Gotcha it.", "bottom", [],
        transcript_video_path=source, source_ranges=[(60.0, 85.0)],
    )

    assert set(written["lines"]) == {"OPEN THE GATE.", "LEFT SIDE, LEFT SIDE.", "GOTCHA IT."}
    assert written["lines"]["OPEN THE GATE."][1] < 2.0

"""Checks on a finished clip (media.clip_checks): what they flag, and that they never cost the clip."""

import json
import logging
import shutil
import subprocess

import numpy as np
import pytest

from src.clip_source_map import clip_source_map_path, save_clip_vertical_layout
from src.media import clip_checks
from src.observability import JsonLogFormatter

ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,TikTok Sans,60,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,4,0,5,60,60,60,1
Style: Hook,TikTok Sans,80,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,4,0,8,60,60,230,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
TITLE = "Dialogue: 1,0:00:00.12,0:00:04.00,Hook,,0,0,0,,{{\\fad(160,240){position}}}{{\\c&HFFFFFF&}}Two{{\\c&HFFFFFF&}} words\\Nand more\n"


def caption(text):
    return f"Dialogue: 0,0:00:00.10,0:00:01.00,Default,,0,0,0,,{{\\an5\\pos(540,1500)\\fad(80,0)}}{text}\n"


def noise(seed=0):
    return np.random.default_rng(seed).integers(0, 255, (640, 360, 3), dtype=np.uint8)


def streaked(top, bottom):
    frame = noise()
    frame[top:bottom] = frame[top]
    return frame


def report(kind="crop", action=None):
    shots = [{"start": 0, "end": 6, "reason": "confident_subject"}, {"start": 6, "end": 8, "reason": "interaction_exceeds_crop"}]
    layout = {"kind": kind, "video_filter": "null", "mode": "vf", "width": 1920, "height": 1080, "duration": 8.0,
              "framing": {"shots": shots}}
    return {"vertical_layout": layout, **({"source_captions": action} if action else {})}


def face(eye_y):
    """A YuNet landmark row: box, score, eyes, nose, mouth corners."""
    return (130, eye_y - 40, 100, 130, 0.9, 155, eye_y, 205, eye_y, 180, eye_y + 30, 160, eye_y + 55, 200, eye_y + 55)


class Detector:
    def __init__(self, *frames):
        self.frames = list(frames)

    def detect(self, frame, landmarks=False):
        assert landmarks
        return self.frames.pop(0)


def test_streaks_are_measured_by_height():
    assert clip_checks.smear_height(streaked(540, 620)) == pytest.approx(80 / 640, abs=0.02)
    assert clip_checks.smear_height(noise()) == 0
    assert clip_checks.smear_height(np.full((640, 360, 3), 90, np.uint8)) == 0


def test_streaks_outside_the_painted_rows_do_not_count():
    frame = streaked(100, 200)
    assert clip_checks.smear_height(frame, [(0.85, 0.95)]) == 0
    assert clip_checks.smear_height(frame, [(0.15, 0.3)]) > 0.1


@pytest.mark.parametrize("kind,top,flagged", [
    ("crop", 550, True), ("crop", 260, False), ("stack", 260, True), ("stack", 100, False),
])
def test_streaks_count_where_the_painted_rows_can_be(monkeypatch, tmp_path, kind, top, flagged):
    """A stack shows the source's bottom rows at the bottom of each panel, a crop only at the bottom."""
    monkeypatch.setattr(clip_checks, "_frames", lambda *a: np.stack([streaked(top, top + 50)]))
    result = clip_checks.check_clip(tmp_path / "c.mp4", report(kind, "mask"), painted_rows=[(0.85, 0.95)])
    assert result["source_smear"]["flagged"] is flagged


def test_streaks_need_a_painted_source(monkeypatch, tmp_path):
    monkeypatch.setattr(clip_checks, "_frames", lambda *a: pytest.fail("nothing was painted: no frame is read"))
    result = clip_checks.check_clip(tmp_path / "c.mp4", report())
    assert result["flags"] == [] and "source_smear" not in result


@pytest.mark.parametrize("position,top,bottom", [
    ("", 230, 390), ("\\an8\\pos(540,1000)", 1000, 1160), ("\\an5\\pos(540,960)", 880, 1040),
    ("\\an2\\pos(540,1800)", 1640, 1800),
])
def test_title_place_is_read_from_the_ass(position, top, bottom):
    rect, start, end = clip_checks.title_rect(ASS + TITLE.format(position=position))
    assert (rect[1] * 1920, rect[3] * 1920) == pytest.approx((top, bottom))
    assert rect[0] + rect[2] == pytest.approx(1.0) and 0.3 < rect[2] - rect[0] < 0.5
    assert (start, end) == (0.12, 4.0)
    assert clip_checks.title_rect(ASS + caption("no title")) is None


@pytest.mark.parametrize("covered,flagged", [(0, False), (1, False), (2, True)])
def test_title_over_a_face_needs_more_than_a_moment(monkeypatch, tmp_path, covered, flagged):
    monkeypatch.setattr(clip_checks, "_frames", lambda *a: np.zeros((4, 640, 360, 3), np.uint8))
    under, clear = [face(100)], [face(300)]       # the title covers rows 77 to 130 of 640
    detector = Detector(*[under] * covered, *[clear] * (4 - covered))
    result = clip_checks.check_title(tmp_path / "c.mp4", ASS + TITLE.format(position=""), detector)
    assert result == {"flagged": flagged, "samples": 4, "covered_samples": covered}


def test_only_text_that_needs_shaping_or_a_fallback_font_is_probed():
    assert clip_checks.glyph_probe_ass(ASS + caption("Olá, ça va? Привет 📈")) is None
    probe, lines = clip_checks.glyph_probe_ass(ASS + caption("مرحبا") + caption("{\\c&HFF&}مرحبا") + caption("नमस्ते\\Nhi"))
    assert lines == 2 and "PlayResY: 320" in probe
    assert "\\pos(540,1500)" not in probe and "\\fad" not in probe
    assert "{\\an8\\pos(540,200)}{}नमस्ते hi" in probe


def has_ass_filter():
    if shutil.which("ffmpeg") is None:
        return False
    filters = subprocess.run(["ffmpeg", "-hide_banner", "-h", "filter=ass"], capture_output=True, text=True).stdout
    return "shaping" in filters


@pytest.mark.skipif(not has_ass_filter(), reason="ffmpeg without the ass filter")
def test_text_drawn_with_shaping_passes(monkeypatch):
    from src.media import ffmpeg

    monkeypatch.setattr(ffmpeg, "subtitles_filter_fragment", lambda path, fonts: (
        f"ass=filename={ffmpeg.ffmpeg_escape_filter_path(path)}:shaping=complex"))
    result = clip_checks.check_glyphs(ASS + caption("مرحبا بالعالم") + caption("नमस्ते दुनिया"), None)
    assert result["lines"] == 2 and result["broken_lines"] == 0


def test_a_line_drawn_unlike_its_shaped_form_is_flagged(monkeypatch):
    """The first row is drawn the same both times, the second row differs (which fonts exist is not the point)."""
    canvas = np.full((2, 2, 160, 1080), 128, np.uint8)
    canvas[:, 0, 40:90, 300:700] = 255
    canvas[0, 1, 40:90, 300:500] = 255
    canvas[1, 1, 40:90, 400:600] = 255
    monkeypatch.setattr(clip_checks.subprocess, "run",
                        lambda command, **_kwargs: subprocess.CompletedProcess(command, 0, canvas.tobytes(), b""))
    result = clip_checks.check_glyphs(ASS + caption("مرحبا") + caption("नमस्ते"), None)
    assert result == {"flagged": True, "lines": 2, "broken_lines": 1, "missing_glyphs": 0}


def test_letters_without_any_font_are_counted(monkeypatch):
    def run(command, **_kwargs):
        log = b"[ass] fontselect: failed to find any fallback with glyph 0xE123 for font: (A, 700, 0)\n" * 2
        return subprocess.CompletedProcess(command, 0, bytes([128]) * (2 * 160 * 1080), log)

    monkeypatch.setattr(clip_checks.subprocess, "run", run)
    assert clip_checks.check_glyphs(ASS + caption("مرحبا"), None) == {
        "flagged": True, "lines": 1, "broken_lines": 0, "missing_glyphs": 1}


def test_result_is_saved_with_the_framing_and_logged_without_text(monkeypatch, tmp_path, caplog):
    ass = tmp_path / "captions.ass"
    ass.write_text(ASS + caption("مرحبا secret"), encoding="utf-8")
    monkeypatch.setattr(clip_checks, "check_glyphs", lambda *a: {"flagged": True, "broken_lines": 1})
    layout = report()
    clip = tmp_path / "c.mp4"
    with caplog.at_level(logging.INFO, logger=clip_checks.__name__):
        clip_checks.check_clip(clip, layout, ass_path=ass)
    save_clip_vertical_layout(clip, layout["vertical_layout"])
    saved = json.loads(clip_source_map_path(clip).read_text())["vertical_layout"]["framing"]["checks"]
    assert saved["flags"] == ["caption_glyphs"] and saved["compromised_share"] == 0.25
    [record] = [r for r in caplog.records if r.message == "Clip checked"]
    assert record.clip_check_flags == ["caption_glyphs"] and record.clip_check_flag_count == 1
    shipped = json.loads(JsonLogFormatter().format(record))
    assert shipped["clip_check_flags"] == ["caption_glyphs"]
    assert {k for k in shipped if k.startswith("clip_check_")} == {k for k in vars(record) if k.startswith("clip_check_")}
    assert "secret" not in str(record.__dict__) and "secret" not in json.dumps(saved)


def test_a_check_that_breaks_is_logged_and_the_others_still_run(monkeypatch, tmp_path):
    def broken(*_args):
        raise subprocess.TimeoutExpired("ffmpeg", 5)

    monkeypatch.setattr(clip_checks, "_frames", broken)
    ass = tmp_path / "captions.ass"
    ass.write_text(ASS + caption("plain"), encoding="utf-8")
    result = clip_checks.check_clip(tmp_path / "missing.mp4", report(action="mask"), ass_path=ass)
    assert result["errors"] == ["source_smear"] and result["flags"] == []


def test_nothing_raises_whatever_the_report_holds(tmp_path):
    assert clip_checks.check_clip(tmp_path / "c.mp4", None) is None
    assert clip_checks.check_clip(tmp_path / "c.mp4", {"vertical_layout": "odd"}) is None

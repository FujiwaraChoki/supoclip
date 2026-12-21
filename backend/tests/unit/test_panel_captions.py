"""Two-speaker placement on the final clip clock."""
import pytest

from src.clip_source_map import generated_caption_settings
from src.editor_document import EditDocument, write_ass
from src.media import panel_captions as panels
from src.media.captions import build_assemblyai_ass_subtitles


def word(start, end, label=None, text="Hello."):
    return {"start": start, "end": end, "speaker": label, "text": text}


def evidence(second, scores):
    return [(second + i / panels.FPS, scores) for i in range(panels.FPS)]


def test_unlabelled_phrases_require_clear_sustained_motion_in_one_panel():
    words = [word(0, .5, text="one"), word(.5, 1), word(1, 2), word(2, 3), word(3, 4)]
    samples = evidence(0, [.4, .06]) + evidence(1, [.1, .5]) + evidence(2, [.45, .4])
    assert panels._assign(words, samples) == [0, 0, 1, None, None]
    assert panels._assign(words, [(0, [.8, 0])]) == [None] * len(words)


def test_identify_from_solo_speech_then_keep_both_during_overlap():
    words = [word(0, 1, "B"), word(1, 2, "A"), word(2, 3, "A"), word(2, 3, "B")]
    samples = evidence(0, [.55, .1]) + evidence(1, [.08, .5]) + evidence(2, [.8, 0])
    assert panels._assign(words, samples) == [0, 1, 1, 0]
    assert panels._assign(words, evidence(2, [.8, 0])) == [None] * 4
    assert panels._assign(words, evidence(0, [.6, 0]) + evidence(1, [.5, 0])) == [None] * 4


def test_reordered_ranges_skip_blends_and_restart_face_matching(monkeypatch, tmp_path):
    calls = []

    def samples(path, faces, source, start, duration):
        calls.append((source, start, duration))
        return evidence(start, [.1, .6] if source > 10 else [.5, .05])

    monkeypatch.setattr(panels, "_samples", samples)
    positions = panels.panel_positions(
        tmp_path / "test.mp4", [{"start": .5, "end": 3, "faces": []}],
        [word(0, .4), word(.5, 1.8), word(1.85, 1.95), word(2, 2.9), word(3, 3.6)],
        keep_ranges=[(20, 22), (5, 7)], output_offsets=[0, 1.8],
    )
    assert calls[0] == pytest.approx((20.5, .5, 1.3))
    assert calls[1] == pytest.approx((5.2, 2, 1))
    assert positions == [None, panels.PANEL_Y[1], None, panels.PANEL_Y[0], None]


def test_overlapping_ass_lines_and_studio_export_keep_distinct_positions(tmp_path):
    source = tmp_path / "test.mp4"
    output = tmp_path / "test.ass"
    words = [word(0, 1, "B", "First"), word(.2, .9, "A", "Second"), word(1, 2, text="Solo")]
    positions = panels.panel_positions(source, [{"start": 0, "end": 1, "speakers": ["B", "A"]}], words)
    report = {}
    assert build_assemblyai_ass_subtitles(
        source, 0, 2, 1080, 1920, output, caption_words=words, panel_positions=positions,
        caption_layout_report=report,
    )
    settings = generated_caption_settings(report)
    offsets = {i: offset for i, _, _, offset in settings["panel_offsets"]}
    assert set(offsets) == {0, 1}
    events = [line for line in output.read_text().splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 3
    assert "0:00:00.00,0:00:01.00" in events[0] and r"\pos(540,778)" in events[0]
    assert "0:00:00.20,0:00:00.90" in events[1] and r"\pos(540,1603)" in events[1]
    assert "SECOND" not in events[0].upper() and "FIRST" not in events[1].upper()
    draft = EditDocument.model_validate({
        "segments": [{"id": "base", "start": 0, "end": 2}],
        "captions": {"y": settings["position_y"]},
        "words": [
            {"id": str(i), "text": w["text"], "start": w["start"], "end": w["end"],
             "panelOffset": offsets.get(i, 0)} for i, w in enumerate(words)
        ],
        "captionTransforms": {'["base","2"]': {"x": .1, "y": 0, "scale": 1}},
    })
    write_ass(output, draft, 1080, 1920)
    ass = output.read_text()
    assert r"\pos(540,778)" in ass and r"\pos(540,1603)" in ass and r"\pos(648," in ass


def test_uncertain_speech_uses_seam_and_protects_existing_text(monkeypatch, tmp_path):
    monkeypatch.setattr(panels, "_samples", lambda *args: [])
    words = [word(0, 1), word(1, 2)]
    source = tmp_path / "test.mp4"
    positions = panels.panel_positions(source, [{"start": 0, "end": 1, "faces": []}], words)
    assert positions == [.5, None]
    report = {}
    assert build_assemblyai_ass_subtitles(
        source, 0, 2, 1080, 1920, tmp_path / "out.ass", caption_words=words,
        panel_positions=positions, avoid_band=(.48, .53), caption_layout_report=report,
    )
    assert "panel_offsets" not in report


def test_short_reaction_cut_does_not_move_the_last_word(tmp_path):
    assert panels.panel_positions(
        tmp_path / "test.mp4", [{"start": 1, "end": 2, "faces": []}], [word(.9, 1.2)]
    ) == [None]


def test_rendered_overlap_has_two_visible_lines_and_no_text_on_the_seam(tmp_path):
    import shutil
    import subprocess

    import numpy as np

    if not shutil.which("ffmpeg"):
        pytest.skip("requires ffmpeg")
    words = [word(0, 1, "B", "Upper"), word(.2, .9, "A", "Lower")]
    source = tmp_path / "test.mp4"
    positions = panels.panel_positions(source, [{"start": 0, "end": 1, "speakers": ["B", "A"]}], words)
    assert build_assemblyai_ass_subtitles(
        source, 0, 1, 1080, 1920, tmp_path / "test.ass", caption_words=words, panel_positions=positions,
    )
    raw = subprocess.check_output([
        "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=540x960:r=10:d=1",
        "-vf", "ass=test.ass", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ], cwd=tmp_path, timeout=20)
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 960, 540)
    assert frames[1, 750:860].max() < 30
    assert frames[5, 350:425].max() > 120 and frames[5, 750:860].max() > 120
    assert frames[5, 450:520].max() < 30

"""Motion graphics from timed words through generation, editing and export."""

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from src import motion_planner
from src.clip_source_map import load_clip_motion_graphics, save_clip_motion_graphics, save_clip_source_ranges
from src.editor_document import EditDocument, mapped_motion_graphics, render_document, write_ass
from src.media.motion_graphics import counter_text, usable_motion_graphics
from src.media.render_ranges import RenderRanges
from src.services.video_service import VideoService

COUNTER = {"id": "amount", "kind": "counter", "start": 1, "end": 3, "text": "$100,000"}
ZOOM = {"id": "zoom", "kind": "zoom", "start": 3, "end": 4, "text": ""}


def draft(cues, cuts=((0, 4),)):
    return EditDocument.model_validate({
        "segments": [{"id": str(i), "start": a, "end": b} for i, (a, b) in enumerate(cuts)],
        "motionGraphics": cues,
        "captions": {"enabled": False},
        "framing": {"aspect": "original"},
    }).validate_duration(4)


@pytest.mark.parametrize("cues", [
    [{**COUNTER, "text": " "}], [{**COUNTER, "text": "a" * 37}], [{**COUNTER, "kind": "unknown"}],
    [{**COUNTER, "end": 1.19}], [{**COUNTER, "end": float("nan")}], [{**COUNTER, "end": 4.01}],
    [COUNTER, {**ZOOM, "id": "amount"}], [COUNTER, {**ZOOM, "start": 2.9}],
])
def test_invalid_cues_rejected(cues):
    with pytest.raises(ValueError):
        draft(cues)


def test_graphics_follow_trim_repetition_reordering_and_split():
    document = draft([COUNTER, ZOOM], [(3, 4), (1, 1.5), (1.5, 3), (0, 1.1), (2, 3)])
    mapped = mapped_motion_graphics(document)
    assert [cue["id"] for cue in mapped] == ["zoom", "amount", "amount"]
    assert [cue["start"] for cue in mapped] == pytest.approx([0, 1, 4.1])
    assert [cue["end"] for cue in mapped] == pytest.approx([1, 3, 5.1])
    assert document.motionGraphics[0].model_dump() == COUNTER


def test_sidecar_survives_source_mapping_and_filters_bad_cues(tmp_path):
    path = tmp_path / "clip.mp4"
    assert load_clip_motion_graphics(path) == []
    save_clip_motion_graphics(path, [COUNTER, {}, COUNTER, ZOOM])
    save_clip_source_ranges(path, [(5, 9)])
    assert load_clip_motion_graphics(path) == [COUNTER, ZOOM]
    assert usable_motion_graphics([COUNTER, ZOOM], 3.1) == [COUNTER]
    assert usable_motion_graphics([COUNTER], 2.8) == [{**COUNTER, "end": 2.8}]


def test_counter_keeps_affixes_and_leaves_ambiguous_numbers_intact():
    assert counter_text("$100,000", 0.5) == "$87,500"
    assert counter_text("+40%", 0.5) == "+35%"
    assert counter_text("3.5M", 0.5) == "3.5M"
    assert counter_text("2 of 3", 0.5) == "2 of 3"
    assert counter_text("€40,500", 1) == "€40,500"


@pytest.mark.parametrize("kind", ["list", "trend", "callout", "counter"])
def test_non_caption_graphics_use_vectors_and_escape_transcript(tmp_path, kind):
    path = tmp_path / "draft.ass"
    write_ass(path, draft([{**COUNTER, "kind": kind, "text": "Hi{\\fs300}\nDialogue: hello"}]), 1080, 1920)
    text = path.read_text()
    assert r"\p1" in text and ",Motion,," in text
    assert r"{\fs300}" not in text and "\nDialogue: hello" not in text
    assert ",Default,," not in text


async def test_generation_reuses_timed_cues_or_matches_cleaned_audio(tmp_path, monkeypatch):
    path = tmp_path / "source.mp4"
    path.with_suffix(".transcript_cache.json").write_text(json.dumps({
        "words": [{"start": 10100, "end": 10500, "text": "amount"}]
    }))
    planner = AsyncMock(return_value=[COUNTER])
    monkeypatch.setattr(motion_planner, "plan_motion_graphics", planner)
    ranges = RenderRanges([(0, 5), (10, 12)], "", [0, 4.8])
    assert await VideoService.plan_graphics(path, {}, ranges) == []
    segment = {"motion_graphics": True, "hook_title": "Opening"}
    assert await VideoService.plan_graphics(path, dict(segment, motion_cues=[ZOOM]), ranges) == [ZOOM]
    planner.assert_not_awaited()
    assert await VideoService.plan_graphics(path, segment, ranges) == [COUNTER]
    assert planner.call_args.args[0][0]["start"] == pytest.approx(4.9)
    assert planner.call_args.args[1] == pytest.approx(6.8)
    assert planner.call_args.kwargs["hook_end"] == 4


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
async def test_vertical_generation_on_model_timeout_keeps_captions_and_chart(tmp_path, monkeypatch):
    path = tmp_path / "talk.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=180x320:r=25:d=4",
        "-c:v", "libx264", str(path),
    ], check=True)
    path.with_suffix(".transcript_cache.json").write_text(json.dumps({
        "words": [
            {"text": text, "start": start, "end": start + 400}
            for text, start in zip(["Sales", "grew", "240%."], [600, 1000, 1400])
        ],
    }))
    model = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(motion_planner, "_choose", model)
    segment = {"start_time": "00:00", "end_time": "00:04", "keep_ranges": [(0, 4)], "motion_graphics": True}
    result = await VideoService.create_single_clip(
        path, segment, 0, tmp_path, output_format="vertical_fit", add_subtitles=True, max_short_side=270,
    )
    model.assert_awaited_once()
    assert result
    generated = Path(result["path"])
    [cue] = load_clip_motion_graphics(generated)
    assert (cue["kind"], cue["text"], cue["start"]) == ("trend", "240%", 1.4)
    cap = cv2.VideoCapture(str(generated))
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, 1700)
        success, image = cap.read()
        assert success and image.shape[:2] == (480, 270)
        # The mint bars sit above the white or highlighted captions.
        b, g, r = cv2.split(image[255:320])
        assert np.count_nonzero((g > 160) & (b > 125) & (r < 155)) > 10
        assert np.count_nonzero(image[330:] > 160) > 30
    finally:
        cap.release()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
async def test_render_generated_and_edited_motion_without_captions(tmp_path, monkeypatch):
    path = tmp_path / "clean.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        "color=c=black:s=320x240:r=24:d=4,drawbox=x=38:y=0:w=6:h=240:c=white:t=fill",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=4", "-c:v", "libx264", "-c:a", "aac", str(path),
    ], check=True)
    monkeypatch.setattr(motion_planner, "plan_motion_graphics", AsyncMock(return_value=[COUNTER, ZOOM]))
    segment = {"start_time": "00:00", "end_time": "00:04", "motion_graphics": True}
    result = await VideoService.create_single_clip(
        path, segment, 0, tmp_path, output_format="original", add_subtitles=False,
    )
    assert result
    generated = Path(result["path"])
    assert load_clip_motion_graphics(generated) == [COUNTER, ZOOM]
    render_document(tmp_path, "test", draft([COUNTER, ZOOM]), "tiktok")
    for output in (generated, tmp_path / "export-test.mp4"):
        cap = cv2.VideoCapture(str(output))
        try:
            duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / cap.get(cv2.CAP_PROP_FPS)
            assert duration == pytest.approx(4, abs=0.08)
            def frame(t):
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                success, image = cap.read()
                assert success
                return image
            before, during, zoom = frame(0.5), frame(2), frame(3.5)
            assert before[:, 80:240].max() < 20
            assert np.count_nonzero(during[:, 80:240, 1] > 150) > 100
            assert zoom[:, 80:240].max() < 20
            assert np.argmax(zoom[50, :, 1]) < np.argmax(before[50, :, 1]) - 4
        finally:
            cap.release()


def test_motion_text_respects_bleep_spans_before_time_warp(tmp_path):
    path = tmp_path / "draft.ass"
    document = draft([{**COUNTER, "kind": "callout", "text": "Hidden"}])
    write_ass(path, document, 1080, 1920, censor_spans=[(1.1, 1.3)], time_map=lambda t: t + 2)
    events = [line for line in path.read_text().splitlines() if line.startswith("Dialogue:")]
    assert events and all("Hidden" not in line for line in events)
    assert any("H*****" in line and "0:00:03." in line for line in events)

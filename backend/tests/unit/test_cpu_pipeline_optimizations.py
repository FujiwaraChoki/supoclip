"""Unit tests for CPU clip-generation performance and quality optimizations."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from src import ai
from src.config import Config
from src.media import (
    common,
    ffmpeg,
    gaming_layout,
    interview_layout,
    motion_crop,
    reframing,
    speaker_framing,
    transcription,
)
from src.media.source_limits import VideoGeometry
from src.services.editor_service import layout_filter_has_zoompan


def test_quality_preserving_default_x264_settings():
    assert common.FINAL_VIDEO_PRESET == "superfast"
    assert common.FINAL_VIDEO_CRF == 21
    assert "deblock=0" not in common.FINAL_X264_PARAMS
    assert "aq-mode=0" not in common.FINAL_X264_PARAMS
    assert "scenecut=40" in common.FINAL_X264_PARAMS


def test_motion_crop_uses_2x_bicubic_supersampling():
    expr = "if(gte(t\\,1.0)\\,200\\,100)"
    chain = motion_crop.precision_crop(1920, 1080, 608, 1080, expr)
    # 1080 / 608 -> ceil = 2 (not 4x)
    assert "scale=1220:1080:flags=bicubic,format=yuv444p" in chain
    assert "flags=lanczos" not in chain


def test_kenburns_uses_multithreaded_scale_crop_and_is_detected_by_editor():
    frag = reframing.kenburns_zoom_fragment(10.0)
    assert frag is not None
    assert "zoompan" not in frag
    assert "eval=frame" in frag
    assert "crop=1080:1920:" in frag
    assert layout_filter_has_zoompan({"vertical_plan": (f"crop=608:1080:656:0,{frag}", "vf")}) is True


def test_kenburns_direct_cap_scales_natively_for_720p(tmp_path):
    commands = []

    def fake_run(cmd, timeout=900):
        commands.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    kb = f"crop=608:1080:656:0,{reframing.kenburns_zoom_fragment(10.0)}"
    with (
        patch.object(reframing, "ffprobe_video_size", return_value=(1920, 1080)),
        patch.object(reframing, "ffprobe_has_audio", return_value=True),
        patch.object(reframing, "run_ffmpeg_command", side_effect=fake_run),
    ):
        ok, _, _ = reframing.render_reframed_clip_ffmpeg(
            tmp_path / "in.mp4",
            tmp_path / "out.mp4",
            "vertical",
            vertical_plan=(kb, "vf"),
            max_short_side=720,
        )
    assert ok is True
    vf = commands[0][commands[0].index("-vf") + 1]
    assert "trunc(720*(" in vf and "trunc(1280*(" in vf
    assert "crop=720:1280:" in vf
    assert "crop=1080:1920:" not in vf


def test_per_clip_hdr_tonemap_applies_to_hdr_sources(tmp_path):
    src = tmp_path / "hdr.mp4"
    src.write_bytes(b"hdr")
    commands = []

    def fake_run(cmd, timeout=900):
        commands.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    hdr_geo = VideoGeometry(3840, 2160, 60.0, 0, color_transfer="smpte2084", pix_fmt="yuv420p10le")
    with (
        patch.object(reframing, "ffprobe_video_size", return_value=(3840, 2160)),
        patch.object(reframing, "ffprobe_has_audio", return_value=True),
        patch.object(reframing, "probe_video_geometry", return_value=hdr_geo),
        patch.object(reframing, "run_ffmpeg_command", side_effect=fake_run),
    ):
        ok, _, _ = reframing.render_reframed_clip_ffmpeg(
            src,
            tmp_path / "out.mp4",
            "vertical",
            vertical_plan=("crop=1216:2160:1312:0,scale=1080:1920:flags=lanczos,setsar=1", "vf"),
        )
    assert ok is True
    cmd = commands[0]
    vf = cmd[cmd.index("-vf") + 1]
    assert "tonemap=tonemap=hable:desat=0" in vf
    assert "-color_trc" in cmd and "bt709" in cmd


def test_gaming_fast_reject_skips_face_detection_when_no_persistent_edges():
    h, w = 54, 96
    ev = gaming_layout.FrameEvidence(
        persist=np.zeros((h, w), np.float32),
        persist_v=np.zeros((h, w), np.float32),
        persist_h=np.zeros((h, w), np.float32),
        change=np.full((h, w), 0.1, np.float32),
        edges=np.zeros((20, h, w), bool),
        times=[i * 0.5 for i in range(20)],
        centre_line=np.zeros(20, np.float32),
    )
    assert gaming_layout._can_skip_face_detection(ev, 10.0) is True


def test_gaming_slice_subranges_maps_multi_range_windows():
    sub, offsets = gaming_layout._slice_subranges(
        2.0,
        4.0,
        keep_ranges=[(10.0, 14.0), (20.0, 26.0)],
        output_offsets=[0.0, 4.0],
    )
    assert sub == [(12.0, 14.0), (20.0, 22.0)]
    assert offsets == [0.0, 2.0]


def test_speaker_framing_skips_decode_when_primary_faces_have_no_wide_shots(tmp_path, monkeypatch):
    def fail_decode(*_a, **_kw):
        raise AssertionError("should not decode when primary face_samples show no wide shots")

    monkeypatch.setattr(speaker_framing, "analyze_speaker_motion", fail_decode)
    samples = [(t * 0.5, [(400.0, 100.0, 200.0, 220.0)]) for t in range(12)]
    turns = [
        {"speaker": "A", "start": 0.0, "end": 3.0},
        {"speaker": "B", "start": 3.0, "end": 6.0},
    ]
    words = [
        {"word": "hi", "start": 0.0, "end": 1.0, "speaker": "A"},
        {"word": "hey", "start": 3.0, "end": 4.0, "speaker": "B"},
    ]
    plan = speaker_framing.build_speaker_filter_plan(
        tmp_path / "in.mp4",
        1920,
        1080,
        608,
        1080,
        6.0,
        turns,
        words,
        face_samples=samples,
        scene_cuts=[],
    )
    assert plan is None


def test_interview_tripod_two_shot_skips_dense_sampling():
    left = (300.0, 200.0, 180.0, 220.0)
    right = (1400.0, 210.0, 180.0, 220.0)
    times = [i / 3.0 for i in range(18)]
    sub = [(t, [left, right]) for t in times]
    seg = interview_layout.Segment(
        0.0,
        6.0,
        kind="pair",
        reason="two_people",
        people=[left, right],
        tracks=[{t: left for t in times}, {t: right for t in times}],
        times=times,
    )
    ev = [SimpleNamespace(camera_motion=0.0005) for _ in times]
    assert interview_layout._pair_needs_dense_sampling(seg, sub, 1920, 1080, ev) is False


def test_transcription_stream_copies_aac_without_reencoding(tmp_path, monkeypatch):
    src = tmp_path / "lecture.mp4"
    src.write_bytes(b"video")
    commands = []

    def fake_ffmpeg(cmd, timeout=900):
        commands.append(cmd)
        Path(cmd[-1]).write_bytes(b"aac-audio")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _p: 0)
    monkeypatch.setattr(transcription, "_probe_audio_codec", lambda _p, _idx: "aac")
    monkeypatch.setattr(transcription, "run_ffmpeg_command", fake_ffmpeg)

    out = transcription._prepare_audio_for_transcription(src)
    assert out.suffix == ".m4a"
    assert out.exists()
    assert "-c:a" in commands[0] and "copy" in commands[0]


def test_compact_transcript_segment_hydrates_grounded_text():
    transcript = "[00:00 - 00:10] Opening setup line here.\n[00:10 - 00:25] Big payoff conclusion lands cleanly."
    lines = ai._parse_transcript_lines(transcript)
    spans = ai._parse_transcript_spans(transcript)
    compact = ai.CompactTranscriptSegment(
        start_time="00:00",
        end_time="00:25",
        relevance_score=0.92,
        reasoning="Strong setup and payoff.",
        virality=ai.CompactViralityAnalysis(
            hook_score=22,
            engagement_score=21,
            value_score=20,
            shareability_score=20,
            total_score=83,
            hook_type="story",
        ),
        hook_title="The opening setup lands",
    )
    validated = ai._validate_segments([compact], lines, spans, "auto")
    assert len(validated) == 1
    assert isinstance(validated[0], ai.TranscriptSegment)
    assert "Opening setup line here." in validated[0].text
    assert "Big payoff conclusion lands cleanly." in validated[0].text


def test_config_fast_llm_does_not_shadow_runtime_llm_override(monkeypatch):
    monkeypatch.delenv("FAST_LLM", raising=False)
    monkeypatch.setenv("LLM", "openai:gpt-5.2")
    cfg = Config()
    assert cfg.fast_llm is None
    assert cfg.openrouter_fast_reasoning == "none"
    cfg.llm = "ollama:llama3"
    assert (cfg.fast_llm or cfg.llm) == "ollama:llama3"


def test_openrouter_model_enables_instruction_cache_and_fast_reasoning():
    cfg = SimpleNamespace(
        llm="openrouter:anthropic/claude-sonnet-5.5",
        openrouter_api_key="test-openrouter-key",
        openrouter_fallback_model="openai/gpt-6-luna",
    )
    fast_model = ai._build_transcript_model(cfg, reasoning_effort="none")
    assert fast_model.settings["openrouter_cache_instructions"] is True
    assert fast_model.settings["openrouter_reasoning"] == {"effort": "none", "exclude": True}

    rerank_model = ai._build_transcript_model(cfg)
    assert rerank_model.settings["openrouter_cache_instructions"] is True
    assert rerank_model.settings["openrouter_reasoning"] == {"effort": "low"}

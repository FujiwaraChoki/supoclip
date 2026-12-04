"""Unit tests for the unified framing ONNX inference module and pipeline hooks."""

from __future__ import annotations

import numpy as np
import pytest

from src.media.framing_model import (
    DETECTOR_CLASSES,
    FRAMING_CLASSES,
    OBSTRUCTION_BINS,
    SCENE_CLASSES,
    DetectedRegion,
    FrameAnalysis,
    choose_safe_overlay_y,
    framing_model_enabled,
)
from src.media.scene_context import (
    SceneEvidence,
    build_context_layout_plan,
    content_reason,
    fill_x,
)


def test_framing_model_env_toggle(monkeypatch):
    monkeypatch.delenv("FRAMING_MODEL", raising=False)
    assert framing_model_enabled() is True
    for off_val in ("off", "0", "false", "disabled", "NO"):
        monkeypatch.setenv("FRAMING_MODEL", off_val)
        assert framing_model_enabled() is False
    monkeypatch.setenv("FRAMING_MODEL", "auto")
    assert framing_model_enabled() is True


def test_choose_safe_overlay_y_keeps_default_when_clear():
    clear = tuple(0.1 for _ in range(OBSTRUCTION_BINS))
    assert choose_safe_overlay_y([clear, clear], [0.14, 0.15], kind="hook", default_y=0.14) is None
    assert choose_safe_overlay_y([clear, clear], [0.78, 0.79], kind="caption", default_y=0.78) is None


def test_choose_safe_overlay_y_shifts_clear_of_face_or_text():
    # Top band (bins 1..3, y=0.06..0.25) heavily obstructed (e.g., high head or burned-in banner)
    top_blocked = tuple(0.92 if 1 <= i <= 3 else 0.08 for i in range(OBSTRUCTION_BINS))
    shifted_hook = choose_safe_overlay_y([top_blocked] * 4, [0.28] * 4, kind="hook", default_y=0.14)
    assert shifted_hook is not None
    assert shifted_hook > 0.23

    # Bottom caption band (bins 11..13, y=0.69..0.88) obstructed by burned-in subtitles
    bot_blocked = tuple(0.95 if 11 <= i <= 13 else 0.05 for i in range(OBSTRUCTION_BINS))
    shifted_cap = choose_safe_overlay_y([bot_blocked] * 4, [0.65] * 4, kind="caption", default_y=0.78)
    assert shifted_cap is not None
    assert shifted_cap < 0.70


def test_fill_x_uses_learned_subject_and_focus_on_cover_shots():
    # Faceless B-roll shot where Canny edge detail is centered at 0.50,
    # but the learned framing model spots the foreground action/product on the right (0.76).
    shot = [
        SceneEvidence(time=t * 0.33, face_count=0, face_area=0.0, detail_left=0.1, detail_right=0.9,
                      model_scene="broll_action", model_focus_x=0.76, model_subject_x=0.78)
        for t in range(6)
    ]
    assert fill_x(shot) == pytest.approx(0.78, abs=0.01)


def test_fill_x_prefers_primary_subject_over_tiny_background_extra():
    # Background extra face detected at x=0.15 with tiny area (0.004), while primary_subject is at x=0.68
    shot = [
        SceneEvidence(time=t * 0.33, face_count=1, face_area=0.004, face_center=0.15,
                      model_scene="multi_person", model_subject_x=0.68, model_focus_x=0.66)
        for t in range(6)
    ]
    assert fill_x(shot) == pytest.approx(0.68, abs=0.01)


def test_content_reason_respects_high_confidence_model_fit_without_ocr():
    # Non-Latin slide or diagram where heuristic text shapes didn't fire, but framing model predicts fit
    shot = [
        SceneEvidence(
            time=t * 0.33,
            face_count=0,
            face_area=0.0,
            text_block_lines=0,
            text_rows=0,
            cut_text_lines=0,
            model_scene="content_fit",
            model_framing="fit",
            model_fit_prob=0.91,
            model_content_span=(0.08, 0.92),
        )
        for t in range(9)
    ]
    protected = []
    reason = content_reason(shot, "no_reliable_close_subject", 0.0, 3.0, 0.5, 0.316, None, set(), protected)
    assert reason == "model_content"
    assert protected == pytest.approx([0.08, 0.92], abs=1e-4)

    plan = build_context_layout_plan(shot, [], 3.0, 0.316, None)
    assert len(plan) == 1
    assert plan[0]["kind"] == "fit"
    assert plan[0]["reason"] == "model_content"


def test_content_reason_prevents_false_fit_on_live_footage_with_posters():
    # Talking head in front of posters/bookshelves: heuristic text shapes fired,
    # but learned model is >95% confident it's live talking_head footage (fit_prob=0.03).
    shot = [
        SceneEvidence(
            time=t * 0.33,
            face_count=1,
            face_area=0.04,
            face_center=0.5,
            motion=0.002,
            camera_motion=0.0,
            text_block_lines=4,
            text_rows=6,
            cut_text_lines=2,
            model_scene="talking_head",
            model_framing="face",
            model_fit_prob=0.03,
        )
        for t in range(9)
    ]
    reason = content_reason(shot, "text_cut_by_crop", 0.0, 3.0, 0.5, 0.316, None, set(), [])
    assert reason is None
    plan = build_context_layout_plan(shot, [], 3.0, 0.316, None)
    assert plan[0]["kind"] == "face"


def test_detected_region_geometry_and_schema_sizes():
    r = DetectedRegion(label="facecam", score=0.88, x1=0.70, y1=0.60, x2=0.95, y2=0.90)
    assert r.width == pytest.approx(0.25)
    assert r.height == pytest.approx(0.30)
    assert r.cx == pytest.approx(0.825)
    assert r.cy == pytest.approx(0.75)
    assert len(SCENE_CLASSES) == 6
    assert len(FRAMING_CLASSES) == 3
    assert len(DETECTOR_CLASSES) == 6
    fa = FrameAnalysis(
        scene="gameplay",
        scene_probs={"gameplay": 0.9},
        framing="cover",
        framing_probs={"cover": 0.85, "fit": 0.05},
        focus_x=0.5,
        safe_hook_y=0.14,
        safe_caption_y=0.78,
        y_obstruction=tuple(0.0 for _ in range(OBSTRUCTION_BINS)),
        boxes=(r,),
    )
    assert fa.fit_prob == pytest.approx(0.05)
    assert len(fa.boxes_of("facecam")) == 1
    assert len(fa.boxes_of("hud_element")) == 0


def test_bundled_onnx_models_load_and_infer_cleanly():
    from src.media.framing_model import DETECTOR_MODEL_PATH, SCENE_MODEL_PATH, open_framing_model

    assert SCENE_MODEL_PATH.is_file(), "Expected bundled framing_scene_v1.onnx"
    assert DETECTOR_MODEL_PATH.is_file(), "Expected bundled framing_detector_v1.onnx"
    analyzer = open_framing_model()
    assert analyzer is not None
    assert analyzer.has_scene is True
    assert analyzer.has_detector is True

    frame = np.full((270, 480, 3), 120, dtype=np.uint8)
    result = analyzer.analyze_frame(frame, run_detector=True)
    assert result.scene in SCENE_CLASSES
    assert result.framing in FRAMING_CLASSES
    assert sum(result.scene_probs.values()) == pytest.approx(1.0, abs=1e-4)
    assert sum(result.framing_probs.values()) == pytest.approx(1.0, abs=1e-4)
    assert 0.0 <= result.focus_x <= 1.0
    assert 0.0 <= result.safe_hook_y <= 1.0
    assert 0.0 <= result.safe_caption_y <= 1.0
    assert len(result.y_obstruction) == OBSTRUCTION_BINS
    assert all(0.0 <= v <= 1.0 for v in result.y_obstruction)


"""Exercise vertical layout decisions on synthetic gameplay and title cards."""

from dataclasses import replace
import shutil
import subprocess

import cv2
import numpy as np
import pytest

from src.media import reframing
from src.media.reframing import build_full_frame_filter, plan_fit_windows
from src.media.scene_context import ContextAnalyzer, SceneEvidence, build_context_layout_plan


def _title_frame(text="RESULT", *, light=False, center=(240, 135), size=1.4):
    bg, fg = (230, 12) if light else (30, 243)
    image = np.full((270, 480, 3), bg, np.uint8)
    font = cv2.FONT_HERSHEY_DUPLEX
    (w, h), _ = cv2.getTextSize(text, font, size, 3)
    x, y = center
    cv2.putText(image, text, (x - w // 2, y + h // 2), font, size, (fg,) * 3, 3, cv2.LINE_AA)
    return image


@pytest.mark.parametrize("light", [True, False])
def test_result_is_readable_over_changing_footage_and_through_a_fade(light):
    analyzer = ContextAnalyzer()
    samples = [SceneEvidence(i / 3, motion=.08) for i in range(30)]
    for i in range(12):
        image = _title_frame(light=light)
        # Details at both edges of the moving picture normally prevent a zoom.
        cv2.circle(image, (14, 25 + 3 * i), 10, (120,) * 3, -1)
        cv2.circle(image, (460, 40 + 3 * i), 10, (120,) * 3, -1)
        samples.append(analyzer.measure(image, [], 10 + i / 3))
    samples += [SceneEvidence(14 + i / 3, near_black=True) for i in range(3)]
    plan = build_context_layout_plan(samples, [10.0, 14.0], 15, 606 / 1920)
    before, result = plan
    assert before["kind"] == "cover"
    assert before["end"] == result["start"] == pytest.approx(10 - 1 / 6)
    assert result["reason"] == "closing_title"
    assert not result["on_black"]
    [(start, end, width, x)] = plan_fit_windows(plan, samples, 1920, 1080)
    assert start == result["start"] and end == 15
    left, right = samples[30].title_span
    assert .75 < (right - left) * 1920 / width < .85
    assert x < left * 1920 < right * 1920 < x + width


def test_title_graphic_on_black_keeps_its_full_width_as_it_expands():
    analyzer = ContextAnalyzer()
    samples = []
    for i in range(12):
        frame = np.zeros((270, 480, 3), np.uint8)
        cv2.rectangle(frame, (130 - i, 40), (350 + i, 220), (145, 78, 90), 5)
        samples.append(analyzer.measure(frame, [], i / 3))
    plan = build_context_layout_plan(samples, [], 4, 606 / 1920)
    assert plan[0]["reason"] == "closing_title"
    assert plan[0]["on_black"]
    [(_, _, width, x)] = plan_fit_windows(plan, samples, 1920, 1080)
    assert x < 116 * 4 and x + width > 364 * 4


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
def test_background_darkens_without_dimming_foreground_or_earlier_footage():
    graph = build_full_frame_filter(fit_windows=[(0, 2, 200, 60)], black_from=1.0)
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=320x180:r=3:d=2",
        "-filter_complex", graph + ";[vout]scale=108:192[small]", "-map", "[small]",
        "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ], capture_output=True, check=True, timeout=30)
    frames = np.frombuffer(result.stdout, np.uint8).reshape(-1, 192, 108)
    assert frames[0, 5, 54] > 240
    assert frames[-1, 5, 54] < 15
    assert np.all(frames[:, 96, 54] > 240)


@pytest.mark.parametrize("image, boxes", [
    (_title_frame(center=(240, 245)), []),
    (_title_frame(center=(110, 135)), []),
    (_title_frame(size=.5), []),
    (_title_frame(), [(130, 12, 62, 62)]),
])
def test_captions_peripheral_text_and_people_do_not_trigger_a_result_crop(image, boxes):
    assert ContextAnalyzer().measure(image, boxes, 0).title_span is None


def test_short_or_changing_words_and_subsequent_content_keep_the_existing_plan():
    base = [SceneEvidence(i / 3) for i in range(15)]
    title = [replace(frame, title_span=(.30, .70)) for frame in base]
    changing = [replace(frame, title_span=(.19, .81)) if i % 2 else frame for i, frame in enumerate(title)]
    for samples in (base[:-2] + title[-2:], changing, title[:-1] + base[-1:]):
        plan = build_context_layout_plan(samples, [], 5, .316)
        assert all(shot["reason"] != "closing_title" for shot in plan)


def _action_and_title():
    # Mid-action pauses occupy more than half the opening shot. Treating
    # them as a still would make the entire sequence a wide composition.
    samples = [SceneEvidence(i / 3, motion=.14 if i % 3 == 0 else 0) for i in range(33)]
    samples += [SceneEvidence(i / 3, motion=.08) for i in range(33, 66)]
    samples += [SceneEvidence(i / 3, title_span=(.3125, .6875)) for i in range(66, 81)]
    return samples


def test_automatic_vertical_render_preserves_intermittent_action_and_result(monkeypatch, tmp_path):
    samples = _action_and_title()
    monkeypatch.setattr(
        reframing, "analyze_vertical_clip",
        lambda path, clip_start, clip_duration: ([], [11, 22, 26], [], samples),
    )
    report = {}
    graph, mode, _ = reframing.build_vertical_filter_plan(
        tmp_path / "video.mp4", 1920, 1080, clip_start=30, clip_duration=27, report=report,
    )
    assert mode == "complex" and report["kind"] == "compositor"
    assert "crop=606:ih" in graph and "crop=900:ih" in graph
    assert "21.833" in graph


def test_one_transition_on_a_still_keeps_context_but_does_not_shrink_the_result():
    samples = [SceneEvidence(i / 3, motion=.2 if i == 5 else 0) for i in range(33)]
    samples += _action_and_title()[33:]
    context, title = build_context_layout_plan(samples, [11, 22, 26], 27, .316)
    assert context["reason"] == "stable_context"
    assert context["end"] == title["start"] == 22
    assert title["reason"] == "closing_title"


def test_a_pan_then_moving_subject_is_one_live_shot_unless_a_text_block_is_present():
    frames = [
        SceneEvidence(i / 3, camera_motion=.01 if 0 < i < 4 else 0, motion=.12 if i == 6 else 0)
        for i in range(7)
    ]
    assert build_context_layout_plan(frames, [], 2.3, .316)[0]["kind"] == "cover"
    same_frames = [replace(s, motion=.12 if s.camera_motion else 0) for s in frames]
    assert build_context_layout_plan(same_frames, [], 2.3, .316)[0]["kind"] == "fit"
    slides = [replace(s, text_block_lines=3) for s in frames]
    assert build_context_layout_plan(slides, [], 2.3, .316)[0]["kind"] == "fit"


@pytest.mark.parametrize("text_samples,expected", [
    ({0, 2, 4}, "face"),
    ({0, 1, 2}, "fit"),
])
def test_handheld_presenter_keeps_repeated_text_but_ignores_fleeting_texture(text_samples, expected):
    frames = [
        SceneEvidence(i / 3, face_area=.05, face_count=1, face_span=.18,
                      camera_motion=.01, cut_text_lines=2 if i in text_samples else 0)
        for i in range(9)
    ]
    assert build_context_layout_plan(frames, [], 3, .316)[0]["kind"] == expected
    aligned = [replace(s, text_block_lines=s.cut_text_lines) for s in frames]
    assert build_context_layout_plan(aligned, [], 3, .316)[0]["kind"] == "fit"


def test_a_single_spurious_screen_detection_in_an_opening_closeup_does_not_force_a_fit():
    frames = [SceneEvidence(i / 3, face_area=.035, face_count=1, face_span=.18,
                            camera_motion=.01, text_rows=4 if i == 0 else 0) for i in range(3)]
    assert build_context_layout_plan(frames, [], 1, .316)[0]["kind"] == "face"
    webcam = [replace(s, face_center=.9, face_area=.05) for s in frames]
    assert build_context_layout_plan(webcam, [], 1, .316)[0]["kind"] == "fit"

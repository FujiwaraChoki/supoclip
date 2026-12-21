"""Synthetic studio, presenter and screen geometry."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from src.media import reframing
from src.media.presenter_layout import find_display, presentations
from src.media.scene_context import SceneEvidence, build_context_layout_plan


def _studio():
    evidence = [SceneEvidence(i / 3, face_count=1, face_area=.007, face_center=.23, motion=.03,
                              display=(.41, .16, .52, .59)) for i in range(21)]
    faces = [(s.time, [(202, 140, 48, 68)]) for s in evidence]
    track = [(s.time, 226, s.face_area) for s in evidence]
    return track, [], faces, evidence


def test_only_a_separate_detailed_board_is_eligible():
    edges = np.zeros((270, 480), np.uint8)
    cv2.rectangle(edges, (200, 40), (450, 185), 255, 1)
    assert find_display(edges, .23) is None
    for y in (65, 100, 135):
        cv2.line(edges, (230, y), (410, y), 255)
    assert find_display(edges, .23) == pytest.approx((.417, .148, .523, .541), abs=.003)
    assert find_display(edges, .69) is None
    assert find_display(cv2.flip(edges, 1), .77) is not None


def test_never_join_short_glimpses_across_cuts_or_ignore_a_second_person():
    _, _, faces, evidence = _studio()
    assert not presentations(evidence, faces, [2, 4, 6], 7, 960, 540)
    assert not presentations(evidence, faces[::3], [], 7, 960, 540)
    assert not presentations(evidence, [(t, boxes * 2) for t, boxes in faces], [], 7, 960, 540)


def test_screen_and_face_share_the_frame_only_while_board_is_visible():
    analyzed = _studio()
    evidence = analyzed[-1]
    evidence[15:] = [replace(s, display=None) for s in evidence[15:]]
    with patch.object(reframing, "analyze_vertical_clip", return_value=analyzed):
        desc = reframing.describe_vertical_layout(Path("studio.mp4"), 960, 540, clip_duration=7)
    graph = desc["video_filter"]
    assert desc["mode"] == "complex" and desc["kind"] == "presentation"
    assert graph.count("[0:v]") == 1 and graph.endswith("[vout]")
    assert "vstack" in graph and "scale=1080:840" in graph and "scale=1080:1080" in graph
    assert "lt(t,4.997)" in graph
    assert desc["hook_center_y"] == pytest.approx(.49)
    assert desc["caption_y"] > .8


def test_pan_follows_subject_without_chasing_an_outlier():
    _, _, _, evidence = _studio()
    pan = [replace(s, face_center=.25 + .015*i, display=None) for i, s in enumerate(evidence)]
    assert build_context_layout_plan(pan, [], 7, .316)[0]["kind"] == "face"
    evidence[12] = replace(evidence[12], face_center=.75)
    assert build_context_layout_plan(evidence, [], 7, .316)[0]["kind"] == "cover"


@pytest.mark.parametrize("y,expected", [(30, .60), (170, None), (80, None)])
def test_generic_crop_title_needs_crowded_headroom_and_room_below_chin(y, expected):
    track, cuts, _, evidence = _studio()
    faces = [(s.time, [(420, y, 140, 200)]) for s in evidence]
    samples = [replace(s, display=None, face_area=.05, face_center=.51) for s in evidence]
    with patch.object(reframing, "analyze_vertical_clip", return_value=(track, cuts, faces, samples)):
        desc = reframing.describe_vertical_layout(Path("solo.mp4"), 960, 540, clip_duration=7)
    assert desc.get("hook_center_y") == expected


def test_distant_speaker_needs_consistent_support_across_the_wide_shot():
    samples = [SceneEvidence(i / 3, motion=.01, distant_center=.35 if i % 3 == 0 else None)
               for i in range(18)]
    assert build_context_layout_plan(samples, [], 6, .316)[0]["x"] == pytest.approx(.35)
    samples[9] = replace(samples[9], distant_center=.7)
    assert build_context_layout_plan(samples, [], 6, .316)[0]["x"] == pytest.approx(.5)


def test_distant_speaker_and_unsteady_board_keep_the_wide_shot():
    _, _, _, samples = _studio()
    samples = [replace(s, face_area=.0025, display=s.display if i < 3 else None) for i, s in enumerate(samples)]
    assert build_context_layout_plan(samples, [], 7, .316)[0]["reason"] == "wide_presentation"


def test_distant_board_widens_only_its_own_shot():
    from unittest.mock import Mock

    from src.media.presenter_layout import distant_subject

    frame = np.zeros((270, 480, 3), np.uint8)
    frame[70:215, 211:453] = (145, 80, 31)
    box = (277, 165, 13, 17, .84)
    center, board = distant_subject(frame, Mock(detect=Mock(return_value=[box])))
    assert .28 < center < .31 and board is not None
    assert distant_subject(frame, Mock(detect=Mock(return_value=[box, box]))) == (None, None)
    close = [SceneEvidence(i / 3, face_count=1, face_area=.05) for i in range(15)]
    wide = [SceneEvidence(i / 3, motion=.025, distant_center=center, display=board) for i in range(15, 45)]
    plan = build_context_layout_plan(close + wide, [5.], 15, .316)
    assert [s["kind"] for s in plan] == ["face", "fit"]
    assert plan[-1]["reason"] == "wide_presentation"
    assert not presentations(close + wide, [], [5.], 15, 960, 540)


def test_ultrawide_display_cannot_be_stretched_to_fill_the_upper_panel():
    _, cuts, faces, evidence = _studio()
    assert not presentations(evidence, faces, cuts, 7, 1920, 540)


def test_a_single_stray_detection_after_a_slide_does_not_hide_the_slide():
    track, _, faces, evidence = _studio()
    for i in range(14, len(evidence)):
        evidence[i] = replace(evidence[i], display=None)
    faces[-1] = (faces[-1][0], faces[-1][1] * 2)
    analyzed = (track, [], faces, evidence)
    with patch.object(reframing, "analyze_vertical_clip", return_value=analyzed):
        desc = reframing.describe_vertical_layout(Path("studio.mp4"), 960, 540, clip_duration=7)
    assert desc["kind"] == "presentation"

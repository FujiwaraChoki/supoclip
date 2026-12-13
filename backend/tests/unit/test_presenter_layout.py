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

"""An interview headline can sit below a close-up when the opening is stable."""

from pathlib import Path

import numpy as np
import pytest

from src.media import interview_layout as layout
from src.media.scene_context import SceneEvidence


def opening(monkeypatch, *, face=(650, 165, 170, 230), missing=(), cut=5):
    pair = [(350, 205, 110, 140), (1200, 205, 110, 140)]
    samples = [(n / 3, [] if n in missing else [face] if n / 3 < cut else pair)
               for n in range(30)]
    times = [n / 30 for n in range(300)]
    frames = np.zeros((300, 64 * 36), dtype=np.uint8)
    frames[cut * 30:] = 180
    monkeypatch.setattr(layout, "frame_changes", lambda *a: (times, frames))
    monkeypatch.setattr(layout, "dense_face_samples", lambda *a: [])
    return layout.plan_interview_layout(
        1600, 900, 10, [cut], samples, [SceneEvidence(t) for t, _ in samples], Path("demo.mp4")
    )


def test_stable_closeup_moves_title_between_chin_and_captions(monkeypatch):
    center = opening(monkeypatch)["hook_center_y"]
    assert center - .07 > (165 + 230) / 900 + .03
    assert center + .07 < .80 - .06


@pytest.mark.parametrize("options", [
    {"face": (650, 260, 170, 230)},  # clear top margin
    {"face": (650, 160, 250, 330)},  # chin too low
    {"face": (650, 120, 145, 190)},  # vertically tracked crop
    {"missing": (5, 6, 7)},  # uncertain face position mid-title
])
def test_uncertain_or_unnecessary_move_keeps_title_at_top(monkeypatch, options):
    assert "hook_center_y" not in opening(monkeypatch, **options)


def test_an_early_cut_to_the_pair_still_uses_the_seam(monkeypatch):
    assert opening(monkeypatch, cut=3)["hook_center_y"] == layout.PAIR_SEAM_Y

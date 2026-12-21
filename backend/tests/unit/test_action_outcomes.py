"""Outcome detection uses only synthetic pictures and synthetic speech times."""
from pathlib import Path
import shutil
import subprocess

import cv2
import numpy as np
import pytest

from src.clip_duration import clip_duration
from src.media.highlights import (
    Moment,
    _visual_outcomes,
    action_windows,
    outcome_windows,
    scan_moments,
)


def _result_frame():
    frame = np.full((270, 480), 20, np.uint8)
    font = cv2.FONT_HERSHEY_DUPLEX
    (width, height), _ = cv2.getTextSize("FINISH", font, 1.4, 4)
    cv2.putText(
        frame, "FINISH", ((480 - width) // 2, (270 + height) // 2),
        font, 1.4, 240, 4, cv2.LINE_AA,
    )
    return frame


def _result_sequence():
    frames = np.zeros((140, 27, 48), np.uint8)
    frames[80:88] = cv2.resize(_result_frame(), (48, 27), interpolation=cv2.INTER_AREA)
    motion = np.zeros(len(frames))
    motion[40:80] = 25
    motion[46] = 55  # the loudest visual beat happens well before the result
    return frames, motion


@pytest.mark.parametrize("invert", [True, False])
def test_card_is_located_without_guessing_result(invert):
    frames, motion = _result_sequence()
    if invert:
        frames = 255 - frames
    moment, = _visual_outcomes(frames, motion, keyframes=False)
    assert moment.reveal == 40 and moment.time == 23
    assert 19 <= moment.onset <= 20
    assert 44 <= moment.offset <= 44.5
    assert "finish" not in moment.evidence.lower()


def test_no_reveal_for_a_flash_menu_single_held_keyframe_or_unrelated_opening():
    frames, motion = _result_sequence()
    assert not _visual_outcomes(frames, motion, keyframes=True)
    assert not _visual_outcomes(frames, np.zeros_like(motion), keyframes=False)
    flash = frames.copy()
    flash[82:] = 0
    assert not _visual_outcomes(flash, motion, keyframes=False)
    frames[88:] = frames[80]
    assert not _visual_outcomes(frames, motion, keyframes=False)


def test_flat_rectangle_and_off_center_hud_do_not_count():
    frames, motion = _result_sequence()
    assert not _visual_outcomes(np.roll(frames, 9, axis=1), motion, keyframes=False)
    frames[80:88, 11:16, 16:32] = 255
    assert not _visual_outcomes(frames, motion, keyframes=False)


def test_sparse_calls_are_kept_whole_but_dense_dialogue_and_previous_picks_are_protected():
    frames, motion = _result_sequence()
    events = _visual_outcomes(frames, motion, keyframes=False)
    bounds = clip_duration("short")
    calls = [(17, 21), (37, 39), (43, 44)]
    cuts = outcome_windows(events, 70, bounds, calls, 1)
    assert cuts == [(17, 45, events[0])]
    assert action_windows(events, 70, bounds, [], calls, 1) == cuts
    assert not action_windows(events, 70, bounds, [(5, 22)], calls, 1)
    assert not action_windows(events, 70, bounds, [], [(20, 40)], 1)
    assert not outcome_windows(events, 70, bounds, [(42, 57)], 1)
    assert not outcome_windows(events, 70, bounds, [(10, 21)], 1)
    assert not outcome_windows(events, 70, bounds, [], 0)


def test_cap_comes_off_the_setup_instead_of_the_reveal_and_duplicates_do_not_repeat():
    result = Moment(15, True, False, 12, 51.5, reveal=48)
    repeated = Moment(18, True, False, 16, 55, reveal=52)
    cuts = action_windows([result, repeated], 100, clip_duration("short"), [], [], 3)
    assert cuts == [(22, 52, result)]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_real_silent_video_keeps_the_finish_and_drops_loading_frames(tmp_path: Path):
    path = tmp_path / "event.mp4"
    frames = []
    for i in range(110):
        frame = np.zeros((270, 480), np.uint8)
        if 46 <= i < 87:
            x = (i * 55) % 380
            frame[20:240, x:x + 90] = 255
        elif 87 <= i < 95:
            frame = _result_frame()
        frames.append(frame)
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray",
        "-s", "480x270", "-r", "2", "-i", "-", "-an",
        "-c:v", "libx264", "-preset", "ultrafast", str(path),
    ], input=np.stack(frames).tobytes(), check=True, timeout=30)
    moments = scan_moments(path, 55)
    start, end, result = action_windows(moments, 55, clip_duration("short"), [], [], 1)[0]
    assert result.reveal is not None and 43 <= result.reveal <= 44
    assert 21 <= start <= 23 and end == 48

"""Full-height crops that go where a shot's people are (``media/people_path.py``)."""

from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch

import numpy as np
import pytest

from src.media import reframing
from src.media.people_path import follow_people, fresh_samples, people_path
from src.media.scene_context import SceneEvidence

W, H, CROP = 1920, 1080, 606
SPAN = W - CROP


def face(centre, height=200.0, y=250.0):
    return (centre - 0.4 * height, y, 0.8 * height, height)


def shot(faces_at, end=10.0, start=0.0, fps=3.0):
    """Face samples of a shot: ``faces_at(t)`` gives the boxes at ``t``."""
    return [(t, faces_at(t)) for t in np.arange(start, end - 1e-9, 1 / fps).round(4).tolist()]


def left_at(path, t):
    return float(np.interp(t, [key[0] for key in path], [key[1] for key in path]))


def test_a_handheld_pan_is_followed_to_the_person_it_carries_across_the_frame():
    # Somebody walks from the left of the picture to the right: the middle of their places shows them for a moment.
    samples = shot(lambda t: [face(300 + 130 * t)])
    path = people_path(samples, 0, 10, W, CROP)
    assert isinstance(path, list) and path[0][0] == 0 and path[-1][0] == 10
    for t in np.arange(1, 9.5, 0.5):
        left = left_at(path, t)
        assert 0 <= left <= SPAN
        assert left < 300 + 130 * t - 80 and 300 + 130 * t + 80 < left + CROP


def test_people_who_stay_in_one_crop_get_a_still_one():
    samples = shot(lambda t: [face(1100 + 15 * np.sin(3 * t)), face(1400 + 15 * np.cos(2 * t))])
    left = people_path(samples, 0, 10, W, CROP)
    assert isinstance(left, float)
    assert left + CROP / 2 == pytest.approx(1250, abs=40)


def test_a_detection_lost_or_flickering_elsewhere_does_not_move_the_crop():
    # Every fifth sample sees a face-like pattern across the room, some see nobody.
    def faces_at(t):
        i = round(t * 3)
        return [] if i % 4 == 3 else [face(500)] + ([face(1500, 150.0)] if i % 5 == 0 else [])
    left = people_path(shot(faces_at), 0, 10, W, CROP)
    assert isinstance(left, float)
    assert left < 420 and 580 < left + CROP


def test_prominent_people_outweigh_a_portrait_behind_them():
    # The portrait hangs still in every sample. The two at the table are twice its size, each seen half the time.
    portrait = face(350, 110.0)
    left = people_path(shot(lambda t: [portrait, face(1300 if round(t * 3) % 2 else 1450, 230.0)]), 0, 10, W, CROP)
    assert isinstance(left, float)
    assert left < 1200 and 1550 < left + CROP
    # On its own it is what the shot shows.
    alone = people_path(shot(lambda t: [face(350 + t, 110.0)]), 0, 10, W, CROP)
    assert isinstance(alone, float) and alone < 300 and 400 < alone + CROP


def test_a_small_face_nearby_does_not_push_the_large_one_to_the_edge():
    # The crop could just hold both, with the person against its left edge.
    left = people_path(shot(lambda t: [face(1230 + t, 290.0), face(1650 + t, 185.0)]), 0, 10, W, CROP)
    assert isinstance(left, float)
    assert left + CROP / 2 == pytest.approx(1230, abs=30)


def test_nobody_to_go_by():
    assert people_path(shot(lambda t: []), 0, 10, W, CROP) is None
    assert people_path(shot(lambda t: [face(500)] if t < 2 else []), 0, 10, W, CROP) is None      # a fifth of it
    assert people_path(shot(lambda t: [face(500)], end=0.9), 0, 0.9, W, CROP) is None             # too short to say
    assert people_path(shot(lambda t: [face(250)]), 0, 10, 600, 600) is None                      # nothing to choose


def test_repeated_boxes_of_the_strided_detector_are_dropped():
    boxes = [face(500)]
    samples = [(0.0, boxes), (0.33, list(boxes)), (0.67, [face(520)]), (1.0, []), (1.33, [])]
    assert [t for t, _ in fresh_samples(samples)] == [0.0, 0.67, 1.0, 1.33]


def test_the_plan_places_each_camera_shot_of_a_cover_entry():
    cover = {"start": 0, "end": 20, "kind": "cover", "reason": "no_reliable_close_subject", "x": 0.5}
    samples = (shot(lambda t: [face(400 + t)], end=5) + shot(lambda t: [face(1500 + t)], start=5, end=10)
               + shot(lambda t: [], start=10, end=14) + shot(lambda t: [face(300 + 200 * (t - 14))], start=14, end=20))
    content = {"start": 20, "end": 25, "kind": "fit", "reason": "text_block"}
    plan = follow_people([cover, content], samples, [5, 10, 14, 20], W, CROP)
    assert [(p["start"], p["end"], p["kind"]) for p in plan] == [
        (0, 5, "cover"), (5, 10, "cover"), (10, 14, "cover"), (14, 20, "cover"), (20, 25, "fit")]
    assert plan[0]["x"] < 0.3 and plan[1]["x"] > 0.7
    assert plan[2]["x"] == 0.5                     # nobody there: the place the scene plan gave it
    assert "path" in plan[3] and not any("path" in p for p in plan[:3])
    # Without anybody the plan is the one that came in.
    assert follow_people([cover, content], shot(lambda t: [], end=25), [5, 10], W, CROP) == [cover, content]


def described(samples, evidence, cuts=(), duration=10.0, track=()):
    report = {}
    with patch.object(reframing, "ffprobe_duration", return_value=duration), \
         patch.object(reframing, "analyze_vertical_clip",
                      return_value=(list(track), list(cuts), samples, evidence)):
        graph, mode, _ = reframing.build_vertical_filter_plan(Path("walk.mp4"), W, H, report=report)
    return graph, mode, report


def test_a_following_crop_only_vouches_for_the_columns_it_never_leaves():
    # What it shows decides whether captions in the source stay whole (source_captions.cut_intervals).
    shot_ = {"start": 0.0, "end": 9.0, "kind": "cover", "x": 0.5}
    drift = {**shot_, "path": [(0.0, 600.0), (9.0, 696.0)]}
    (start, end, left, right), = reframing.crop_windows([drift], CROP / W, W)
    assert (start, end) == (0.0, 9.0)
    assert (left * W, right * W) == pytest.approx((696, 600 + CROP))
    # Across the picture: no column is there throughout.
    assert reframing.crop_windows([{**shot_, "path": [(0.0, 0.0), (9.0, 1300.0)]}], CROP / W, W) == []


def crowd(t):
    return SceneEvidence(t, face_count=5, face_area=0.02, face_center=0.5, face_span=0.8, motion=0.1)


def test_a_wide_walk_renders_one_moving_full_height_crop():
    # One person walks through a street of small faces.
    others = [face(centre, 60.0) for centre in (150, 700, 1250, 1800)]
    samples = shot(lambda t: [face(300 + 130 * t, 120.0), *others])
    with patch("src.media.interview_layout.plan_interview_layout", return_value=None):
        graph, mode, report = described(samples, [crowd(t) for t, _ in samples])
    assert mode == "complex" and "gblur" not in graph
    row, = report["foregrounds"]
    assert row["foreground_share"] == 1
    assert isinstance(row["crop"][0], str) and row["crop"][2] == CROP


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
@pytest.mark.parametrize("layers", ["cover", "cover and fit", "cover and face"])
def test_the_moving_crop_keeps_the_person_in_every_layout(tmp_path, layers):
    """A white bar crosses a green picture; the graph must hold it in view to the last frame."""
    source = tmp_path / "bar.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=green:s=640x360:r=10:d=6",
        "-f", "lavfi", "-i", "color=white:s=30x360:r=10:d=6",
        "-filter_complex", "[0][1]overlay=x='60+80*t':y=0", "-pix_fmt", "yuv420p", str(source)], check=True, timeout=60)
    crop_w = 202
    moving = [(t / 10, max(0.0, min(60 + 8 * t + 15 - crop_w / 2, 640 - crop_w))) for t in range(0, 61, 5)]
    windows = reframing.cover_windows(
        [{"kind": "cover", "start": 0.0, "end": 6.0, "x": 0.5, "path": moving}], 640, crop_w)
    if layers == "cover":
        graph = reframing.build_full_frame_filter(fit_windows=windows, source=(640, 360))
    elif layers == "cover and fit":
        graph = reframing.build_full_frame_filter(
            fit_windows=[(0.0, 4.0, *windows[0][2:]), (4.0, 6.0, None, 0)], source=(640, 360))
    else:
        graph = reframing.build_vertical_compositor_filter(
            f"crop={crop_w}:360:0:0,scale=1080:1920,setsar=1", [(4.0, 6.0)], [(0.0, 4.0)],
            fit_windows=[(0.0, 4.0, *windows[0][2:])], source=(640, 360))
    raw = subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(source), "-filter_complex",
        graph + ";[vout]fps=2,scale=108:192[small]", "-map", "[small]", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ], capture_output=True, check=True, timeout=120).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 192, 108, 3)
    assert len(frames) == 12
    for i, frame in enumerate(frames[:7]):
        bar = np.flatnonzero(frame[96, :, 0] > 150)
        # Held in the middle, except while the crop rests against the left edge of the picture.
        assert len(bar) and (i < 2 or abs(bar.mean() - 53.5) < 8), (i, bar)

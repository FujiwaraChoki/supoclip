"""Motion measured on decoded frames, including small and fractional sources."""
from fractions import Fraction
import json
import shutil
import subprocess

import numpy as np
import pytest

from src.media import ffmpeg, reframing
from src.media.motion_crop import pan_curve, precision_crop, simplify_path

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required",
)


def test_keyframes_preserve_holds_and_begin_and_end_of_linear_motion():
    times = [i / 3 for i in range(91)]
    offsets = [min(650, max(50, t * 60 - 550)) for t in times]
    keys = simplify_path(times, offsets, .2)
    assert keys == [(0, 50), (10, 50), (times[31], 70), (times[59], 630), (20, 650), (30, 650)]
    assert len(simplify_path(times, [80 + i % 2 for i in range(91)], .01)) <= 90


def test_curve_holds_at_shot_edges_and_never_overshoots_a_turn():
    keys = [(1., 10.), (2., 21.), (2.5, 40.), (3., 40.), (4., 12.)]
    expr = pan_curve(keys).replace("\\,", ",").replace("if(", "choose(")

    def position(t):
        return eval(expr, {"__builtins__": {}}, {
            "t": t, "gte": lambda a, b: a >= b, "choose": lambda b, x, y: x if b else y,
        })

    assert position(0) == 10 and position(5) == 12
    assert position(2.75) == 40
    for (a, x), (b, y) in zip(keys, keys[1:]):
        for t in np.linspace(a, b, 21):
            assert min(x, y) - .001 <= position(t) <= max(x, y) + .001
    for t in (1, 2, 2.5, 3, 4):
        left = (position(t) - position(t - .0001)) * 10_000
        right = (position(t + .0001) - position(t)) * 10_000
        assert left == pytest.approx(right, abs=.1)


@needs_ffmpeg
@pytest.mark.parametrize("axis", ["x", "y", "both"])
def test_slow_pan_moves_one_output_pixel_per_frame_even_at_far_edge(axis):
    x = "70+6.25*t" if axis != "y" else "0"
    y = "70+6.25*t" if axis != "x" else "0"
    chain = precision_crop(160, 160, 80, 80, x, y, out_w=320, out_h=320)
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-filter_threads", "1", "-f", "lavfi",
        "-i", "color=black:s=160x160:r=25:d=1.64,drawbox=55:55:50:50:white:fill",
        "-vf", f"{chain},scale=320:320:flags=lanczos,format=gray", "-f", "rawvideo", "-",
    ], timeout=30)
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 320, 320)
    for moving, strip in [(x, frames[:, 40 if y != "0" else 280, :]),
                          (y, frames[:, :, 40 if x != "0" else 280])]:
        if moving != "0":
            edge = np.sum(strip > 128, axis=1)
            assert len(edge) == 41
            np.testing.assert_array_equal(np.diff(edge), -np.ones(40))


@needs_ffmpeg
@pytest.mark.parametrize("fps, zoom", [("25", False), ("30000/1001", False), ("60", False), ("25", True)])
def test_moving_crop_respects_source_or_effect_cadence_across_a_join(tmp_path, fps, zoom):
    source, output = tmp_path / "input.mp4", tmp_path / "out.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={fps}:d=2",
        "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", "-c:a", "aac", str(source),
    ], check=True, timeout=30)
    graph = precision_crop(320, 180, 100, 180, "35+4*t", out_w=180) + ",scale=180:320,setsar=1"
    if zoom:
        graph += ",fps=30,zoompan=z=1.1:d=1:s=180x320:fps=30"
    ok, _, _ = reframing.render_reframed_clip_ffmpeg(
        source, output, "vertical", vertical_plan=(graph, "vf"),
        input_audio_stream=0, input_ranges=[(0., .75), (1., 1.75)], input_output_offsets=[0., .67],
    )
    assert ok
    video, audio = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=avg_frame_rate,duration",
        "-of", "json", str(output),
    ]))["streams"]
    assert Fraction(video["avg_frame_rate"]) == (30 if zoom else Fraction(fps))
    assert abs(float(video["duration"]) - float(audio["duration"])) < .11


@needs_ffmpeg
def test_oversized_graph_renders_without_exceeding_argument_limit():
    graph = "[0:v]null" + " " * 145_000 + "[out]"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=16x16:d=0.1",
           "-filter_complex", graph, "-map", "[out]", "-f", "null", "-"]
    assert ffmpeg.run_ffmpeg_command(cmd).returncode == 0


def test_tracking_requires_a_single_reliable_subject():
    from dataclasses import replace
    from src.media.scene_context import SceneEvidence, build_context_layout_plan

    samples = [SceneEvidence(i / 3, action_x=.2 + i / 40, action_width=.15) for i in range(24)]
    assert reframing._action_pan(samples, 960, 304)
    for change in (dict(camera_motion=.2), dict(action_width=.8), dict(face_count=1)):
        assert not reframing._action_pan([replace(s, **change) for s in samples], 960, 304)
    faces = [replace(s, face_center=s.action_x, face_count=1, face_area=.006) for s in samples]
    assert build_context_layout_plan(faces, [], 8, .316)[0]["kind"] == "face"
    assert build_context_layout_plan([replace(s, face_count=2) for s in faces], [], 8, .316)[0]["kind"] != "face"

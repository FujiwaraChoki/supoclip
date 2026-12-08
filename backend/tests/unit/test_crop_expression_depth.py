"""Time-varying crop expressions must stay parseable by ffmpeg however long the clip is.

ffmpeg's expression parser has a fixed nesting budget (about 100 levels). A crop
x written as a chain of ``if(lt(t,a),x,if(...))`` nests once per keyframe or
shot, so a long tracked clip failed to render on every attempt with
"Missing ')' or too many args". These tests run the generated filters through
real ffmpeg on a tiny synthetic source.
"""

import shutil
import subprocess

import pytest

from src.media import reframing
from src.media.crop_expression import MAX_CROP_PIECES
from src.media.ffmpeg import ffmpeg_error_summary

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

WIDTH, HEIGHT, CROP_W = 640, 360, 202
DURATION = 4.0


def _ffmpeg(video_filter: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error",
         "-f", "lavfi", "-i", f"testsrc=size={WIDTH}x{HEIGHT}:rate=25:duration={DURATION}",
         "-vf", video_filter, *extra],
        capture_output=True, text=True, timeout=120,
    )


def _crop(x_expr: str) -> str:
    return f"crop={CROP_W}:{HEIGHT}:x='{x_expr}':y=0"


def _frame_hashes(x_expr: str) -> list:
    result = _ffmpeg(_crop(x_expr), "-f", "framemd5", "-")
    assert result.returncode == 0, ffmpeg_error_summary(result.stderr)
    return [line.rsplit(",", 1)[-1].strip() for line in result.stdout.splitlines() if not line.startswith("#")]


def _legacy_pan_expression(keys):
    """The nested form the renderer used to emit, kept to check frames are unchanged."""
    expr = str(int(keys[-1][1]))
    for i in range(len(keys) - 2, -1, -1):
        t0, x0 = keys[i]
        t1, x1 = keys[i + 1]
        span = max(1e-3, t1 - t0)
        lerp = f"({int(x0)}+({int(x1) - int(x0)})*(t-{t0:.3f})/{span:.3f})"
        expr = f"if(lt(t\\,{t1:.3f})\\,{lerp}\\,{expr})"
    return f"trunc(({expr})/2)*2"


def _keys(count: int):
    return [(round(i * DURATION / count, 3), (i * 37) % (WIDTH - CROP_W)) for i in range(count + 1)]


def _wandering_track(duration: float, step: float = 0.04):
    track, t, i = [], 0.0, 0
    while t < duration:
        track.append((round(t, 3), 120.0 + 400.0 * ((i * 7) % 50) / 50.0, 0.05))
        t += step
        i += 1
    return track


@needs_ffmpeg
def test_legacy_nested_form_breaks_past_the_parser_budget():
    # Documents the root cause: the same piecewise curve as nested ifs fails to parse.
    result = _ffmpeg(_crop(_legacy_pan_expression(_keys(120))), "-f", "null", "-")
    assert result.returncode != 0
    assert "Missing ')' or too many args" in result.stderr


@needs_ffmpeg
@pytest.mark.parametrize("count", [96, 175, 400])
def test_smooth_pan_with_many_keyframes_renders(count):
    result = _ffmpeg(_crop(reframing.build_smooth_pan_expression(_keys(count))), "-f", "null", "-")
    assert result.returncode == 0, ffmpeg_error_summary(result.stderr)


@needs_ffmpeg
def test_scene_crop_with_many_tracked_shots_renders_and_stays_small():
    # A long series part: many camera shots, each with its own moving face track.
    duration = 600.0
    track = _wandering_track(duration, step=0.25)
    cuts = [i * 3.4 for i in range(1, 176)]
    expr = reframing.build_scene_crop_expression(track, cuts, duration, WIDTH, CROP_W)
    assert expr.count("gte(t") <= 2 * MAX_CROP_PIECES + 2
    assert len(expr) < 64 * 1024
    result = _ffmpeg(_crop(expr), "-f", "null", "-")
    assert result.returncode == 0, ffmpeg_error_summary(result.stderr)


def test_scene_crop_past_the_budget_holds_each_shot_still():
    duration = 2000.0
    track = _wandering_track(duration, step=0.25)
    cuts = [i * 2.5 for i in range(1, 800)]
    expr = reframing.build_scene_crop_expression(track, cuts, duration, WIDTH, CROP_W)
    assert "(t-" not in expr  # no sloped pieces left
    assert len(expr) < 128 * 1024


@needs_ffmpeg
def test_fit_layers_with_many_windows_render():
    windows = [(i * 0.02, (i + 1) * 0.02, CROP_W, (i * 10) % (WIDTH - CROP_W)) for i in range(150)]
    [(chain, _)] = reframing.build_fit_layers([], windows)
    crop = chain.split(",scale=")[0].replace(":ih:", f":{HEIGHT}:")
    result = _ffmpeg(crop, "-f", "null", "-")
    assert result.returncode == 0, ffmpeg_error_summary(result.stderr)


@needs_ffmpeg
def test_short_clip_frames_match_the_nested_form():
    keys = _keys(40)
    assert _frame_hashes(reframing.build_smooth_pan_expression(keys)) == _frame_hashes(_legacy_pan_expression(keys))


@needs_ffmpeg
def test_scene_crop_frames_match_the_nested_form_for_a_normal_clip():
    track = _wandering_track(DURATION)
    cuts = [1.3, 2.7]
    expr = reframing.build_scene_crop_expression(track, cuts, DURATION, WIDTH, CROP_W)
    # The old renderer: one nested pan per shot, chained by shot end.
    shots = []
    for start, end in zip([0.0, *cuts], [*cuts, DURATION]):
        keys = reframing.build_crop_trajectory([s for s in track if start <= s[0] < end], WIDTH, CROP_W)
        keys = [(start, keys[0][1]), *[(t, x) for t, x in keys if start < t < end], (end, keys[-1][1])]
        shots.append((end, _legacy_pan_expression(keys)))
    legacy = shots[-1][1]
    for end, shot_expr in reversed(shots[:-1]):
        legacy = f"if(lt(t\\,{end:.3f})\\,{shot_expr}\\,{legacy})"
    assert _frame_hashes(expr) == _frame_hashes(legacy)


def test_trajectory_respects_max_keys():
    track = _wandering_track(60.0)
    assert len(reframing.build_crop_trajectory(track, WIDTH, CROP_W)) <= 90
    assert len(reframing.build_crop_trajectory(track, WIDTH, CROP_W, max_keys=5)) <= 5


@needs_ffmpeg
def test_error_summary_keeps_the_parser_error_without_paths(tmp_path):
    source = tmp_path / "jobs" / "0f3c2a" / "clip.mp4"
    source.parent.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:duration=0.2",
                    str(source)], check=True, capture_output=True)
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-i", str(source), "-vf", _crop(_legacy_pan_expression(_keys(150))), "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode != 0
    summary = ffmpeg_error_summary(result.stderr)
    assert "Missing ')' or too many args" in summary
    assert "0f3c2a" not in summary and str(tmp_path) not in summary
    assert len(summary) <= 401


def test_error_summary_redacts_paths_and_falls_back_to_the_last_line():
    stderr = "ffmpeg version 6\n  configuration: --enable-x\n/data/abc123/in.mp4: No such file or directory\n"
    assert ffmpeg_error_summary(stderr) == "<path>: No such file or directory"
    assert ffmpeg_error_summary("frame=  10 fps=0.0\nsomething odd\n") == "something odd"
    assert ffmpeg_error_summary("") == ""

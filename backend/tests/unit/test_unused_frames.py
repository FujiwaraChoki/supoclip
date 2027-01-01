"""Frames a 30 fps clip never shows are dropped before they are cropped, captioned and encoded, not after."""

import json
import shutil
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from src.media import ffmpeg, reframing
from src.media.motion_crop import precision_crop
from src.media.source_limits import VideoGeometry

RATE = "fps=30:start_time=0"
CROP = "crop=606:1080:x='100+t':y=0,scale=1080:1920:flags=lanczos,setsar=1"
STACK = "[0:v]crop=10:10[a];[0:v]crop=20:20[b];[a][b]overlay=0:0[vout]"

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required",
)


@pytest.fixture
def render(tmp_path, monkeypatch):
    """The command of one render of a source with this frame rate."""
    source = tmp_path / "in.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(reframing, "ffprobe_video_size", lambda _path: (1920, 1080))
    monkeypatch.setattr(reframing, "ffprobe_has_audio", lambda _path: True)
    monkeypatch.setattr(reframing, "ffprobe_duration", lambda _path: 10.0)

    def run(fps, plan=(CROP, "vf"), output_format="vertical", **options):
        commands = []
        monkeypatch.setattr(reframing, "probe_video_geometry", lambda _path: VideoGeometry(1920, 1080, fps, 0))
        monkeypatch.setattr(reframing, "run_ffmpeg_command",
                            lambda cmd, **_kw: commands.append(cmd) or SimpleNamespace(returncode=0))
        ok, _, _ = reframing.render_reframed_clip_ffmpeg(
            source, tmp_path / "out.mp4", output_format, vertical_plan=plan, **options)
        assert ok
        command, = commands
        flag = "-vf" if "-vf" in command else "-filter_complex"
        return command, command[command.index(flag) + 1]

    return run


@pytest.mark.parametrize("fps,drops", [(None, False), (24, False), (30000 / 1001, False), (30, False), (50, True), (60, True)])
def test_only_faster_sources_are_dropped_first(render, fps, drops):
    _, graph = render(fps, input_start=5.0, input_duration=10.0, input_audio_stream=0)
    assert graph == (f"{RATE},{CROP}" if drops else CROP)


def test_every_read_of_the_source_shares_one_drop(render):
    _, graph = render(60, plan=(STACK, "complex"))
    assert graph == (f"[0:v]{RATE},split=2[rate0][rate1];"
                     "[rate0]crop=10:10[a];[rate1]crop=20:20[b];[a][b]overlay=0:0[vout]")
    assert render(30, plan=(STACK, "complex"))[1] == STACK


def test_a_tracked_pan_keeps_the_frames_it_is_encoded_with(render):
    pan = precision_crop(1920, 1080, 606, 1080, "100+4*t") + ",setsar=1"
    command, graph = render(60, plan=(pan, "vf"))
    assert command[command.index("-r") + 1] == "60"
    assert RATE not in graph


def test_stock_footage_keeps_its_own_clock(render, tmp_path):
    film = tmp_path / "film.mp4"
    film.write_bytes(b"x")
    _, graph = render(60, broll_overlays=[{"path": str(film), "start": 1.0, "duration": 2.0}])
    assert graph.startswith(f"[0:v]{RATE}[rate0];[rate0]{CROP}")
    assert graph.count(RATE) == 1 and "[1:v]" in graph


@pytest.mark.parametrize("ranges", [[(1, 3)], [(1, 3), (3.2, 5)]])
@pytest.mark.parametrize("rate,seekable,drops", [
    ("60/1", True, True), ("60000/1001", True, True), ("30/1", True, False), ("24000/1001", True, False),
    ("0/0", True, False), ("60/1", False, False),
])
def test_only_the_cut_under_dynamic_edits_drops_frames(tmp_path, monkeypatch, ranges, rate, seekable, drops):
    commands = []
    monkeypatch.setattr(ffmpeg, "select_audio_stream_index", lambda _path: 0)
    monkeypatch.setattr(ffmpeg, "_probe_media_cached", lambda _path, **_kw: {
        "streams": [{"codec_type": "audio", "avg_frame_rate": "0/0"}, {"codec_type": "video", "avg_frame_rate": rate}]})
    monkeypatch.setattr(ffmpeg, "run_ffmpeg_command",
                        lambda cmd, **_kw: commands.append(cmd) or SimpleNamespace(returncode=0))
    offsets = [0.0, 2.0][:len(ranges)]  # a hard cut: crossfades set the rate themselves
    assert ffmpeg.render_source_ranges_ffmpeg(
        tmp_path / "in.mp4", ranges, tmp_path / "out.mp4", ephemeral=True, seekable=seekable, output_offsets=offsets)
    command, = commands
    assert "-r" not in command      # it drops the wrong frames
    if len(ranges) == 1:            # the cut's own thread limits stay (test_fleece_cut_cpu.py)
        assert ffmpeg.inject_bounded_thread_args(command) == command
    assert sum(RATE in part for part in command) == drops
    if len(ranges) == 2 and drops:
        assert command[command.index("-filter_complex") + 1].endswith(f"[v]{RATE}[paced]")
        assert command[command.index("-map") + 1] == "[paced]"


@pytest.fixture(scope="module")
def numbered(tmp_path_factory):
    """Three seconds at 60 fps. Every frame has its number on it in binary: eight bars, white for a one."""
    source = tmp_path_factory.mktemp("numbered") / "in.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        "color=black:s=160x160:r=60:d=3,format=yuv420p,geq=lum='16+219*mod(floor(N/pow(2,floor(Y/20))),2)':cb=128:cr=128",
        "-f", "lavfi", "-i", "sine=duration=3", "-c:v", "libx264", "-crf", "10", "-c:a", "aac", str(source),
    ], check=True, timeout=60)
    return source


def frame_numbers(path):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=16:160", "-pix_fmt", "gray",
                                   "-f", "rawvideo", "-"], timeout=60)
    bars = np.frombuffer(raw, np.uint8).reshape(-1, 8, 20, 16)[:, :, 6:14].mean(axis=(2, 3))
    return ((bars > 128) * 2 ** np.arange(8)).sum(axis=1)


@needs_ffmpeg
@pytest.mark.parametrize("made", ["crop", "stack", "cut", "joined cut"])
def test_the_clip_shows_the_same_moments(tmp_path, numbered, made):
    output = tmp_path / "out.mp4"
    if made.endswith("cut"):
        ranges = [(0.5, 2.5)] if made == "cut" else [(0.5, 1.5), (1.5, 2.5)]
        ok = ffmpeg.render_source_ranges_ffmpeg(numbered, ranges, output, ephemeral=True, seekable=True,
                                                output_offsets=[0.0, 1.0][:len(ranges)])
    else:
        plan = {"crop": ("crop=90:160:20:0,setsar=1", "vf"),
                "stack": ("[0:v]crop=44:160:0:0[a];[0:v]crop=44:160:20:0[b];[a][b]hstack,setsar=1[vout]", "complex")}[made]
        ok, _, _ = reframing.render_reframed_clip_ffmpeg(
            numbered, output, "vertical", vertical_plan=plan, input_start=0.5, input_duration=2.0, input_audio_stream=0)
    assert ok
    shown = frame_numbers(output)
    assert abs(len(shown) - 60) <= 1
    late = shown[:59] - (30 + 2 * np.arange(len(shown[:59])))
    assert np.abs(late).max() <= 1, late.tolist()
    video, audio = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "json", str(output)]))["streams"]
    assert abs(float(video["duration"]) - float(audio["duration"])) < 0.1

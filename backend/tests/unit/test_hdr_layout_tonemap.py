"""HDR sources render through composed (stacked) layouts.

Stacking drops the colour tags, so a tone map after composition fails with
"no path between colorspaces". The renderer tone-maps the source first.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.media import reframing


def _has_zscale() -> bool:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return False
    filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return " zscale " in filters


pytestmark = pytest.mark.skipif(not _has_zscale(), reason="ffmpeg with zscale is required")

STACKED = (
    "[0:v]split=2[a][b];"
    "[a]crop=320:360:0:0,scale=1080:960:flags=lanczos,setsar=1[top];"
    "[b]crop=320:360:320:0,scale=1080:960:flags=lanczos,setsar=1[bottom];"
    "[top][bottom]vstack,setsar=1[vout]"
)
SOURCES = {
    "pq": ("bt2020", "smpte2084", "bt2020nc", "yuv420p10le"),
    "hlg": ("bt2020", "arib-std-b67", "bt2020nc", "yuv420p10le"),
    "sdr": ("bt709", "bt709", "bt709", "yuv420p"),
}


def _source(tmp_path: Path, kind: str) -> Path:
    primaries, transfer, matrix, pix_fmt = SOURCES[kind]
    path = tmp_path / f"{kind}.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=1",
            "-f", "lavfi", "-i", "sine=duration=1",
            "-vf", f"format={pix_fmt},setparams=color_primaries={primaries}:color_trc={transfer}:colorspace={matrix}:range=tv",
            "-c:v", "libx264", "-c:a", "aac", "-shortest",
            "-color_primaries", primaries, "-color_trc", transfer, "-colorspace", matrix,
            str(path),
        ],
        check=True,
    )
    return path


def _video_stream(path: Path) -> dict:
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json",
            "-show_entries", "stream=width,height,color_transfer,color_primaries,color_space",
            str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return json.loads(probe.stdout)["streams"][0]


def _commands(monkeypatch) -> list:
    seen = []
    run = reframing.run_ffmpeg_command

    def record(command, *args, **kwargs):
        seen.append(command)
        return run(command, *args, **kwargs)

    monkeypatch.setattr(reframing, "run_ffmpeg_command", record)
    return seen


def _split_plan() -> dict:
    tile = {"tile_w": 320, "tile_h": 360, "tile_y": 0}
    return {"mode": "split", "regions": {"left": {**tile, "tile_x": 0}, "right": {**tile, "tile_x": 320}}}


def _assert_bt709(output: Path, width: int = 1080, height: int = 1920) -> None:
    assert output.stat().st_size > 0
    stream = _video_stream(output)
    assert (stream["width"], stream["height"]) == (width, height)
    assert stream["color_transfer"] == "bt709"
    assert stream["color_primaries"] == "bt709"
    assert stream["color_space"] == "bt709"


@pytest.mark.parametrize("kind", ["pq", "hlg"])
def test_hdr_source_renders_through_stacked_layout(tmp_path, monkeypatch, kind):
    commands = _commands(monkeypatch)
    output = tmp_path / "out.mp4"
    ok, _, _ = reframing.render_reframed_clip_ffmpeg(
        _source(tmp_path, kind), output, "vertical", vertical_plan=(STACKED, "complex"),
    )
    assert ok is True
    _assert_bt709(output)
    graph = commands[-1][commands[-1].index("-filter_complex") + 1]
    # One tone map, on the source, before the stack.
    assert graph.count("tonemap=hable") == 1
    assert graph.index("tonemap=hable") < graph.index("vstack")


@pytest.mark.parametrize("kind", ["pq", "hlg"])
def test_hdr_source_renders_through_speaker_split(tmp_path, monkeypatch, kind):
    commands = _commands(monkeypatch)
    output = tmp_path / "out.mp4"
    ok, _, _ = reframing.render_reframed_clip_ffmpeg(
        _source(tmp_path, kind), output, "vertical_split", speaker_plan=_split_plan(),
    )
    assert ok is True
    _assert_bt709(output)
    graph = commands[-1][commands[-1].index("-filter_complex") + 1]
    assert graph.count("tonemap=hable") == 1


def test_hdr_source_renders_through_stacked_multi_range(tmp_path):
    output = tmp_path / "out.mp4"
    ok, _, _ = reframing.render_reframed_clip_ffmpeg(
        _source(tmp_path, "pq"), output, "vertical",
        vertical_plan=(STACKED, "complex"),
        input_ranges=[(0.0, 0.4), (0.5, 0.9)],
        input_audio_stream=0,
    )
    assert ok is True
    _assert_bt709(output)


def test_hdr_source_renders_through_speaker_pan(tmp_path):
    output = tmp_path / "out.mp4"
    plan = {"mode": "pan", "crop_w": 202, "crop_h": 360, "x_expression": "100"}
    ok, _, _ = reframing.render_reframed_clip_ffmpeg(
        _source(tmp_path, "hlg"), output, "vertical_pan", speaker_plan=plan,
    )
    assert ok is True
    _assert_bt709(output)


def test_sdr_source_through_stacked_layout_is_not_tone_mapped(tmp_path, monkeypatch):
    commands = _commands(monkeypatch)
    output = tmp_path / "out.mp4"
    ok, _, _ = reframing.render_reframed_clip_ffmpeg(
        _source(tmp_path, "sdr"), output, "vertical", vertical_plan=(STACKED, "complex"),
    )
    assert ok is True
    assert output.stat().st_size > 0
    graph = commands[-1][commands[-1].index("-filter_complex") + 1]
    assert graph == STACKED
    assert "-color_trc" not in commands[-1]


def test_tonemap_source_reads_feeds_every_read_from_one_tone_map():
    single = reframing._tonemap_source_reads("[0:v]crop=2:2:0:0[vout]", "TM")
    assert single == "[0:v]TM[sdr_src];[sdr_src]crop=2:2:0:0[vout]"
    double = reframing._tonemap_source_reads("[0:v]crop=2:2:0:0[a];[0:v]crop=2:2:2:0[b];[a][b]vstack[vout]", "TM")
    assert double.startswith("[0:v]TM,split=2[sdr_src0][sdr_src1];")
    assert double.count("[0:v]") == 1 and double.count("TM") == 1

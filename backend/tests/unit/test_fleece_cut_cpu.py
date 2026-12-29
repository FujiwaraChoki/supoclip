"""Sharing the worker CPU between planning and encoding changes neither intermediate movie."""

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from src.edit_fx import env
from src.media import ffmpeg, fx_chain
from tests.unit.fx_media.fx_chain_kit import chain_deps, plan, run_chain  # noqa: F401 - chain_deps is a fixture


@pytest.mark.parametrize("active,seekable,ephemeral,override,size,limit", [
    (True, True, True, "", (1920, 1080), "1"),
    (True, True, True, "", (1080, 1920), "1"),
    (True, True, True, "", (3840, 2160), "2"),
    (True, True, True, "", (2160, 3840), "2"),
    (True, True, True, "", None, "2"),
    (False, True, True, "", None, None),
    (True, False, True, "", None, None),
    (True, True, False, "", None, None),
    (True, True, True, "0", None, None),
    (True, True, True, "6", None, "6"),
    (True, True, True, "auto", (1280, 720), "1"),
])
def test_fleece_work_cut_and_base_decoder_limits(tmp_path, monkeypatch, active, seekable, ephemeral, override, size, limit):
    commands = []

    def probe(path):
        if size is None:
            raise RuntimeError("no dimensions")
        return size

    monkeypatch.setattr(env, "fleece_job", lambda: active)
    monkeypatch.setenv("FFMPEG_FILTER_THREADS", override)
    monkeypatch.setattr(ffmpeg, "FFMPEG_ENCODE_THREADS", 4)
    monkeypatch.setattr(ffmpeg, "select_audio_stream_index", lambda _: 1)
    monkeypatch.setattr(ffmpeg, "ffprobe_video_size", probe)
    monkeypatch.setattr(ffmpeg, "run_ffmpeg_command", lambda cmd: commands.append(cmd) or SimpleNamespace(returncode=0))
    assert ffmpeg.render_source_ranges_ffmpeg(
        tmp_path / "in.mp4", [(1, 3)], tmp_path / "out.mp4", ephemeral=ephemeral, seekable=seekable,
    )
    command, = commands
    early = command[:command.index("-i")]
    for flag in ("-threads", "-filter_threads"):
        assert (early[early.index(flag) + 1] if flag in early else None) == limit
    assert command[command.index("-threads", command.index("-i")) + 1] == "4"
    if ephemeral and seekable:
        base = fx_chain._framing_input(tmp_path / "cut.mp4")
        for flag in ("-threads", "-filter_complex_threads"):
            expected = limit if active else str(fx_chain.FRAMING_THREADS)
            assert (base[base.index(flag) + 1] if flag in base else None) == expected


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_cut_and_base_match_with_fewer_threads(tmp_path, monkeypatch, chain_deps):
    source = tmp_path / "in.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3",
        "-f", "lavfi", "-i", "sine=d=3", "-c:v", "libx264", "-bf", "2", "-c:a", "aac", str(source),
    ], check=True)
    monkeypatch.delenv("FFMPEG_FILTER_THREADS", raising=False)
    monkeypatch.setattr(ffmpeg, "FFMPEG_ENCODE_THREADS", 4)
    inputs = []
    build = fx_chain.build_p3_command

    def capture(**kwargs):
        inputs.append(kwargs["video_input"])
        return build(**kwargs)

    monkeypatch.setattr(fx_chain, "build_p3_command", capture)
    results = []
    for enabled in (False, True):
        monkeypatch.setattr(env, "fleece_job", lambda: enabled)
        cut, base = tmp_path / f"cut-{enabled}.mp4", tmp_path / f"base-{enabled}.mp4"
        assert ffmpeg.render_source_ranges_ffmpeg(source, [(0.3, 2.3)], cut, ephemeral=True, seekable=True)
        request = fx_chain.FxRequest(plan=plan(duration=2.0), words=[], caption=None)
        result = run_chain(
            cut, base, request, mode="safe",
            head="[0:v]crop=200:360:80:0,scale=360:640:flags=lanczos[base]",
            encode_args=ffmpeg.build_layer_base_encode_args(),
        )
        assert result.ok, result.error
        video = inputs.pop()
        for flag in ("-threads", "-filter_complex_threads"):
            assert video[video.index(flag) + 1] == ("1" if enabled else "4")
        results.append((cut.read_bytes(), base.read_bytes()))
    assert results[0] == results[1]

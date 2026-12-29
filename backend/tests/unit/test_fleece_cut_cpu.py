"""Sharing the worker CPU between planning and encoding changes neither intermediate movie."""

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from src.edit_fx import env
from src.media import ffmpeg, fx_chain


@pytest.mark.parametrize("active,seekable,ephemeral,override,limited", [
    (True, True, True, "", True),
    (False, True, True, "", False),
    (True, False, True, "", False),
    (True, True, False, "", False),
    (True, True, True, "0", False),
    (True, True, True, "6", False),
])
def test_only_fleece_work_cuts_bound_the_decoder(tmp_path, monkeypatch, active, seekable, ephemeral, override, limited):
    commands = []
    monkeypatch.setattr(env, "fleece_job", lambda: active)
    monkeypatch.setenv("FFMPEG_FILTER_THREADS", override)
    monkeypatch.setattr(ffmpeg, "FFMPEG_ENCODE_THREADS", 4)
    monkeypatch.setattr(ffmpeg, "select_audio_stream_index", lambda _: 1)
    monkeypatch.setattr(ffmpeg, "run_ffmpeg_command", lambda cmd: commands.append(cmd) or SimpleNamespace(returncode=0))
    assert ffmpeg.render_source_ranges_ffmpeg(
        tmp_path / "in.mp4", [(1, 3)], tmp_path / "out.mp4", ephemeral=ephemeral, seekable=seekable,
    )
    command, = commands
    early = command[:command.index("-i")]
    assert ("-threads" in early) == limited
    if limited:
        assert early[early.index("-threads") + 1] == "1"
    assert command[command.index("-threads", command.index("-i")) + 1] == "4"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_cut_and_base_match_with_fewer_threads(tmp_path, monkeypatch):
    source = tmp_path / "in.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3",
        "-f", "lavfi", "-i", "sine=d=3", "-c:v", "libx264", "-bf", "2", "-c:a", "aac", str(source),
    ], check=True)
    monkeypatch.delenv("FFMPEG_FILTER_THREADS", raising=False)
    monkeypatch.setattr(ffmpeg, "FFMPEG_ENCODE_THREADS", 4)
    results = []
    for enabled in (False, True):
        monkeypatch.setattr(env, "fleece_job", lambda: enabled)
        cut, base = tmp_path / f"cut-{enabled}.mp4", tmp_path / f"base-{enabled}.mp4"
        assert ffmpeg.render_source_ranges_ffmpeg(source, [(0.3, 2.3)], cut, ephemeral=True, seekable=True)
        video = fx_chain._framing_input(cut)
        assert video[video.index("-threads") + 1] == ("1" if enabled else "4")
        command = fx_chain.build_p3_command(
            video_input=video, input_path=cut, output_path=base, out_frames=60,
            framing="[0:v]crop=200:360:80:0,scale=360:640:flags=lanczos[fxp_v]",
            color=("bt709", "tv"), audio_graph="[1:a]anull[fxa_out]", bus_path=None, subs=None,
            encode_args=ffmpeg.build_layer_base_encode_args(),
        )
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        results.append((cut.read_bytes(), base.read_bytes()))
    assert results[0] == results[1]

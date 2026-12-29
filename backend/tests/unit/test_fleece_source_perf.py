"""Tests for single-decode direct Fleece base creation under production (aim_enabled) settings."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src import video_utils
from src.edit_fx import env as fx_env
from src.edit_fx.contracts import EditStyle, FxPlan
from src.media import common, ffmpeg, fleece, fx_audio
from src.media.common import VERTICAL_SCALE_CHAIN
from src.media.fx_chain import FxRenderInput, FxRequest
from src.media.reframing import build_full_frame_filter, render_reframed_clip_ffmpeg
from src.media.source_limits import VideoGeometry


def _make_source_video(
    path: Path,
    seconds: int = 12,
    size: str = "640x360",
    *,
    fps: str = "30",
    with_audio: bool = True,
    dynamic_audio: bool = False,
) -> Path:
    cmd = [
        "ffmpeg", "-y", "-v", "error", "-threads", "1",
        "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}:duration={seconds}",
    ]
    if with_audio:
        if dynamic_audio:
            # Alternating quiet (-36 dB) and loud (-12 dB) segments so LRA > SPREAD_MOST triggers aim levelling.
            af = f"sine=f=440:sample_rate=48000:d={seconds},volume='if(lt(mod(t,4),2),0.015,0.28)':eval=frame"
        else:
            af = f"sine=f=440:sample_rate=48000:d={seconds},volume=-18dB"
        cmd += ["-f", "lavfi", "-i", af]
    cmd += [
        "-t", str(seconds),
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-g", "60", "-threads", "1",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
    ]
    if with_audio:
        cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    else:
        cmd += ["-an"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True)
    return path


def _probe_streams(path: Path) -> list[dict]:
    res = subprocess.run(
        [
            "ffprobe", "-v", "error", "-count_packets",
            "-show_entries", "stream=codec_type,width,height,nb_read_packets,duration,color_space,color_range",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return json.loads(res.stdout).get("streams") or []


def _ssim(dist: Path, ref: Path) -> float:
    res = subprocess.run(
        ["ffmpeg", "-v", "info", "-threads", "1", "-i", str(dist), "-i", str(ref),
         "-lavfi", "[0:v][1:v]ssim", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    match = re.search(r"All:([0-9.]+)", res.stderr)
    assert match, f"missing SSIM in stderr: {res.stderr[-400:]}"
    return float(match.group(1))


def _lufs(path: Path) -> float:
    res = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
         "-vn", "-i", str(path), "-af", "ebur128=framelog=verbose", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    matches = fx_audio._INTEGRATED.findall(res.stderr)
    assert matches, f"missing LUFS in stderr: {res.stderr[-400:]}"
    return float(matches[-1])


def test_layer_base_crf_unchanged_and_audio_preamble():
    args = ffmpeg.build_layer_base_encode_args()
    assert args[args.index("-crf") + 1] == str(common.LAYER_BASE_CRF)
    assert args[args.index("-g") + 1] == "60"

    parts, a_lbl = ffmpeg.build_ranges_audio_preamble(
        [(0.0, 2.0), (4.0, 6.0), (8.0, 10.0)],
        [(0, 0.0)] * 3,
        0,
        label_prefix="fdira",
    )
    graph = ";".join(parts)
    assert "[0:a:0]atrim=start=0.000:end=2.000,asetpts=PTS-STARTPTS[fdira_a0]" in graph
    assert "acrossfade=" in graph
    assert a_lbl == "[fdira_afinal]"


def test_direct_fleece_base_matches_pass1_for_1080p_720p_aim_fit_levelling_and_silent(fleece_clip, tmp_path):
    assert fx_env.aim_enabled()
    src = _make_source_video(tmp_path / "recording.mp4", seconds=8, size="640x360", dynamic_audio=True)
    words = [{"id": "w0", "text": "Hello", "start": 0.5, "end": 1.0}]
    plan = FxPlan(style=EditStyle(intensity="bold", graphics=True), template="default", seed=1, edit_duration=4.0)
    crop_plan = (f"crop=202:360:218:0,{VERTICAL_SCALE_CHAIN}", "vf")

    # Reference Pass 1 source for pixel + LUFS parity checks.
    ref_src = tmp_path / "ref_source.mp4"
    assert ffmpeg.render_source_ranges_ffmpeg(src, [(1.0, 5.0)], ref_src, ephemeral=True, seekable=True)
    fx_req = FxRequest(plan=plan, words=words, caption=None)

    # 1. 1080p crop with initial-gen 480px plan proxy + aim voice levelling
    ref_1080 = tmp_path / "ref_1080.mp4"
    assert render_reframed_clip_ffmpeg(
        ref_src, ref_1080, "vertical", vertical_plan=crop_plan, fx_request=fx_req,
        fx_report={"mode": "safe", "intermediate": True},
    )[0]
    base_1080 = tmp_path / "base_1080.mp4"
    plan_1080 = tmp_path / "plan_1080.mp4"
    ok, res = video_utils._render_direct_fleece_base(
        source_path=src, base_output=base_1080, plan_output=plan_1080,
        keep_ranges=[(1.0, 5.0)], output_offsets=None, direct_single_range=True,
        src_size=(640, 360), vertical_plan=crop_plan, base_plan=plan, words=words,
        max_short_side=None, scratch_dir=tmp_path,
    )
    assert ok and res is not None and res.ok
    b_streams = _probe_streams(base_1080)
    assert [s["codec_type"] for s in b_streams] == ["video", "audio"]
    assert (b_streams[0]["width"], b_streams[0]["height"]) == (1080, 1920)
    assert int(b_streams[0]["nb_read_packets"]) == 120
    assert b_streams[0]["color_space"] == "bt709"
    p_streams = _probe_streams(plan_1080)
    assert [s["codec_type"] for s in p_streams] == ["video"]
    assert (p_streams[0]["width"], p_streams[0]["height"]) == (480, 270)
    assert int(p_streams[0]["nb_read_packets"]) == 120
    assert _ssim(base_1080, ref_1080) > 0.995
    assert abs(_lufs(base_1080) - _lufs(ref_1080)) < 0.15

    # 2. 720p Pro clip: preserves sharpen-at-1080-then-downscale-to-720 order
    ref_720 = tmp_path / "ref_720.mp4"
    assert render_reframed_clip_ffmpeg(
        ref_src, ref_720, "vertical", vertical_plan=crop_plan, fx_request=fx_req,
        fx_report={"mode": "safe", "intermediate": True}, max_short_side=720,
    )[0]
    base_720 = tmp_path / "base_720.mp4"
    ok2, res2 = video_utils._render_direct_fleece_base(
        source_path=src, base_output=base_720, plan_output=None,
        keep_ranges=[(1.0, 5.0)], output_offsets=None, direct_single_range=True,
        src_size=(640, 360), vertical_plan=crop_plan, base_plan=plan, words=words,
        max_short_side=720, scratch_dir=tmp_path,
    )
    assert ok2 and res2 is not None and (res2.width, res2.height) == (720, 1280)
    assert (_probe_streams(base_720)[0]["width"], _probe_streams(base_720)[0]["height"]) == (720, 1280)
    assert _ssim(base_720, ref_720) > 0.995

    # 3. vertical_fit under aim_enabled() (FIT_BLUR = 40 -> gblur=sigma=20 preserved verbatim)
    fit_filter = build_full_frame_filter()
    assert "gblur=sigma=20" in fit_filter
    fit_plan = (fit_filter, "complex")
    ref_fit = tmp_path / "ref_fit.mp4"
    assert render_reframed_clip_ffmpeg(
        ref_src, ref_fit, "vertical_fit", vertical_plan=fit_plan, fx_request=fx_req,
        fx_report={"mode": "safe", "intermediate": True},
    )[0]
    base_fit = tmp_path / "base_fit.mp4"
    plan_fit = tmp_path / "plan_fit.mp4"
    ok3, _ = video_utils._render_direct_fleece_base(
        source_path=src, base_output=base_fit, plan_output=plan_fit,
        keep_ranges=[(1.0, 5.0)], output_offsets=None, direct_single_range=True,
        src_size=(640, 360), vertical_plan=fit_plan, base_plan=plan, words=words,
        max_short_side=None, scratch_dir=tmp_path,
    )
    assert ok3
    assert _ssim(base_fit, ref_fit) > 0.995

    # 4. Silent source (no audio stream)
    silent_src = _make_source_video(tmp_path / "silent.mp4", seconds=6, size="640x360", with_audio=False)
    base_silent = tmp_path / "base_silent.mp4"
    ok4, _ = video_utils._render_direct_fleece_base(
        source_path=silent_src, base_output=base_silent, plan_output=None,
        keep_ranges=[(0.5, 4.5)], output_offsets=None, direct_single_range=True,
        src_size=(640, 360), vertical_plan=crop_plan, base_plan=plan, words=words,
        max_short_side=None, scratch_dir=tmp_path,
    )
    assert ok4
    s_streams = _probe_streams(base_silent)
    assert [s["codec_type"] for s in s_streams] == ["video"]
    assert int(s_streams[0]["nb_read_packets"]) == 120


def test_direct_fleece_proxy_threads_stay_bounded_when_encode_threads_unset(fleece_clip, tmp_path, monkeypatch):
    monkeypatch.delenv("FFMPEG_ENCODE_THREADS", raising=False)
    captured: list[list[str]] = []
    real_run = subprocess.run

    def spy_run(cmd, *args, **kwargs):
        if cmd and Path(str(cmd[0])).name == "ffmpeg" and "-filter_complex" in cmd and "[fdir_plan]" in cmd[cmd.index("-filter_complex") + 1]:
            captured.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    src = _make_source_video(tmp_path / "recording.mp4", seconds=5, size="640x360")
    plan = FxPlan(style=EditStyle(intensity="bold", graphics=True), template="default", seed=1, edit_duration=2.0)
    with patch.object(video_utils.subprocess, "run", side_effect=spy_run):
        ok, _ = video_utils._render_direct_fleece_base(
            source_path=src, base_output=tmp_path / "b.mp4", plan_output=tmp_path / "p.mp4",
            keep_ranges=[(0.5, 2.5)], output_offsets=None, direct_single_range=True,
            src_size=(640, 360), vertical_plan=(f"crop=202:360:218:0,{VERTICAL_SCALE_CHAIN}", "vf"),
            base_plan=plan, words=[{"id": "w0", "text": "Hi", "start": 0.2, "end": 0.5}],
            max_short_side=None, scratch_dir=tmp_path,
        )
    assert ok and len(captured) == 1
    cmd = captured[0]
    plan_map_idx = cmd.index("[fdir_plan]")
    proxy_tail = cmd[plan_map_idx:]
    assert proxy_tail[proxy_tail.index("-threads") + 1] == "2"


def test_direct_fleece_multi_range_crossfade_and_hard_cut_fallback(fleece_clip, tmp_path, monkeypatch):
    src = _make_source_video(tmp_path / "film_23976.mp4", seconds=12, size="640x360", fps="24000/1001")
    words = [{"id": "w0", "text": "Hello", "start": 0.5, "end": 1.0, "src_start": 1.0, "src_end": 1.5}]
    ranges3 = [(0.5, 2.5), (3.5, 5.5), (6.5, 8.5)]
    dur3 = ffmpeg.rendered_ranges_duration(ranges3)
    plan3 = FxPlan(style=EditStyle(intensity="bold", graphics=True), template="default", seed=1, edit_duration=dur3)

    # Crossfaded multi-range: direct tee succeeds with exact duration + 480x270 proxy.
    base_m = tmp_path / "base_multi.mp4"
    plan_m = tmp_path / "plan_multi.mp4"
    ok, res = video_utils._render_direct_fleece_base(
        source_path=src, base_output=base_m, plan_output=plan_m,
        keep_ranges=ranges3, output_offsets=None, direct_single_range=False,
        src_size=(640, 360), vertical_plan=(f"crop=202:360:218:0,{VERTICAL_SCALE_CHAIN}", "vf"),
        base_plan=plan3, words=words, max_short_side=None, scratch_dir=tmp_path,
    )
    assert ok and res is not None
    bm_streams = _probe_streams(base_m)
    pm_streams = _probe_streams(plan_m)
    assert (bm_streams[0]["width"], bm_streams[0]["height"]) == (1080, 1920)
    assert (pm_streams[0]["width"], pm_streams[0]["height"]) == (480, 270)
    assert abs(float(bm_streams[0]["duration"]) - dur3) < 0.08
    assert abs(float(pm_streams[0]["duration"]) - dur3) < 0.08

    # Pure hard-cut multi-range at 23.976 fps (explicit non-overlapping offsets -> zero fade):
    # must NOT take direct mode; must materialize Pass 1 joint concat=v=1:a=1.
    seen_footage: list[Path] = []

    def fake_render_layer(job, *, footage, base, output, should_cancel=None):
        seen_footage.append(Path(footage))
        base_path = Path(output).with_name("base.mp4")
        assert base(base_path) and base_path.is_file()
        Path(output).write_bytes(base_path.read_bytes())
        return fleece.FleeceRender(plan={"version": 1, "words": [], "scenes": []}, scenes=1, dropped=0, pictures=0, reused=False)

    monkeypatch.setattr(fleece, "available", lambda stored=None: True)
    monkeypatch.setattr(fleece, "render_layer", fake_render_layer)
    monkeypatch.setattr(video_utils, "get_config", lambda: SimpleNamespace(speaker_framing=False, transcription_language=None))
    monkeypatch.setattr("src.media.edge_shots.has_stray_edge_shots_in_ranges", lambda *_a, **_k: False)
    monkeypatch.setattr("src.media.edge_shots.hold_stray_edge_shots", lambda *_a, **_k: None)
    monkeypatch.setattr("src.media.cut_picture.find", lambda *_a, **_k: ([], None))
    monkeypatch.setattr(video_utils, "_resolve_source_captions", lambda *_a, **_k: (None, "none"))
    monkeypatch.delenv("FX_RUNTIME", raising=False)
    monkeypatch.delenv("FLEECE_RUNTIME", raising=False)

    out_hc = tmp_path / "hardcut.mp4"
    rep_hc: dict = {}
    hard_plan = FxPlan(style=EditStyle(intensity="bold", graphics=True), template="default", seed=1, edit_duration=6.0)
    ok_hc = video_utils.create_optimized_clip(
        src, 0.5, 8.5, out_hc, add_subtitles=False, output_format="vertical_fit",
        keep_ranges=ranges3, output_offsets=[0.0, 2.0, 4.0], extend_to_sentence=False,
        layout_report=rep_hc, fx=FxRenderInput(plan=hard_plan, words=words),
    )
    assert ok_hc and rep_hc["fx_level"] == "fleece"
    assert seen_footage == [seen_footage[0]] and seen_footage[0].name == "source.mp4"


def test_direct_fleece_gates_hdr_masked_captions_fills_and_setup_fallback(fleece_clip, tmp_path, monkeypatch):
    src = _make_source_video(tmp_path / "recording.mp4", seconds=6, size="640x360")
    words = [{"id": "w0", "text": "Hello", "start": 0.5, "end": 1.0, "src_start": 1.5, "src_end": 2.0}]
    plan = FxPlan(style=EditStyle(intensity="bold", graphics=True), template="default", seed=1, edit_duration=4.0)
    seen_footage: list[tuple[Path, int]] = []

    def fake_render_layer(job, *, footage, base, output, should_cancel=None):
        seen_footage.append((Path(footage), Path(footage).stat().st_size))
        base_path = Path(output).with_name("base.mp4")
        assert base(base_path) and base_path.is_file()
        Path(output).write_bytes(base_path.read_bytes())
        return fleece.FleeceRender(
            plan={"version": 1, "words": [], "scenes": []},
            scenes=1, dropped=0, pictures=0, reused=bool(job.stored),
        )

    monkeypatch.setattr(fleece, "available", lambda stored=None: True)
    monkeypatch.setattr(fleece, "render_layer", fake_render_layer)
    monkeypatch.setattr(video_utils, "get_config", lambda: SimpleNamespace(speaker_framing=False, transcription_language=None))
    monkeypatch.setattr("src.media.edge_shots.has_stray_edge_shots_in_ranges", lambda *_a, **_k: False)
    monkeypatch.setattr("src.media.edge_shots.hold_stray_edge_shots", lambda *_a, **_k: None)
    monkeypatch.setattr("src.media.cut_picture.find", lambda *_a, **_k: ([], None))
    monkeypatch.delenv("FX_RUNTIME", raising=False)
    monkeypatch.delenv("FLEECE_RUNTIME", raising=False)

    # 1. Eligible initial gen (no masked captions): skips Pass 1 -> 480x270 plan proxy
    monkeypatch.setattr(video_utils, "_resolve_source_captions", lambda *_a, **_k: (None, "none"))
    rep1: dict = {}
    assert video_utils.create_optimized_clip(
        src, 1.0, 5.0, tmp_path / "c1.mp4", add_subtitles=False, output_format="vertical_fit",
        keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=rep1,
        fx=FxRenderInput(plan=plan, words=words),
    )
    assert rep1["fx_level"] == "fleece"
    assert seen_footage[-1][0].name == "fleece_plan_footage.mp4" and seen_footage[-1][1] > 0

    # 2. Stored plan: 0-byte stub (no proxy encode)
    rep2: dict = {}
    assert video_utils.create_optimized_clip(
        src, 1.0, 5.0, tmp_path / "c2.mp4", add_subtitles=False, output_format="vertical_fit",
        keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=rep2,
        fx=FxRenderInput(plan=plan, words=words, fleece_plan={"version": 1, "words": [], "scenes": []}),
    )
    assert rep2["fx_level"] == "fleece"
    assert seen_footage[-1][0].name == "fleece_stub_footage.mp4" and seen_footage[-1][1] == 0

    # 3. Masked captions under aim_enabled(): inline_mask_out is None so letter_paint materializes source.mp4
    # and BOTH base and planning footage use the painted source.mp4 (not an unmasked proxy).
    seen_inline_mask: list[object] = []

    def fake_resolve_masked(*_args, **kwargs):
        seen_inline_mask.append(kwargs.get("inline_mask_out"))
        kwargs["ensure_source_clip"]()
        return (0.75, 0.90), "mask"

    monkeypatch.setattr(video_utils, "_resolve_source_captions", fake_resolve_masked)
    rep3: dict = {}
    assert video_utils.create_optimized_clip(
        src, 1.0, 5.0, tmp_path / "c3.mp4", add_subtitles=True, output_format="vertical_fit",
        keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=rep3,
        fx=FxRenderInput(plan=plan, words=words),
    )
    assert seen_inline_mask == [None]
    assert seen_footage[-1][0].name == "source.mp4"

    # 4. HDR source: rejected from direct mode -> Pass 1 source.mp4
    monkeypatch.setattr(video_utils, "_resolve_source_captions", lambda *_a, **_k: (None, "none"))
    hdr_geom = VideoGeometry(width=640, height=360, fps=30.0, rotation=0, color_transfer="smpte2084")
    assert hdr_geom.hdr
    with patch.object(video_utils, "probe_video_geometry", return_value=hdr_geom):
        rep4: dict = {}
        assert video_utils.create_optimized_clip(
            src, 1.0, 5.0, tmp_path / "c4.mp4", add_subtitles=False, output_format="vertical_fit",
            keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=rep4,
            fx=FxRenderInput(plan=plan, words=words),
        )
    assert seen_footage[-1][0].name == "source.mp4"

    # 5. Cut-picture fills under aim_enabled(): rejected from direct mode -> Pass 1 source.mp4
    from src.media.cut_picture import Fill

    with patch("src.media.cut_picture.find", return_value=([Fill(start=0.0, end=0.5, source=0.2, moves=False)], [0.5])):
        rep5_fills: dict = {}
        assert video_utils.create_optimized_clip(
            src, 1.0, 5.0, tmp_path / "c5_fills.mp4", add_subtitles=False, output_format="vertical_fit",
            keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=rep5_fills,
            fx=FxRenderInput(plan=plan, words=words),
        )
    assert seen_footage[-1][0].name == "source.mp4"

    # 6. Setup error inside Fleece direct block (e.g. _fleece_base_plan raises) falls back down ladder instead of crashing.
    with patch.object(video_utils, "_fleece_base_plan", side_effect=RuntimeError("boom")):
        rep6: dict = {}
        assert video_utils.create_optimized_clip(
            src, 1.0, 5.0, tmp_path / "c6.mp4", add_subtitles=False, output_format="vertical_fit",
            keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=rep6,
            fx=FxRenderInput(plan=plan, words=words),
        )
    assert rep6["fx_level"] in ("full", "safe", "none")

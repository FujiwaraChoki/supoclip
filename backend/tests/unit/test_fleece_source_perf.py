"""Tests for direct single-pass Fleece base creation and Fleece filtergraph/CRF optimization."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from src import video_utils
from src.edit_fx.contracts import EditStyle, FxPlan
from src.media import common, ffmpeg, fleece
from src.media.common import VERTICAL_SCALE_CHAIN
from src.media.fx_chain import FxRenderInput
from src.media.reframing import build_full_frame_filter


def _make_source_video(path: Path, seconds: int = 12, size: str = "640x360") -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-threads", "2",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=f=440:sample_rate=48000:d={seconds}",
            "-t", str(seconds),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-g", "60", "-threads", "2",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-c:a", "aac", "-b:a", "192k", "-ac", "2",
            str(path),
        ],
        check=True,
    )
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


def test_optimize_filtergraph_string_and_layer_base_crf(monkeypatch):
    raw = f"crop=608:1080:656:0,{VERTICAL_SCALE_CHAIN}"
    monkeypatch.delenv("FFMPEG_UPSCALE_SHARPEN", raising=False)
    opt = ffmpeg.optimize_filtergraph_string(raw)
    assert "convolution=" not in opt
    assert "flags=bicubic" in opt and "flags=lanczos" not in opt

    # keep_sharpen=True preserves foreground lanczos + convolution while optimizing blurred bg.
    kept = ffmpeg.optimize_filtergraph_string(raw, keep_sharpen=True)
    assert "convolution=" in kept and "flags=lanczos" in kept
    fit_kept = ffmpeg.optimize_filtergraph_string(build_full_frame_filter(), keep_sharpen=True)
    assert "boxblur=" in fit_kept and "gblur=" not in fit_kept and "flags=lanczos" in fit_kept

    monkeypatch.setenv("FFMPEG_UPSCALE_SHARPEN", "1")
    assert ffmpeg.optimize_filtergraph_string(raw) == raw

    monkeypatch.delenv("FFMPEG_UPSCALE_SHARPEN", raising=False)
    fit_opt = ffmpeg.optimize_filtergraph_string(build_full_frame_filter())
    assert "boxblur=" in fit_opt and "gblur=" not in fit_opt

    args = ffmpeg.build_layer_base_encode_args()
    assert args[args.index("-crf") + 1] == str(common.INTERMEDIATE_CRF)
    assert args[args.index("-g") + 1] == "60"


def test_build_ranges_audio_preamble():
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


def test_direct_fleece_base_single_and_multi_range_and_fit(tmp_path):
    src = _make_source_video(tmp_path / "recording.mp4", seconds=12, size="640x360")
    words = [{"id": "w0", "text": "Hello", "start": 0.5, "end": 1.0}]
    plan = FxPlan(style=EditStyle(intensity="bold", graphics=True), template="default", seed=1, edit_duration=4.0)

    # 1. Single-range with plan_output (initial generation tee)
    base1 = tmp_path / "base1.mp4"
    plan1 = tmp_path / "plan1.mp4"
    ok, res = video_utils._render_direct_fleece_base(
        source_path=src,
        base_output=base1,
        plan_output=plan1,
        keep_ranges=[(1.0, 5.0)],
        output_offsets=None,
        direct_single_range=True,
        src_size=(640, 360),
        vertical_plan=(f"crop=202:360:218:0,{VERTICAL_SCALE_CHAIN}", "vf"),
        base_plan=plan,
        words=words,
        max_short_side=None,
        scratch_dir=tmp_path,
    )
    assert ok and res is not None and res.ok
    b_streams = _probe_streams(base1)
    assert [s["codec_type"] for s in b_streams] == ["video", "audio"]
    assert (b_streams[0]["width"], b_streams[0]["height"]) == (1080, 1920)
    assert int(b_streams[0]["nb_read_packets"]) == 120
    assert b_streams[0]["color_space"] == "bt709"

    p_streams = _probe_streams(plan1)
    assert [s["codec_type"] for s in p_streams] == ["video"]
    assert (p_streams[0]["width"], p_streams[0]["height"]) == (480, 270)
    assert int(p_streams[0]["nb_read_packets"]) == 120

    # 2. Single-range stored plan (no plan_output) + 720p cap
    base_720 = tmp_path / "base_720.mp4"
    ok2, res2 = video_utils._render_direct_fleece_base(
        source_path=src,
        base_output=base_720,
        plan_output=None,
        keep_ranges=[(1.0, 5.0)],
        output_offsets=None,
        direct_single_range=True,
        src_size=(640, 360),
        vertical_plan=(f"crop=202:360:218:0,{VERTICAL_SCALE_CHAIN}", "vf"),
        base_plan=plan,
        words=words,
        max_short_side=720,
        scratch_dir=tmp_path,
    )
    assert ok2 and res2 is not None and (res2.width, res2.height) == (720, 1280)
    b720_streams = _probe_streams(base_720)
    assert (b720_streams[0]["width"], b720_streams[0]["height"]) == (720, 1280)

    # 3. Multi-range (3 ranges with crossfade) with plan_output
    ranges3 = [(0.5, 2.5), (3.5, 5.5), (6.5, 8.5)]
    dur3 = ffmpeg.rendered_ranges_duration(ranges3)
    plan3 = plan.model_copy(update={"edit_duration": dur3})
    base_m = tmp_path / "base_multi.mp4"
    plan_m = tmp_path / "plan_multi.mp4"
    ok3, res3 = video_utils._render_direct_fleece_base(
        source_path=src,
        base_output=base_m,
        plan_output=plan_m,
        keep_ranges=ranges3,
        output_offsets=None,
        direct_single_range=False,
        src_size=(640, 360),
        vertical_plan=(f"crop=202:360:218:0,{VERTICAL_SCALE_CHAIN}", "vf"),
        base_plan=plan3,
        words=words,
        max_short_side=None,
        scratch_dir=tmp_path,
    )
    assert ok3 and res3 is not None
    bm_streams = _probe_streams(base_m)
    pm_streams = _probe_streams(plan_m)
    assert (bm_streams[0]["width"], bm_streams[0]["height"]) == (1080, 1920)
    assert (pm_streams[0]["width"], pm_streams[0]["height"]) == (480, 270)
    assert abs(float(bm_streams[0]["duration"]) - dur3) < 0.08
    assert abs(float(pm_streams[0]["duration"]) - dur3) < 0.08

    # 4. Complex multi-read vertical_fit graph with plan_output
    base_fit = tmp_path / "base_fit.mp4"
    plan_fit = tmp_path / "plan_fit.mp4"
    ok4, _ = video_utils._render_direct_fleece_base(
        source_path=src,
        base_output=base_fit,
        plan_output=plan_fit,
        keep_ranges=[(1.0, 5.0)],
        output_offsets=None,
        direct_single_range=True,
        src_size=(640, 360),
        vertical_plan=(build_full_frame_filter(), "complex"),
        base_plan=plan,
        words=words,
        max_short_side=None,
        scratch_dir=tmp_path,
    )
    assert ok4
    assert (_probe_streams(base_fit)[0]["width"], _probe_streams(base_fit)[0]["height"]) == (1080, 1920)
    assert (_probe_streams(plan_fit)[0]["width"], _probe_streams(plan_fit)[0]["height"]) == (480, 270)


def test_direct_fleece_skips_pass1_and_falls_back_cleanly_if_fleece_fails(tmp_path, monkeypatch):
    src = _make_source_video(tmp_path / "recording.mp4", seconds=6, size="640x360")
    out = tmp_path / "clip.mp4"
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
    monkeypatch.setattr(video_utils, "_resolve_source_captions", lambda *_a, **_k: (None, "none"))
    monkeypatch.delenv("FX_RUNTIME", raising=False)
    monkeypatch.delenv("FLEECE_RUNTIME", raising=False)

    words = [{"id": "w0", "text": "Hello", "start": 0.5, "end": 1.0, "src_start": 1.5, "src_end": 2.0}]
    plan = FxPlan(style=EditStyle(intensity="bold", graphics=True), template="default", seed=1, edit_duration=4.0)
    report: dict = {}

    # Initial generation: footage is the 480x270 plan proxy, NOT a 1080p Pass 1 encode!
    ok = video_utils.create_optimized_clip(
        src, 1.0, 5.0, out, add_subtitles=False, output_format="vertical_fit",
        keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=report,
        fx=FxRenderInput(plan=plan, words=words),
    )
    assert ok and out.is_file() and report["fx_level"] == "fleece"
    assert len(seen_footage) == 1
    assert seen_footage[0][0].name == "fleece_plan_footage.mp4" and seen_footage[0][1] > 0

    # Stored plan re-render: footage is a 0-byte stub (zero planning proxy encode!).
    out2 = tmp_path / "clip2.mp4"
    report2: dict = {}
    ok2 = video_utils.create_optimized_clip(
        src, 1.0, 5.0, out2, add_subtitles=False, output_format="vertical_fit",
        keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=report2,
        fx=FxRenderInput(plan=plan, words=words, fleece_plan={"version": 1, "words": [], "scenes": []}),
    )
    assert ok2 and out2.is_file() and report2["fx_level"] == "fleece"
    assert seen_footage[1][0].name == "fleece_stub_footage.mp4" and seen_footage[1][1] == 0

    # If Fleece raises after direct mode skipped Pass 1, fallback materializes source_clip_path lazily and succeeds.
    def failing_render_layer(*_a, **_k):
        raise fleece.FleeceError("render", "simulated failure")

    monkeypatch.setattr(fleece, "render_layer", failing_render_layer)
    out3 = tmp_path / "clip3.mp4"
    report3: dict = {}
    ok3 = video_utils.create_optimized_clip(
        src, 1.0, 5.0, out3, add_subtitles=False, output_format="vertical_fit",
        keep_ranges=[(1.0, 5.0)], extend_to_sentence=False, layout_report=report3,
        fx=FxRenderInput(plan=plan, words=words),
    )
    assert ok3 and out3.is_file() and report3["fx_level"] in ("full", "safe", "none")

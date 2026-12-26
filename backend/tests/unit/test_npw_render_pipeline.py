"""Unit and real-FFmpeg tests for NPW PR 1: fused WebP thumbnails, faster encode, parallel pre-analysis & batch render."""

from __future__ import annotations

import json
import struct
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import cv2
import pytest

from src import video_utils
from src.media import common as media_common
from src.media import ffmpeg as media_ffmpeg
from src.services import email_previews
from src.services import video_service as vs_mod


def _make_synthetic_mp4(path: Path, duration: int = 4, size: str = "1280x720") -> None:
    res = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(path),
        ],
        capture_output=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")


def test_inject_fused_thumbnail_args_rewrites_vf_and_filter_complex(tmp_path):
    out_mp4 = tmp_path / "final.mp4"
    out_thumb = tmp_path / "final.thumb.webp"

    vf_cmd = [
        "ffmpeg", "-y", "-filter_threads", "4", "-threads", "2",
        "-i", str(tmp_path / "in.mp4"),
        "-vf", "crop=606:1080:654:0,scale=1080:1920:flags=lanczos,setsar=1",
        "-c:v", "libx264", "-preset", "superfast", "-crf", "21",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(out_mp4),
    ]
    rewritten = media_ffmpeg.inject_fused_thumbnail_args(
        vf_cmd, out_mp4, out_thumb, width=360, quality=75, frame_index=12
    )
    assert rewritten is not None
    assert "-vf" not in rewritten
    assert "-filter_complex" in rewritten
    assert "-filter_complex_threads" in rewritten
    fc = rewritten[rewritten.index("-filter_complex") + 1]
    assert "split=2[vmain][vth_src]" in fc
    assert "trim=start_frame=12:end_frame=13" in fc
    assert "scale=360:-2:flags=fast_bilinear[vth_out]" in fc
    assert "-map" in rewritten and "[vmain]" in rewritten
    assert "[vth_out]" in rewritten and "libwebp" in rewritten
    assert rewritten[-1] == str(out_thumb)

    # Complex filtergraph preserves existing graph and appends split on the mapped video pad.
    fc_cmd = [
        "ffmpeg", "-y", "-filter_complex_threads", "4", "-i", str(tmp_path / "in.mp4"),
        "-filter_complex", "[0:v]scale=1080:1920[vout]",
        "-map", "[vout]", "-map", "0:a?",
        "-c:v", "libx264", "-c:a", "aac", str(out_mp4),
    ]
    rewritten_fc = media_ffmpeg.inject_fused_thumbnail_args(fc_cmd, out_mp4, out_thumb, frame_index=8)
    assert rewritten_fc is not None
    fc2 = rewritten_fc[rewritten_fc.index("-filter_complex") + 1]
    assert "[0:v]scale=1080:1920[vout];[vout]split=2[vmain][vth_src]" in fc2
    assert rewritten_fc[rewritten_fc.index("-map") + 1] == "[vmain]"
    assert rewritten_fc[-1] == str(out_thumb)

    # Stream copy and unmatched output path are left untouched.
    copy_cmd = ["ffmpeg", "-y", "-i", "a.mp4", "-c", "copy", str(out_mp4)]
    assert media_ffmpeg.inject_fused_thumbnail_args(copy_cmd, out_mp4, out_thumb) is None
    assert media_ffmpeg.inject_fused_thumbnail_args(vf_cmd, tmp_path / "other.mp4", out_thumb) is None


def test_run_ffmpeg_command_retries_original_when_fused_thumbnail_fails(tmp_path, monkeypatch):
    out_mp4 = tmp_path / "final.mp4"
    out_thumb = tmp_path / "final.thumb.webp"
    seen_cmds = []

    def fake_run(cmd, **_kwargs):
        seen_cmds.append(list(cmd))
        if len(seen_cmds) == 1:
            out_thumb.write_bytes(b"corrupt")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="libwebp error")
        out_mp4.write_bytes(b"ok-mp4")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(media_ffmpeg.subprocess, "run", fake_run)
    orig_cmd = [
        "ffmpeg", "-y", "-i", "in.mp4",
        "-vf", "scale=1080:1920",
        "-c:v", "libx264", str(out_mp4),
    ]
    with media_ffmpeg.fused_webp_thumbnail(out_mp4, out_thumb):
        res = media_ffmpeg.run_ffmpeg_command(orig_cmd)

    assert res.returncode == 0
    assert len(seen_cmds) == 2
    assert "libwebp" in seen_cmds[0]
    assert "libwebp" not in seen_cmds[1]
    assert seen_cmds[1] == media_ffmpeg.inject_bounded_thread_args(orig_cmd, active_encodes=1)
    assert not out_thumb.exists()


def test_mp4_mvhd_duration_parses_real_mp4_without_ffprobe_and_skips_fragmented(tmp_path, monkeypatch):
    src = tmp_path / "sample.mp4"
    _make_synthetic_mp4(src, duration=3, size="320x240")

    # Compare pure-Python parser with real ffprobe.
    parsed = media_ffmpeg._mp4_mvhd_duration(src)
    assert parsed is not None
    assert abs(parsed - 3.0) <= 0.15

    # ffprobe_duration must use the pure-Python fast path with ZERO subprocess spawns.
    media_ffmpeg._PROBE_CACHE.clear()
    with patch.object(media_ffmpeg.subprocess, "run", side_effect=AssertionError("ffprobe must not run")):
        dur = media_ffmpeg.ffprobe_duration(src)
    assert abs(dur - parsed) < 1e-6

    # Fragmented MP4 containing an mvex box inside moov must return None so ffprobe handles it.
    frag = tmp_path / "frag.mp4"
    mvhd_body = bytearray(28)
    struct.pack_into(">II", mvhd_body, 12, 1000, 5000)
    mvhd_box = struct.pack(">I4s", 8 + len(mvhd_body), b"mvhd") + bytes(mvhd_body)
    mvex_box = struct.pack(">I4s", 8, b"mvex")
    moov_box = struct.pack(">I4s", 8 + len(mvhd_box) + len(mvex_box), b"moov") + mvhd_box + mvex_box
    frag.write_bytes(moov_box)
    assert media_ffmpeg._mp4_mvhd_duration(frag) is None


def test_create_optimized_clip_fuses_webp_thumbnail_and_accelerates_email_preview(tmp_path):
    src = tmp_path / "src.mp4"
    out = tmp_path / "clip_1.mp4"
    _make_synthetic_mp4(src, duration=4, size="1280x720")

    ok = video_utils.create_optimized_clip(
        src,
        0.5,
        3.5,
        out,
        add_subtitles=False,
        output_format="vertical_fit",
        keep_ranges=[(0.5, 3.5)],
        extend_to_sentence=False,
        max_short_side=720,
    )
    assert ok is True
    assert out.is_file() and out.stat().st_size > 1024
    assert media_ffmpeg.ffprobe_video_size(out) == (720, 1280)
    assert media_ffmpeg.ffprobe_has_audio(out) is True

    thumb = media_ffmpeg.clip_thumbnail_path(out)
    assert thumb.is_file() and 500 < thumb.stat().st_size < 100_000
    decoded = cv2.imread(str(thumb), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape[1] == media_ffmpeg.THUMBNAIL_DEFAULT_WIDTH
    assert decoded.shape[0] > decoded.shape[1]

    # Email preview must reuse <clip_stem>.thumb.webp with zero ffmpeg/ffprobe spawns!
    with patch.object(email_previews.subprocess, "run", side_effect=AssertionError("subprocess not expected")):
        preview = email_previews.clip_preview(out, "Fast clip")
    assert preview is not None
    assert preview.image[:2] == b"\xff\xd8"  # valid JPEG
    assert preview.title == "Fast clip"


def test_parallel_pre_analysis_overlaps_vertical_plan_and_source_captions(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    out = tmp_path / "out.mp4"
    _make_synthetic_mp4(src, duration=3, size="640x360")
    src.with_suffix(".transcript_cache.json").write_text(
        json.dumps({"version": 2, "words": [{"text": "hello", "start": 200, "end": 800}], "utterances": [], "text": "hello"}),
        encoding="utf-8",
    )

    from src.media import edge_shots, source_captions

    barrier_lock = threading.Lock()
    active = 0
    peak_active = 0

    def slow_edges(*_args, **_kwargs):
        nonlocal active, peak_active
        with barrier_lock:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.06)
        with barrier_lock:
            active -= 1
        return False

    orig_build_plan = video_utils._DEFAULT_BUILD_VERTICAL_FILTER_PLAN

    def slow_plan(*args, **kwargs):
        nonlocal active, peak_active
        with barrier_lock:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.06)
        with barrier_lock:
            active -= 1
        return (f"crop=202:360:219:0,{media_common.VERTICAL_SCALE_CHAIN}", "vf", None)

    def slow_captions(*_args, **_kwargs):
        nonlocal active, peak_active
        with barrier_lock:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.06)
        with barrier_lock:
            active -= 1
        return None

    monkeypatch.setattr(edge_shots, "has_stray_edge_shots_in_ranges", slow_edges)
    monkeypatch.setattr(video_utils, "build_vertical_filter_plan", slow_plan)
    monkeypatch.setattr(video_utils, "_DEFAULT_BUILD_VERTICAL_FILTER_PLAN", slow_plan)
    monkeypatch.setattr(source_captions, "analyze_source_captions", slow_captions)

    try:
        ok = video_utils.create_optimized_clip(
            src, 0.2, 2.6, out,
            add_subtitles=True, output_format="vertical",
            keep_ranges=[(0.2, 2.6)], extend_to_sentence=False,
        )
    finally:
        monkeypatch.setattr(video_utils, "_DEFAULT_BUILD_VERTICAL_FILTER_PLAN", orig_build_plan)

    assert ok is True
    assert peak_active >= 2, f"Expected concurrent pre-analysis overlap, got peak_active={peak_active}"


def test_create_clips_from_segments_runs_in_parallel_and_preserves_order_and_short_side(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"src")
    out_dir = tmp_path / "clips"

    lock = threading.Lock()
    active = 0
    peak_active = 0
    seen_short_sides = []

    def fake_create(video_path, start, end, clip_path, *args, max_short_side=None, **kwargs):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
            seen_short_sides.append(max_short_side)
        # Make clip 1 slower than clip 2 to prove ordering stays deterministic.
        time.sleep(0.08 if start < 5.0 else 0.02)
        Path(clip_path).write_bytes(b"mp4")
        with lock:
            active -= 1
        return True

    class _Cfg:
        clip_render_concurrency = 3

    monkeypatch.setattr(video_utils, "get_config", lambda: _Cfg())
    monkeypatch.setattr(video_utils, "create_optimized_clip", fake_create)
    monkeypatch.setattr(video_utils, "_DEFAULT_CREATE_OPTIMIZED_CLIP", fake_create)
    monkeypatch.setattr(video_utils, "rendered_clip_duration", lambda *_a, **_kw: 5.0)
    monkeypatch.setattr(video_utils, "save_clip_source_ranges", lambda *_a, **_kw: None)
    monkeypatch.setattr(video_utils, "save_clip_broll", lambda *_a, **_kw: None)
    monkeypatch.setattr(video_utils, "save_clip_vertical_layout", lambda *_a, **_kw: None)

    segments = [
        {"start_time": "00:00", "end_time": "00:05", "text": "one", "relevance_score": 0.9, "reasoning": "r1"},
        {"start_time": "00:10", "end_time": "00:15", "text": "two", "relevance_score": 0.8, "reasoning": "r2"},
        {"start_time": "00:20", "end_time": "00:25", "text": "three", "relevance_score": 0.7, "reasoning": "r3"},
    ]
    clips = video_utils.create_clips_from_segments(
        src, segments, out_dir, add_subtitles=False, max_short_side=720
    )

    assert peak_active >= 2
    assert [c["clip_id"] for c in clips] == [1, 2, 3]
    assert [c["start_time"] for c in clips] == ["00:00", "00:10", "00:20"]
    assert seen_short_sides == [720, 720, 720]


@pytest.mark.asyncio
async def test_create_video_clips_fuses_max_short_side_and_skips_second_encode(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"src")

    captured_kwargs = {}

    def fake_batch(video_path, segments, output_dir, *args, max_short_side=None, **kwargs):
        captured_kwargs["max_short_side"] = max_short_side
        clip = Path(output_dir) / "c1.mp4"
        clip.write_bytes(b"mp4")
        return [{"clip_id": 1, "filename": "c1.mp4", "path": str(clip), "duration": 10.0, "keep_ranges": [(0.0, 10.0)]}]

    duration_calls = 0

    def fake_duration(*_a, **_kw):
        nonlocal duration_calls
        duration_calls += 1
        return 10.0

    monkeypatch.setattr(vs_mod, "create_clips_with_transitions", fake_batch)
    monkeypatch.setattr(vs_mod, "cap_video_short_side", lambda *_a, **_kw: False)
    monkeypatch.setattr(vs_mod, "rendered_clip_duration", fake_duration)

    clips = await vs_mod.VideoService.create_video_clips(
        src,
        [{"start_time": "00:00", "end_time": "00:10", "text": "a", "relevance_score": 0.9, "reasoning": "r"}],
        max_short_side=720,
    )
    assert captured_kwargs["max_short_side"] == 720
    assert len(clips) == 1
    assert duration_calls == 0


def test_final_x264_params_applied_in_build_final_video_encode_args():
    args = media_ffmpeg.build_final_video_encode_args()
    assert args[args.index("-preset") + 1] == media_common.FINAL_VIDEO_PRESET
    assert args[args.index("-crf") + 1] == str(media_common.FINAL_VIDEO_CRF)
    assert args[args.index("-x264-params") + 1] == media_common.FINAL_X264_PARAMS


def test_inject_bounded_thread_args_scales_for_single_and_concurrent_renders(monkeypatch):
    monkeypatch.delenv("FFMPEG_FILTER_THREADS", raising=False)
    monkeypatch.delenv("FFMPEG_ENCODE_THREADS", raising=False)
    monkeypatch.setattr(media_ffmpeg.os, "cpu_count", lambda: 32)
    monkeypatch.setattr(media_ffmpeg.os, "sched_getaffinity", lambda pid: set(range(32)), raising=False)
    base_cmd = ["ffmpeg", "-y", "-i", "in.mp4", "-vf", "scale=1080:1920", "-c:v", "libx264", "-threads", "4", "out.mp4"]

    # 1..4 active encodes on 32 CPUs -> enc=8, filter=4, decoder=4.
    single = media_ffmpeg.inject_bounded_thread_args(base_cmd, active_encodes=1)
    assert single[single.index("-filter_threads") + 1] == "4"
    assert single[single.index("-filter_complex_threads") + 1] == "4"
    first_i = single.index("-i")
    assert single[first_i - 2 : first_i] == ["-threads", "4"]
    assert single[single.index("-c:v") :] == ["-c:v", "libx264", "-threads", "8", "out.mp4"]

    # 8 active encodes on 32 CPUs -> enc=4, filter=2, decoder=2.
    heavy = media_ffmpeg.inject_bounded_thread_args(base_cmd, active_encodes=8)
    assert heavy[heavy.index("-filter_threads") + 1] == "2"
    assert heavy[heavy.index("-filter_complex_threads") + 1] == "2"
    h_first_i = heavy.index("-i")
    assert heavy[h_first_i - 2 : h_first_i] == ["-threads", "2"]
    assert heavy[heavy.index("-c:v") :] == ["-c:v", "libx264", "-threads", "4", "out.mp4"]

    # Stream-copy, rawvideo/null probes, and ffprobe are left untouched.
    copy_cmd = ["ffmpeg", "-y", "-i", "in.mp4", "-c", "copy", "out.mp4"]
    assert media_ffmpeg.inject_bounded_thread_args(copy_cmd, active_encodes=4) == copy_cmd
    raw_cmd = ["ffmpeg", "-y", "-i", "in.mp4", "-vf", "scale=320:-2", "-f", "rawvideo", "-"]
    assert media_ffmpeg.inject_bounded_thread_args(raw_cmd, active_encodes=4) == raw_cmd
    probe_cmd = ["ffprobe", "-v", "error", "in.mp4"]
    assert media_ffmpeg.inject_bounded_thread_args(probe_cmd, active_encodes=4) == probe_cmd

    # A four-CPU cpuset on the same host reduces both filter and encoder budgets.
    monkeypatch.setattr(media_ffmpeg.os, "sched_getaffinity", lambda pid: {0, 1, 2, 3})
    pinned = media_ffmpeg.inject_bounded_thread_args(base_cmd, active_encodes=1)
    assert pinned[pinned.index("-filter_threads") + 1] == "2"
    assert pinned[pinned.index("-i") - 1] == "2"
    assert pinned[-2] == "4"

    # Env override FFMPEG_FILTER_THREADS=0 disables injection.
    monkeypatch.setenv("FFMPEG_FILTER_THREADS", "0")
    assert media_ffmpeg.inject_bounded_thread_args(base_cmd, active_encodes=4) == base_cmd


def test_optimize_render_filtergraph_rewrites_heavy_filters_and_respects_optout(monkeypatch):
    monkeypatch.delenv("FFMPEG_UPSCALE_SHARPEN", raising=False)
    cmd = [
        "ffmpeg", "-y", "-i", "in.mp4",
        "-filter_complex",
        "[0:v]delogo=x=80:y=870:w=1760:h=140:enable='between(t,0,10)',"
        "split[whole][patch];[patch]crop=1760:140:80:870,gblur=sigma=12[soft];"
        "[whole][soft]overlay=80:870:enable='between(t,0,10)'[painted];"
        "[painted]split=2[bg][ft];"
        "[bg]scale=270:480:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=270:480,gblur=sigma=7:steps=2,scale=1080:1920:flags=bilinear[bgo];"
        "[ft]crop=608:1080:0:0,scale=1080:1920:flags=lanczos,format=yuv420p,convolution=0m=0 -18 0 -18 172 -18 0 -18 0:0rdiv=0.01,setsar=1[fto]",
        "-c:v", "libx264", "out.mp4",
    ]
    opt = media_ffmpeg.optimize_render_filtergraph(cmd)
    fc = opt[opt.index("-filter_complex") + 1]
    assert "delogo=x=80:y=870:w=1760:h=140:enable='between(t,0,10)'[painted]" in fc
    assert "gblur=sigma=12" not in fc
    assert "convolution=" not in fc
    assert "flags=lanczos" not in fc
    assert "gblur=sigma=7" not in fc
    assert "scale=135:240" in fc and "boxblur=2:1" in fc
    assert "scale=1080:1920:flags=bicubic" in fc
    assert "scale=1080:1920:flags=fast_bilinear" in fc

    monkeypatch.setenv("FFMPEG_UPSCALE_SHARPEN", "1")
    assert media_ffmpeg.optimize_render_filtergraph(cmd) == cmd


def test_probe_hw_encoder_skips_unlisted_encoders_without_probe_spawn(monkeypatch):
    monkeypatch.setattr(media_ffmpeg, "_AVAILABLE_ENCODERS", frozenset({"libx264"}))
    called = False

    def fail_run(*_a, **_kw):
        nonlocal called
        called = True
        raise AssertionError("should not spawn probe for unlisted encoder")

    monkeypatch.setattr(media_ffmpeg.subprocess, "run", fail_run)
    assert media_ffmpeg._probe_hw_encoder("h264_nvenc") is False
    assert called is False

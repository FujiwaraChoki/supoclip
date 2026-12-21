"""Unit tests for A-Z pipeline performance optimizations."""
from __future__ import annotations

import json
import subprocess
import threading
import time
from unittest.mock import MagicMock, patch

import numpy as np

from src.media import edge_shots
from src.media import ffmpeg as media_ffmpeg
from src.media import reframing
from src.media import source_captions
from src.media import transcription
from src.media.scene_context import ContextAnalyzer


def test_probe_media_cached_deduplicates_calls_and_singleflights(tmp_path, monkeypatch):
    sample = tmp_path / "clip.mp4"
    sample.write_bytes(b"fake-video-bytes")

    calls = 0
    payload = {
        "format": {"duration": "32.5"},
        "streams": [
            {"codec_type": "video", "width": 1920, "height": 1080},
            {"codec_type": "audio", "index": 1, "tags": {"language": "eng"}, "disposition": {"default": 1}},
        ],
    }

    def fake_run(cmd, timeout=900):
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(media_ffmpeg, "run_ffmpeg_command", fake_run)
    monkeypatch.setattr(media_ffmpeg, "_DEFAULT_RUN_FFMPEG_COMMAND", fake_run)
    media_ffmpeg._PROBE_CACHE.clear()
    media_ffmpeg._PROBE_INFLIGHT.clear()

    results = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        size = media_ffmpeg.ffprobe_video_size(sample)
        dur = media_ffmpeg.ffprobe_duration(sample)
        has_a = media_ffmpeg.ffprobe_has_audio(sample)
        a_idx = media_ffmpeg.select_audio_stream_index(sample, preferred_language="en")
        results.append((size, dur, has_a, a_idx))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert calls == 1
    assert len(results) == 4
    assert all(r == ((1920, 1080), 32.5, True, 0) for r in results)


def test_can_fuse_multi_range_and_stitch_preamble_lifts_static_crop():
    dense = [(0.1, 8.8), (11.8, 20.4), (23.4, 32.4)]
    assert media_ffmpeg.can_fuse_multi_range(dense) is True
    assert media_ffmpeg.can_fuse_multi_range([(0.0, 10.0)]) is False
    # Out-of-order (hook teaser) is not fused.
    assert media_ffmpeg.can_fuse_multi_range([(20.0, 25.0), (0.0, 10.0)]) is False
    # Sparse ranges spanning >120s with >3x span/kept ratio are not fused.
    assert media_ffmpeg.can_fuse_multi_range([(0.0, 5.0), (200.0, 205.0)]) is False

    parts, v_label, a_label = media_ffmpeg.build_ranges_stitch_preamble(
        dense,
        [(0, 0.1), (0, 0.1), (0, 0.1)],
        audio_stream=0,
        pre_video_filter="crop=606:1080:x='654':y=0",
        share_pre_filter=True,
    )
    graph = ";".join(parts)
    # One shared fps+tpad+split per source input, with pre-crop lifted before fps/tpad/xfade.
    assert graph.count("fps=30:start_time=0") == 1
    assert "crop=606:1080:x='654':y=0,fps=30:start_time=0,tpad=stop=-1:stop_mode=clone,split=3" in graph
    assert "xfade=" in graph
    assert "acrossfade=" in graph
    # Leading/trailing audio edge fades are preserved on fused multi-range audio.
    assert "afade=t=in:" in graph
    assert "afade=t=out:" in graph
    assert v_label == "[st_vx2]"
    assert a_label == "[st_afinal]"


def test_try_native_complex_cap_scales_relative_graphs_and_skips_absolute_ones():
    ff_graph = reframing.build_full_frame_filter(
        fit_windows=[(0.0, 10.0, 606, 654), (10.0, 20.0, None, 0)]
    )
    scaled = reframing._try_native_complex_cap(ff_graph, 720, 1280)
    assert scaled is not None
    assert "scale=720:1280" in scaled
    assert "scale=720:-2" in scaled
    assert "scale=1080:1920" not in scaled

    # Absolute overlay coordinates or stacked layouts must NOT be rewritten.
    abs_graph = "[0:v]scale=1080:1920[bg];[bg][fg]overlay=120:340[vout]"
    assert reframing._try_native_complex_cap(abs_graph, 720, 1280) is None
    vstack_graph = "[0:v]scale=1080:1920[a];[a][b]vstack[vout]"
    assert reframing._try_native_complex_cap(vstack_graph, 720, 1280) is None


def test_detect_rendered_caption_band_hoists_fps_for_time_invariant_vf(monkeypatch, tmp_path):
    captured_cmds = []

    def fake_run(cmd, capture_output=True, timeout=60):
        captured_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"\x00" * (540 * 960), stderr=b"")

    monkeypatch.setattr(source_captions.subprocess, "run", fake_run)
    source_captions.detect_rendered_caption_band(
        tmp_path / "in.mp4",
        "crop=606:1080:654:0,scale=1080:1920:flags=lanczos,setsar=1",
        "vf",
        30.0,
    )
    vf = captured_cmds[0][captured_cmds[0].index("-vf") + 1]
    assert vf.startswith("fps=")
    assert vf.index("fps=") < vf.index("scale=1080:1920")

    # Time-varying expressions keep fps AFTER the crop filter.
    captured_cmds.clear()
    source_captions.detect_rendered_caption_band(
        tmp_path / "in.mp4",
        "crop=606:1080:x='if(lt(t\\,5)\\,100\\,500)':y=0,scale=1080:1920:flags=lanczos",
        "vf",
        30.0,
    )
    vf_dyn = captured_cmds[0][captured_cmds[0].index("-vf") + 1]
    assert vf_dyn.index("scale=1080:1920") < vf_dyn.index("fps=")


def test_context_analyzer_merged_text_pass_matches_legacy_helpers():
    gray = np.full((270, 480), 240, dtype=np.uint8)
    for i in range(10):
        x0 = 40 + i * 16
        gray[120:130, x0 : x0 + 8] = 20

    merged_comp, merged_lines = ContextAnalyzer._text_components_and_lines(gray)
    legacy_comp = ContextAnalyzer._text_components(gray)
    legacy_lines = ContextAnalyzer._text_lines(gray)
    assert len(merged_comp) == len(legacy_comp)
    assert merged_lines == legacy_lines


def test_prepare_audio_passthrough_skips_ffmpeg_for_compact_audio(tmp_path):
    audio_file = tmp_path / "podcast.m4a"
    audio_file.write_bytes(b"0" * 1024)

    with patch.object(transcription, "run_ffmpeg_command") as mock_ffmpeg:
        out = transcription._prepare_audio_for_transcription(audio_file)
    assert out == audio_file
    mock_ffmpeg.assert_not_called()


def test_resolve_video_encoder_falls_back_to_libx264_for_unknown_hw_encoder(monkeypatch):
    media_ffmpeg._HW_ENCODER_CACHE.clear()
    monkeypatch.setattr(media_ffmpeg, "_probe_hw_encoder", lambda enc: False)
    fake_cfg = MagicMock(ffmpeg_video_encoder="h264_nvenc")
    monkeypatch.setattr(media_ffmpeg, "get_config", lambda: fake_cfg)
    assert media_ffmpeg.resolve_video_encoder() == "libx264"


def test_has_stray_edge_shots_in_ranges_detects_stray_and_clean_edges(monkeypatch, tmp_path):
    steady = np.full((30, 36, 64), 120.0, dtype=np.float32)
    monkeypatch.setattr(edge_shots, "_frames", lambda *_args, **_kwargs: steady)
    assert edge_shots.has_stray_edge_shots_in_ranges(tmp_path / "v.mp4", [(10.0, 40.0)], 30.0) is False

    # Inject a sharp scene cut 3 frames from the start (0.10s < EDGE_CUT_WINDOW).
    with_stray = steady.copy()
    with_stray[:3] = 20.0
    with_stray[3:] = 220.0
    monkeypatch.setattr(edge_shots, "_frames", lambda *_args, **_kwargs: with_stray)
    assert edge_shots.has_stray_edge_shots_in_ranges(tmp_path / "v.mp4", [(10.0, 40.0)], 30.0) is True


def test_apply_source_mask_filter_and_native_cap_preserve_mask_coords():
    mask = "[0:v]delogo=x=100:y=800:w=800:h=120,split[whole][patch];[patch]crop=800:120:100:800,gblur=sigma=8[soft];[whole][soft]overlay=100:800[painted]"
    vf = "crop=606:1080:654:0,scale=1080:1920:flags=lanczos,setsar=1"
    combined, mode = source_captions.apply_source_mask_filter(vf, "vf", mask)
    assert mode == "complex"
    assert combined.startswith(mask + ";[painted]")
    assert combined.endswith("[vout]")

    # Native 720p cap scales output scale=1080:1920 -> 720:1280 while leaving source-space delogo/overlay untouched.
    scaled = reframing._try_native_complex_cap(combined, 720, 1280)
    assert scaled is not None
    assert "overlay=100:800[painted];" in scaled
    assert "scale=720:1280" in scaled
    assert "scale=1080:1920" not in scaled


def test_screen_text_ocr_cache_reuses_full_frame_for_read_top_subset(tmp_path):
    from src.media import screen_text

    sample = tmp_path / "video.mp4"
    sample.write_bytes(b"0" * 64)
    sig = screen_text._ocr_file_sig(sample)
    assert sig is not None
    full_key = screen_text._ocr_cache_key(sig, 5.0, None)
    top_word = screen_text.ScreenWord("chrome", 0.1, 0.01, 0.2, 0.03, 95.0)
    body_word = screen_text.ScreenWord("caption", 0.3, 0.80, 0.5, 0.85, 95.0)
    screen_text._ocr_cache_store(full_key, [top_word, body_word])

    sub_key = screen_text._ocr_cache_key(sig, 5.0, (0.04, 1.0))
    hit, words = screen_text._ocr_cache_lookup(sub_key)
    assert hit is True
    assert words == [body_word]

    # Failed OCR reads (None) must NOT be cached.
    none_key = screen_text._ocr_cache_key(sig, 9.0, None)
    screen_text._ocr_cache_store(none_key, None)
    hit_none, _ = screen_text._ocr_cache_lookup(none_key)
    assert hit_none is False


def test_build_analysis_range_args_runs_vf_after_concat(tmp_path):
    ranges = [(1.0, 4.0), (6.0, 9.5), (12.0, 15.2)]
    _in_args, flt_args = media_ffmpeg.build_analysis_range_args(
        tmp_path / "src.mp4", ranges, "fps=3.000,scale=480:270:flags=bilinear"
    )
    graph = flt_args[flt_args.index("-filter_complex") + 1]
    assert graph.startswith("[0:v]split=3[as0][as1][as2];")
    assert graph.index("concat=n=3:v=1:a=0[aconcat]") < graph.index("fps=3.000,scale=480:270:flags=bilinear[aout]")


def test_detect_rendered_caption_band_splits_multi_read_complex_graph(monkeypatch, tmp_path):
    captured = []

    def fake_run(cmd, capture_output=True, timeout=60):
        captured.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"\x00" * (540 * 960), stderr=b"")

    monkeypatch.setattr(source_captions.subprocess, "run", fake_run)
    multi_read = "[0:v]crop=606:1080:0:0[a];[0:v]crop=606:1080:500:0[b];[a][b]overlay=0:0[vout]"
    source_captions.detect_rendered_caption_band(
        tmp_path / "src.mp4",
        multi_read,
        "complex",
        10.0,
        keep_ranges=[(1.0, 6.0), (8.0, 13.0)],
    )
    fc = captured[0][captured[0].index("-filter_complex") + 1]
    assert "[aout]split=2[rcap0][rcap1];" in fc
    assert "[rcap0]crop=" in fc
    assert "[rcap1]crop=" in fc


def test_fused_multi_range_render_executes_cleanly_in_ffmpeg(tmp_path):
    """End-to-end execution of a fused multi-range graph (crossfade + mask + ASS + 720p cap) in real ffmpeg."""
    src = tmp_path / "src.mp4"
    out = tmp_path / "out.mp4"
    ass = tmp_path / "subs.ass"

    gen = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=8",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(src),
        ],
        capture_output=True,
        timeout=60,
    )
    assert gen.returncode == 0, gen.stderr.decode("utf-8", "replace")

    ass.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
        "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Sans,48,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.20,0:00:02.00,Default,,0,0,0,,Hello Fused World\n",
        encoding="utf-8",
    )

    ranges = [(0.5, 2.5), (3.5, 5.5), (6.0, 7.5)]
    mask = (
        "[0:v]delogo=x=100:y=560:w=600:h=80,split[whole][patch];"
        "[patch]crop=600:80:100:560,gblur=sigma=8[soft];"
        "[whole][soft]overlay=100:560[painted]"
    )
    base_vf = f"crop=404:720:438:0,{reframing.VERTICAL_SCALE_CHAIN}"
    masked_graph, masked_mode = source_captions.apply_source_mask_filter(base_vf, "vf", mask)

    ok, _w, _h = reframing.render_reframed_clip_ffmpeg(
        src,
        out,
        "vertical",
        subtitle_ass_path=ass,
        vertical_plan=(masked_graph, masked_mode),
        max_short_side=720,
        input_ranges=ranges,
        input_audio_stream=0,
    )
    assert ok is True
    assert out.exists() and out.stat().st_size > 1024
    assert media_ffmpeg.ffprobe_video_size(out) == (720, 1280)
    assert media_ffmpeg.ffprobe_has_audio(out) is True
    expected = media_ffmpeg.rendered_ranges_duration(ranges)
    actual = media_ffmpeg.ffprobe_duration(out)
    assert abs(actual - expected) <= 0.25, f"duration mismatch: actual={actual:.3f}s expected={expected:.3f}s"


def test_direct_render_failure_falls_back_to_two_pass_intermediate(tmp_path, monkeypatch):
    from src import video_utils

    src = tmp_path / "src.mp4"
    out = tmp_path / "out.mp4"
    gen = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=4",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=4",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(src),
        ],
        capture_output=True,
        timeout=60,
    )
    assert gen.returncode == 0

    # Fail only the first (direct) call to render_reframed_clip_ffmpeg; let the fallback succeed.
    real_render = video_utils._DEFAULT_RENDER_REFRAMED_CLIP
    calls = []

    def flaky_render(*args, **kwargs):
        calls.append(("input_start" in kwargs or "input_ranges" in kwargs))
        if len(calls) == 1:
            return False, 1080, 1920
        return real_render(*args, **kwargs)

    # Keep _DEFAULT_RENDER_REFRAMED_CLIP aligned so direct single-pass mode activates first.
    monkeypatch.setattr(video_utils, "render_reframed_clip_ffmpeg", flaky_render)
    monkeypatch.setattr(video_utils, "_DEFAULT_RENDER_REFRAMED_CLIP", flaky_render)

    ok = video_utils.create_optimized_clip(
        src,
        0.5,
        2.5,
        out,
        add_subtitles=False,
        output_format="vertical_fit",
        keep_ranges=[(0.5, 2.5)],
        extend_to_sentence=False,
    )
    assert ok is True
    assert out.exists() and out.stat().st_size > 1024
    # First attempt used direct kwargs; second attempt materialized Pass 1 without direct kwargs.
    assert calls == [True, False]


def test_compositor_and_stacked_overlap_use_trim_concat_instead_of_overlay_enable():
    from src.media.speaker_framing import build_stacked_overlap_filter

    comp = reframing.build_vertical_compositor_filter(
        "crop=606:1080:x='657':y=0,scale=1080:1920:flags=lanczos,setsar=1",
        face_intervals=[(0.0, 8.0)],
        fit_intervals=[(8.0, 16.0)],
    )
    assert "concat=n=2:v=1:a=0[vout]" in comp
    assert "overlay=0:0:enable=" not in comp

    stacked = build_stacked_overlap_filter(
        "crop=606:1080:x='200':y=0,scale=1080:1920:flags=lanczos,setsar=1",
        1920,
        1080,
        [
            {"cx": 400.0, "cy": 300.0, "w": 180.0, "h": 220.0, "support": 0.9},
            {"cx": 1400.0, "cy": 300.0, "w": 180.0, "h": 220.0, "support": 0.9},
        ],
        [(5.0, 10.0)],
        duration=10.0,
    )
    assert "concat=n=2:v=1:a=0[vout]" in stacked
    assert "overlay=0:0:enable=" not in stacked


def test_compositor_keeps_overlays_for_irregular_spans():
    for start in (0.8, 1.01, 1.9):
        graph = reframing.build_vertical_compositor_filter(
            "null", [(0.0, 1.0)], [(start, 2.0)]
        )
        assert "overlay=0:0:enable=" in graph
        assert "concat=" not in graph

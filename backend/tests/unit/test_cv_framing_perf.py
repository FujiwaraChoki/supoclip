"""Unit and parity tests for unified ClipFramePack cache and CV/framing speedups."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from src.context_pool import ContextPool
from src.edit_fx import env
from src.media import (
    call_split,
    frame_pack,
    interview_layout,
    letterbox,
    reframing,
    scene_context,
)

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="FFmpeg required",
)


def _make_sample_video(path: Path, *, duration: float = 4.0, width: int = 640, height: int = 360) -> None:
    res = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=24:duration={duration}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(path),
        ],
        capture_output=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")


@needs_ffmpeg
def test_analysis_frames_are_decoded_once_and_reused_with_identical_results(tmp_path, monkeypatch):
    video = tmp_path / "shared.mp4"
    _make_sample_video(video, duration=4.0)
    frame_pack.clear_frame_pack_cache()

    def no_decode(*_args, **_kwargs):
        raise AssertionError("the pack must come from the streamed analysis decode")

    monkeypatch.setattr(frame_pack, "_decode_pack", no_decode)

    # The first analysis streams its decode as before and keeps the frames for the stages after it.
    first = reframing.analyze_vertical_clip(video, clip_start=0.0, clip_duration=4.0)
    track, _cuts, face_samples, ctx = first
    assert len(track) >= 10 and len(face_samples) == len(track) == len(ctx)
    pack = frame_pack.get_clip_frame_pack(video, clip_start=0.0, clip_duration=4.0, create=False)
    assert pack is not None and pack.count == len(track)

    # The same slice analyzed again reads the kept frames and gets exactly the same answer.
    again = reframing.analyze_vertical_clip(video, clip_start=0.0, clip_duration=4.0)
    assert again[0] == first[0] and again[1] == first[1] and again[2] == first[2]
    assert again[3] == first[3]

    # The call-split probe samples the kept frames instead of decoding the clip again.
    grey = call_split.read_probe_frames(video, 4.0, clip_start=0.0, clip_duration=4.0)
    assert grey is not None and len(grey) >= call_split.MIN_FRAMES
    assert grey.shape[2] == call_split.PROBE_W


@needs_ffmpeg
def test_clip_frame_pack_singleflights_concurrent_callers(tmp_path, monkeypatch):
    video = tmp_path / "concurrent.mp4"
    _make_sample_video(video, duration=3.0)
    frame_pack.clear_frame_pack_cache()

    calls = 0
    real_decode = frame_pack._decode_pack

    def slow_decode(*args, **kwargs):
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return real_decode(*args, **kwargs)

    monkeypatch.setattr(frame_pack, "_decode_pack", slow_decode)

    results = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        results.append(frame_pack.get_clip_frame_pack(video, clip_start=0.0, clip_duration=3.0))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert calls == 1
    assert len(results) == 4
    assert all(r is not None and r is results[0] for r in results)


@needs_ffmpeg
def test_frame_changes_cache_deduplicates_calls(tmp_path, monkeypatch):
    video = tmp_path / "cuts.mp4"
    _make_sample_video(video, duration=2.0)
    interview_layout._FC_CACHE.clear()
    interview_layout._FC_INFLIGHT.clear()

    calls = 0
    real_run = interview_layout._DEFAULT_SUBPROCESS_RUN

    def counting_run(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_run(*args, **kwargs)

    # Keep _DEFAULT_SUBPROCESS_RUN aligned so cache stays enabled while counting calls.
    monkeypatch.setattr(interview_layout.subprocess, "run", counting_run)
    monkeypatch.setattr(interview_layout, "_DEFAULT_SUBPROCESS_RUN", counting_run)

    t1, f1 = interview_layout.frame_changes(video, clip_start=0.0, clip_duration=2.0)
    t2, f2 = interview_layout.frame_changes(video, clip_start=0.0, clip_duration=2.0)
    assert calls == 1
    assert t1 == t2 and len(t1) > 0
    assert np.array_equal(f1, f2)


def test_vectorized_text_components_and_lines_exact_parity():
    rng = np.random.default_rng(7)
    frame = np.full((270, 480), 235, dtype=np.uint8)
    # Mix of dark-on-light text, light-on-dark banner, and small texture clutter.
    for y in (40, 68, 96):
        cv2.putText(frame, "Quarterly revenue summary chart", (24, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, 20, 1, cv2.LINE_AA)
    frame[180:240, 20:460] = 25
    cv2.putText(frame, "Inverted subtitle banner text", (40, 215),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, 240, 1, cv2.LINE_AA)
    for _ in range(80):
        x, y = int(rng.integers(10, 460)), int(rng.integers(110, 170))
        frame[y:y + 5, x:x + 4] = 30

    merged_comp, merged_lines = scene_context.ContextAnalyzer._text_components_and_lines(frame)
    legacy_comp = scene_context.ContextAnalyzer._text_components(frame)
    legacy_lines = scene_context.ContextAnalyzer._text_lines(frame)

    assert len(merged_comp) == len(legacy_comp)
    for a, b in zip(merged_comp, legacy_comp):
        assert a[0] == pytest.approx(b[0])
        assert a[1] == pytest.approx(b[1])
        assert a[2:] == b[2:]
    assert merged_lines == legacy_lines


def test_context_analyzer_static_fast_path_preserves_evidence_and_detects_motion():
    frame = np.full((270, 480, 3), 240, dtype=np.uint8)
    for y in (35, 65, 95, 125):
        cv2.putText(frame, "Slide content line with words", (30, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (20, 20, 20), 1, cv2.LINE_AA)

    analyzer = scene_context.ContextAnalyzer()
    ev0 = analyzer.measure(frame, [], 0.0)
    ev1 = analyzer.measure(frame, [], 1 / 3)
    assert ev1.motion == 0.0
    assert ev1.camera_motion == 0.0
    assert ev1.cut is False
    assert ev1.text_block_lines == ev0.text_block_lines
    assert ev1.detail_left == ev0.detail_left
    assert ev1.detail_right == ev0.detail_right
    assert ev1.focus_center == ev0.focus_center

    # Sudden scene change breaks the static path and is detected immediately.
    different = np.full((270, 480, 3), (20, 80, 200), dtype=np.uint8)
    ev2 = analyzer.measure(different, [], 2 / 3)
    assert ev2.cut is True


def test_fleece_shares_one_large_decode_only_while_planning(tmp_path, monkeypatch):
    path = tmp_path / "clip.mp4"
    path.touch()
    monkeypatch.setattr(env, "fleece_job", lambda: True)
    monkeypatch.setattr(frame_pack, "MAX_SINGLE_PACK_BYTES", 100)
    monkeypatch.setattr(frame_pack, "MAX_CACHE_BYTES", 500)
    calls = []

    def decode(*args, **kwargs):
        calls.append(kwargs["sample_fps"])
        time.sleep(0.02)
        frames = np.zeros((2, 8, 8, 3), dtype=np.uint8)
        frames.flags.writeable = False
        return frame_pack.ClipFramePack(80, 80, 8, 8, kwargs["sample_fps"], frames)

    monkeypatch.setattr(frame_pack, "_decode_pack", decode)
    get = frame_pack.get_clip_frame_pack
    with frame_pack.share_analysis_frames() as slot:
        with ContextPool(max_workers=2) as pool:
            a, b = pool.map(get, [path, path])
        assert a is b is get(path)
        assert len(calls) == 1
        assert get(path, create=False) is None
        assert frame_pack.lookup_cached_frame_at(path, 0.2) is None
        assert frame_pack.lookup_cached_frames_in_range(path, 0, 1, 2) is None
        assert get(path, sample_fps=2) is not a
        assert slot.pack is not None and get(path) is not a
        assert len(calls) == 3
    assert slot.pack is None and get(path) is not a
    assert len(calls) == 4


def test_large_packs_share_a_worker_budget_and_release_it_before_encoding(tmp_path, monkeypatch):
    path = tmp_path / "clip.mp4"
    path.touch()
    monkeypatch.setattr(env, "fleece_job", lambda: True)
    monkeypatch.setattr(frame_pack, "MAX_SINGLE_PACK_BYTES", 100)
    monkeypatch.setattr(frame_pack, "MAX_ANALYSIS_BYTES", 2 * 384)

    def decode(*args, **kwargs):
        frames = np.zeros((2, 8, 8, 3), dtype=np.uint8)
        return frame_pack.ClipFramePack(80, 80, 8, 8, kwargs["sample_fps"], frames)

    monkeypatch.setattr(frame_pack, "_decode_pack", decode)
    get = frame_pack.get_clip_frame_pack
    share = frame_pack.share_analysis_frames
    with share() as first:
        a = get(path)
        assert a is first.pack
        with share() as second:
            assert get(path) is not a
            b = get(path, sample_fps=2)
            assert b is second.pack
            with share() as third:
                # All slots are full. Readers still receive frames without retaining them.
                assert get(path) is not get(path)
                assert third.pack is None
                first.clear()
                first.retain(("late",), a)
                assert first.pack is None
                assert get(path) is get(path) is third.pack
            assert get(path, sample_fps=2) is b
    assert frame_pack._ANALYSIS_BYTES == 0


def test_parallel_analysis_releases_reservations_even_on_failure(monkeypatch):
    monkeypatch.setattr(env, "fleece_job", lambda: True)
    monkeypatch.setattr(frame_pack, "MAX_ANALYSIS_BYTES", 768)
    ready = threading.Barrier(4, timeout=10)

    def analyze(i):
        frames = np.zeros((2, 8, 8, 3), dtype=np.uint8)
        pack = frame_pack.ClipFramePack(80, 80, 8, 8, 3.0, frames)
        with pytest.raises(RuntimeError, match="cancelled"):
            with frame_pack.share_analysis_frames() as slot:
                slot.retain((i,), pack)
                ready.wait()
                retained = slot.pack is pack
                raise RuntimeError("cancelled")
        return retained

    with ContextPool(max_workers=4) as pool:
        assert sum(pool.map(analyze, range(4))) == 2
    assert frame_pack._ANALYSIS_BYTES == 0


@pytest.mark.parametrize("enabled,budget", [(False, 500), (True, 300)])
def test_other_jobs_and_oversized_packs_are_not_retained(tmp_path, monkeypatch, enabled, budget):
    path = tmp_path / "clip.mp4"
    path.touch()
    monkeypatch.setattr(env, "fleece_job", lambda: enabled)
    monkeypatch.setattr(frame_pack, "MAX_SINGLE_PACK_BYTES", 100)
    monkeypatch.setattr(frame_pack, "MAX_CACHE_BYTES", budget)
    frames = np.zeros((2, 8, 8, 3), dtype=np.uint8)
    monkeypatch.setattr(frame_pack, "_decode_pack", lambda *a, **k: frame_pack.ClipFramePack(80, 80, 8, 8, 3.0, frames))
    with frame_pack.share_analysis_frames() as slot:
        assert frame_pack.get_clip_frame_pack(path) is not frame_pack.get_clip_frame_pack(path)
        assert slot.pack is None


def test_clip_frame_pack_evicts_over_budget():
    frame_pack.clear_frame_pack_cache()
    # Create synthetic packs exceeding MAX_CACHE_ENTRIES and verify cache stays bounded.
    for i in range(frame_pack.MAX_CACHE_ENTRIES + 3):
        arr = np.zeros((2, 36, 64, 3), dtype=np.uint8)
        arr.flags.writeable = False
        pack = frame_pack.ClipFramePack(640, 360, 64, 36, 3.0, arr)
        frame_pack._cache_store((f"fake_{i}", 1, 1, 3000, 480, 0, None, None, None), pack)
    assert len(frame_pack._CACHE) <= frame_pack.MAX_CACHE_ENTRIES
    frame_pack.clear_frame_pack_cache()


@needs_ffmpeg
def test_detect_letterbox_reuses_clip_frame_pack_and_detects_bars(tmp_path):
    video = tmp_path / "letterboxed.mp4"
    res = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i",
            "testsrc2=size=640x240:rate=24:duration=4,pad=640:360:0:60:black",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")
    frame_pack.clear_frame_pack_cache()

    bars = letterbox.detect_letterbox(video, 640, 360, clip_start=0.0, clip_duration=4.0)
    assert bars is not None
    top, bottom = bars
    assert 50 <= top <= 72 and 50 <= bottom <= 72
    # The ClipFramePack populated by detect_letterbox is now warm for downstream stages.
    pack = frame_pack.get_clip_frame_pack(video, clip_start=0.0, clip_duration=4.0, create=False)
    assert pack is not None and pack.count >= 10


@needs_ffmpeg
def test_look_cuts_on_real_cuts_uses_local_windows_for_sparse_candidates(tmp_path, monkeypatch):
    video = tmp_path / "cut_clip.mp4"
    res = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=red:s=320x180:r=24:d=5",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=5",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(video),
        ],
        capture_output=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")
    interview_layout._FC_CACHE.clear()

    seen_durations: list[float] = []
    real_fc = interview_layout.frame_changes

    def spy_fc(path, *, clip_start=0.0, clip_duration=None, **kwargs):
        seen_durations.append(float(clip_duration or 0.0))
        return real_fc(path, clip_start=clip_start, clip_duration=clip_duration, **kwargs)

    monkeypatch.setattr(interview_layout, "frame_changes", spy_fc)
    monkeypatch.setattr(interview_layout, "_DEFAULT_FRAME_CHANGES", spy_fc)

    confirmed = reframing._look_cuts_on_real_cuts(
        video, [5.1], 10.0, clip_start=0.0, clip_duration=10.0
    )
    assert confirmed == [5.1]
    assert seen_durations and all(d < 3.0 for d in seen_durations)


@needs_ffmpeg
def test_frame_pack_lookup_helpers_and_short_slice_thread_cap(tmp_path):
    video = tmp_path / "lookup.mp4"
    _make_sample_video(video, duration=4.0)
    frame_pack.clear_frame_pack_cache()

    pack = frame_pack.get_clip_frame_pack(video, clip_start=0.0, clip_duration=4.0)
    assert pack is not None
    fr = frame_pack.lookup_cached_frame_at(video, 1.5)
    assert fr is not None and fr.shape[:2] == (pack.height, pack.width)
    ranged = frame_pack.lookup_cached_frames_in_range(video, 0.5, 3.5, 4)
    assert ranged is not None
    arr, pw = ranged
    assert len(arr) == 4 and pw == pack.width
    # Short probes (<=3s) cap decoder threads to 2 to avoid thread-pool startup overhead.
    short_args = frame_pack.fast_decode_input_args(duration_hint=1.4)
    assert short_args[:2] == ["-threads", "2"]



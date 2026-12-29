"""Tests for track_caption_boxes() streaming transport, bounded buffers, timeouts, and cleanup."""

from __future__ import annotations

import hashlib
import io
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import List

import cv2
import numpy as np
import pytest

from src.media import caption_paint as paint
from src.media.screen_text import dedup_thumb, same_picture


def _write_synthetic_video(
    path: Path,
    colors: List[tuple[int, int, int]],
    *,
    fps: int = 12,
    size: tuple[int, int] = (360, 640),
    frames_per_color: int = 6,
) -> None:
    """Create a synthetic portrait MP4 with distinct solid/banded scenes."""
    width, height = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    assert writer.isOpened()
    try:
        for idx, bgr in enumerate(colors):
            frame = np.full((height, width, 3), bgr, dtype=np.uint8)
            cv2.rectangle(frame, (40, height - 160), (width - 40, height - 100), (250, 250, 250), -1)
            cv2.putText(frame, f"SCENE {idx}", (60, height - 118), cv2.FONT_HERSHEY_DUPLEX, 1.0, (10, 10, 10), 2, cv2.LINE_AA)
            for _ in range(frames_per_color):
                writer.write(frame)
    finally:
        writer.release()


def _fake_popen(stdout_bytes: bytes, stderr_bytes: bytes = b"", returncode: int = 0) -> SimpleNamespace:
    stdout = tempfile.TemporaryFile(buffering=0)
    stdout.write(stdout_bytes)
    stdout.seek(0)
    state = {"rc": returncode, "killed": False}
    return SimpleNamespace(
        stdout=stdout,
        stderr=io.BytesIO(stderr_bytes),
        poll=lambda: state["rc"],
        wait=lambda **_kw: state["rc"],
        kill=lambda: state.__setitem__("killed", True),
        state=state,
    )


def test_track_caption_boxes_stream_matches_reference_rawvideo_and_dedup(tmp_path: Path) -> None:
    video = tmp_path / "synthetic.mp4"
    # Second color repeats so deduplication skips redundant detector calls.
    _write_synthetic_video(video, [(30, 40, 200), (30, 40, 200), (200, 180, 40)], fps=12, frames_per_color=6)
    band = (0.70, 0.90)
    columns = (0.10, 0.90)
    width, height = 360, 640

    top = int(max(0.0, band[0] - paint.TRACK_REACH) * height)
    bottom = int(min(1.0, band[1] + paint.TRACK_REACH) * height)
    strip_h = max(32, int(round((bottom - top) * paint.TRACK_WIDTH / width / 32)) * 32)
    vf = f"fps={paint.TRACK_FPS},crop={width}:{bottom - top}:0:{top},scale={paint.TRACK_WIDTH}:{strip_h}:flags=area,format=bgr24"
    ref = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-flags2", "fast", "-skip_loop_filter", "all",
         "-i", str(video), "-an", "-sn", "-vf", vf, "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    )
    frame_size = paint.TRACK_WIDTH * strip_h * 3
    ref_count = len(ref.stdout) // frame_size
    ref_strips = np.frombuffer(ref.stdout[: ref_count * frame_size], dtype=np.uint8).reshape(ref_count, strip_h, paint.TRACK_WIDTH, 3)
    ref_unique_digests: List[str] = []
    prev = None
    for idx in range(ref_count):
        thumb = dedup_thumb(ref_strips[idx])
        if not same_picture(thumb, prev):
            ref_unique_digests.append(hashlib.blake2b(ref_strips[idx], digest_size=16).hexdigest())
            prev = thumb

    lock = threading.Lock()
    stream_digests: List[str] = []
    stream_shapes: List[tuple[int, ...]] = []

    def spy_detect(strip: np.ndarray):
        assert strip.dtype == np.uint8
        assert strip.flags["C_CONTIGUOUS"]
        assert not strip.flags["WRITEABLE"]
        digest = hashlib.blake2b(strip, digest_size=16).hexdigest()
        with lock:
            stream_digests.append(digest)
            stream_shapes.append(strip.shape)
        return [(0.2, 0.4, 0.8, 0.6)]

    boxes = paint.track_caption_boxes(video, band, columns, width, height, 1.5, detect=spy_detect)
    assert len(boxes) == 1
    assert sorted(stream_digests) == sorted(ref_unique_digests)
    assert all(shape == (strip_h, paint.TRACK_WIDTH, 3) for shape in stream_shapes)


@pytest.mark.parametrize("override", [None, "3"])
def test_track_caption_boxes_bounds_threads_for_single_and_multiple_ranges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, override: str | None
) -> None:
    video = tmp_path / "ranges.mp4"
    _write_synthetic_video(video, [(40, 120, 40), (180, 50, 50), (50, 50, 190)], fps=12, frames_per_color=12)
    if override:
        monkeypatch.setenv("FFMPEG_ANALYSIS_THREADS", override)
    else:
        monkeypatch.delenv("FFMPEG_ANALYSIS_THREADS", raising=False)

    recorded_cmds: List[List[str]] = []
    real_stream = paint._stream_caption_strips

    def record_stream(command: List[str], *args, **kwargs):
        recorded_cmds.append(list(command))
        return real_stream(command, *args, **kwargs)

    monkeypatch.setattr(paint, "_stream_caption_strips", record_stream)
    stub_detect = lambda _strip: [(0.2, 0.4, 0.8, 0.6)]

    single = paint.track_caption_boxes(
        video, (0.7, 0.9), (0.1, 0.9), 360, 640, 1.5, detect=stub_detect, clip_start=0.0, clip_duration=1.5
    )
    multi = paint.track_caption_boxes(
        video, (0.7, 0.9), (0.1, 0.9), 360, 640, 2.0, detect=stub_detect, keep_ranges=[(0.0, 1.0), (2.0, 3.0)]
    )

    assert single and multi
    assert len(recorded_cmds) == 2
    for command, limit in zip(recorded_cmds, ("-filter_threads", "-filter_complex_threads")):
        assert command[command.index(limit) + 1] == "1"
        inputs = command[:command.index("-i")]
        assert [inputs[i + 1] for i, arg in enumerate(inputs) if arg == "-threads"] == [override or "1"]
        output = command[command.index("-i") + 2:]
        assert output[output.index("-threads") + 1] == "1"
    assert "-filter_complex" in recorded_cmds[1]


def test_stream_caption_strips_reuses_bounded_buffers_without_early_overwrite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    strip_h = 32
    frame_size = paint.TRACK_WIDTH * strip_h * 3
    # 24 distinct frames + 1 duplicate + partial trailing bytes.
    shades = [idx * 10 for idx in range(24)] + [23 * 10]
    payload = b"".join(bytes([shade]) * frame_size for shade in shades) + b"partial"
    monkeypatch.setattr(paint.subprocess, "Popen", lambda *a, **k: _fake_popen(payload))

    lock = threading.Lock()
    buffer_ptrs: set[int] = set()
    seen_values: List[int] = []

    def detect(strip: np.ndarray):
        before = hashlib.blake2b(strip, digest_size=16).digest()
        val = int(strip[0, 0, 0])
        time.sleep(0.015)
        after = hashlib.blake2b(strip, digest_size=16).digest()
        assert before == after, "strip buffer was overwritten while detector still held it"
        with lock:
            buffer_ptrs.add(strip.ctypes.data)
            seen_values.append(val)
        return [(0.1, 0.2, 0.3, 0.4)]

    first_of, found = paint._stream_caption_strips(["ffmpeg"], strip_h, detect, dedup_thumb, same_picture)
    assert len(first_of) == 25
    assert first_of[-1] == first_of[-2] == 23
    assert sorted(seen_values) == [idx * 10 for idx in range(24)]
    assert len(found) == 24
    # At most max_workers + 1 backing buffers ever allocated (capped at 5).
    assert len(buffer_ptrs) <= 5


def test_stream_caption_strips_timeout_counts_only_decode_wait_not_detector_time() -> None:
    strip_h = 32
    frame_size = paint.TRACK_WIDTH * strip_h * 3
    # Child emits 24 distinct frames immediately (~0.01s), while detector takes >0.8s wall (> 0.35s timeout).
    emitter = [
        sys.executable,
        "-c",
        f"import sys\nfor i in range(24):\n sys.stdout.buffer.write(bytes([i * 10]) * {frame_size})\nsys.stdout.buffer.flush()\n",
    ]

    def slow_detect(strip: np.ndarray):
        time.sleep(0.08)
        return [(0.1, 0.2, 0.3, 0.4)]

    t0 = time.monotonic()
    first_of, found = paint._stream_caption_strips(
        emitter, strip_h, slow_detect, dedup_thumb, same_picture, timeout=0.35
    )
    elapsed = time.monotonic() - t0
    assert elapsed > 0.4, f"expected total detector runtime to exceed timeout, got {elapsed:.3f}s"
    assert len(first_of) == 24
    assert len(found) == 24


def test_stream_caption_strips_raises_on_ffmpeg_error_or_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    strip_h = 32
    frame_size = paint.TRACK_WIDTH * strip_h * 3
    one_frame = bytes([20]) * frame_size

    # Non-zero exit code after emitting a frame still raises RuntimeError with stderr text.
    monkeypatch.setattr(
        paint.subprocess, "Popen", lambda *a, **k: _fake_popen(one_frame, b"corrupt stream", returncode=1)
    )
    with pytest.raises(RuntimeError, match="corrupt stream"):
        paint._stream_caption_strips(["ffmpeg"], strip_h, lambda _s: [], dedup_thumb, same_picture)

    # Zero complete frames raises RuntimeError("...no frames").
    monkeypatch.setattr(paint.subprocess, "Popen", lambda *a, **k: _fake_popen(b"short", b"", returncode=0))
    with pytest.raises(RuntimeError, match="no frames"):
        paint._stream_caption_strips(["ffmpeg"], strip_h, lambda _s: [], dedup_thumb, same_picture)


def test_stream_caption_strips_propagates_detector_error_and_stops_child() -> None:
    strip_h = 32
    frame_size = paint.TRACK_WIDTH * strip_h * 3
    emitter = [
        sys.executable,
        "-c",
        f"import sys, time\nfor i in range(40):\n sys.stdout.buffer.write(bytes([i * 5 % 256]) * {frame_size})\n sys.stdout.buffer.flush()\n time.sleep(0.05)\n",
    ]

    def boom(_strip: np.ndarray):
        raise ValueError("detector crashed")

    t0 = time.monotonic()
    with pytest.raises(ValueError, match="detector crashed"):
        paint._stream_caption_strips(emitter, strip_h, boom, dedup_thumb, same_picture, timeout=10.0)
    assert time.monotonic() - t0 < 1.5


def test_stream_caption_strips_enforces_timeout_on_stalled_child() -> None:
    strip_h = 32
    sleeper = [sys.executable, "-c", "import sys, time; sys.stderr.write('stalled'); sys.stderr.flush(); time.sleep(10)"]
    t0 = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as exc_info:
        paint._stream_caption_strips(sleeper, strip_h, lambda _s: [], dedup_thumb, same_picture, timeout=1.0)
    assert time.monotonic() - t0 < 3.0
    assert b"stalled" in (exc_info.value.stderr or b"")


def test_stream_caption_strips_cleans_up_child_on_startup_error(monkeypatch: pytest.MonkeyPatch) -> None:
    strip_h = 32
    spawned: List[subprocess.Popen] = []
    real_popen = subprocess.Popen

    def track_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        spawned.append(proc)
        return proc

    sleeper = [sys.executable, "-c", "import time; time.sleep(10)"]

    # 1) PollSelector init failure kills and reaps the child.
    monkeypatch.setattr(paint.subprocess, "Popen", track_popen)
    monkeypatch.setattr(paint.selectors, "PollSelector", lambda: (_ for _ in ()).throw(RuntimeError("poll init failed")))
    with pytest.raises(RuntimeError, match="poll init failed"):
        paint._stream_caption_strips(sleeper, strip_h, lambda _s: [], dedup_thumb, same_picture, timeout=5.0)
    assert len(spawned) == 1
    assert spawned[0].poll() is not None

    # 2) Thread.start failure preserves the real exception and closes stderr + kills/reaps child.
    monkeypatch.undo()
    monkeypatch.setattr(paint.subprocess, "Popen", track_popen)
    monkeypatch.setattr(paint.threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("thread start failed")))
    with pytest.raises(RuntimeError, match="thread start failed"):
        paint._stream_caption_strips(sleeper, strip_h, lambda _s: [], dedup_thumb, same_picture, timeout=5.0)
    assert len(spawned) == 2
    assert spawned[1].poll() is not None
    assert spawned[1].stderr is not None and spawned[1].stderr.closed

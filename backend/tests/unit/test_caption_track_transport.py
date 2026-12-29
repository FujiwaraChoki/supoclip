"""Tests for track_caption_boxes() raw-frame transport, mmap cleanup, and fallbacks."""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import List

import cv2
import numpy as np
import pytest

from src.media import caption_paint as paint


def _write_synthetic_video(path: Path, colors: List[tuple[int, int, int]], *, fps: int = 12, size: tuple[int, int] = (360, 640), frames_per_color: int = 6) -> None:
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


def test_track_caption_boxes_transport_matches_reference_frames_and_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "synthetic.mp4"
    # Second color repeats so deduplication skips redundant detector calls.
    _write_synthetic_video(video, [(30, 40, 200), (30, 40, 200), (200, 180, 40)], fps=12, frames_per_color=6)
    band = (0.70, 0.90)
    columns = (0.10, 0.90)
    width, height = 360, 640

    def run_once():
        lock = threading.Lock()
        digests: List[str] = []
        shapes: List[tuple[int, ...]] = []

        def spy_detect(strip: np.ndarray):
            assert strip.dtype == np.uint8
            assert strip.flags["C_CONTIGUOUS"]
            assert not strip.flags["WRITEABLE"]
            h = hashlib.blake2b(strip, digest_size=16).hexdigest()
            with lock:
                digests.append(h)
                shapes.append(strip.shape)
            return [(0.2, 0.4, 0.8, 0.6)]

        boxes = paint.track_caption_boxes(video, band, columns, width, height, 1.5, detect=spy_detect)
        return boxes, sorted(digests), shapes

    mapped_boxes, mapped_digests, mapped_shapes = run_once()
    # Force capture_output fallback and verify bit-identical decoded frames and PaintBox output.
    monkeypatch.setattr(paint.tempfile, "TemporaryFile", lambda **_kw: (_ for _ in ()).throw(OSError("no tmp")))
    fallback_boxes, fallback_digests, fallback_shapes = run_once()

    assert mapped_boxes == fallback_boxes
    assert mapped_digests == fallback_digests
    assert mapped_shapes == fallback_shapes
    assert len(mapped_boxes) == 1
    assert 2 <= len(mapped_digests) <= 4
    assert all(shape[1] == paint.TRACK_WIDTH and shape[2] == 3 for shape in mapped_shapes)


def test_track_caption_boxes_sets_single_filter_thread_for_single_and_multi_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "ranges.mp4"
    _write_synthetic_video(video, [(40, 120, 40), (180, 50, 50), (50, 50, 190)], fps=12, frames_per_color=12)

    recorded_cmds: List[List[str]] = []
    real_decode = paint._decode_caption_strips

    def record_decode(command: List[str], strip_h: int):
        recorded_cmds.append(list(command))
        return real_decode(command, strip_h)

    monkeypatch.setattr(paint, "_decode_caption_strips", record_decode)
    stub_detect = lambda _strip: [(0.2, 0.4, 0.8, 0.6)]

    single = paint.track_caption_boxes(video, (0.7, 0.9), (0.1, 0.9), 360, 640, 1.5, detect=stub_detect, clip_start=0.0, clip_duration=1.5)
    multi = paint.track_caption_boxes(
        video, (0.7, 0.9), (0.1, 0.9), 360, 640, 2.0, detect=stub_detect, keep_ranges=[(0.0, 1.0), (2.0, 3.0)]
    )

    assert single and multi
    assert len(recorded_cmds) == 2
    assert "-filter_threads" in recorded_cmds[0]
    assert recorded_cmds[0][recorded_cmds[0].index("-filter_threads") + 1] == "1"
    assert "-filter_complex_threads" in recorded_cmds[1]
    assert recorded_cmds[1][recorded_cmds[1].index("-filter_complex_threads") + 1] == "1"


def test_mapped_strips_closes_cleanly_and_tolerates_retained_view() -> None:
    strip_h, width = 32, paint.TRACK_WIDTH
    raw = tempfile.TemporaryFile(prefix="test_mapped_")
    frame0 = np.full((strip_h, width, 3), 17, dtype=np.uint8)
    frame1 = np.full((strip_h, width, 3), 99, dtype=np.uint8)
    raw.write(frame0.tobytes())
    raw.write(frame1.tobytes())
    raw.flush()

    strips = paint._MappedStrips(raw, 2, strip_h, width)
    assert len(strips) == 2
    assert np.array_equal(strips[0], frame0)
    assert np.array_equal(strips[-1], frame1)
    with pytest.raises(IndexError):
        _ = strips[2]

    retained = strips[1]
    strips.close()
    # Close is idempotent, closes underlying fd, and doesn't crash when a caller kept a view.
    assert raw.closed
    assert int(retained[0, 0, 0]) == 99
    with pytest.raises(ValueError):
        _ = strips[0]
    del retained
    strips.close()


def test_decode_caption_strips_falls_back_when_temp_file_or_mmap_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    strip_h = 32
    frame_size = paint.TRACK_WIDTH * strip_h * 3
    payload = bytes([42]) * frame_size + bytes([84]) * frame_size + b"tail"

    def fake_run(command, **kwargs):
        if kwargs.get("capture_output"):
            return subprocess.CompletedProcess(command, 0, stdout=payload, stderr=b"")
        out_file = kwargs["stdout"]
        out_file.write(payload)
        out_file.flush()
        return subprocess.CompletedProcess(command, 0, stdout=None, stderr=b"")

    monkeypatch.setattr(paint.subprocess, "run", fake_run)

    # 1) TemporaryFile unavailable -> falls back to capture_output=True.
    monkeypatch.setattr(paint.tempfile, "TemporaryFile", lambda **_kw: (_ for _ in ()).throw(OSError("ro fs")))
    fallback_pipe = paint._decode_caption_strips(["ffmpeg"], strip_h)
    assert fallback_pipe.shape == (2, strip_h, paint.TRACK_WIDTH, 3)
    assert int(fallback_pipe[0, 0, 0, 0]) == 42
    assert int(fallback_pipe[1, 0, 0, 0]) == 84

    # 2) mmap unavailable -> falls back to reading from the temp file and closes it.
    monkeypatch.undo()
    monkeypatch.setattr(paint.subprocess, "run", fake_run)
    opened: List[object] = []
    real_tmp = tempfile.TemporaryFile

    def track_tmp(**kw):
        f = real_tmp(**kw)
        opened.append(f)
        return f

    monkeypatch.setattr(paint.tempfile, "TemporaryFile", track_tmp)
    monkeypatch.setattr(paint.mmap, "mmap", lambda *_a, **_k: (_ for _ in ()).throw(OSError("no mmap")))
    fallback_read = paint._decode_caption_strips(["ffmpeg"], strip_h)
    assert fallback_read.shape == (2, strip_h, paint.TRACK_WIDTH, 3)
    assert int(fallback_read[0, 0, 0, 0]) == 42
    assert int(fallback_read[1, 0, 0, 0]) == 84
    assert len(opened) == 1 and opened[0].closed


def test_decode_caption_strips_raises_and_closes_on_error_or_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    strip_h = 32
    opened: List[object] = []
    real_tmp = tempfile.TemporaryFile

    def track_tmp(**kw):
        f = real_tmp(**kw)
        opened.append(f)
        return f

    monkeypatch.setattr(paint.tempfile, "TemporaryFile", track_tmp)

    # Non-zero exit code raises RuntimeError with stderr text.
    monkeypatch.setattr(
        paint.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout=None, stderr=b"invalid input stream"),
    )
    with pytest.raises(RuntimeError, match="invalid input stream"):
        paint._decode_caption_strips(["ffmpeg"], strip_h)
    assert opened[-1].closed

    # Zero complete frames raises RuntimeError("...no frames").
    def write_partial(cmd, **kw):
        kw["stdout"].write(b"12345")
        kw["stdout"].flush()
        return subprocess.CompletedProcess(cmd, 0, stdout=None, stderr=b"")

    monkeypatch.setattr(paint.subprocess, "run", write_partial)
    with pytest.raises(RuntimeError, match="no frames"):
        paint._decode_caption_strips(["ffmpeg"], strip_h)
    assert opened[-1].closed

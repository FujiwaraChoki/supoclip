"""Batched recording search (``media/recording.py``): identity, cancellation, bounds, and fallbacks."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from src.media import recording


@pytest.fixture(autouse=True)
def _clean_caches(monkeypatch):
    monkeypatch.setattr(recording, "_seen", type(recording._seen)())
    monkeypatch.setattr(recording, "_grabbed", type(recording._grabbed)())
    monkeypatch.setattr(recording, "_busy", {})


def _make_clip(path: Path, *, duration: int = 24, gop: int = 50, extra: list[str] | None = None) -> Path:
    # Rotating pattern keeps sharp edges and distinct grayscale layout at every moment.
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
        "-i", f"testsrc2=s=320x180:r=25:d={duration}",
        "-vf", "rotate=t*0.7", "-c:v", "libx264", "-preset", "ultrafast",
        "-g", str(gop), "-sc_threshold", "0", "-pix_fmt", "yuv420p", "-threads", "1",
        *(extra or []), str(path),
    ]
    subprocess.run(cmd, check=True)
    return path


def _unbatched_looks(monkeypatch, path: Path, **kwargs):
    monkeypatch.setattr(recording, "_seen", type(recording._seen)())
    monkeypatch.setattr(recording, "_grabbed", type(recording._grabbed)())
    monkeypatch.setattr(recording, "_zero_based_start", lambda p, c: False)
    return recording.looks(path, **kwargs)


def test_batched_keyframe_hits_match_unbatched_jpegs_and_timestamps(tmp_path, monkeypatch):
    clip = _make_clip(tmp_path / "dense.mp4", duration=24, gop=50)  # 2s GOP, every 4s bucket hits a keyframe

    launches = 0
    real_popen = subprocess.Popen

    def counting_popen(*args, **kwargs):
        nonlocal launches
        launches += 1
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", counting_popen)
    batched = recording.looks(clip, most=72, apart=4.0)
    batched_launches = launches

    launches = 0
    unbatched = _unbatched_looks(monkeypatch, clip, most=72, apart=4.0)
    unbatched_launches = launches

    assert len(batched) >= recording.FEWEST
    assert [look.at for look in batched] == [look.at for look in unbatched]
    assert [look.jpeg for look in batched] == [look.jpeg for look in unbatched]
    assert batched_launches < unbatched_launches


def test_batched_missed_gops_preserve_timestamps_and_visual_identity(tmp_path, monkeypatch):
    # 7s GOP (175 frames @ 25fps) with 2.5s buckets forces multiple missed buckets per GOP.
    clip = _make_clip(tmp_path / "sparse.mp4", duration=28, gop=175)

    launches = 0
    real_popen = subprocess.Popen

    def counting_popen(*args, **kwargs):
        nonlocal launches
        launches += 1
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", counting_popen)
    batched = recording.looks(clip, most=140, apart=2.5)
    batched_launches = launches
    cached_after_batched = len(recording._grabbed)

    launches = 0
    unbatched = _unbatched_looks(monkeypatch, clip, most=140, apart=2.5)
    unbatched_launches = launches

    assert cached_after_batched > 0
    assert len(batched) == len(unbatched) >= recording.FEWEST
    assert [look.at for look in batched] == [look.at for look in unbatched]
    for got, ref in zip(batched, unbatched):
        a = cv2.imdecode(np.frombuffer(got.jpeg, np.uint8), cv2.IMREAD_COLOR)
        b = cv2.imdecode(np.frombuffer(ref.jpeg, np.uint8), cv2.IMREAD_COLOR)
        assert a is not None and b is not None and a.shape == b.shape
        # Keyframe hits match byte-for-byte; missed-GOP fallbacks are within ~1 frame of ``at``.
        if got.jpeg != ref.jpeg:
            # Verify batched JPEG matches a real frame within 0.08s of ``got.at``.
            exact = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, got.at - 0.05):.3f}", "-i", str(clip),
                 "-frames:v", "3", "-vf", f"scale={recording.SMALL_WIDTH}:-2", "-q:v", "4", "-f", "mjpeg", "pipe:1"],
                capture_output=True, check=True,
            ).stdout
            assert got.jpeg in recording._split_jpegs(exact)
    assert batched_launches <= 4 < unbatched_launches


@pytest.mark.parametrize("name,extra", [
    ("normal.mkv", []),
    ("offset.mp4", ["-output_ts_offset", "1.4"]),
    ("stream.ts", []),
    ("dir with 'quote' #1? 100%/a 'b' #c.mp4", []),
])
def test_containers_offsets_and_special_paths_match_unbatched(tmp_path, monkeypatch, name, extra):
    clip = tmp_path / name
    clip.parent.mkdir(parents=True, exist_ok=True)
    _make_clip(clip, duration=20, gop=50, extra=extra)

    batched = recording.looks(clip, most=72, apart=4.0)
    unbatched = _unbatched_looks(monkeypatch, clip, most=72, apart=4.0)

    assert len(batched) == len(unbatched) >= recording.FEWEST
    assert [look.at for look in batched] == [look.at for look in unbatched]
    assert [look.jpeg for look in batched] == [look.jpeg for look in unbatched]


def test_cancellation_aborts_before_launch_and_kills_active_subprocess(tmp_path, monkeypatch):
    clip = _make_clip(tmp_path / "cancel.mp4", duration=20, gop=50)

    # Pre-cancelled: spawns nothing and does not populate _seen.
    spawned = 0
    real_popen = subprocess.Popen

    def track_popen(*args, **kwargs):
        nonlocal spawned
        spawned += 1
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", track_popen)
    assert recording.looks(clip, cancelled=lambda: True) == []
    assert spawned == 0
    assert len(recording._seen) == 0

    # Active cancellation: kills a running child process promptly and leaves it reaped.
    stop = threading.Event()
    started = threading.Event()
    proc_holder: list[subprocess.Popen] = []

    def slow_popen(*args, **kwargs):
        p = real_popen([sys.executable, "-c", "import time; time.sleep(30)"],
                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc_holder.append(p)
        started.set()
        return p

    monkeypatch.setattr(subprocess, "Popen", slow_popen)

    def trigger():
        started.wait(timeout=2.0)
        time.sleep(0.05)
        stop.set()

    t = threading.Thread(target=trigger, daemon=True)
    t.start()
    t0 = time.monotonic()
    res = recording._run_cancellable(["unused"], b"", timeout=10.0, cancelled=stop.is_set)
    elapsed = time.monotonic() - t0
    t.join(timeout=2.0)

    assert res is None
    assert elapsed < 2.0
    assert proc_holder and proc_holder[0].poll() is not None


def test_split_jpegs_handles_stuffed_bytes_and_truncation():
    # Minimal synthetic JPEG frames: SOI + SOS (with 0xFF 0x00 stuffed byte) + EOI.
    frame1 = b"\xff\xd8\xff\xda\x00\x04\x00\x00\x12\xff\x00\x34\xff\xd9"
    frame2 = b"\xff\xd8\xff\xe0\x00\x04\xaa\xbb\xff\xda\x00\x04\x00\x00\x56\xff\xd9"
    truncated = b"\xff\xd8\xff\xda\x00\x04\x00\x00\x78"
    assert recording._split_jpegs(frame1 + frame2 + truncated) == [frame1, frame2]


def test_select_windows_is_logarithmic_depth_and_reuses_grabbed_cache(tmp_path, monkeypatch):
    windows = [(i * 10.0 - 0.05, i * 10.0 + 0.45) for i in range(128)]
    expr = recording._select_windows(windows)
    # Balanced binary tree over 128 items has depth 7 (well below FFmpeg's 100 eval recursion limit).
    max_depth = depth = 0
    for ch in expr:
        if ch == "(":
            depth += 1
            max_depth = max(max_depth, depth)
        elif ch == ")":
            depth -= 1
    assert max_depth <= 12

    # _batch_read_missed uses _grabbed entries without invoking ffmpeg.
    clip = tmp_path / "cached.mp4"
    clip.write_bytes(b"stub")
    st = clip.stat()
    key = recording._grab_key(clip, 5.0, (st.st_size, st.st_mtime_ns))
    assert key is not None
    recording._remember_grab(key, b"j" * 1000)

    monkeypatch.setattr(recording, "_run_cancellable", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not run ffmpeg")))
    got = recording._batch_read_missed(clip, "file:/unused", [(0, 5.0, 0.0)], (st.st_size, st.st_mtime_ns), 1000.0, lambda: False)
    assert got == {0: b"j" * 1000}

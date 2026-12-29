"""Unit and parity tests for sequential grab frame sampling in ``detect_faces_in_clip``."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
import pytest

from src.media import capture as media_capture
from src.media import reframing

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"),
    reason="FFmpeg required",
)


def _run_ffmpeg(args: List[str]) -> None:
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", *args]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"ffmpeg failed: {res.stderr}"


def _sample_times_for(start_time: float, end_time: float) -> List[float]:
    duration = end_time - start_time
    sample_interval = min(0.5, duration / 10)
    sample_times: List[float] = []
    current_time = start_time
    while current_time < end_time:
        sample_times.append(current_time)
        current_time += sample_interval
    if duration > 1.0:
        middle_time = start_time + duration / 2
        if middle_time not in sample_times:
            sample_times.append(middle_time)
    return [t for t in sample_times if t < end_time]


def _reference_seek_frames(
    video_path: Path, sample_times: List[float]
) -> List[Optional[np.ndarray]]:
    cap = cv2.VideoCapture(str(video_path))
    assert cap.isOpened()
    out: List[Optional[np.ndarray]] = []
    try:
        for t in sample_times:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000.0)
            ok, frame = cap.read()
            out.append(frame if ok and frame is not None else None)
    finally:
        cap.release()
    return out


def _iter_sampled_frames(
    video_path: Path, sample_times: List[float]
) -> List[Optional[np.ndarray]]:
    cap = cv2.VideoCapture(str(video_path))
    assert cap.isOpened()
    by_sample: dict[int, np.ndarray] = {}
    try:
        for sample_indices, frame in reframing._iter_face_sample_frames(
            cap, video_path, sample_times
        ):
            for idx in sample_indices:
                by_sample[idx] = frame.copy()
    finally:
        cap.release()
    return [by_sample.get(i) for i in range(len(sample_times))]


def _assert_exact_frame_parity(
    video_path: Path, start_time: float, end_time: float
) -> None:
    sample_times = _sample_times_for(start_time, end_time)
    expected = _reference_seek_frames(video_path, sample_times)
    actual = _iter_sampled_frames(video_path, sample_times)
    assert len(actual) == len(expected)
    for i, (exp, got) in enumerate(zip(expected, actual)):
        if exp is None:
            assert got is None, f"sample {i} (t={sample_times[i]}): expected None"
        else:
            assert got is not None, f"sample {i} (t={sample_times[i]}): got None"
            assert np.array_equal(
                got, exp
            ), f"sample {i} (t={sample_times[i]}): pixel mismatch"


@needs_ffmpeg
@pytest.mark.parametrize(
    "rate",
    ["24", "25", "30", "24000/1001", "30000/1001", "60000/1001"],
)
def test_opencv_msec_frame_index_matches_opencv_rounding(tmp_path, rate):
    video = tmp_path / f"rate_{rate.replace('/', '_')}.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s=64x64:r={rate}:d=4",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "30",
            "-bf",
            "0",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ]
    )
    cap = cv2.VideoCapture(str(video))
    assert cap.isOpened()
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        candidates: List[float] = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]
        # Probe exact half-frame boundaries (n + 0.5) / fps and +/- 1e-15 ULPs.
        for n in range(min(frame_count - 2, 40)):
            half = (n + 0.5) / fps
            for delta in (-1e-15, 0.0, 1e-15):
                if half + delta >= 0.0:
                    candidates.append(half + delta)
        # Specific ULP case where (t*1000)/1000*fps differs from t*fps at 23.976fps.
        candidates.append(3.0238541666666663)

        for t in candidates:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000.0)
            actual_idx = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
            assert reframing._opencv_msec_frame_index(t, fps) == actual_idx, (
                rate,
                t,
                fps,
            )
    finally:
        cap.release()


@needs_ffmpeg
def test_cfr_bframes_and_open_gop_exact_parity(tmp_path):
    closed = tmp_path / "cfr30_bframes.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=8",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "120",
            "-bf",
            "4",
            "-x264-params",
            "b-pyramid=normal:threads=2",
            "-pix_fmt",
            "yuv420p",
            str(closed),
        ]
    )
    _assert_exact_frame_parity(closed, 0.0, 7.5)
    _assert_exact_frame_parity(closed, 1.3, 6.8)

    # Mid-GOP stream-copy edit list (elst)
    elst = tmp_path / "cfr30_elst.mp4"
    _run_ffmpeg(
        ["-ss", "0.37", "-i", str(closed), "-t", "6", "-c:v", "copy", str(elst)]
    )
    _assert_exact_frame_parity(elst, 0.0, 5.5)

    # Open-GOP with B-pyramid
    open_gop = tmp_path / "cfr30_opengop.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=8",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "3",
            "-x264-params",
            "open-gop=1:b-pyramid=normal:threads=2",
            "-pix_fmt",
            "yuv420p",
            str(open_gop),
        ]
    )
    _assert_exact_frame_parity(open_gop, 0.0, 7.5)
    _assert_exact_frame_parity(open_gop, 1.2, 6.9)


@needs_ffmpeg
def test_ntsc_mkv_and_display_rotation_exact_parity(tmp_path):
    # MKV with 1ms timestamp quantization at 29.97fps
    mkv = tmp_path / "ntsc_2997.mkv"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30000/1001:d=8",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "90",
            "-bf",
            "3",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(mkv),
        ]
    )
    _assert_exact_frame_parity(mkv, 0.0, 7.5)
    _assert_exact_frame_parity(mkv, 0.7, 7.2)

    # Display-matrix rotated MP4 (90 and 270 degrees)
    base = tmp_path / "rot_base.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=6",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(base),
        ]
    )
    for deg in (90, 180, 270):
        rot = tmp_path / f"rot_{deg}.mp4"
        _run_ffmpeg(
            ["-display_rotation:v:0", str(deg), "-i", str(base), "-c", "copy", str(rot)]
        )
        _assert_exact_frame_parity(rot, 0.0, 5.5)


@needs_ffmpeg
def test_vfr_skipped_frames_and_unindexed_ts_fall_back_exactly(tmp_path):
    # 1. Strong VFR (30fps -> 10fps)
    vfr = tmp_path / "vfr.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=8",
            "-vf",
            "select='if(lt(t,3),1,eq(mod(n,3),0))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(vfr),
        ]
    )
    _assert_exact_frame_parity(vfr, 0.0, 7.5)
    _assert_exact_frame_parity(vfr, 1.3, 6.8)

    # 2. Subtle VFR (7s @ 30fps + 1s @ 15fps)
    subtle = tmp_path / "subtle_vfr.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=8",
            "-vf",
            "select='if(lt(t,7),1,eq(mod(n,2),0))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(subtle),
        ]
    )
    _assert_exact_frame_parity(subtle, 0.0, 7.5)

    # 3. Dropped/skipped frames mid-clip
    skipped = tmp_path / "skipped.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=8",
            "-vf",
            "select='not(between(n,90,93))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(skipped),
        ]
    )
    _assert_exact_frame_parity(skipped, 0.0, 7.5)

    # 4. Unindexed MPEG-TS container
    ts = tmp_path / "stream.ts"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=8",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(ts),
        ]
    )
    _assert_exact_frame_parity(ts, 0.0, 7.5)


@needs_ffmpeg
def test_short_clips_negative_start_past_eof_and_middle_order(tmp_path, monkeypatch):
    video = tmp_path / "cfr25.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=25:d=4",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "50",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ]
    )

    # Short clips (multiple samples map to the same frame), negative start, past EOF,
    # and duration=3.5 (appends middle_time=1.75 out of order at the end).
    for start, end in [
        (0.0, 0.15),
        (0.0, 0.4),
        (-1.0, 2.5),
        (0.0, 6.0),
        (0.0, 3.5),
    ]:
        _assert_exact_frame_parity(video, start, end)

    # Verify detect_faces_in_clip preserves exact order (including out-of-order middle_time)
    # and exact counts when duplicate sample_times share a frame on a short clip.
    class PixelKeyedDetector:
        def detect(self, frame_bgr: np.ndarray) -> List[Tuple[float, float, float, float, float]]:
            # Encode a deterministic box derived solely from frame pixels so any
            # frame mismatch or reordering is immediately observable.
            mean_b = int(frame_bgr[:, :, 0].mean())
            x = 20 + (mean_b % 40)
            return [(float(x), 10.0, 40.0, 40.0, 0.9)]

    monkeypatch.setattr(
        reframing, "_open_face_detectors", lambda: (PixelKeyedDetector(), None)
    )
    # Disable outlier filtering to compare raw per-sample ordering directly.
    monkeypatch.setattr(reframing, "filter_face_outliers", lambda faces: faces)

    for start, end in [(0.0, 0.15), (0.0, 3.5), (-0.5, 2.0)]:
        actual = reframing.detect_faces_in_clip(video, start, end)

        # Compute reference via per-sample CAP_PROP_POS_MSEC seek + PixelKeyedDetector.
        det = PixelKeyedDetector()
        expected = []
        for frame in _reference_seek_frames(video, _sample_times_for(start, end)):
            if frame is None:
                continue
            h, w = frame.shape[:2]
            for fx, fy, fw, fh, conf in det.detect(frame):
                x, y, bw, bh = int(fx), int(fy), int(fw), int(fh)
                if bw > 30 and bh > 30 and 0.005 < (bw * bh) / (w * h) < 0.3:
                    expected.append((x + bw // 2, y + bh // 2, bw * bh, conf))
        assert actual == expected, (start, end)


@needs_ffmpeg
def test_non_opencv_capture_and_ffmpeg_capture_fallback(tmp_path, monkeypatch):
    video = tmp_path / "cfr30.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=3",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "30",
            "-bf",
            "0",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ]
    )

    # 1. Custom fake capture implementing only isOpened/set/read/release (no grab/retrieve)
    class MinimalCapture:
        def __init__(self) -> None:
            self.seeks: List[float] = []
            self.released = False

        def isOpened(self) -> bool:
            return True

        def set(self, prop: int, value: float) -> bool:
            if prop == cv2.CAP_PROP_POS_MSEC:
                self.seeks.append(value)
            return True

        def read(self) -> Tuple[bool, np.ndarray]:
            return True, np.full((180, 320, 3), 120, dtype=np.uint8)

        def release(self) -> None:
            self.released = True

    fake = MinimalCapture()

    class FixedDetector:
        def detect(self, frame_bgr: np.ndarray):
            return [(80.0, 40.0, 50.0, 50.0, 0.95)]

    monkeypatch.setattr(reframing, "open_video", lambda _p: fake)
    monkeypatch.setattr(
        reframing, "_open_face_detectors", lambda: (FixedDetector(), None)
    )
    expected_count = len(_sample_times_for(0.0, 2.0))
    faces = reframing.detect_faces_in_clip(video, 0.0, 2.0)
    assert fake.released is True
    assert len(fake.seeks) == expected_count
    assert len(faces) == expected_count

    # 2. Real FfmpegCapture fallback (OpenCV unreadable path, e.g. AV1)
    monkeypatch.undo()
    monkeypatch.setattr(media_capture, "_opencv_reads", lambda _p: False)
    monkeypatch.setattr(
        reframing, "_open_face_detectors", lambda: (FixedDetector(), None)
    )
    ffmpeg_faces = reframing.detect_faces_in_clip(video, 0.0, 2.0)
    assert len(ffmpeg_faces) == expected_count


@needs_ffmpeg
def test_cfr_uses_single_seek_while_vfr_and_ts_fall_back(tmp_path, monkeypatch):
    class SpyCapture:
        def __init__(self, path: str) -> None:
            self._cap = cv2.VideoCapture(path)
            self.set_calls = 0
            self.grab_calls = 0
            self.retrieve_calls = 0
            self.read_calls = 0

        def isOpened(self) -> bool:
            return self._cap.isOpened()

        def get(self, prop: int) -> float:
            return self._cap.get(prop)

        def set(self, prop: int, value: float) -> bool:
            self.set_calls += 1
            return self._cap.set(prop, value)

        def grab(self) -> bool:
            self.grab_calls += 1
            return self._cap.grab()

        def retrieve(self, *args, **kwargs):
            self.retrieve_calls += 1
            return self._cap.retrieve(*args, **kwargs)

        def read(self, *args, **kwargs):
            self.read_calls += 1
            return self._cap.read(*args, **kwargs)

        def release(self) -> None:
            self._cap.release()

    monkeypatch.setattr(
        reframing,
        "_is_opencv_capture",
        lambda cap: isinstance(cap, (cv2.VideoCapture, SpyCapture)),
    )

    # 1. CFR 30fps with B-frames: single seek, grab through, zero fallback reads.
    cfr = tmp_path / "cfr.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=8",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "120",
            "-bf",
            "3",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(cfr),
        ]
    )
    times = _sample_times_for(0.0, 7.5)
    spy = SpyCapture(str(cfr))
    try:
        frames = list(reframing._iter_face_sample_frames(spy, cfr, times))
    finally:
        spy.release()
    assert spy.set_calls == 1
    assert spy.read_calls == 0
    assert spy.retrieve_calls == len(times)
    assert spy.grab_calls > len(times)
    assert sum(len(idxs) for idxs, _ in frames) == len(times)

    # 2. Short clip (duplicate frame indices): single seek, deduplicated retrieves.
    short_times = _sample_times_for(0.0, 0.15)
    spy_short = SpyCapture(str(cfr))
    try:
        short_frames = list(
            reframing._iter_face_sample_frames(spy_short, cfr, short_times)
        )
    finally:
        spy_short.release()
    assert spy_short.set_calls == 1
    assert spy_short.read_calls == 0
    assert spy_short.retrieve_calls < len(short_times)
    assert sum(len(idxs) for idxs, _ in short_frames) == len(short_times)

    # 3. VFR: detects drift and falls back to per-sample read(), matching reference count.
    vfr = tmp_path / "vfr.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=6",
            "-vf",
            "select='if(lt(t,3),1,eq(mod(n,3),0))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(vfr),
        ]
    )
    vfr_times = _sample_times_for(0.0, 5.5)
    vfr_ref = _reference_seek_frames(vfr, vfr_times)
    spy_vfr = SpyCapture(str(vfr))
    try:
        vfr_frames = list(reframing._iter_face_sample_frames(spy_vfr, vfr, vfr_times))
    finally:
        spy_vfr.release()
    assert spy_vfr.read_calls > 0
    assert sum(len(idxs) for idxs, _ in vfr_frames) == sum(
        f is not None for f in vfr_ref
    )

    # 4. Unindexed MPEG-TS: bypasses sequential grab upfront.
    ts = tmp_path / "unindexed.ts"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=6",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-g",
            "60",
            "-bf",
            "2",
            "-x264-params",
            "threads=2",
            "-pix_fmt",
            "yuv420p",
            str(ts),
        ]
    )
    ts_times = _sample_times_for(0.0, 5.5)
    ts_ref = _reference_seek_frames(ts, ts_times)
    spy_ts = SpyCapture(str(ts))
    try:
        ts_frames = list(reframing._iter_face_sample_frames(spy_ts, ts, ts_times))
    finally:
        spy_ts.release()
    assert spy_ts.grab_calls == 0
    assert spy_ts.read_calls == len(ts_times)
    assert sum(len(idxs) for idxs, _ in ts_frames) == sum(f is not None for f in ts_ref)


def test_detect_faces_in_clip_preserves_haar_fallback_options(monkeypatch, tmp_path):
    """Verify Haar cascade fallback keeps its exact scaleFactor/minNeighbors/minSize/maxSize."""
    recorded_calls = []

    class FakeHaar:
        def detectMultiScale(self, gray, **kwargs):
            recorded_calls.append((gray.shape, kwargs))
            return [(50, 40, 60, 60)]

    class EmptyYuNet:
        def detect(self, _frame):
            return []

    class SingleFrameCapture:
        def isOpened(self) -> bool:
            return True

        def set(self, _prop: int, _value: float) -> bool:
            return True

        def read(self):
            return True, np.zeros((200, 300, 3), dtype=np.uint8)

        def release(self) -> None:
            pass

    monkeypatch.setattr(reframing, "open_video", lambda _p: SingleFrameCapture())
    monkeypatch.setattr(
        reframing, "_open_face_detectors", lambda: (EmptyYuNet(), FakeHaar())
    )
    faces = reframing.detect_faces_in_clip(tmp_path / "dummy.mp4", 0.0, 0.5)
    assert recorded_calls
    shape, kwargs = recorded_calls[0]
    assert shape == (200, 300)
    assert kwargs == {
        "scaleFactor": 1.05,
        "minNeighbors": 3,
        "minSize": (40, 40),
        "maxSize": (210, 140),
    }
    assert len(faces) == len(recorded_calls)

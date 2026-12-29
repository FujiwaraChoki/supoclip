"""Unit and parity tests for sequential grab sampling in ``detect_faces_in_clip``."""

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

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")


def _run_ffmpeg(args: List[str]) -> None:
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", *args]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"ffmpeg failed: {res.stderr}"


def _make_video(
    path: Path,
    *,
    size: str = "160x90",
    rate: str = "30",
    duration: float = 6.0,
    gop: int = 60,
    bf: int = 2,
    preset: str = "superfast",
    vf: Optional[str] = None,
    vfr: bool = False,
    x264_params: str = "threads=2",
) -> Path:
    args = ["-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={duration}"]
    if vf:
        args += ["-vf", vf]
    if vfr:
        args += ["-fps_mode", "vfr"]
    args += [
        "-c:v", "libx264", "-preset", preset, "-g", str(gop), "-bf", str(bf),
        "-x264-params", x264_params, "-pix_fmt", "yuv420p", str(path),
    ]
    _run_ffmpeg(args)
    return path


def _sample_times_for(start_time: float, end_time: float) -> List[float]:
    duration = end_time - start_time
    step = min(0.5, duration / 10)
    times: List[float] = []
    t = start_time
    while t < end_time:
        times.append(t)
        t += step
    if duration > 1.0:
        mid = start_time + duration / 2
        if mid not in times:
            times.append(mid)
    return [x for x in times if x < end_time]


def _reference_seek_frames(
    video_path: Path, sample_times: List[float]
) -> List[Optional[np.ndarray]]:
    cap = cv2.VideoCapture(str(video_path))
    assert cap.isOpened()
    try:
        out: List[Optional[np.ndarray]] = []
        for t in sample_times:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000.0)
            ok, frame = cap.read()
            out.append(frame if ok and frame is not None else None)
        return out
    finally:
        cap.release()


def _assert_exact_frame_parity(video_path: Path, start: float, end: float) -> None:
    times = _sample_times_for(start, end)
    expected = _reference_seek_frames(video_path, times)
    cap = cv2.VideoCapture(str(video_path))
    assert cap.isOpened()
    by_sample: dict[int, np.ndarray] = {}
    try:
        for idxs, frame in reframing._iter_face_sample_frames(cap, video_path, times):
            for idx in idxs:
                by_sample[idx] = frame.copy()
    finally:
        cap.release()
    actual = [by_sample.get(i) for i in range(len(times))]
    for i, (exp, got) in enumerate(zip(expected, actual)):
        if exp is None:
            assert got is None, f"sample {i} (t={times[i]}): expected None"
        else:
            assert got is not None and np.array_equal(got, exp), f"sample {i} mismatch"


class _SpyCapture:
    def __init__(self, path: Path) -> None:
        self._cap = cv2.VideoCapture(str(path))
        self.set_calls = self.grab_calls = self.retrieve_calls = self.read_calls = 0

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


@needs_ffmpeg
@pytest.mark.parametrize("rate", ["24", "25", "30", "24000/1001", "30000/1001", "60000/1001"])
def test_opencv_msec_frame_index_matches_opencv_rounding(tmp_path, rate):
    video = _make_video(
        tmp_path / f"r_{rate.replace('/', '_')}.mp4",
        size="64x64", rate=rate, duration=4.0, gop=30, bf=0, preset="ultrafast",
    )
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        fc = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        probes = [0.0, 0.5, 1.5, 2.5, 3.0238541666666663]
        for n in range(min(fc - 2, 30)):
            half = (n + 0.5) / fps
            probes.extend(t for t in (half - 1e-15, half, half + 1e-15) if t >= 0.0)
        for t in probes:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000.0)
            assert reframing._opencv_msec_frame_index(t, fps) == int(
                cap.get(cv2.CAP_PROP_POS_FRAMES)
            )
    finally:
        cap.release()


@needs_ffmpeg
def test_cfr_bframes_open_gop_mkv_and_rotation_exact_parity(tmp_path):
    closed = _make_video(
        tmp_path / "cfr30.mp4", duration=7.0, gop=120, bf=4, x264_params="b-pyramid=normal:threads=2",
    )
    _assert_exact_frame_parity(closed, 0.0, 6.5)
    _assert_exact_frame_parity(closed, 1.3, 6.3)

    elst = tmp_path / "elst.mp4"
    _run_ffmpeg(["-ss", "0.37", "-i", str(closed), "-t", "5", "-c:v", "copy", str(elst)])
    _assert_exact_frame_parity(elst, 0.0, 4.5)

    open_gop = _make_video(
        tmp_path / "opengop.mp4", duration=7.0, gop=60, bf=3, x264_params="open-gop=1:b-pyramid=normal:threads=2",
    )
    _assert_exact_frame_parity(open_gop, 1.2, 6.4)

    mkv = _make_video(tmp_path / "ntsc.mkv", rate="30000/1001", duration=7.0, gop=90, bf=3)
    _assert_exact_frame_parity(mkv, 0.7, 6.5)

    for deg in (90, 180, 270):
        rot = tmp_path / f"rot_{deg}.mp4"
        _run_ffmpeg(["-display_rotation:v:0", str(deg), "-i", str(closed), "-c", "copy", str(rot)])
        _assert_exact_frame_parity(rot, 0.0, 5.5)


@needs_ffmpeg
def test_vfr_skipped_frames_and_unindexed_ts_fall_back_exactly(tmp_path):
    vfr = _make_video(
        tmp_path / "vfr.mp4", duration=7.0, vf="select='if(lt(t,3),1,eq(mod(n,3),0))'", vfr=True,
    )
    _assert_exact_frame_parity(vfr, 0.0, 6.5)
    _assert_exact_frame_parity(vfr, 1.3, 6.2)

    subtle = _make_video(
        tmp_path / "subtle.mp4", duration=7.0, vf="select='if(lt(t,6),1,eq(mod(n,2),0))'", vfr=True,
    )
    _assert_exact_frame_parity(subtle, 0.0, 6.5)

    skipped = _make_video(
        tmp_path / "skipped.mp4", duration=7.0, vf="select='not(between(n,90,93))'", vfr=True,
    )
    _assert_exact_frame_parity(skipped, 0.0, 6.5)

    ts = _make_video(tmp_path / "stream.ts", duration=6.0)
    _assert_exact_frame_parity(ts, 0.0, 5.5)


@needs_ffmpeg
def test_short_clips_negative_start_past_eof_and_middle_order(tmp_path, monkeypatch):
    video = _make_video(tmp_path / "cfr25.mp4", rate="25", duration=4.0, gop=50)
    for start, end in [(0.0, 0.15), (0.0, 0.4), (-1.0, 2.5), (0.0, 6.0), (0.0, 3.5)]:
        _assert_exact_frame_parity(video, start, end)

    class PixelKeyedDetector:
        def detect(self, frame_bgr: np.ndarray) -> List[Tuple[float, float, float, float, float]]:
            x = 20 + (int(frame_bgr[:, :, 0].mean()) % 40)
            return [(float(x), 10.0, 40.0, 40.0, 0.9)]

    monkeypatch.setattr(reframing, "_open_face_detectors", lambda: (PixelKeyedDetector(), None))
    monkeypatch.setattr(reframing, "filter_face_outliers", lambda faces: faces)
    det = PixelKeyedDetector()
    for start, end in [(0.0, 0.15), (0.0, 3.5), (-0.5, 2.0)]:
        actual = reframing.detect_faces_in_clip(video, start, end)
        expected = []
        for frame in _reference_seek_frames(video, _sample_times_for(start, end)):
            if frame is None:
                continue
            h, w = frame.shape[:2]
            for fx, fy, fw, fh, conf in det.detect(frame):
                x, y, bw, bh = int(fx), int(fy), int(fw), int(fh)
                if bw > 30 and bh > 30 and 0.005 < (bw * bh) / (w * h) < 0.3:
                    expected.append((x + bw // 2, y + bh // 2, bw * bh, conf))
        assert actual == expected


@needs_ffmpeg
def test_grab_eligibility_single_seek_and_high_fps_all_intra_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(
        reframing,
        "_is_opencv_capture",
        lambda cap: isinstance(cap, (cv2.VideoCapture, _SpyCapture)),
    )

    # 30 fps CFR (15-frame steps <= 16): single seek, grab through, zero fallback reads.
    cfr30 = _make_video(tmp_path / "cfr30.mp4", duration=7.0, gop=120, bf=3)
    times = _sample_times_for(0.0, 6.5)
    spy = _SpyCapture(cfr30)
    try:
        frames = list(reframing._iter_face_sample_frames(spy, cfr30, times))
    finally:
        spy.release()
    assert spy.set_calls == 1 and spy.read_calls == 0
    assert spy.retrieve_calls == len(times) and spy.grab_calls > len(times)
    assert sum(len(idxs) for idxs, _ in frames) == len(times)

    # Short clip: deduplicated retrieves on duplicate frame indices.
    short_times = _sample_times_for(0.0, 0.15)
    spy_short = _SpyCapture(cfr30)
    try:
        short_frames = list(reframing._iter_face_sample_frames(spy_short, cfr30, short_times))
    finally:
        spy_short.release()
    assert spy_short.set_calls == 1 and spy_short.read_calls == 0
    assert spy_short.retrieve_calls < len(short_times)
    assert sum(len(idxs) for idxs, _ in short_frames) == len(short_times)

    # 60 fps & 120 fps all-intra (-g 1): step gap (30 / 60 frames > 16) bypasses grab upfront.
    for rate in ("60", "120"):
        hi = _make_video(
            tmp_path / f"intra_{rate}.mp4",
            size="64x64", rate=rate, duration=6.0, gop=1, bf=0, preset="ultrafast",
        )
        hi_times = _sample_times_for(0.0, 5.5)
        spy_hi = _SpyCapture(hi)
        try:
            hi_frames = list(reframing._iter_face_sample_frames(spy_hi, hi, hi_times))
        finally:
            spy_hi.release()
        assert spy_hi.grab_calls == 0 and spy_hi.read_calls == len(hi_times), rate
        assert sum(len(idxs) for idxs, _ in hi_frames) == len(hi_times)
        _assert_exact_frame_parity(hi, 0.0, 5.5)

    # VFR triggers runtime drift fallback; unindexed .ts bypasses grab upfront.
    vfr = _make_video(
        tmp_path / "vfr.mp4", duration=6.0, vf="select='if(lt(t,3),1,eq(mod(n,3),0))'", vfr=True,
    )
    vfr_times = _sample_times_for(0.0, 5.5)
    spy_vfr = _SpyCapture(vfr)
    try:
        list(reframing._iter_face_sample_frames(spy_vfr, vfr, vfr_times))
    finally:
        spy_vfr.release()
    assert spy_vfr.read_calls > 0

    ts = _make_video(tmp_path / "unindexed.ts", duration=6.0)
    ts_times = _sample_times_for(0.0, 5.5)
    spy_ts = _SpyCapture(ts)
    try:
        list(reframing._iter_face_sample_frames(spy_ts, ts, ts_times))
    finally:
        spy_ts.release()
    assert spy_ts.grab_calls == 0 and spy_ts.read_calls == len(ts_times)


@needs_ffmpeg
def test_non_opencv_capture_ffmpeg_capture_and_haar_options(tmp_path, monkeypatch):
    video = _make_video(tmp_path / "cfr.mp4", duration=2.5, gop=30, bf=0, preset="ultrafast")
    expected_n = len(_sample_times_for(0.0, 2.0))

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
            return True, np.full((200, 300, 3), 120, dtype=np.uint8)

        def release(self) -> None:
            self.released = True

    recorded_haar = []

    class FakeHaar:
        def detectMultiScale(self, gray, **kwargs):
            recorded_haar.append((gray.shape, kwargs))
            return [(50, 40, 60, 60)]

    class EmptyYuNet:
        def detect(self, _frame):
            return []

    fake = MinimalCapture()
    monkeypatch.setattr(reframing, "open_video", lambda _p: fake)
    monkeypatch.setattr(reframing, "_open_face_detectors", lambda: (EmptyYuNet(), FakeHaar()))
    faces = reframing.detect_faces_in_clip(video, 0.0, 2.0)
    assert fake.released and len(fake.seeks) == expected_n and len(faces) == expected_n
    assert recorded_haar[0] == (
        (200, 300),
        {"scaleFactor": 1.05, "minNeighbors": 3, "minSize": (40, 40), "maxSize": (210, 140)},
    )

    # Real FfmpegCapture fallback (e.g. AV1 unreadable by OpenCV).
    monkeypatch.undo()
    monkeypatch.setattr(media_capture, "_opencv_reads", lambda _p: False)
    monkeypatch.setattr(
        reframing, "_open_face_detectors", lambda: (type("D", (), {"detect": lambda *_: [(60, 20, 40, 40, 0.9)]})(), None)
    )
    assert len(reframing.detect_faces_in_clip(video, 0.0, 2.0)) == expected_n

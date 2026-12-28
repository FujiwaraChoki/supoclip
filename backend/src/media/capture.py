"""Opens a video for reading single frames, whatever it is encoded in.

The OpenCV wheels open an AV1 file, name its size, and then return no frame: they have no software decoder for it. Everything
that looks at the pictures (faces, subtitles, layouts) would go on as if there was nothing to see. Such files are read through
ffmpeg instead, with the few methods of ``cv2.VideoCapture`` this code uses.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional, Sequence, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

REMEMBERED = 64
READ_ON = 4.0          # seconds ahead are read through; farther away it is quicker to begin again there
DEFAULT_RATE = 25.0

_lock = threading.Lock()
_readable: "OrderedDict[Tuple[str, int, int], bool]" = OrderedDict()


def _opencv_reads(path: str) -> bool:
    """Whether OpenCV gets a picture out of the file, asked once per file. True as well where there is no file: its own error is clear."""
    try:
        stat = os.stat(path)
    except OSError:
        return True
    key = (path, stat.st_size, stat.st_mtime_ns)
    with _lock:
        if key in _readable:
            _readable.move_to_end(key)
            return _readable[key]
    capture = cv2.VideoCapture(path)
    try:
        # One that does not even open is no video, or one ffmpeg cannot help with either.
        reads = not capture.isOpened() or bool(capture.read()[0])
    finally:
        capture.release()
    if not reads:
        logger.info("video_read_with_ffmpeg name=%s", os.path.splitext(path)[1])
    with _lock:
        _readable[key] = reads
        while len(_readable) > REMEMBERED:
            _readable.popitem(last=False)
    return reads


def key_picture(path: Path | str, at: float, reach: float, arguments: Sequence[str], timeout: float = 25.0) -> Optional[Tuple[float, bytes]]:
    """The last key frame less than ``reach`` seconds around ``at``, as (its second in the file, what ffmpeg wrote), or None.

    For looking through a whole recording, where a picture some seconds earlier says the same. It is decoded by itself; any other
    frame needs all the ones since its key frame, seconds of film for one picture. ``arguments``: filters (``-vf`` first) and output."""
    wanted = max(0.0, at + reach)
    filters = f"showinfo=checksum=0,{arguments[1]}"
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-protocol_whitelist", "file,pipe", "-skip_frame", "nokey", "-ss", f"{wanted:.3f}",
               "-noaccurate_seek", "-threads", "1", "-i", str(path), "-frames:v", "1", "-an", "-sn", "-fps_mode", "passthrough",
               "-vf", filters, *arguments[2:], "-threads", "1", "pipe:1"]
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    shown = re.search(rb"pts_time:\s*(-?[\d.]+)", done.stderr)
    if done.returncode != 0 or not done.stdout or shown is None:
        return None
    second = wanted + float(shown[1])
    return (max(0.0, second), done.stdout) if abs(second - at) <= reach else None


def open_video(path: Path | str) -> Any:
    """``cv2.VideoCapture`` of the file, or something that reads it the same way."""
    return cv2.VideoCapture(str(path)) if _opencv_reads(str(path)) else FfmpegCapture(str(path))


class FfmpegCapture:
    """The part of ``cv2.VideoCapture`` that is used here: seek to a time, read a frame, ask for the size."""

    def __init__(self, path: str) -> None:
        from .ffmpeg import ffprobe_video_size

        self._path, self._process = path, None  # type: Tuple[str, Optional[subprocess.Popen[bytes]]]
        probe = cv2.VideoCapture(path)
        self._rate = probe.get(cv2.CAP_PROP_FPS) or DEFAULT_RATE
        self._count = probe.get(cv2.CAP_PROP_FRAME_COUNT)
        probe.release()
        self._rate = self._rate if 1.0 <= self._rate <= 240.0 else DEFAULT_RATE
        try:
            self._width, self._height = ffprobe_video_size(Path(path))
        except Exception:  # noqa: BLE001 - then it does not open, like any broken file
            self._width = self._height = 0
        self._wanted = 0.0          # seconds of the next frame to hand out
        self._at = 0.0              # seconds of the next frame in the pipe

    def isOpened(self) -> bool:  # noqa: N802 - OpenCV's name
        return self._width > 0 and self._height > 0

    def get(self, name: int) -> float:
        return float({cv2.CAP_PROP_FRAME_WIDTH: self._width, cv2.CAP_PROP_FRAME_HEIGHT: self._height, cv2.CAP_PROP_FPS: self._rate,
                      cv2.CAP_PROP_FRAME_COUNT: self._count, cv2.CAP_PROP_POS_MSEC: self._wanted * 1000,
                      cv2.CAP_PROP_POS_FRAMES: round(self._wanted * self._rate)}.get(name, 0.0))

    def set(self, name: int, value: float) -> bool:
        if name not in (cv2.CAP_PROP_POS_MSEC, cv2.CAP_PROP_POS_FRAMES):
            return False
        self._wanted = max(0.0, value / 1000 if name == cv2.CAP_PROP_POS_MSEC else value / self._rate)
        return True

    def _begin(self, at: float) -> None:
        self.release()
        self._process = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-threads", "4", "-ss", f"{at:.4f}", "-i", self._path, "-an", "-sn",
             "-vf", f"scale={self._width}:{self._height}", "-fps_mode", "cfr", "-r", f"{self._rate:.6f}", "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        self._at = at

    def _next(self) -> Optional[bytes]:
        size, parts = self._width * self._height * 3, []
        while size and self._process and self._process.stdout:
            part = self._process.stdout.read(size)
            if not part:
                return None
            parts.append(part)
            size -= len(part)
        return b"".join(parts) or None

    def read(self) -> Tuple[bool, Optional[np.ndarray]]:
        if not self.isOpened():
            return False, None
        step = 1 / self._rate
        if self._process is None or not self._at - step / 2 <= self._wanted <= self._at + READ_ON:
            self._begin(self._wanted)
        while True:
            raw = self._next()
            if raw is None:
                self.release()
                return False, None
            self._at += step
            if self._at > self._wanted + step / 2:
                break
        self._wanted = self._at
        return True, np.frombuffer(raw, np.uint8).reshape(self._height, self._width, 3).copy()

    def release(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            if process.stdout:
                process.stdout.close()
            process.kill()
            process.wait()

    def __del__(self) -> None:
        self.release()

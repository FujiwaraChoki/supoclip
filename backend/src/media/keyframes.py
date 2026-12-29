"""Batched counterpart to capture.key_picture for recording thumbnails and letterbox probes."""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from ..config import get_config

MAX_PICTURES = 140
GRAB_SECONDS = 25.0
SCAN_BYTES = 512 * 1024 * 1024          # beyond this, seek directly instead of reading the whole recording
KEYS_PER_LOOK = 6


def _seek_keys(path: Path, targets: Sequence[float]) -> Optional[tuple[int, list[int]]]:
    """The first video packet of each independent seek, in the stream's time base."""
    # Use the same rounded seek positions as key_picture. DTS can precede PTS
    # by several frames, so picking the last PTS before a target isn't equivalent.
    intervals = ",".join(f"{target:.3f}%+#1" for target in targets)
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "v",
        "-read_intervals", intervals, "-show_entries",
        "packet=pts,flags:stream=codec_name,time_base,start_time:format=start_time,format_name",
        "-of", "json", str(path),
    ], capture_output=True, timeout=6, check=True)
    info = json.loads(probe.stdout)
    stream, = info["streams"]
    container, packets = info["format"], info["packets"]
    # Other demuxers can land on different packets. Some decoders also ignore skip_frame.
    if ("mp4" not in container["format_name"].split(",") or stream["codec_name"] != "h264"
            or float(container["start_time"]) != 0 or float(stream["start_time"]) != 0
            or len(packets) != len(targets) or not all("K" in p["flags"] for p in packets)):
        return None
    num, rate = map(int, stream["time_base"].split("/"))
    ticks = [int(p["pts"]) for p in packets]
    if num != 1 or rate <= 0 or min(ticks) < 0 or max(ticks) >= 2**31 or ticks != sorted(ticks):
        return None
    # A full scan of a long recording with frequent keyframes costs more than the
    # independent seeks. Estimate density from actual packets, not the gaps between
    # the selected frames (several seeks can land on the same keyframe).
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "v:0",
        "-read_intervals", "0%+60", "-show_entries", "packet=flags", "-of", "csv=p=0", str(path),
    ], capture_output=True, timeout=6, check=True)
    keys = sum(line.startswith(b"K") for line in probe.stdout.splitlines())
    if not keys or keys * max(1.0, targets[-1] / 60) > KEYS_PER_LOOK * len(targets):
        return None
    return rate, ticks


def _write_keys(path: Path, ticks: Sequence[int], folder: Path, cancelled: Callable[[], bool],
                width: int, bgr_height: Optional[int]) -> bool:
    """Decode in presentation order, with the timestamp on the file itself, including for B-frames."""
    # Group the comparisons to bound the expression depth even on a 140-picture scan.
    terms = [f"eq(pts,{tick})" for tick in sorted(set(ticks))]
    selected = "+".join("(" + "+".join(terms[i:i + 20]) + ")" for i in range(0, len(terms), 20))
    if bgr_height is None:
        scale, output = f"scale={width}:-2", ["-q:v", "4", "-c:v", "mjpeg"]
    else:
        scale, output = f"scale={width}:{bgr_height}:flags=area", ["-pix_fmt", "bgr24", "-c:v", "rawvideo"]
    # Keep the same bound if the keyframes become more frequent later in the file.
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe", "-filter_threads", "1",
        "-skip_frame", "nokey", "-threads", "1", "-i", str(path), "-map", "0:v:0",
        "-an", "-sn", "-fps_mode", "passthrough", "-enc_time_base", "filter", "-frame_pts", "1",
        "-vf", f"trim=end_frame={KEYS_PER_LOOK * len(ticks)},select='{selected}',{scale}",
        *output, "-threads", "1", "-f", "image2", "%d.frame",
    ]
    with subprocess.Popen(command, cwd=folder, stderr=subprocess.DEVNULL) as process:
        deadline = time.monotonic() + GRAB_SECONDS
        try:
            while not cancelled() and time.monotonic() < deadline:
                try:
                    return process.wait(timeout=0.1) == 0
                except subprocess.TimeoutExpired:
                    continue
            return False
        finally:
            if process.poll() is None:
                process.kill()


def read(
    path: Path, times: Sequence[float], reach: float, width: int, *,
    bgr_height: Optional[int] = None, cancelled: Callable[[], bool] = lambda: False,
) -> dict[float, Optional[tuple[float, bytes]]]:
    """Sample JPEG thumbnails, or area-scaled BGR frames when a height is given.

    Missing entries require an independent seek. None means the keyframe is out of reach.
    Times are rounded down to the hundredth, as in the picture planner.
    """
    if not 12 <= len(times) <= MAX_PICTURES or path.suffix.lower() not in {".mp4", ".mov"} or cancelled():
        return {}
    try:
        if bgr_height is not None and width * bgr_height * 3 * len(times) > 64 * 1024 * 1024:
            return {}
        if path.stat().st_size > SCAN_BYTES:
            return {}
        targets = [at + reach for at in times]
        index = _seek_keys(path.resolve(), targets)
        if index is None or cancelled():
            return {}
        rate, ticks = index
        # The worker reclaims interrupted videoscale directories in its scratch root.
        root = Path(get_config().temp_dir)
        with tempfile.TemporaryDirectory(prefix="videoscale-looks-", dir=root if root.is_dir() else path.parent) as folder:
            if not _write_keys(path.resolve(), ticks, Path(folder), cancelled, width, bgr_height):
                return {}
            results: dict[float, Optional[tuple[float, bytes]]] = {}
            for at, target, tick in zip(times, targets, ticks):
                file = Path(folder) / f"{tick}.frame"
                if not file.exists():
                    continue
                size = file.stat().st_size
                if size <= 500 or (bgr_height is not None and size != bgr_height * width * 3):
                    continue
                # showinfo measures from -ss in stream ticks. Keep the original seek
                # unless both supported print precisions agree to the hundredth.
                seek = (round(float(f"{target:.3f}") * 1000) * rate + 500) // 1000
                offset = (tick - seek) / rate
                if "e" in f"{offset:.6g}":
                    continue
                seconds = [target + float(format(offset, spec)) for spec in (".6g", ".6f")]
                if all(abs(second - at) > reach for second in seconds):
                    results[at] = None
                elif all(abs(second - at) <= reach for second in seconds):
                    shown = {math.floor(max(0.0, second) * 100) / 100 for second in seconds}
                    if len(shown) == 1:
                        results[at] = (shown.pop(), file.read_bytes())
            return results
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        return {}

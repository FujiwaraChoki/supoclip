"""Other moments of the user's own recording, as pictures for a clip made from it.

Somebody who talks about the house they built has usually filmed it, a few minutes earlier or later in the same video.
No library has a better picture of it. This module looks through the recording for moments that differ from each other;
the planner sees them on numbered sheets and says which of them show what is being said (``fleece plan --recording``).

Times here are seconds in the file on this machine. A YouTube job may hold only sections of the original.
"""

from __future__ import annotations

import json
import logging
import math
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from ..config import get_config
from ..context_pool import ContextPool
from .capture import key_picture

logger = logging.getLogger(__name__)

LOOKS = 72               # moments looked at in one recording
MOST = 40                # moments offered: two sheets
FEWEST = 5               # a camera that never moves has nothing to add
APART_SECONDS = 4.0
CLEAR_SECONDS = 3.0      # this close to the clip it is the clip
CLOSE_LOOKS, CLOSE_APART = 140, 2.5     # when a clip needs many of them
SAME = 0.055             # mean difference of two small grey pictures that show the same thing
SMALL_WIDTH = 480
GRAB_SECONDS = 25.0
REMEMBERED = 4           # recordings
GRABBED_BYTES = 48 * 1024 * 1024        # single pictures kept, about 25 kB each
SCAN_BYTES = 512 * 1024 * 1024          # beyond this, seek directly instead of reading the whole recording
KEYS_PER_LOOK = 6


@dataclass(frozen=True)
class Look:
    at: float
    jpeg: bytes


_lock = threading.Lock()
_busy: dict[tuple, threading.Lock] = {}
_seen: "OrderedDict[tuple, list[Look]]" = OrderedDict()
_grabbed: "OrderedDict[tuple, bytes]" = OrderedDict()


def _grab(path: Path, at: float) -> Optional[bytes]:
    """The picture at ``at``. Remembered: the same moments are looked at again by whoever judges a cut, and when a clip is cut anew."""
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns, f"{at:.3f}")
    with _lock:
        if key in _grabbed:
            _grabbed.move_to_end(key)
            return _grabbed[key]
    jpeg = _read(path, at)
    if jpeg:
        with _lock:
            _grabbed[key] = jpeg
            while len(_grabbed) > 1 and sum(map(len, _grabbed.values())) > GRABBED_BYTES:
                _grabbed.popitem(last=False)
    return jpeg


def _read(path: Path, at: float) -> Optional[bytes]:
    # ffmpeg decodes from the key frame before ``at``, seconds of film, and would scale all of it to throw it away afterwards. ``trim``
    # drops it before that; the frames right before ``at`` stay, because the first picture may be made from one of them.
    command = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-ss", f"{at:.3f}", "-noaccurate_seek",
               "-threads", "1", "-i", str(path), "-frames:v", "1", "-an", "-sn", "-vf", f"trim=start=-0.15,scale={SMALL_WIDTH}:-2",
               "-q:v", "4", "-threads", "1", "-f", "mjpeg", "pipe:1"]
    try:
        done = subprocess.run(command, capture_output=True, timeout=GRAB_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 and len(done.stdout) > 500 else None


def _moment(path: Path, at: float, reach: float) -> Optional[Look]:
    """What the recording shows around ``at``: a key frame less than ``reach`` seconds away, else the picture at that moment."""
    found = key_picture(path, at, reach, ["-vf", f"scale={SMALL_WIDTH}:-2", "-q:v", "4", "-f", "mjpeg"], GRAB_SECONDS)
    if found is not None and len(found[1]) > 500:
        # Rounded down: a little earlier is still read as this picture, a little later may be the next one.
        return Look(math.floor(found[0] * 100) / 100, found[1])
    return _at(path, at)


def _at(path: Path, at: float) -> Optional[Look]:
    jpeg = _grab(path, at)
    return Look(round(at, 2), jpeg) if jpeg else None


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


def _write_keys(path: Path, ticks: Sequence[int], folder: Path, cancelled: Callable[[], bool]) -> bool:
    """Decode in presentation order, with the timestamp on the JPEG itself, including for B-frames."""
    # Group the comparisons to bound the expression depth even on a 140-picture scan.
    terms = [f"eq(pts,{tick})" for tick in sorted(set(ticks))]
    selected = "+".join("(" + "+".join(terms[i:i + 20]) + ")" for i in range(0, len(terms), 20))
    # Keep the same bound if the keyframes become more frequent later in the file.
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe", "-filter_threads", "1",
        "-skip_frame", "nokey", "-threads", "1", "-i", str(path), "-map", "0:v:0",
        "-an", "-sn", "-fps_mode", "passthrough", "-enc_time_base", "filter", "-frame_pts", "1",
        "-vf", f"trim=end_frame={KEYS_PER_LOOK * len(ticks)},select='{selected}',scale={SMALL_WIDTH}:-2",
        "-q:v", "4", "-threads", "1", "-f", "image2", "%d.jpg",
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


def _key_looks(path: Path, times: Sequence[float], reach: float, cancelled: Callable[[], bool]) -> dict[float, Optional[Look]]:
    """A missing entry needs an independent seek. None means the key frame is out of reach."""
    if not 12 <= len(times) <= CLOSE_LOOKS or path.suffix.lower() not in {".mp4", ".mov"} or cancelled():
        return {}
    try:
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
            if not _write_keys(path.resolve(), ticks, Path(folder), cancelled):
                return {}
            results: dict[float, Optional[Look]] = {}
            for at, target, tick in zip(times, targets, ticks):
                file = Path(folder) / f"{tick}.jpg"
                if not file.exists() or file.stat().st_size <= 500:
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
                        results[at] = Look(shown.pop(), file.read_bytes())
            return results
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        return {}


def _different(looks: Sequence[Look]) -> list[Look]:
    """Without the ones that look like one before them, and without black, white and blurred ones."""
    import cv2
    import numpy as np

    kept: list[Look] = []
    seen: list = []
    for look in looks:
        grey = cv2.imdecode(np.frombuffer(look.jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        if grey is None or grey.std() < 18 or cv2.Laplacian(grey, cv2.CV_64F).var() < 25:
            continue
        small = cv2.resize(grey, (32, 18), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        if any(float(np.abs(small - other).mean()) < SAME for other in seen):
            continue
        seen.append(small)
        kept.append(look)
    return kept


def looks(path: Path, cancelled: Callable[[], bool] = lambda: False, *, most: int = LOOKS, apart: float = APART_SECONDS) -> list[Look]:
    """Moments of the whole recording that differ from each other, in order. Remembered: a task makes many clips of it."""
    from .ffmpeg import ffprobe_duration

    try:
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns, most)
        duration = float(ffprobe_duration(path) or 0.0)
    except (OSError, RuntimeError, ValueError):
        return []
    with _lock:
        turn = _busy.setdefault(key, threading.Lock())
    with turn:
        with _lock:
            if key in _seen:
                _seen.move_to_end(key)
                return _seen[key]
        count = min(most, int(duration / apart))
        times = [duration * (i + 0.5) / count for i in range(count)] if count >= FEWEST else []
        reach = duration / count / 2 if times else 0.0
        keys = _key_looks(path, times, reach, cancelled)

        def moment(at: float) -> Optional[Look]:
            if cancelled():
                return None
            if at not in keys:
                return _moment(path, at, reach)
            return keys[at] or _at(path, at)

        with ContextPool(max_workers=3, thread_name_prefix="recording") as pool:
            grabbed = list(pool.map(moment, times))
        if cancelled():
            return []
        found = _different([look for look in grabbed if look])
        with _lock:
            _seen[key] = found
            _busy.pop(key, None)
            while len(_seen) > REMEMBERED:
                _seen.popitem(last=False)
        return found


def still(path: Path, at: float, used: Sequence[tuple[float, float]]) -> Optional[bytes]:
    """One more moment, unless the clip itself shows it."""
    return None if any(start - CLEAR_SECONDS <= at <= end + CLEAR_SECONDS for start, end in used) else _grab(path, at)


def elsewhere(path: Path, used: Sequence[tuple[float, float]], cancelled: Callable[[], bool] = lambda: False, *, closely: bool = False) -> list[Look]:
    """The moments that are not in the clip itself, evenly thinned to what fits on the sheets. ``closely``: all there are, several of every room."""
    found = [look for look in (looks(path, cancelled, most=CLOSE_LOOKS, apart=CLOSE_APART) if closely else looks(path, cancelled))
             if not any(start - CLEAR_SECONDS <= look.at <= end + CLEAR_SECONDS for start, end in used)]
    if len(found) < FEWEST:
        return []
    if len(found) > MOST and not closely:
        found = [found[round(i * (len(found) - 1) / (MOST - 1))] for i in range(MOST)]
    return found


def steady_start(path: Path, at: float, seconds: float) -> float:
    """Where ``seconds`` of film around ``at`` begin so that no cut falls into them, as far as that is possible."""
    first = max(0.0, at - seconds)
    command = ["ffmpeg", "-nostdin", "-v", "info", "-protocol_whitelist", "file", "-ss", f"{first:.3f}", "-t", f"{2 * seconds:.3f}",
               "-threads", "2", "-i", str(path), "-an", "-vf", "scale=160:-2,select='gt(scene,0.25)',showinfo", "-f", "null", "-"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=GRAB_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return max(0.0, at - 0.3)
    cuts = [first + float(part.split()[0]) for part in done.stderr.split("pts_time:")[1:]]
    begins = max([cut for cut in cuts if cut <= at + 0.02], default=first)
    ends = min([cut for cut in cuts if cut > at + 0.02], default=at + seconds)
    return round(max(0.0, begins + 0.05, min(at - 0.3, ends - seconds - 0.05)), 3)

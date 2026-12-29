"""Other moments of the user's own recording, as pictures for a clip made from it.

Somebody who talks about the house they built has usually filmed it, a few minutes earlier or later in the same video.
No library has a better picture of it. This module looks through the recording for moments that differ from each other;
the planner sees them on numbered sheets and says which of them show what is being said (``fleece plan --recording``).

Times here are seconds in the file on this machine. A YouTube job may hold only sections of the original.
"""

from __future__ import annotations

import logging
import math
import re
import subprocess
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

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
KEY_BATCH = 36           # key-frame seeks per ffmpeg concat pass
READ_BATCH_GOPS = 12     # GOP spans per ffmpeg concat fallback pass
READ_GOP_TARGETS = 8     # max fallback targets merged into one GOP span
READ_GOP_SPAN = 30.0     # max seconds merged into one GOP span
CANCEL_POLL = 0.02       # seconds between cancellation checks while ffmpeg runs
_PTS_RE = re.compile(rb"pts_time:\s*(-?[\d.]+)")
_SELECT_BIAS = 10.0      # keeps ld(0) thresholds strictly positive (> initial 0)


@dataclass(frozen=True)
class Look:
    at: float
    jpeg: bytes


_lock = threading.Lock()
_busy: dict[tuple, threading.Lock] = {}
_seen: "OrderedDict[tuple, list[Look]]" = OrderedDict()
_grabbed: "OrderedDict[tuple, bytes]" = OrderedDict()


def _grab_key(path: Path, at: float, stat: Optional[tuple[int, int]] = None) -> Optional[tuple]:
    if stat is None:
        try:
            st = path.stat()
            stat = (st.st_size, st.st_mtime_ns)
        except OSError:
            return None
    return (str(path), stat[0], stat[1], f"{at:.3f}")


def _remember_grab(key: tuple, jpeg: bytes) -> None:
    with _lock:
        _grabbed[key] = jpeg
        _grabbed.move_to_end(key)
        while len(_grabbed) > 1 and sum(map(len, _grabbed.values())) > GRABBED_BYTES:
            _grabbed.popitem(last=False)


def _grab(path: Path, at: float) -> Optional[bytes]:
    """The picture at ``at``. Remembered: the same moments are looked at again by whoever judges a cut, and when a clip is cut anew."""
    key = _grab_key(path, at)
    if key is None:
        return None
    with _lock:
        if key in _grabbed:
            _grabbed.move_to_end(key)
            return _grabbed[key]
    jpeg = _read(path, at)
    if jpeg:
        _remember_grab(key, jpeg)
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
    jpeg = _grab(path, at)
    return Look(round(at, 2), jpeg) if jpeg else None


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


def _concat_uri(path: Path) -> Optional[str]:
    text = str(path.resolve())
    if "\n" in text or "\r" in text:
        return None
    return "file:" + text.replace("'", "'\\''")


def _split_jpegs(data: bytes) -> list[bytes]:
    """Split concatenated MJPEG frames by walking SOI, length-prefixed segments, SOS scan data, and EOI."""
    out: list[bytes] = []
    pos, total = 0, len(data)
    while (soi := data.find(b"\xff\xd8", pos)) >= 0:
        i, eoi = soi + 2, -1
        while i + 1 < total:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < total and data[i] == 0xFF:
                i += 1
            if i >= total:
                break
            marker = data[i]
            i += 1
            if marker == 0xD9:
                eoi = i
                break
            if marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if i + 2 > total:
                break
            seg_len = int.from_bytes(data[i:i + 2], "big")
            if seg_len < 2:
                break
            i += seg_len
            if marker == 0xDA:
                # Inside entropy-coded scan data, only 0xFF followed by a non-0x00/non-RST byte ends the scan.
                while (ff := data.find(b"\xff", i)) >= 0 and ff + 1 < total:
                    nxt = data[ff + 1]
                    if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                        i = ff + 2
                    elif nxt == 0xFF:
                        i = ff + 1
                    else:
                        i = ff
                        break
                else:
                    break
        if eoi < 0:
            break
        out.append(data[soi:eoi])
        pos = eoi
    return out


def _run_cancellable(
    command: Sequence[str],
    stdin_bytes: Optional[bytes],
    timeout: float,
    cancelled: Callable[[], bool],
) -> Optional[tuple[bytes, bytes]]:
    if cancelled():
        return None
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError:
        return None
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []

    def _drain(pipe, chunks: list[bytes]) -> None:
        try:
            while chunk := pipe.read(65536):
                chunks.append(chunk)
        finally:
            pipe.close()

    threads = [threading.Thread(target=_drain, args=(pipe, buf), daemon=True)
               for pipe, buf in ((proc.stdout, out_chunks), (proc.stderr, err_chunks))]
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        if stdin_bytes is not None and proc.stdin is not None:
            try:
                proc.stdin.write(stdin_bytes)
            except BrokenPipeError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            if cancelled() or (timed_out := time.monotonic() > deadline):
                proc.kill()
                break
            time.sleep(CANCEL_POLL)
        proc.wait()
        for thread in threads:
            thread.join(timeout=2.0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if cancelled() or timed_out or proc.returncode != 0:
        return None
    return b"".join(out_chunks), b"".join(err_chunks)


def _zero_based_start(path: Path, cancelled: Callable[[], bool]) -> bool:
    """True when container and video stream start at 0, so concat inpoints match ``-ss`` seeks."""
    done = _run_cancellable(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "format=start_time:stream=start_time", "-of", "csv=p=0", str(path)],
        None, min(GRAB_SECONDS, 10.0), cancelled,
    )
    if done is None:
        return False
    values: list[float] = []
    for raw in done[0].splitlines():
        token = raw.strip()
        if not token or token == b"N/A":
            continue
        try:
            values.append(float(token))
        except ValueError:
            return False
    return bool(values) and all(abs(val) <= 0.001 for val in values)


def _select_windows(windows: Sequence[tuple[float, float]], lo: int = 0, hi: Optional[int] = None) -> str:
    """Balanced select expression emitting the first frame in each disjoint ``[start, end]`` window."""
    hi = len(windows) if hi is None else hi
    if hi - lo == 1:
        start, end = windows[lo]
        return f"if(between(t,{start:.6f},{end:.6f})*lt(ld(0),{start + _SELECT_BIAS:.6f}),st(0,{end + _SELECT_BIAS:.6f}),0)"
    mid = (lo + hi) // 2
    return f"if(lt(t,{windows[mid][0]:.6f}),{_select_windows(windows, lo, mid)},{_select_windows(windows, mid, hi)})"


def _concat_frames(
    lines: Sequence[str],
    vf: str,
    extra_input: Sequence[str],
    cancelled: Callable[[], bool],
) -> Optional[list[tuple[float, bytes]]]:
    """Run one single-decoder ffconcat pass and pair each emitted ``pts_time`` with its JPEG frame."""
    done = _run_cancellable(
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-protocol_whitelist", "file,pipe",
         "-copyts", *extra_input, "-f", "concat", "-safe", "0", "-threads", "1", "-i", "pipe:0",
         "-an", "-sn", "-fps_mode", "passthrough",
         "-vf", f"{vf},scale={SMALL_WIDTH}:-2,settb=1/1,setpts=N",
         "-q:v", "4", "-threads", "1", "-f", "mjpeg", "pipe:1"],
        ("\n".join(lines) + "\n").encode(), GRAB_SECONDS * 2, cancelled,
    )
    if done is None:
        return None
    pts = [float(match[1]) for match in _PTS_RE.finditer(done[1])]
    jpegs = _split_jpegs(done[0])
    return list(zip(pts, jpegs)) if len(pts) == len(jpegs) else None


def _batch_key_pictures(
    uri: str,
    times: Sequence[float],
    reach: float,
    slot_step: float,
    cancelled: Callable[[], bool],
) -> tuple[dict[int, Look], dict[int, float]]:
    """Batch key-frame seeks into a few concat passes; also records each missed bucket's preceding keyframe."""
    hits: dict[int, Look] = {}
    gops: dict[int, float] = {}
    for start in range(0, len(times), KEY_BATCH):
        if cancelled():
            return {}, {}
        chunk = times[start:start + KEY_BATCH]
        wanteds = [max(0.0, at + reach) for at in chunk]
        lines = ["ffconcat version 1.0"]
        for wanted in wanteds:
            lines += [f"file '{uri}'", f"inpoint {wanted:.3f}", f"outpoint {wanted + 0.001:.3f}", f"duration {slot_step:.1f}"]
        frames = _concat_frames(lines, "showinfo=checksum=0", ("-skip_frame", "nokey"), cancelled)
        if not frames:
            continue
        for pt, jpeg in frames:
            slot = int(round(pt / slot_step))
            if not (0 <= slot < len(chunk)):
                continue
            index, at, wanted = start + slot, chunk[slot], wanteds[slot]
            raw_second = wanted + (pt - slot * slot_step)
            if raw_second <= round(wanted, 3) + 1e-6:
                if raw_second <= at + 0.05:
                    gops[index] = max(0.0, raw_second)
                if abs(raw_second - at) <= reach and len(jpeg) > 500:
                    hits[index] = Look(math.floor(max(0.0, raw_second) * 100) / 100, jpeg)
    return hits, gops


def _batch_read_missed(
    path: Path,
    uri: str,
    missed: Sequence[tuple[int, float, Optional[float]]],
    stat: tuple[int, int],
    slot_step: float,
    cancelled: Callable[[], bool],
) -> dict[int, bytes]:
    """Decode missed moments in batched concat passes, merging targets that share the same GOP."""
    found: dict[int, bytes] = {}
    uncached: list[tuple[int, float, Optional[float], tuple]] = []
    with _lock:
        for index, at, gop in missed:
            key = _grab_key(path, at, stat)
            if key is not None and key in _grabbed:
                _grabbed.move_to_end(key)
                found[index] = _grabbed[key]
            elif key is not None:
                uncached.append((index, at, gop, key))
    if not uncached:
        return found

    groups: list[list[tuple[int, float, tuple]]] = []
    current: list[tuple[int, float, tuple]] = []
    current_gop: Optional[float] = None
    for index, at, gop, key in uncached:
        if (current and gop is not None and current_gop is not None
                and abs(gop - current_gop) < 0.05
                and at - current[0][1] <= READ_GOP_SPAN
                and at - current[-1][1] >= 0.1
                and len(current) < READ_GOP_TARGETS):
            current.append((index, at, key))
        else:
            if current:
                groups.append(current)
            current, current_gop = [(index, at, key)], gop
    if current:
        groups.append(current)

    for start in range(0, len(groups), READ_BATCH_GOPS):
        if cancelled():
            return {}
        batch = groups[start:start + READ_BATCH_GOPS]
        lines = ["ffconcat version 1.0"]
        lows: list[float] = []
        items: list[tuple[int, tuple]] = []
        for seg_idx, group in enumerate(batch):
            first_at, last_at = group[0][1], group[-1][1]
            lines += [f"file '{uri}'", f"inpoint {first_at:.3f}", f"outpoint {last_at + 0.150:.3f}", f"duration {slot_step:.1f}"]
            for index, at, key in group:
                lows.append(seg_idx * slot_step + (at - first_at) - 0.05)
                items.append((index, key))
        windows = [
            (low, min(low + 0.50, lows[i + 1] - 0.02) if i + 1 < len(lows) else low + 0.50)
            for i, low in enumerate(lows)
        ]
        frames = _concat_frames(lines, f"select='{_select_windows(windows)}',showinfo=checksum=0", (), cancelled)
        if not frames:
            continue
        for pt, jpeg in frames:
            if len(jpeg) <= 500:
                continue
            for i, (w_lo, w_hi) in enumerate(windows):
                if w_lo - 1e-4 <= pt <= w_hi + 1e-4:
                    index, key = items[i]
                    if index not in found:
                        found[index] = jpeg
                        _remember_grab(key, jpeg)
                    break
    return found


def _grab_moments(
    path: Path,
    times: Sequence[float],
    duration: float,
    stat: tuple[int, int],
    cancelled: Callable[[], bool],
) -> list[Look]:
    if not times or cancelled():
        return []
    reach = duration / len(times) / 2
    uri = _concat_uri(path)
    if uri is not None and _zero_based_start(path, cancelled):
        slot_step = max(1000.0, math.ceil(duration) * 2 + 100.0)
        hits, gops = _batch_key_pictures(uri, times, reach, slot_step, cancelled)
        if cancelled():
            return []
        missed = [(i, times[i], gops.get(i)) for i in range(len(times)) if i not in hits]
        reads = _batch_read_missed(path, uri, missed, stat, slot_step, cancelled) if missed else {}
        if cancelled():
            return []
        grabbed: list[Optional[Look]] = [None] * len(times)
        remaining: list[int] = []
        for i, at in enumerate(times):
            if i in hits:
                grabbed[i] = hits[i]
            elif i in reads:
                grabbed[i] = Look(round(at, 2), reads[i])
            else:
                remaining.append(i)
        if remaining and not cancelled():
            with ContextPool(max_workers=3, thread_name_prefix="recording") as pool:
                fallback = list(pool.map(lambda i: None if cancelled() else _moment(path, times[i], reach), remaining))
            for i, look in zip(remaining, fallback):
                grabbed[i] = look
        return [look for look in grabbed if look]

    if cancelled():
        return []
    with ContextPool(max_workers=3, thread_name_prefix="recording") as pool:
        grabbed_fb = list(pool.map(lambda at: None if cancelled() else _moment(path, at, reach), times))
    return [look for look in grabbed_fb if look]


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
        grabbed = _grab_moments(path, times, duration, (stat.st_size, stat.st_mtime_ns), cancelled)
        if cancelled():
            return []
        found = _different(grabbed)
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

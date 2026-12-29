"""Unified single-pass decoded frame cache for CV, reframing, and layout analysis.

Multiple analysis stages run on the same clip (letterbox detection, vertical
face/context tracking, side-by-side call-split probing, reaction inset
measurement, and facing probes). Decoding the same clip slice once at analysis
resolution into a bounded, read-only ``ClipFramePack`` eliminates redundant
video decode passes across those stages while preserving exact framing outputs.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import mmap
import os
from pathlib import Path
import subprocess
import threading
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .common import logger
from .ffmpeg import build_analysis_range_args, ffprobe_video_size, round_to_even

DEFAULT_PACK_FPS = 3.0
DEFAULT_PACK_WIDTH = 480
MAX_CACHE_ENTRIES = 8
MAX_CACHE_BYTES = 256 * 1024 * 1024   # 256 MiB total across cached clips
MAX_SINGLE_PACK_BYTES = 128 * 1024 * 1024  # skip caching very long clips (>~5 min @ 3fps 480x270)
MAX_ANALYSIS_BYTES = 512 * 1024 * 1024  # room for two long portrait clips across the worker


def resolve_analysis_decode_threads() -> int:
    """Decoder threads for analysis-only video decodes.

    Several clips are analyzed at once on a worker, so this stays small (it was a fixed 2); threaded
    H.264 decoding returns exactly the same frames.
    """
    raw = os.getenv("FFMPEG_ANALYSIS_THREADS", "").strip()
    if raw:
        try:
            val = int(raw)
            if val >= 1:
                return val
        except ValueError:
            pass
    cpus = os.cpu_count() or 4
    return min(4, max(2, cpus // 4))


def fast_decode_input_args(duration_hint: Optional[float] = None) -> List[str]:
    """Fast analysis-only input-side ffmpeg flags (never affects final render quality).

    Short slices (<=3s) cap decoder threads to 2 so thread-pool startup never exceeds decode time.
    """
    threads = 2 if (duration_hint is not None and duration_hint <= 3.0) else resolve_analysis_decode_threads()
    return ["-threads", str(threads), "-flags2", "fast", "-skip_loop_filter", "all"]


def _file_sig(path: Path) -> Optional[Tuple[str, int, int]]:
    try:
        resolved = Path(path).resolve()
        st = resolved.stat()
    except OSError:
        return None
    if not resolved.is_file():
        return None
    return (str(resolved), int(st.st_size), int(st.st_mtime_ns))


def _slice_key(
    sig: Tuple[str, int, int],
    *,
    sample_fps: float,
    proc_width: int,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> tuple:
    ranges_key = (
        tuple((int(round(a * 1000)), int(round(b * 1000))) for a, b in keep_ranges)
        if keep_ranges and len(keep_ranges) >= 2
        else None
    )
    offsets_key = (
        tuple(int(round(o * 1000)) for o in output_offsets)
        if ranges_key is not None and output_offsets is not None
        else None
    )
    dur_key = (
        None
        if ranges_key is not None
        else (int(round(clip_duration * 1000)) if clip_duration is not None else None)
    )
    start_key = 0 if ranges_key is not None else int(round(max(0.0, clip_start) * 1000))
    return (
        sig,
        int(round(sample_fps * 1000)),
        int(proc_width),
        start_key,
        dur_key,
        ranges_key,
        offsets_key,
    )


@dataclass(frozen=True)
class ClipFramePack:
    """Read-only sampled BGR frames decoded once for a clip slice."""

    source_width: int
    source_height: int
    width: int
    height: int
    fps: float
    frames: np.ndarray  # shape (N, height, width, 3), uint8 BGR

    @property
    def nbytes(self) -> int:
        return int(self.frames.nbytes)

    @property
    def count(self) -> int:
        return int(len(self.frames))

    def sample_uniform_bgr(
        self, count: int, out_width: Optional[int] = None, out_height: Optional[int] = None
    ) -> np.ndarray:
        """Pick ``count`` evenly spread BGR frames (midpoint-sampled like ``(i + 0.5) / count``)."""
        n = len(self.frames)
        if n == 0 or count <= 0:
            h = out_height or self.height
            w = out_width or self.width
            return np.empty((0, h, w, 3), dtype=np.uint8)
        indices = [
            min(n - 1, max(0, int((i + 0.5) * n / count)))
            for i in range(count)
        ]
        target_w = out_width or self.width
        target_h = out_height or self.height
        if target_w == self.width and target_h == self.height:
            return np.stack([self.frames[idx] for idx in indices])
        interp = cv2.INTER_AREA if target_w < self.width else cv2.INTER_LINEAR
        return np.stack([
            cv2.resize(self.frames[idx], (target_w, target_h), interpolation=interp)
            for idx in indices
        ])

    def sample_grey(
        self,
        *,
        max_frames: int,
        max_fps: float,
        out_width: int,
        out_height: int,
    ) -> np.ndarray:
        """Return up to ``max_frames`` grey frames at <= ``max_fps`` resized to ``(out_width, out_height)``."""
        n = len(self.frames)
        if n == 0:
            return np.empty((0, out_height, out_width), dtype=np.uint8)
        duration = n / max(self.fps, 1e-6)
        target_fps = min(max_fps, max_frames / max(duration, 1e-3))
        target_count = max(1, min(n, max_frames, int(round(duration * target_fps))))
        if target_count >= n:
            indices = list(range(n))
        else:
            indices = [min(n - 1, int(round(i * (n - 1) / max(1, target_count - 1)))) for i in range(target_count)]
        interp = cv2.INTER_AREA if out_width < self.width else cv2.INTER_LINEAR
        out = np.empty((len(indices), out_height, out_width), dtype=np.uint8)
        for pos, idx in enumerate(indices):
            frame = self.frames[idx]
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if self.width != out_width or self.height != out_height:
                gray = cv2.resize(gray, (out_width, out_height), interpolation=interp)
            out[pos] = gray
        return out

    def slice_bgr(
        self,
        start: float,
        end: float,
        count: int,
        out_width: Optional[int] = None,
        out_height: Optional[int] = None,
    ) -> np.ndarray:
        """Return up to ``count`` BGR frames spanning ``[start, end]`` in clip seconds."""
        n = len(self.frames)
        if n == 0 or count <= 0 or end <= start:
            h = out_height or self.height
            w = out_width or self.width
            return np.empty((0, h, w, 3), dtype=np.uint8)
        lo = max(0, int(round(start * self.fps)))
        hi = min(n - 1, int(round(end * self.fps)))
        if hi < lo:
            lo = hi = min(n - 1, max(0, lo))
        span_n = hi - lo + 1
        pick = min(count, span_n)
        if pick <= 1:
            indices = [lo]
        else:
            indices = [lo + int(round(i * (span_n - 1) / (pick - 1))) for i in range(pick)]
        target_w = out_width or self.width
        target_h = out_height or self.height
        if target_w == self.width and target_h == self.height:
            return np.stack([self.frames[idx] for idx in indices])
        interp = cv2.INTER_AREA if target_w < self.width else cv2.INTER_LINEAR
        return np.stack([
            cv2.resize(self.frames[idx], (target_w, target_h), interpolation=interp)
            for idx in indices
        ])


_LOCK = threading.Lock()
_CACHE: "OrderedDict[tuple, ClipFramePack]" = OrderedDict()
_CACHE_BYTES = 0
_INFLIGHT: Dict[tuple, threading.Event] = {}
_ANALYSIS_BYTES = 0


@dataclass
class _AnalysisFrames:
    """One large pack for a clip's readers, charged to the worker until encoding."""

    key: Optional[tuple] = None
    pack: Optional[ClipFramePack] = None
    closed: bool = False

    def retain(self, key: tuple, pack: ClipFramePack) -> None:
        global _ANALYSIS_BYTES
        with _LOCK:
            if self.closed:  # A parallel reader finished decoding after the clip was released.
                return
            previous = self.pack.nbytes if self.pack is not None else 0
            total = _ANALYSIS_BYTES - previous + pack.nbytes
            if total <= MAX_ANALYSIS_BYTES:
                self.key, self.pack = key, pack
                _ANALYSIS_BYTES = total

    def clear(self) -> None:
        global _ANALYSIS_BYTES
        with _LOCK:
            self.closed = True
            if self.pack is not None:
                _ANALYSIS_BYTES -= self.pack.nbytes
                self.key, self.pack = None, None


_CLIP_PACK: ContextVar[Optional[_AnalysisFrames]] = ContextVar("clip_frames", default=None)


@contextmanager
def share_analysis_frames() -> Iterator[_AnalysisFrames]:
    """Keep one large decode just for the stages planning this clip.

    A minute of portrait frames is over the shared cache's per-entry limit.
    ContextPool passes the same slot to the clip's parallel readers. A cache-only
    caller still sees a miss, so it keeps using its usual full-resolution input.
    """
    from ..edit_fx.env import fleece_job

    slot = _AnalysisFrames()
    token = _CLIP_PACK.set(slot if fleece_job() else None)
    try:
        yield slot
    finally:
        _CLIP_PACK.reset(token)
        slot.clear()


def clear_frame_pack_cache() -> None:
    """Drop all cached frame packs (primarily for tests and memory cleanup)."""
    global _CACHE_BYTES
    with _LOCK:
        _CACHE.clear()
        _CACHE_BYTES = 0


def _cache_store(key: tuple, pack: ClipFramePack) -> None:
    global _CACHE_BYTES
    if pack.nbytes > MAX_SINGLE_PACK_BYTES:
        return
    with _LOCK:
        old = _CACHE.pop(key, None)
        if old is not None:
            _CACHE_BYTES -= old.nbytes
        _CACHE[key] = pack
        _CACHE_BYTES += pack.nbytes
        while len(_CACHE) > MAX_CACHE_ENTRIES or _CACHE_BYTES > MAX_CACHE_BYTES:
            _, evicted = _CACHE.popitem(last=False)
            _CACHE_BYTES -= evicted.nbytes


_SINGLE_THREAD_MAX_PIXELS = 1920 * 1080


def _resolve_pack_decode_threads(width: int, height: int) -> int:
    """Decoder thread budget for frame packs and caption strips.

    Honors an explicit ``FFMPEG_ANALYSIS_THREADS`` override; otherwise uses 1 thread up to
    1920x1080 pixels to avoid H.264 frame-threading CPU overhead, and keeps at least 2 threads
    (``resolve_analysis_decode_threads()``) above 1080p so 4K clips keep decode headroom.
    """
    raw = os.getenv("FFMPEG_ANALYSIS_THREADS", "").strip()
    if raw:
        try:
            val = int(raw)
            if val >= 1:
                return val
        except ValueError:
            pass
    if width * height > _SINGLE_THREAD_MAX_PIXELS:
        return max(2, resolve_analysis_decode_threads())
    return 1


def analysis_frame_command(
    input_path: Path,
    width: int,
    height: int,
    video_filter: str,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> List[str]:
    """Read BGR samples for analysis. Keep filtering and raw output on one thread each."""
    threads = _resolve_pack_decode_threads(width, height)
    if keep_ranges and len(keep_ranges) >= 2:
        inputs, filters = build_analysis_range_args(
            input_path, list(keep_ranges), video_filter,
            list(output_offsets) if output_offsets is not None else None, decoder_threads=threads,
        )
        limit = "-filter_complex_threads"
    else:
        inputs = ["-threads", str(threads)]
        if clip_duration is not None:
            inputs += ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{clip_duration:.3f}"]
        inputs += ["-i", str(input_path)]
        filters = ["-vf", video_filter]
        limit = "-filter_threads"
    return [
        "ffmpeg", "-v", "error", "-nostdin", "-an", "-sn", limit, "1",
        "-flags2", "fast", "-skip_loop_filter", "all", *inputs, *filters,
        "-threads", "1", "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
    ]


def _run_raw_decode(
    command: List[str],
    *,
    frame_bytes: int,
    timeout: int,
) -> Tuple[int, Optional[object], int]:
    """Run ffmpeg rawvideo decode, returning ``(returncode, buffer_obj, byte_len)``.

    On Linux, writes straight into an anonymous memfd and returns a read-only mmap so
    Python avoids pipe chunk assembly and frame-buffer copies. Falls back cleanly to pipe
    capture on other platforms or when ``memfd_create`` or ``mmap`` fails.
    """
    if hasattr(os, "memfd_create"):
        try:
            fd = os.memfd_create("clip_frame_pack", os.MFD_CLOEXEC)
        except OSError:
            fd = -1
        if fd >= 0:
            try:
                result = subprocess.run(
                    command, stdout=fd, stderr=subprocess.DEVNULL, timeout=timeout
                )
                size = os.lseek(fd, 0, os.SEEK_END)
                if result.returncode == 0 and size > 0 and size % frame_bytes == 0:
                    try:
                        mm = mmap.mmap(fd, size, access=mmap.ACCESS_READ)
                        return 0, mm, size
                    except OSError:
                        pass
                else:
                    return result.returncode, None, size
            finally:
                os.close(fd)

    result = subprocess.run(command, capture_output=True, timeout=timeout)
    out = result.stdout or b""
    return result.returncode, out if out else None, len(out)


def _decode_pack(
    input_path: Path,
    *,
    sample_fps: float,
    proc_width: int,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Optional[ClipFramePack]:
    width, height = ffprobe_video_size(input_path)
    if width <= 0 or height <= 0:
        return None
    proc_w = round_to_even(min(proc_width, width))
    proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
    frame_bytes = proc_w * proc_h * 3

    # Estimate size before decoding; avoid buffering huge clips in RAM.
    if clip_duration is not None and clip_duration > 0:
        est_frames = int(clip_duration * sample_fps) + 4
        if est_frames * frame_bytes > MAX_SINGLE_PACK_BYTES:
            return None

    vf_base = f"fps={sample_fps:.3f},scale={proc_w}:{proc_h}:flags=fast_bilinear"
    command = analysis_frame_command(
        input_path, width, height, vf_base, clip_start=clip_start, clip_duration=clip_duration,
        keep_ranges=keep_ranges, output_offsets=output_offsets,
    )
    timeout = max(60, int((clip_duration or 60.0) * 3))
    returncode = -1
    raw_buf: Optional[object] = None
    raw_len = 0
    for attempt in range(2):
        try:
            returncode, raw_buf, raw_len = _run_raw_decode(
                command, frame_bytes=frame_bytes, timeout=timeout
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("ClipFramePack decode failed (%s)", type(exc).__name__)
            return None
        if returncode == 0 and raw_buf is not None and raw_len > 0 and raw_len % frame_bytes == 0:
            break
        # Everything that looks at the picture is worse without it, and a busy machine fails now and then.
        logger.warning("ClipFramePack decode failed (exit %s, %d bytes, attempt %d)", returncode, raw_len, attempt + 1)
    if returncode != 0 or raw_buf is None or raw_len <= 0:
        return None
    count = raw_len // frame_bytes
    if count <= 0:
        return None
    if raw_len % frame_bytes != 0:
        # Incomplete trailing frame indicates truncated stream; reject to match analyze_vertical_clip.
        return None
    arr = np.frombuffer(raw_buf, dtype=np.uint8).reshape(count, proc_h, proc_w, 3)  # type: ignore[arg-type]
    if arr.flags.writeable:
        arr = arr.copy()
        arr.flags.writeable = False
    return ClipFramePack(
        source_width=width,
        source_height=height,
        width=proc_w,
        height=proc_h,
        fps=float(sample_fps),
        frames=arr,
    )


def store_clip_frame_pack(
    input_path: Path,
    frames: Sequence[np.ndarray],
    *,
    source_width: int,
    source_height: int,
    sample_fps: float = DEFAULT_PACK_FPS,
    proc_width: int = DEFAULT_PACK_WIDTH,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Optional[ClipFramePack]:
    """Cache frames a caller already decoded (streamed) as this slice's pack, for the stages after it."""
    sig = _file_sig(input_path)
    if sig is None or not frames:
        return None
    first = frames[0]
    if first.ndim != 3 or any(f.shape != first.shape for f in frames):
        return None
    if len(frames) * first.nbytes > MAX_SINGLE_PACK_BYTES:
        return None
    arr = np.stack(frames)
    arr.flags.writeable = False
    pack = ClipFramePack(
        source_width=int(source_width), source_height=int(source_height),
        width=int(first.shape[1]), height=int(first.shape[0]), fps=float(sample_fps), frames=arr,
    )
    key = _slice_key(
        sig, sample_fps=sample_fps, proc_width=proc_width, clip_start=clip_start,
        clip_duration=clip_duration, keep_ranges=keep_ranges, output_offsets=output_offsets,
    )
    _cache_store(key, pack)
    return pack


def get_clip_frame_pack(
    input_path: Path,
    *,
    sample_fps: float = DEFAULT_PACK_FPS,
    proc_width: int = DEFAULT_PACK_WIDTH,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
    create: bool = True,
) -> Optional[ClipFramePack]:
    """Fetch (or decode once and cache) a ``ClipFramePack`` for this clip slice.

    When ``create=False``, performs a cache-only lookup and returns None on miss.
    """
    sig = _file_sig(input_path)
    if sig is None:
        return None
    key = _slice_key(
        sig,
        sample_fps=sample_fps,
        proc_width=proc_width,
        clip_start=clip_start,
        clip_duration=clip_duration,
        keep_ranges=keep_ranges,
        output_offsets=output_offsets,
    )
    slot = _CLIP_PACK.get()
    while True:
        with _LOCK:
            cached = _CACHE.get(key)
            if cached is not None:
                _CACHE.move_to_end(key)
                return cached
            if not create:
                return None
            if slot is not None and slot.key == key:
                return slot.pack
            inflight = _INFLIGHT.get(key)
            if inflight is None:
                my_ev = threading.Event()
                _INFLIGHT[key] = my_ev
                break
        inflight.wait(timeout=120.0)

    try:
        pack = _decode_pack(
            input_path,
            sample_fps=sample_fps,
            proc_width=proc_width,
            clip_start=clip_start,
            clip_duration=clip_duration,
            keep_ranges=keep_ranges,
            output_offsets=output_offsets,
        )
        if pack is not None:
            if slot is not None and MAX_SINGLE_PACK_BYTES < pack.nbytes <= MAX_CACHE_BYTES:
                slot.retain(key, pack)
            else:
                _cache_store(key, pack)
        return pack
    finally:
        with _LOCK:
            ev = _INFLIGHT.pop(key, None)
            if ev is not None:
                ev.set()


def _source_time_to_clip_time(
    key: tuple, source_seconds: float, pack: ClipFramePack,
) -> Optional[float]:
    """Map a source timestamp into a cached pack's clip timeline, or None if uncovered."""
    _sig, _fps_ms, _pw, start_ms, dur_ms, ranges_key, offsets_key = key
    if ranges_key:
        cursor = 0.0
        for idx, (r0_ms, r1_ms) in enumerate(ranges_key):
            r0, r1 = r0_ms / 1000.0, r1_ms / 1000.0
            off = (offsets_key[idx] / 1000.0) if (offsets_key and idx < len(offsets_key)) else cursor
            if r0 - 0.15 <= source_seconds <= r1 + 0.15:
                return max(0.0, off + max(0.0, min(r1 - r0, source_seconds - r0)))
            cursor = off + max(0.0, r1 - r0)
        return None
    s0 = start_ms / 1000.0
    span = (dur_ms / 1000.0) if dur_ms is not None else (pack.count / max(pack.fps, 1e-6))
    if s0 - 0.15 <= source_seconds <= s0 + span + 0.15:
        return max(0.0, source_seconds - s0)
    return None


def lookup_cached_frame_at(
    input_path: Path, source_seconds: float, max_delta: float = 0.40,
) -> Optional[np.ndarray]:
    """Return a cached BGR frame near ``source_seconds`` from any warm pack of ``input_path``, or None."""
    sig = _file_sig(input_path)
    if sig is None:
        return None
    with _LOCK:
        items = list(_CACHE.items())
    best_frame: Optional[np.ndarray] = None
    best_err = max_delta + 1e-6
    for key, pack in reversed(items):
        if key[0] != sig or pack.count == 0 or pack.fps <= 0:
            continue
        clip_t = _source_time_to_clip_time(key, source_seconds, pack)
        if clip_t is None:
            continue
        idx = max(0, min(pack.count - 1, int(round(clip_t * pack.fps - 0.5))))
        err = abs((idx + 0.5) / pack.fps - clip_t)
        if err < best_err:
            best_err = err
            best_frame = pack.frames[idx]
    return best_frame


def lookup_cached_frames_in_range(
    input_path: Path, src_start: float, src_end: float, count: int,
) -> Optional[Tuple[np.ndarray, int]]:
    """Return ``(frames_bgr, pack_width)`` spanning ``[src_start, src_end]`` from a warm pack, or None."""
    if src_end <= src_start or count <= 0:
        return None
    sig = _file_sig(input_path)
    if sig is None:
        return None
    with _LOCK:
        items = list(_CACHE.items())
    for key, pack in reversed(items):
        if key[0] != sig or pack.count < 2 or pack.fps <= 0:
            continue
        c0 = _source_time_to_clip_time(key, src_start, pack)
        c1 = _source_time_to_clip_time(key, src_end, pack)
        if c0 is None or c1 is None or c1 <= c0:
            continue
        sliced = pack.slice_bgr(c0, c1, count)
        if len(sliced) >= min(2, count):
            return sliced, pack.width
    return None

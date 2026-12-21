"""Tell dead air apart from silent action before pause cleanup cuts a gap.

Speech timings alone call any stretch without words a pause. In gameplay,
sports or cooking footage that stretch is often the point of the clip
(gunfire, a goal, the pan going on the heat), so a gap is only compressed
when the source is also visually still and quiet. Both checks decode a few
low-resolution frames or a mono 8 kHz track, so they stay cheap.
"""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
import threading
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .common import logger
from .ffmpeg import select_audio_stream_index

GAP_ACTIVITY_SAMPLE_FPS = 4

GAP_ACTIVITY_FRAME_SIZE = (64, 36)

# Median mean-absolute difference between sampled grey frames (0-255). A
# talking head or a static slate stays under ~5; a moving game camera,
# hands at work or a cut between shots sits well above 15.
GAP_MOTION_THRESHOLD = 10.0

# Sound within this many dB of the clip's own speech level is not silence:
# gunfire, crowd noise, a sizzling pan, or a shout the transcript missed.
GAP_LOUD_RELATIVE_DB = 6.0

GAP_LOUD_FLOOR_DB = -40.0

# Share of 50ms audio windows in the gap that must be that loud.
GAP_LOUD_FRACTION = 0.15

# Word timings blur into the gap edges; judge only its inside.
GAP_EDGE_INSET_SECONDS = 0.15

# The motion check samples at most this much from the middle of a long gap, so
# a minute-long pause in a 4K source never means a minute of decoding.
GAP_MOTION_MAX_SAMPLE_SECONDS = 8.0

_AUDIO_RATE = 8000

_AUDIO_WINDOW_SECONDS = 0.05


def _decode(command: List[str], timeout: int = 120) -> bytes:
    result = subprocess.run(command, capture_output=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-500:])
    return result.stdout


_DEFAULT_DECODE = _decode
_GAP_MOTION_CACHE_MAX = 512
_GAP_MOTION_CACHE: "OrderedDict[Tuple[str, int, int, int, int], List[Tuple[float, float]]]" = OrderedDict()
_GAP_MOTION_LOCK = threading.Lock()
_GAP_MOTION_INFLIGHT: Dict[Tuple[str, int, int, int, int], threading.Event] = {}


def _window_levels_db(
    video_path: Path, audio_stream: int, start: float, end: float
) -> np.ndarray:
    raw = _decode(
        [
            "ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(video_path),
            "-t", f"{max(0.05, end - start):.3f}", "-map", f"0:a:{audio_stream}",
            "-vn", "-ac", "1", "-ar", str(_AUDIO_RATE), "-f", "f32le", "-",
        ]
    )
    samples = np.frombuffer(raw, dtype=np.float32)
    size = int(_AUDIO_RATE * _AUDIO_WINDOW_SECONDS)
    count = len(samples) // size
    if count == 0:
        return np.zeros(0, dtype=np.float32)
    blocks = samples[: count * size].reshape(count, size).astype(np.float64)
    return (20.0 * np.log10(np.sqrt((blocks**2).mean(axis=1)) + 1e-6)).astype(np.float32)


def _decode_threads() -> str:
    return str(min(4, max(2, (os.cpu_count() or 4) // 8)))


def gap_motion_score(video_path: Path, start: float, end: float) -> float:
    """Median frame-to-frame change across ``start``-``end`` (0 when still)."""
    width, height = GAP_ACTIVITY_FRAME_SIZE
    raw = _decode(
        [
            "ffmpeg", "-v", "error", "-threads", _decode_threads(), "-ss", f"{start:.3f}", "-i", str(video_path),
            "-t", f"{max(0.05, end - start):.3f}", "-an",
            "-vf", f"fps={GAP_ACTIVITY_SAMPLE_FPS},scale={width}:{height},format=gray",
            "-f", "rawvideo", "-",
        ]
    )
    frames = np.frombuffer(raw, dtype=np.uint8)
    count = len(frames) // (width * height)
    if count < 2:
        return 0.0
    frames = frames[: count * width * height].reshape(count, height, width).astype(np.float32)
    changes = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    return float(np.median(changes))


def _speech_level_db(levels: np.ndarray, origin: float, speech: Sequence[Tuple[float, float]]) -> Optional[float]:
    selected = []
    for start, end in speech:
        first = max(0, int((start - origin) / _AUDIO_WINDOW_SECONDS))
        last = min(len(levels), int((end - origin) / _AUDIO_WINDOW_SECONDS))
        if last > first:
            selected.append(levels[first:last])
    if not selected:
        return None
    return float(np.median(np.concatenate(selected)))


def active_gaps(
    video_path: Path,
    gaps: Sequence[Tuple[float, float]],
    speech: Sequence[Tuple[float, float]],
) -> List[bool]:
    """For each silent gap, whether the source shows or sounds like action there.

    ``speech`` is the clip's spoken word spans; their loudness is the reference
    for "loud". Any failure (no file, no audio, decoder error) reports the gap
    as inactive so cleanup behaves as it did before; it never fails the clip.
    """
    try:
        return _active_gaps(Path(video_path), gaps, speech)
    except Exception as exc:
        logger.warning("Gap activity check failed for %s; cutting pauses as before: %s", video_path, exc)
        return [False] * len(gaps)


def _active_gaps(
    video_path: Path,
    gaps: Sequence[Tuple[float, float]],
    speech: Sequence[Tuple[float, float]],
) -> List[bool]:
    flags = [False] * len(gaps)
    if not gaps or not video_path.exists():
        return flags

    inner = [
        (start + GAP_EDGE_INSET_SECONDS, end - GAP_EDGE_INSET_SECONDS)
        for start, end in gaps
    ]

    levels = np.zeros(0, dtype=np.float32)
    origin = 0.0
    speech_db: Optional[float] = None
    try:
        audio_stream = select_audio_stream_index(video_path)
        if audio_stream is not None:
            origin = min([start for start, _ in gaps] + [start for start, _ in speech])
            span_end = max([end for _, end in gaps] + [end for _, end in speech])
            levels = _window_levels_db(video_path, audio_stream, origin, span_end)
            speech_db = _speech_level_db(levels, origin, speech)
    except Exception as exc:
        logger.warning("Gap audio check unavailable for %s: %s", video_path, exc)

    for index, (start, end) in enumerate(inner):
        if end - start < 0.25:
            continue
        if speech_db is not None and len(levels):
            first = max(0, int((start - origin) / _AUDIO_WINDOW_SECONDS))
            last = min(len(levels), int((end - origin) / _AUDIO_WINDOW_SECONDS))
            window = levels[first:last]
            loud_db = max(GAP_LOUD_FLOOR_DB, speech_db - GAP_LOUD_RELATIVE_DB)
            if len(window) and float(np.mean(window >= loud_db)) >= GAP_LOUD_FRACTION:
                flags[index] = True
                continue
        if end - start > GAP_MOTION_MAX_SAMPLE_SECONDS:
            middle = (start + end) / 2.0
            start = middle - GAP_MOTION_MAX_SAMPLE_SECONDS / 2.0
            end = middle + GAP_MOTION_MAX_SAMPLE_SECONDS / 2.0
        try:
            flags[index] = gap_motion_score(video_path, start, end) >= GAP_MOTION_THRESHOLD
        except Exception as exc:
            logger.warning("Gap motion check unavailable for %s: %s", video_path, exc)
    return flags


def _merge_active_windows(windows: Sequence[Tuple[float, float]], start: float, end: float) -> List[Tuple[float, float]]:
    result: List[Tuple[float, float]] = []
    for a, b in sorted(windows):
        a, b = max(start, a - .2), min(end, b + .2)
        if b <= a:
            continue
        if result and a <= result[-1][1] + .35:
            result[-1] = (result[-1][0], max(b, result[-1][1]))
        else:
            result.append((a, b))
    return result


def _local_motion(first: np.ndarray, second: np.ndarray) -> float:
    """Measure changing content after removing a confident global camera translation."""
    import cv2
    first, second = first.astype(np.float32), second.astype(np.float32)
    if not first.size:
        return 0.0
    diff = np.abs(first - second)
    raw_diff = float(diff.mean())
    if raw_diff >= GAP_MOTION_THRESHOLD * 0.5:
        shift, response = cv2.phaseCorrelate(first, second)
        if response > .25 and .3 < np.hypot(*shift) < min(first.shape) / 3:
            dx, dy = shift
            transform = np.array([[1, 0, -dx], [0, 1, -dy]], dtype=np.float32)
            aligned = cv2.warpAffine(second, transform, (first.shape[1], first.shape[0]))
            border = int(np.ceil(max(abs(dx), abs(dy)))) + 1
            diff = np.abs(first - aligned)[border:-border, border:-border]
            if not diff.size:
                return 0.0
    # A small moving subject can change a substantial part of one tile
    # without changing much of the frame. Ignore isolated noisy pixels.
    local = cv2.resize(diff, (4, 3), interpolation=cv2.INTER_AREA)
    return max(float(diff.mean()), float(local.max()) / 3)


def moving_lead_in(path: Path, start: float, first_word: float) -> bool:
    """Check for continuous activity through the start of an on-camera setup."""
    try:
        raw = _decode([
            "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", str(start),
            "-t", str(first_word - start + .2), "-i", str(path), "-map", "0:V:0",
            "-vf", "fps=10,scale=96:54,format=gray", "-f", "rawvideo", "-",
        ], timeout=6)
        frames = np.frombuffer(raw, np.uint8).reshape(-1, 54, 96)
        changes = [_local_motion(a, b) for a, b in zip(frames, frames[1:])]
        return (len(changes) >= 5 and max(changes) < 22
                and min(np.median(changes[:3]), np.median(changes[-3:])) >= 4)
    except Exception as exc:
        logger.debug("Opening picture unavailable (%s)", type(exc).__name__)
        return False


def _video_motion_windows(
    video_path: Path,
    start: float,
    end: float,
) -> List[Tuple[float, float]]:
    """Decode a gap's video frames and return active-motion windows (cached per file+span)."""
    cache_key: Optional[Tuple[str, int, int, int, int]] = None
    if _decode is _DEFAULT_DECODE:
        try:
            st = os.stat(video_path)
            cache_key = (str(video_path), st.st_mtime_ns, st.st_size, round(start * 1000), round(end * 1000))
        except OSError:
            cache_key = None

    if cache_key is not None:
        while True:
            with _GAP_MOTION_LOCK:
                cached = _GAP_MOTION_CACHE.get(cache_key)
                if cached is not None:
                    _GAP_MOTION_CACHE.move_to_end(cache_key)
                    return list(cached)
                inflight = _GAP_MOTION_INFLIGHT.get(cache_key)
                if inflight is None:
                    inflight = threading.Event()
                    _GAP_MOTION_INFLIGHT[cache_key] = inflight
                    break
            inflight.wait(timeout=120)

    try:
        width, height = GAP_ACTIVITY_FRAME_SIZE
        fps = min(GAP_ACTIVITY_SAMPLE_FPS, 240 / max(.01, end - start))
        raw = _decode([
            "ffmpeg", "-v", "error", "-threads", _decode_threads(), "-ss", f"{start:.6f}", "-i", str(video_path),
            "-t", f"{end-start:.6f}", "-an",
            "-vf", f"fps={fps},scale={width}:{height}:flags=area,format=gray", "-f", "rawvideo", "-",
        ])
        data = np.frombuffer(raw, dtype=np.uint8)
        frames = data[:len(data) // (width * height) * (width * height)].reshape(-1, height, width)
        if len(frames) < 2:
            raise ValueError("Insufficient frames to assess action")
        motion_windows: List[Tuple[float, float]] = []
        for index in range(1, len(frames)):
            if _local_motion(frames[index - 1], frames[index]) >= GAP_MOTION_THRESHOLD:
                motion_windows.append((start + (index - 1) / fps, start + index / fps))
        if cache_key is not None:
            with _GAP_MOTION_LOCK:
                _GAP_MOTION_CACHE[cache_key] = list(motion_windows)
                _GAP_MOTION_CACHE.move_to_end(cache_key)
                while len(_GAP_MOTION_CACHE) > _GAP_MOTION_CACHE_MAX:
                    _GAP_MOTION_CACHE.popitem(last=False)
        return motion_windows
    finally:
        if cache_key is not None:
            with _GAP_MOTION_LOCK:
                ev = _GAP_MOTION_INFLIGHT.pop(cache_key, None)
                if ev is not None:
                    ev.set()


def _evaluate_gap_video(
    video_path: Path,
    start: float,
    end: float,
    audio_windows: List[Tuple[float, float]],
) -> List[Tuple[float, float]]:
    if end - start > 120:
        return [(start, end)]
    merged_audio = _merge_active_windows(audio_windows, start, end) if audio_windows else []
    if len(merged_audio) == 1 and merged_audio[0][0] <= start + 1e-3 and merged_audio[0][1] >= end - 1e-3:
        return merged_audio
    windows = list(audio_windows)
    try:
        windows.extend(_video_motion_windows(video_path, start, end))
        return _merge_active_windows(windows, start, end)
    except Exception as exc:
        logger.warning("Action windows uncertain for %s; preserving gap: %s", video_path, exc)
        return [(start, end)]


def active_gap_ranges(video_path: Path, gaps: Sequence[Tuple[float, float]], speech: Sequence[Tuple[float, float]]) -> List[List[Tuple[float, float]]]:
    """Keep action windows, allowing quiet filler on either side to be compressed.

    Audio pulses and local motion protect their own time ranges. Uniform camera
    movement alone is not enough to preserve an entire long pause. Decode failures
    preserve the uncertain gap, rather than silently removing possible action.
    """
    video_path = Path(video_path)
    if not gaps or not video_path.exists():
        return [[] for _ in gaps]
    levels, origin, speech_db = np.zeros(0), 0.0, None
    try:
        stream = select_audio_stream_index(video_path)
        if stream is not None:
            origin = min(a for a, _ in [*gaps, *speech])
            span_end = max(b for _, b in [*gaps, *speech])
            if span_end - origin <= 120:
                levels = _window_levels_db(video_path, stream, origin, span_end)
                speech_db = _speech_level_db(levels, origin, speech)
    except Exception as exc:
        logger.warning("Action audio unavailable for %s: %s", video_path, exc)

    per_gap_inputs: List[Tuple[float, float, List[Tuple[float, float]]]] = []
    for start, end in gaps:
        windows: List[Tuple[float, float]] = []
        if speech_db is not None and end - start <= 120:
            threshold = max(GAP_LOUD_FLOOR_DB, speech_db - GAP_LOUD_RELATIVE_DB)
            first, last = max(0, int((start - origin) / _AUDIO_WINDOW_SECONDS)), min(len(levels), int((end - origin) / _AUDIO_WINDOW_SECONDS))
            for index in range(first, last):
                if levels[index] >= threshold:
                    a = origin + index * _AUDIO_WINDOW_SECONDS
                    windows.append((a, a + _AUDIO_WINDOW_SECONDS))
        per_gap_inputs.append((start, end, windows))

    if len(per_gap_inputs) > 1 and _decode is _DEFAULT_DECODE:
        workers = min(4, len(per_gap_inputs), max(2, (os.cpu_count() or 4) // 2))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(lambda item: _evaluate_gap_video(video_path, item[0], item[1], item[2]), per_gap_inputs))
    return [_evaluate_gap_video(video_path, start, end, windows) for start, end, windows in per_gap_inputs]


def reaction_windows(levels: np.ndarray, origin: float, speech_db: float,
                     start: float, end: float) -> list[tuple[float, float]]:
    """Keep softer pulses in a cluster, or a breath right next to speech."""
    step = _AUDIO_WINDOW_SECONDS
    first = max(0, round((start - origin) / step))
    samples = levels[first:round((end - origin) / step)]
    if len(samples) < 8:
        return []
    threshold = max(-50, speech_db - 18, np.percentile(samples, 15) + 8)
    active = np.flatnonzero(samples >= threshold)
    pulses = []
    for run in np.split(active, np.flatnonzero(np.diff(active) > 1) + 1):
        if 2 <= len(run) <= 14:
            pulses.append((origin + (first + int(run[0])) * step,
                           origin + (first + int(run[-1]) + 1) * step))
    return [
        (max(start, a), min(end, b)) for i, (a, b) in enumerate(pulses)
        if (i > 0 and a - pulses[i-1][1] <= .45)
        or (i+1 < len(pulses) and pulses[i+1][0] - b <= .45)
        or (b - a >= .14 and min(a - start, end - b) <= .28)
    ]


def payoff_intensity(path: Path, beat: float, ranges: Sequence[tuple[float, float]],
                     offsets: Sequence[float]) -> float:
    """Compare the reaction to its own lead-in, without crossing a jump cut."""
    for (a, b), offset in reversed(list(zip(ranges, offsets))):
        source = a + beat - offset
        if not a + .8 <= source <= b - .55:
            continue
        try:
            stream = select_audio_stream_index(path)
            if stream is None:
                break
            origin = max(a, source - 2)
            levels = _window_levels_db(path, stream, origin, min(b, source + 1.35))
            split = round((source - origin) / _AUDIO_WINDOW_SECONDS)
            if len(levels) < split + 8:
                break
            base, peak = (np.percentile(section, 80) for section in (levels[:split], levels[split:]))
            if peak < -48:
                return 0.
            return float(np.clip(.45 + (peak - max(base, -45)) / 16, 0, 1))
        except Exception as exc:
            logger.debug("Reaction level unavailable (%s)", type(exc).__name__)
            break
    return .5


def closing_reaction(path: Path, line_start: float, line_end: float, limit: float) -> float:
    """Follow a reaction contiguous with the closing line, within the word gap."""
    try:
        stream = select_audio_stream_index(path)
        if stream is None:
            return line_end
        origin = max(line_start, line_end - 3)
        levels = _window_levels_db(path, stream, origin, limit)
        speech = _speech_level_db(levels, origin, [(origin, line_end)])
        if speech is None:
            return line_end
        cursor = line_end
        for a, b in reaction_windows(levels, origin, speech, line_end, limit):
            if a - cursor > .55:
                break
            cursor = b
        return min(limit, cursor + .2)
    except Exception as exc:
        logger.debug("Closing audio unavailable (%s)", type(exc).__name__)
        return line_end

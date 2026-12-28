"""Cheap visual suitability check for selected clip segments.

Selection is transcript-driven, so a strong spoken passage can sit on a
picture that is unusable as a short: a broadcaster's interruption card
("Diese Bilder dürfen ... nicht gezeigt werden"), a placeholder, a test card or
black. Those pictures hold one frame for the whole segment. Real content,
even a slow diagram or a locked-off podcast camera, keeps changing somewhere.

Frames are sampled at 2 fps and 32x18 grey, so a 60 s segment is about 70 KB
of pixels. A frame counts as the same picture when almost no pixel moved
against the start of the current run; the score is the longest such run as a
share of the sampled frames.

A still picture is not always unusable: a news anchor or presenter standing
in front of a fixed backdrop barely moves at this resolution (the 2026-10
tagesschau "Endlager" clip scores 1.0, the same as the interruption card). So
a static segment is only rejected when its held picture shows no face.
"""

from collections import OrderedDict
import os
import subprocess
import threading
import unittest.mock
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np


def _analysis_decode_args() -> List[str]:
    """Fast analysis-only decoder flags (never affects final render encode quality)."""
    cpus = os.cpu_count() or 4
    return ["-threads", str(min(4, max(2, cpus // 4))), "-flags2", "fast", "-skip_loop_filter", "all"]


_GREY_STRIP_MAX_DURATION = 600.0   # 10 min @ 2 fps 32x18 = ~690 KB
_GREY_STRIP_CACHE_MAX = 4
_GREY_STRIP_LOCK = threading.Lock()
_GREY_STRIP_CACHE: "OrderedDict[Tuple[str, int, int], np.ndarray]" = OrderedDict()
_GREY_STRIP_INFLIGHT: Dict[Tuple[str, int, int], threading.Event] = {}
_KEYFRAME_STRIP_CACHE: "OrderedDict[Tuple[str, int, int], Tuple[np.ndarray, np.ndarray, np.ndarray]]" = OrderedDict()
_KEYFRAME_STRIP_INFLIGHT: Dict[Tuple[str, int, int], threading.Event] = {}
_KEYFRAME_STRIP_WIDTH = 480
# Some videos have a keyframe in every frame, or a decoder that skips none: 10 minutes of those are 6 GB.
_KEYFRAME_STRIP_SPACING = 0.9


def _get_keyframe_visual_strip(
    video_path: Path,
) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Single-flight keyframe-only decode (``-skip_frame nokey -fps_mode vfr``) at 480w.

    Decodes ~38 keyframes across a 75s 1080p source in ~110 ms (10x faster than full decode)
    and produces ``(times_sec, bgr_480w, grey_32x18)`` shared by both static suitability checks
    and interruption-notice OCR without opening ``cv2.VideoCapture``.
    """
    import re
    import cv2

    if isinstance(subprocess.run, unittest.mock.NonCallableMock):
        return None
    sig = _grey_strip_sig(video_path)
    if sig is None:
        return None
    while True:
        with _GREY_STRIP_LOCK:
            cached = _KEYFRAME_STRIP_CACHE.get(sig)
            if cached is not None:
                _KEYFRAME_STRIP_CACHE.move_to_end(sig)
                return cached
            wait_ev = _KEYFRAME_STRIP_INFLIGHT.get(sig)
            if wait_ev is None:
                _KEYFRAME_STRIP_INFLIGHT[sig] = threading.Event()
                break
        wait_ev.wait(timeout=60.0)

    strip: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]] = None
    try:
        from .ffmpeg import ffprobe_duration, ffprobe_video_size

        total_dur = ffprobe_duration(video_path)
        width, height = ffprobe_video_size(video_path)
        if 0.0 < total_dur <= _GREY_STRIP_MAX_DURATION and width > 0 and height > 0:
            out_w = max(2, min(_KEYFRAME_STRIP_WIDTH, width) // 2 * 2)
            out_h = max(2, int(round(height * out_w / float(width))) // 2 * 2)
            command = [
                "ffmpeg", "-v", "info", "-nostdin",
                *_analysis_decode_args(),
                "-skip_frame", "nokey",
                "-i", str(video_path),
                "-an", "-sn",
                "-fps_mode", "vfr",
                "-vf", f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{_KEYFRAME_STRIP_SPACING})',scale={out_w}:{out_h}:flags=fast_bilinear,showinfo",
                "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
            ]
            result = subprocess.run(command, capture_output=True, timeout=max(60, int(total_dur * 2)))
            frame_bytes = out_w * out_h * 3
            if result.returncode == 0 and len(result.stdout) >= frame_bytes:
                times = [
                    float(m) for m in re.findall(rb"pts_time:\s*(-?[\d.]+)", result.stderr)
                ]
                count = min(len(times), len(result.stdout) // frame_bytes)
                if count >= 3:
                    # Of immutable bytes, so read-only, and no second copy of them.
                    bgr = np.frombuffer(result.stdout, dtype=np.uint8, count=count * frame_bytes).reshape(count, out_h, out_w, 3)
                    grey = np.empty((count, STATIC_SAMPLE_HEIGHT, STATIC_SAMPLE_WIDTH), dtype=np.uint8)
                    for i in range(count):
                        g = cv2.cvtColor(bgr[i], cv2.COLOR_BGR2GRAY)
                        grey[i] = cv2.resize(
                            g, (STATIC_SAMPLE_WIDTH, STATIC_SAMPLE_HEIGHT), interpolation=cv2.INTER_AREA
                        )
                    grey.flags.writeable = False
                    t_arr = np.asarray(times[:count], dtype=np.float64)
                    t_arr.flags.writeable = False
                    strip = (t_arr, bgr, grey)
    except Exception:
        strip = None
    finally:
        with _GREY_STRIP_LOCK:
            if strip is not None:
                _KEYFRAME_STRIP_CACHE[sig] = strip
                _KEYFRAME_STRIP_CACHE.move_to_end(sig)
                while len(_KEYFRAME_STRIP_CACHE) > _GREY_STRIP_CACHE_MAX:
                    _KEYFRAME_STRIP_CACHE.popitem(last=False)
            ev = _KEYFRAME_STRIP_INFLIGHT.pop(sig, None)
            if ev is not None:
                ev.set()
    return strip


def _grey_strip_sig(video_path: Path) -> Optional[Tuple[str, int, int]]:
    try:
        resolved = Path(video_path).resolve()
        st = resolved.stat()
    except OSError:
        return None
    if not resolved.is_file() or st.st_size <= 0:
        return None
    return (str(resolved), int(st.st_size), int(st.st_mtime_ns))


def _get_whole_grey_strip(video_path: Path) -> Optional[np.ndarray]:
    """Single-flight whole-video 2 fps 32x18 grey strip for <=10 min sources (~86 KB per 75s).

    Collapses 6-10 parallel per-segment ffmpeg spawns in ``_drop_static_segments`` into one
    shared fast decode (~120 ms total instead of ~800 ms).
    """
    if isinstance(subprocess.run, unittest.mock.NonCallableMock):
        return None
    sig = _grey_strip_sig(video_path)
    if sig is None:
        return None
    while True:
        with _GREY_STRIP_LOCK:
            cached = _GREY_STRIP_CACHE.get(sig)
            if cached is not None:
                _GREY_STRIP_CACHE.move_to_end(sig)
                return cached
            wait_ev = _GREY_STRIP_INFLIGHT.get(sig)
            if wait_ev is None:
                _GREY_STRIP_INFLIGHT[sig] = threading.Event()
                break
        wait_ev.wait(timeout=60.0)

    strip: Optional[np.ndarray] = None
    try:
        from .ffmpeg import ffprobe_duration

        total_dur = ffprobe_duration(video_path)
        if 0.0 < total_dur <= _GREY_STRIP_MAX_DURATION:
            width, height = STATIC_SAMPLE_WIDTH, STATIC_SAMPLE_HEIGHT
            command = [
                "ffmpeg", "-v", "error", "-nostdin",
                *_analysis_decode_args(),
                "-i", str(video_path),
                "-an", "-sn",
                "-vf", f"fps={STATIC_SAMPLE_FPS:g},scale={width}:{height}:flags=fast_bilinear,format=gray",
                "-f", "rawvideo", "-",
            ]
            result = subprocess.run(command, capture_output=True, timeout=max(60, int(total_dur * 2)))
            frame_bytes = width * height
            if result.returncode == 0 and len(result.stdout) >= frame_bytes:
                raw = result.stdout[: len(result.stdout) - len(result.stdout) % frame_bytes]
                arr = np.frombuffer(raw, dtype=np.uint8).reshape(-1, height, width).copy()
                arr.flags.writeable = False
                strip = arr
    except Exception:
        strip = None
    finally:
        with _GREY_STRIP_LOCK:
            if strip is not None:
                _GREY_STRIP_CACHE[sig] = strip
                _GREY_STRIP_CACHE.move_to_end(sig)
                while len(_GREY_STRIP_CACHE) > _GREY_STRIP_CACHE_MAX:
                    _GREY_STRIP_CACHE.popitem(last=False)
            ev = _GREY_STRIP_INFLIGHT.pop(sig, None)
            if ev is not None:
                ev.set()
    return strip

STATIC_SAMPLE_FPS = 2.0
STATIC_SAMPLE_WIDTH = 32
STATIC_SAMPLE_HEIGHT = 18
# Grey levels a pixel must move to count as changed (compression noise stays
# well below this), and the share of changed pixels a frame may have and still
# be the same picture. Measured on the 2026-10 audit sources: the rendered
# interruption card scores 0.84-1.0 even with the renderer's slow punch-in on
# top, while podcasts, news, gameplay, cooking and 3Blue1Brown animation stay
# at or below 0.6 over any 20 s window.
STATIC_PIXEL_DELTA = 12
STATIC_CHANGED_PIXEL_RATIO = 0.05
# A segment is visually static when one picture covers this share of it.
STATIC_SEGMENT_MIN_FRACTION = 0.8
STATIC_MIN_SAMPLED_FRAMES = 6


# Face check on the held picture: frames decoded this wide, a face must be at
# least this share of the frame width (an anchor in a wide studio shot is
# about 6%) and YuNet must be this sure, so crowds of tiny faces and printed
# text do not count.
STATIC_FACE_FRAME_WIDTH = 640
STATIC_FACE_MIN_WIDTH_RATIO = 0.03
STATIC_FACE_MIN_SCORE = 0.8
STATIC_FACE_SAMPLES = 3


def same_picture(first: np.ndarray, second: np.ndarray) -> bool:
    changed = np.abs(first.astype(np.int16) - second.astype(np.int16)) > STATIC_PIXEL_DELTA
    return float(changed.mean()) <= STATIC_CHANGED_PIXEL_RATIO


def longest_static_run(frames: Sequence[np.ndarray]) -> Tuple[int, int]:
    """(first index, length) of the longest run of frames showing the run's first picture.

    Comparing against the run's first frame (not just the previous one) keeps a
    slow pan or fade from chaining into one long "static" run.
    """
    if len(frames) == 0:
        return 0, 0
    best_start, best = 0, 1
    run_start, run = 0, 1
    anchor = frames[0]
    for index, frame in enumerate(frames[1:], start=1):
        if same_picture(anchor, frame):
            run += 1
        else:
            anchor = frame
            run_start, run = index, 1
        if run > best:
            best_start, best = run_start, run
    return best_start, best


def static_run_fraction(frames: Sequence[np.ndarray]) -> float:
    """Longest static run as a share of all frames (see ``longest_static_run``)."""
    if len(frames) == 0:
        return 0.0
    return longest_static_run(frames)[1] / len(frames)


def sample_grey_frames(video_path: Path, start: float, end: float) -> List[np.ndarray]:
    """Decode ``start``-``end`` of ``video_path`` as tiny grey frames."""
    duration = end - start
    if duration <= 0:
        return []
    width, height = STATIC_SAMPLE_WIDTH, STATIC_SAMPLE_HEIGHT
    if Path(video_path).is_file():
        try:
            from .frame_pack import get_clip_frame_pack

            pack = get_clip_frame_pack(
                video_path,
                clip_start=max(0.0, start),
                clip_duration=duration,
                create=False,
            )
            if pack is not None and pack.count >= 2:
                max_f = max(2, int(np.ceil(duration * STATIC_SAMPLE_FPS)))
                sampled = pack.sample_grey(
                    max_frames=max_f,
                    max_fps=STATIC_SAMPLE_FPS,
                    out_width=width,
                    out_height=height,
                )
                if len(sampled):
                    return list(sampled)
        except ImportError:
            pass
        kf = _get_keyframe_visual_strip(video_path)
        if kf is not None:
            kf_times, _kf_bgr, kf_grey = kf
            lo_idx = int(np.searchsorted(kf_times, max(0.0, start) - 0.15, side="left"))
            hi_idx = int(np.searchsorted(kf_times, end + 0.15, side="right"))
            min_needed = max(STATIC_MIN_SAMPLED_FRAMES, int(duration * 0.35))
            if hi_idx - lo_idx >= min_needed:
                return [kf_grey[i] for i in range(lo_idx, hi_idx)]
        whole = _get_whole_grey_strip(video_path)
        if whole is not None and len(whole) > 0:
            i0 = max(0, int(round(max(0.0, start) * STATIC_SAMPLE_FPS)))
            i1 = min(len(whole), max(i0, int(round(end * STATIC_SAMPLE_FPS))))
            if i1 > i0:
                return [whole[i] for i in range(i0, i1)]
    command = [
        "ffmpeg", "-v", "error", "-nostdin",
        *_analysis_decode_args(),
        "-ss", f"{max(0.0, start):.3f}", "-t", f"{duration:.3f}",
        "-i", str(video_path),
        "-an", "-sn",
        "-vf", f"fps={STATIC_SAMPLE_FPS:g},scale={width}:{height}:flags=area,format=gray",
        "-f", "rawvideo", "-",
    ]
    result = subprocess.run(command, capture_output=True, timeout=max(60, int(duration * 2)))
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-500:])
    frame_bytes = width * height
    raw = result.stdout[: len(result.stdout) - len(result.stdout) % frame_bytes]
    if not raw:
        return []
    return list(np.frombuffer(raw, dtype=np.uint8).reshape(-1, height, width))


def segment_static_analysis(
    video_path: Path, ranges: Iterable[Tuple[float, float]]
) -> Tuple[Optional[float], List[np.ndarray]]:
    """Return (static_fraction, decoded_grey_frames) in one decode pass."""
    frames: List[np.ndarray] = []
    for start, end in ranges:
        frames.extend(sample_grey_frames(video_path, float(start), float(end)))
    if len(frames) < STATIC_MIN_SAMPLED_FRAMES:
        return None, frames
    return static_run_fraction(frames), frames


def segment_static_fraction(
    video_path: Path, ranges: Iterable[Tuple[float, float]]
) -> Optional[float]:
    """Static-run share over the segment's ranges, or None if too little was decoded.

    Ranges are played back to back, so a picture held across a range boundary
    still counts as one run.
    """
    fraction, _ = segment_static_analysis(video_path, ranges)
    return fraction


def is_visually_static(fraction: Optional[float]) -> bool:
    return fraction is not None and fraction >= STATIC_SEGMENT_MIN_FRACTION


def _sample_times(ranges: Sequence[Tuple[float, float]]) -> List[float]:
    """Local timestamp of each frame ``sample_grey_frames`` returns for ``ranges``."""
    times: List[float] = []
    for start, end in ranges:
        start, end = float(start), float(end)
        count = int(np.ceil(max(0.0, end - start) * STATIC_SAMPLE_FPS))
        times.extend(max(0.0, start) + index / STATIC_SAMPLE_FPS for index in range(count))
    return times


def _decode_frame_bgr(video_path: Path, time: float) -> Optional[np.ndarray]:
    width = STATIC_FACE_FRAME_WIDTH
    command = [
        "ffmpeg", "-v", "error", "-nostdin",
        *_analysis_decode_args(),
        "-ss", f"{max(0.0, time):.3f}", "-i", str(video_path),
        "-frames:v", "1", "-an", "-sn",
        "-vf", f"scale={width}:-2:flags=bilinear", "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
    ]
    result = subprocess.run(command, capture_output=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-500:])
    height = len(result.stdout) // (width * 3)
    if height <= 0:
        return None
    return np.frombuffer(result.stdout[: height * width * 3], dtype=np.uint8).reshape(height, width, 3)


_DEFAULT_DECODE_FRAME_BGR = _decode_frame_bgr


_NOTICE_FRAME_CACHE_MAX = 48
_NOTICE_FRAME_CACHE: "OrderedDict[Tuple[Tuple[str, int, int], int, int], Optional[np.ndarray]]" = OrderedDict()


def _grab_frames_bgr_cv2(
    video_path: Path, timestamps: Sequence[float], target_w: int = STATIC_FACE_FRAME_WIDTH
) -> List[Optional[np.ndarray]]:
    """Grab multiple BGR frames at ``target_w`` via cached frame pack / LRU / one OpenCV handle."""
    import cv2

    if cv2.getNumThreads() > 2:
        cv2.setNumThreads(2)
    results: List[Optional[np.ndarray]] = [None] * len(timestamps)
    sig = _grey_strip_sig(video_path)
    lookup_fn = None
    try:
        from . import frame_pack as _fp

        lookup_fn = getattr(_fp, "lookup_cached_frame_at", None)
    except ImportError:
        lookup_fn = None

    kf_strip = _get_keyframe_visual_strip(video_path) if target_w <= _KEYFRAME_STRIP_WIDTH else None
    missing: List[Tuple[int, float]] = []
    for idx, ts in enumerate(timestamps):
        t_sec = max(0.0, float(ts))
        if sig is not None:
            ck = (sig, int(round(t_sec)), int(target_w))
            with _GREY_STRIP_LOCK:
                if ck in _NOTICE_FRAME_CACHE:
                    _NOTICE_FRAME_CACHE.move_to_end(ck)
                    results[idx] = _NOTICE_FRAME_CACHE[ck]
                    continue
        if lookup_fn is not None:
            cached_fr = lookup_fn(video_path, t_sec)
            if cached_fr is not None:
                results[idx] = cached_fr
                continue
        if kf_strip is not None:
            kf_times, kf_bgr, _kf_grey = kf_strip
            if len(kf_times) > 0:
                pos = min(len(kf_times) - 1, int(np.searchsorted(kf_times, t_sec)))
                if pos > 0 and abs(float(kf_times[pos - 1]) - t_sec) < abs(float(kf_times[pos]) - t_sec):
                    pos -= 1
                if abs(float(kf_times[pos]) - t_sec) <= 2.5:
                    results[idx] = kf_bgr[pos]
                    continue
        missing.append((idx, t_sec))

    if not missing:
        return results

    from .capture import open_video

    cap = open_video(video_path)
    try:
        if not cap.isOpened():
            return results
        for idx, t_sec in missing:
            cap.set(cv2.CAP_PROP_POS_MSEC, t_sec * 1000.0)
            ok, frame = cap.read()
            resized: Optional[np.ndarray] = None
            if ok and frame is not None and frame.size > 0:
                h, w = frame.shape[:2]
                if w > 0 and h > 0:
                    target_h = max(2, int(round(h * target_w / float(w))) // 2 * 2)
                    interp = cv2.INTER_AREA if target_w < w else cv2.INTER_LINEAR
                    resized = cv2.resize(frame, (target_w, target_h), interpolation=interp)
            results[idx] = resized
            if sig is not None:
                ck = (sig, int(round(t_sec)), int(target_w))
                with _GREY_STRIP_LOCK:
                    _NOTICE_FRAME_CACHE[ck] = resized
                    _NOTICE_FRAME_CACHE.move_to_end(ck)
                    while len(_NOTICE_FRAME_CACHE) > _NOTICE_FRAME_CACHE_MAX:
                        _NOTICE_FRAME_CACHE.popitem(last=False)
    finally:
        cap.release()
    return results


def still_picture_shows_face(
    video_path: Path,
    ranges: Sequence[Tuple[float, float]],
    detector=None,
    *,
    frames: Optional[Sequence[np.ndarray]] = None,
) -> bool:
    """Whether the segment's held picture shows a face (a presenter, not a card).

    Decodes a few frames from inside the longest static run and runs YuNet on
    them. Raises when the picture cannot be checked, so the caller can keep
    the segment.
    """
    ranges = [(float(start), float(end)) for start, end in ranges]
    if frames is None:
        decoded: List[np.ndarray] = []
        for start, end in ranges:
            decoded.extend(sample_grey_frames(video_path, start, end))
        frames = decoded
    if not frames:
        raise RuntimeError("no frames decoded")
    times = _sample_times(ranges)
    run_start, run_length = longest_static_run(frames)
    picks = sorted(
        {
            run_start + (run_length - 1) * step // max(1, STATIC_FACE_SAMPLES - 1)
            for step in range(STATIC_FACE_SAMPLES)
        }
    )
    if detector is None:
        from .face_detection import open_yunet_detector

        detector = open_yunet_detector()
        if detector is None:
            raise RuntimeError("YuNet face detector unavailable")
    pick_times = [times[pick] for pick in picks if pick < len(times)]
    decoded_frames: List[Optional[np.ndarray]] = []
    if _decode_frame_bgr is _DEFAULT_DECODE_FRAME_BGR and Path(video_path).is_file():
        decoded_frames = _grab_frames_bgr_cv2(video_path, pick_times)
    for idx, ts in enumerate(pick_times):
        frame = decoded_frames[idx] if idx < len(decoded_frames) else None
        if frame is None:
            frame = _decode_frame_bgr(video_path, ts)
        if frame is None:
            continue
        for _x, _y, face_width, _h, score in detector.detect(frame):
            if (
                score >= STATIC_FACE_MIN_SCORE
                and face_width >= STATIC_FACE_MIN_WIDTH_RATIO * frame.shape[1]
            ):
                return True
    return False


def is_interruption_notice(text: str) -> bool:
    """Explicit unavailability notices, including animated/zoomed broadcaster slates."""
    import re
    text = " ".join((text or "").lower().split())
    patterns = [r"kurze unterbrechung", r"(?:these|this) (?:images|pictures|footage).{0,80}(?:cannot|can't|not allowed).{0,40}(?:show|display)",
                r"(?:footage|images|video) (?:is |are )?(?:unavailable|not available)",
                r"(?:technical difficulties|please stand by|we(?:'ll| will) be right back)",
                r"(?:diese|die) bilder.{0,100}(?:nicht|leider nicht).{0,30}(?:zeigen|gezeigt)",
                r"aus (?:rechtlichen|lizenzrechtlichen) gründen.{0,80}(?:nicht|keine).{0,30}(?:zeigen|bilder)"]
    return any(re.search(pattern, text) for pattern in patterns)


def segment_shows_interruption_notice(video_path: Path, ranges: Sequence[Tuple[float, float]]) -> bool:
    try:
        return _segment_shows_interruption_notice(video_path, ranges)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False


def _segment_shows_interruption_notice(video_path: Path, ranges: Sequence[Tuple[float, float]]) -> bool:
    """Read up to three picture samples locally; motion/zoom cannot disguise a notice.

    A majority must contain an explicit interruption message. Grabs the first two
    samples via one in-process OpenCV handle (zero ffmpeg spawns), pre-screens
    flat/no-stroke frames, deduplicates identical frames, and runs in-process
    libtesseract (falling back to CLI tesseract when unavailable). Only reads the
    third sample on a 1-1 tie.
    """
    from concurrent.futures import ThreadPoolExecutor
    import shutil
    import cv2
    from .screen_text import has_text_stroke_signal, ocr_gray_text

    binary = shutil.which("tesseract")
    total = sum(max(0., end - start) for start, end in ranges)
    if binary is None or total <= 0 or not Path(video_path).is_file():
        return False
    fractions = (.15, .5, .85)
    ocr_env = {**os.environ, "OMP_THREAD_LIMIT": "1"}

    def _timestamp_for(fraction: float) -> Optional[float]:
        cursor, target = 0., total * fraction
        for start, end in ranges:
            if target < cursor + end - start:
                return start + target - cursor
            cursor += end - start
        return None

    def _ocr_frame_is_notice(frame: Optional[np.ndarray]) -> bool:
        if frame is None or frame.size == 0:
            return False
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        if not has_text_stroke_signal(gray):
            return False
        text = ocr_gray_text(gray)
        if text is None:
            ok, encoded = cv2.imencode(".bmp", gray)
            if not ok:
                return False
            result = subprocess.run(
                [binary, "stdin", "stdout", "-l", "eng", "--psm", "11"],
                input=encoded.tobytes(), capture_output=True, timeout=10,
                env=ocr_env,
            )
            if result.returncode:
                return False
            text = result.stdout.decode("utf-8", "replace")
        return is_interruption_notice(text)

    ts_list = [_timestamp_for(f) for f in fractions]
    first_two_ts = [t for t in ts_list[:2] if t is not None]
    if not first_two_ts:
        return False

    if _decode_frame_bgr is _DEFAULT_DECODE_FRAME_BGR:
        first_two_frames = _grab_frames_bgr_cv2(video_path, first_two_ts, target_w=480)
        for idx, ts in enumerate(first_two_ts):
            if first_two_frames[idx] is None:
                first_two_frames[idx] = _decode_frame_bgr(video_path, ts)
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first_two_frames = list(pool.map(lambda t: _decode_frame_bgr(video_path, t), first_two_ts))

    # Frame-diff shortcut: if the first two samples show the exact same held card/picture,
    # run OCR once instead of twice.
    if (
        len(first_two_frames) == 2
        and first_two_frames[0] is not None
        and first_two_frames[1] is not None
        and first_two_frames[0].shape == first_two_frames[1].shape
    ):
        from .screen_text import dedup_thumb, same_picture

        if same_picture(dedup_thumb(first_two_frames[0]), dedup_thumb(first_two_frames[1])):
            return _ocr_frame_is_notice(first_two_frames[0])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_two = list(pool.map(_ocr_frame_is_notice, first_two_frames))
    matches = sum(1 for r in first_two if r is True)
    if matches >= 2:
        return True
    if matches == 0:
        return False
    third_ts = ts_list[2]
    if third_ts is None:
        return False
    third_frame = (
        _grab_frames_bgr_cv2(video_path, [third_ts], target_w=480)[0]
        if _decode_frame_bgr is _DEFAULT_DECODE_FRAME_BGR
        else None
    )
    if third_frame is None:
        third_frame = _decode_frame_bgr(video_path, third_ts)
    return matches + int(_ocr_frame_is_notice(third_frame)) >= 2

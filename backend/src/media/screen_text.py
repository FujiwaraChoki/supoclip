"""Words written on the picture, read with the local OCR (tesseract).

The 9:16 planner and the caption code both need to know what a frame says, not
just that something in it looks like text: brick courses, window bars and
foliage pass every shape test for "lines of text", and a subtitle is not a
slide. ``read_frame_words`` reads one frame and returns each word with its box,
so callers can count the words a crop would lose or compare them with speech.

Everything here degrades to "unknown": a missing binary, a failed decode or a
timeout returns None, and callers keep their no-OCR behaviour.
"""

from __future__ import annotations

import atexit
import ctypes
import ctypes.util
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .capture import open_video

logger = logging.getLogger(__name__)

READ_WIDTH = 1280            # frames are read at this width: small subtitles need tall letters
MIN_CONFIDENCE = 60.0        # tesseract's own 0-100 score; lower is mostly texture
MIN_WORD_CHARS = 2
LINE_TOLERANCE = 0.6         # words whose centres are within this share of a word height share a line
MAX_FRAME_READS = 24         # frames read per clip (about half a second each)
READ_GRID_SECONDS = 0.2      # moments this close are the same frame
BRIGHT_INK_LEVEL = 190       # grey level from which a pixel is "ink" in the bright-ink reading

_WORD = re.compile(r"[^\W_]{2,}", re.UNICODE)


@dataclass(frozen=True)
class ScreenWord:
    """One word read off a frame; coordinates are 0-1 fractions of the frame."""

    text: str
    left: float
    top: float
    right: float
    bottom: float
    confidence: float

    @property
    def centre_y(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> float:
        return self.bottom - self.top


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None


def parse_tsv(tsv: str, width: int, height: int) -> List[ScreenWord]:
    """Words of a tesseract TSV page, as fractions of a ``width`` x ``height`` frame."""
    words: List[ScreenWord] = []
    for row in tsv.splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) < 12 or cells[0] != "5":
            continue
        try:
            left, top, w, h = (int(cells[i]) for i in (6, 7, 8, 9))
            confidence = float(cells[10])
        except ValueError:
            continue
        text = cells[11].strip()
        if confidence < MIN_CONFIDENCE or w <= 0 or h <= 0:
            continue
        match = _WORD.search(text)
        if not match or len(match.group(0)) < MIN_WORD_CHARS:
            continue
        words.append(ScreenWord(
            text=text, left=left / width, top=top / height,
            right=(left + w) / width, bottom=(top + h) / height, confidence=confidence,
        ))
    return words


def _ffmpeg_frame_png(video_path: Path, seconds: float, video_filter: str) -> bytes:
    frame = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, seconds):.3f}", "-i", str(video_path),
         "-frames:v", "1", "-an", "-sn", "-filter_complex", video_filter, "-f", "image2pipe", "-c:v", "png", "-threads", "1", "-"],
        capture_output=True, timeout=30,
    )
    if frame.returncode != 0 or not frame.stdout:
        raise RuntimeError(frame.stderr.decode("utf-8", "replace")[-200:] or "no frame")
    return frame.stdout


_frame_png = _ffmpeg_frame_png


_OCR_LOCK = threading.Lock()
_OCR_CACHE: "OrderedDict[tuple, Optional[List[ScreenWord]]]" = OrderedDict()
_OCR_INFLIGHT: dict[tuple, threading.Event] = {}
_OCR_CACHE_MAX = 512
_OCR_SEMAPHORE = threading.Semaphore(min(12, max(2, (os.cpu_count() or 4) // 2)))


def _ocr_file_sig(video_path: Path) -> Optional[tuple[str, int, int]]:
    try:
        st = Path(video_path).stat()
    except OSError:
        return None
    return (str(Path(video_path).resolve()), int(st.st_size), int(st.st_mtime_ns))


def _ocr_cache_key(
    sig: tuple[str, int, int], seconds: float, region: Optional[Tuple[float, float]]
) -> tuple:
    q_sec = round(round(max(0.0, float(seconds)) / READ_GRID_SECONDS) * READ_GRID_SECONDS, 3)
    reg = (
        (round(float(region[0]), 3), round(float(region[1]), 3))
        if region is not None
        else (0.0, 1.0)
    )
    return (sig[0], sig[1], sig[2], q_sec, reg)


def _ocr_cache_lookup(key: tuple) -> tuple[bool, Optional[List[ScreenWord]]]:
    with _OCR_LOCK:
        if key in _OCR_CACHE:
            _OCR_CACHE.move_to_end(key)
            val = _OCR_CACHE[key]
            return True, (list(val) if val is not None else None)
        # A full-frame (0.0, 1.0) read is a direct superset of a near-full read like (0.04, 1.0).
        reg = key[4]
        if reg != (0.0, 1.0) and reg[0] <= 0.10 and reg[1] >= 0.99:
            full_key = (key[0], key[1], key[2], key[3], (0.0, 1.0))
            if full_key in _OCR_CACHE:
                _OCR_CACHE.move_to_end(full_key)
                full_val = _OCR_CACHE[full_key]
                if full_val is None:
                    return True, None
                return True, [w for w in full_val if reg[0] <= w.centre_y <= reg[1]]
    return False, None


def _ocr_cache_store(key: tuple, words: Optional[List[ScreenWord]]) -> None:
    # Never cache failed/timed-out OCR reads (None) so transient errors can recover.
    if words is None:
        return
    with _OCR_LOCK:
        _OCR_CACHE[key] = list(words)
        _OCR_CACHE.move_to_end(key)
        while len(_OCR_CACHE) > _OCR_CACHE_MAX:
            _OCR_CACHE.popitem(last=False)


_TSV_HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
# Full-frame OCR reads at 640w (4x fewer pixels than 1280w with full caption/headline recall);
# narrow subtitle strips (<=45% frame height) keep READ_WIDTH=1280 so small glyphs stay crisp.
FULL_FRAME_READ_WIDTH = 640
_BRIGHT_INK_MIN_RATIO = 0.001
# Pre-screen: an OCR page with fewer than this many neighbouring-pixel steps of at least
# _MIN_STROKE_STEP grey levels cannot hold a word the OCR reads at MIN_CONFIDENCE. Deliberately
# far below what any legible word produces, so only flat frames (cards, black, blur) skip the OCR.
_MIN_STROKE_STEP = 12
_MIN_STROKE_PIXELS = 40
_MIN_DYNAMIC_RANGE = 12
# Frame dedup: two frames are the same picture when no pixel of a DEDUP_WIDTH-wide thumbnail moves
# more than DEDUP_MAX_DIFF grey levels. At 320 px a pixel covers ~6x6 px of a 1080p frame, so one
# changed letter of a subtitle moves pixels by far more than this; compression noise does not.
DEDUP_WIDTH = 320
DEDUP_MAX_DIFF = 20
DEDUP_MAX_MEAN = 1.0


def dedup_thumb(image: np.ndarray, region: Optional[Tuple[float, float]] = None) -> Optional[np.ndarray]:
    """Grey thumbnail (``DEDUP_WIDTH`` wide) of ``region`` of ``image`` for exact-picture comparisons."""
    if image is None or image.size == 0:
        return None
    height, width = image.shape[:2]
    if region is not None:
        top = max(0, min(height - 1, int(height * region[0])))
        bottom = max(top + 1, min(height, int(round(height * region[1]))))
        image = image[top:bottom]
        height = image.shape[0]
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if width <= DEDUP_WIDTH:
        return gray.astype(np.int16)
    out_h = max(1, int(round(height * DEDUP_WIDTH / width)))
    return cv2.resize(gray, (DEDUP_WIDTH, out_h), interpolation=cv2.INTER_AREA).astype(np.int16)


def same_picture(first: Optional[np.ndarray], second: Optional[np.ndarray]) -> bool:
    """Whether two ``dedup_thumb`` thumbnails show the same picture (no pixel moved past the noise)."""
    if first is None or second is None or first.shape != second.shape:
        return False
    diff = np.abs(first - second)
    return int(diff.max()) < DEDUP_MAX_DIFF and float(diff.mean()) < DEDUP_MAX_MEAN


# A seek decodes from the keyframe before the target; for moments this close together (on average),
# decoding straight through from the first one is cheaper than one seek each.
SEQUENTIAL_GRAB_MAX_GAP_SECONDS = 4.0


def grab_frames_at(capture: "cv2.VideoCapture", seconds: Sequence[float]) -> dict:
    """Frames at ``seconds`` (source seconds) from an open capture, ``{seconds: frame or None}``.

    The frames are exactly those ``capture.set(CAP_PROP_POS_MSEC, s * 1000); capture.read()`` returns
    (OpenCV seeks to frame ``int(s * fps + 0.5)``): when the moments are dense the capture seeks once and
    decodes straight through to the last one, else it seeks to each.
    """
    wanted = sorted({max(0.0, float(s)) for s in seconds})
    found: dict = {}
    if not wanted:
        return found
    fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    span = wanted[-1] - wanted[0]
    if fps > 0 and len(wanted) >= 3 and span <= SEQUENTIAL_GRAB_MAX_GAP_SECONDS * (len(wanted) - 1):
        by_index: dict = {}
        for moment in wanted:
            by_index.setdefault(int(moment * fps + 0.5), []).append(moment)
        index, last = min(by_index), max(by_index)
        if capture.set(cv2.CAP_PROP_POS_FRAMES, index):
            while index <= last and capture.grab():
                if index in by_index:
                    ok, frame = capture.retrieve()
                    for moment in by_index[index]:
                        found[moment] = frame if ok and frame is not None and frame.size > 0 else None
                index += 1
    for moment in wanted:
        if moment not in found:
            capture.set(cv2.CAP_PROP_POS_MSEC, moment * 1000.0)
            ok, frame = capture.read()
            found[moment] = frame if ok and frame is not None and frame.size > 0 else None
    return found


class _LibTesseractPool:
    """Thread-safe bounded pool of persistent in-process libtesseract TessBaseAPI handles.

    Eliminates the ~120ms subprocess spawn + LSTM model load cost on every frame
    while keeping zero external Python dependencies. Automatically degrades to
    None when libtesseract is unavailable, letting callers fall back to the CLI.
    """

    def __init__(self, max_handles: Optional[int] = None):
        self._max_handles = max_handles or min(6, max(2, (os.cpu_count() or 4) // 2))
        self._init_lock = threading.Lock()
        self._initialized = False
        self._available = False
        self._lib: Optional[ctypes.CDLL] = None
        self._pool: "queue.Queue[int]" = queue.Queue()
        self._created = 0
        self._all_handles: List[int] = []

    def _ensure_loaded(self) -> bool:
        if self._initialized:
            return self._available
        with self._init_lock:
            if self._initialized:
                return self._available
            try:
                lib_path = ctypes.util.find_library("tesseract")
                if not lib_path:
                    self._available = False
                    return False
                lib = ctypes.CDLL(lib_path)
                lib.TessBaseAPICreate.restype = ctypes.c_void_p
                lib.TessBaseAPIInit3.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
                lib.TessBaseAPIInit3.restype = ctypes.c_int
                lib.TessBaseAPISetPageSegMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
                lib.TessBaseAPISetVariable.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
                lib.TessBaseAPISetVariable.restype = ctypes.c_int
                lib.TessBaseAPISetImage.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ]
                lib.TessBaseAPISetSourceResolution.argtypes = [ctypes.c_void_p, ctypes.c_int]
                lib.TessBaseAPIGetTsvText.argtypes = [ctypes.c_void_p, ctypes.c_int]
                lib.TessBaseAPIGetTsvText.restype = ctypes.c_void_p
                lib.TessBaseAPIGetUTF8Text.argtypes = [ctypes.c_void_p]
                lib.TessBaseAPIGetUTF8Text.restype = ctypes.c_void_p
                lib.TessDeleteText.argtypes = [ctypes.c_void_p]
                lib.TessBaseAPIDelete.argtypes = [ctypes.c_void_p]
                self._lib = lib
                # The CLI ran with OMP_THREAD_LIMIT=1. In process, the same limit is set per calling thread on
                # the OpenMP runtime tesseract links (``omp_set_num_threads`` is a per-thread setting), so
                # parallel reads do not each fan out to every core, and other OpenMP users are untouched.
                self._omp_set_num_threads = None
                gomp_path = ctypes.util.find_library("gomp")
                if gomp_path:
                    try:
                        gomp = ctypes.CDLL(gomp_path)
                        gomp.omp_set_num_threads.argtypes = [ctypes.c_int]
                        gomp.omp_set_num_threads.restype = None
                        self._omp_set_num_threads = gomp.omp_set_num_threads
                    except (OSError, AttributeError):
                        self._omp_set_num_threads = None
                self._available = True
                atexit.register(self.close)
            except Exception as exc:  # noqa: BLE001 - fall back to subprocess tesseract
                logger.debug("In-process libtesseract unavailable (%s); using CLI fallback", exc)
                self._available = False
            finally:
                self._initialized = True
            return self._available

    def _create_handle(self) -> Optional[int]:
        assert self._lib is not None
        api = self._lib.TessBaseAPICreate()
        if not api:
            return None
        rc = self._lib.TessBaseAPIInit3(api, None, b"eng")
        if rc != 0:
            self._lib.TessBaseAPIDelete(api)
            return None
        # Same settings as the CLI call it replaces (``--psm 11``). Stacked TSV pages already include
        # an explicit inverted copy so ``tessedit_do_invert=0`` avoids redundant internal inversions;
        # ``run_text`` re-enables inversion for single non-stacked frames.
        self._lib.TessBaseAPISetPageSegMode(api, 11)  # PSM_SPARSE_TEXT
        self._lib.TessBaseAPISetVariable(api, b"tessedit_do_invert", b"0")
        self._lib.TessBaseAPISetVariable(api, b"user_defined_dpi", b"70")
        self._lib.TessBaseAPISetVariable(api, b"debug_file", b"/dev/null")
        return int(api)

    def _acquire(self) -> Optional[int]:
        if not self._ensure_loaded():
            return None
        try:
            return self._pool.get_nowait()
        except queue.Empty:
            pass
        create = False
        with self._init_lock:
            if self._created < self._max_handles:
                self._created += 1
                create = True
        if create:
            handle = self._create_handle()
            if handle is None:
                with self._init_lock:
                    self._created -= 1
                    self._available = False
                return None
            with self._init_lock:
                self._all_handles.append(handle)
            return handle
        return self._pool.get()

    def _release(self, handle: int) -> None:
        self._pool.put(handle)

    def _single_thread(self) -> None:
        setter = getattr(self, "_omp_set_num_threads", None)
        if setter is not None:
            try:
                setter(1)
            except Exception:  # noqa: BLE001 - only a performance hint
                pass

    def run_tsv(self, gray_uint8: np.ndarray) -> Optional[str]:
        handle = self._acquire()
        if handle is None or self._lib is None:
            return None
        try:
            img = np.ascontiguousarray(gray_uint8, dtype=np.uint8)
            h, w = img.shape[:2]
            self._single_thread()
            self._lib.TessBaseAPISetImage(handle, img.ctypes.data, w, h, 1, w)
            ptr = self._lib.TessBaseAPIGetTsvText(handle, 0)
            if not ptr:
                return None
            try:
                body = ctypes.string_at(ptr).decode("utf-8", "replace")
            finally:
                self._lib.TessDeleteText(ptr)
            return _TSV_HEADER + body
        except Exception as exc:  # noqa: BLE001 - caller falls back to CLI
            logger.debug("In-process libtesseract TSV failed (%s)", exc)
            return None
        finally:
            self._release(handle)

    def run_text(self, gray_uint8: np.ndarray) -> Optional[str]:
        handle = self._acquire()
        if handle is None or self._lib is None:
            return None
        try:
            self._lib.TessBaseAPISetVariable(handle, b"tessedit_do_invert", b"1")
            img = np.ascontiguousarray(gray_uint8, dtype=np.uint8)
            h, w = img.shape[:2]
            self._single_thread()
            self._lib.TessBaseAPISetImage(handle, img.ctypes.data, w, h, 1, w)
            ptr = self._lib.TessBaseAPIGetUTF8Text(handle)
            if not ptr:
                return None
            try:
                return ctypes.string_at(ptr).decode("utf-8", "replace")
            finally:
                self._lib.TessDeleteText(ptr)
        except Exception as exc:  # noqa: BLE001 - caller falls back to CLI
            logger.debug("In-process libtesseract UTF8 failed (%s)", exc)
            return None
        finally:
            try:
                self._lib.TessBaseAPISetVariable(handle, b"tessedit_do_invert", b"0")
            except Exception:
                pass
            self._release(handle)

    def close(self) -> None:
        if self._lib is None:
            return
        with self._init_lock:
            handles = list(self._all_handles)
            self._all_handles.clear()
            while not self._pool.empty():
                try:
                    self._pool.get_nowait()
                except queue.Empty:
                    break
            for handle in handles:
                try:
                    self._lib.TessBaseAPIDelete(handle)
                except Exception:
                    pass


_TESS_POOL = _LibTesseractPool()


def ocr_gray_tsv(gray_uint8: np.ndarray) -> Optional[str]:
    """Run in-process libtesseract TSV on a contiguous uint8 grayscale array, or None if unavailable."""
    return _TESS_POOL.run_tsv(gray_uint8)


def ocr_gray_text(gray_uint8: np.ndarray) -> Optional[str]:
    """Run in-process libtesseract UTF-8 text OCR on a uint8 grayscale array, or None if unavailable."""
    return _TESS_POOL.run_text(gray_uint8)


def has_text_stroke_signal(gray_uint8: np.ndarray) -> bool:
    """Cheap pre-screen (~1 ms): False only when the image is too flat to hold a legible word.

    Measured on the image itself (no downscale, which would soften thin strokes), every other row.
    """
    if gray_uint8 is None or gray_uint8.size == 0:
        return False
    if int(gray_uint8.max()) - int(gray_uint8.min()) < _MIN_DYNAMIC_RANGE:
        return False
    rows = gray_uint8[::2].astype(np.int16)
    steps = np.abs(np.diff(rows, axis=1))
    return int(np.count_nonzero(steps >= _MIN_STROKE_STEP)) >= _MIN_STROKE_PIXELS


def _tesseract_tsv(png: bytes) -> str:
    binary = shutil.which("tesseract")
    if binary is None:
        raise RuntimeError("tesseract is not installed")
    with _OCR_SEMAPHORE:
        read = subprocess.run(
            [binary, "stdin", "stdout", "--psm", "11", "tsv"],
            input=png, capture_output=True, timeout=45,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    if read.returncode != 0:
        raise RuntimeError(read.stderr.decode("utf-8", "replace")[-200:])
    return read.stdout.decode("utf-8", "replace")


_DEFAULT_TESSERACT_TSV = _tesseract_tsv


def _parse_stacked_words(
    tsv: str, out_w: int, out_h: int, top: float, bottom: float, max_stack_index: int = 2,
) -> List[ScreenWord]:
    found: List[ScreenWord] = []
    for word in parse_tsv(tsv, out_w, out_h):
        # The page stacks 2 or 3 readings of the same band: as it is, inverted, and (when bright pixels exist) bright ink.
        shift = float(min(max_stack_index, int(word.top)))
        if word.bottom > shift + 1.0 + 1e-6:
            continue        # a box that runs from one reading into the next is not a word
        placed = ScreenWord(
            word.text, word.left, top + (word.top - shift) * (bottom - top), word.right,
            top + (word.bottom - shift) * (bottom - top), word.confidence,
        )
        if not any(_same_place(placed, other) for other in found):
            found.append(placed)
    return found


def build_ocr_page_gray(
    frame_bgr: np.ndarray, region: Optional[Tuple[float, float]] = None,
) -> Optional[Tuple[Optional[np.ndarray], int, int, float, float, int]]:
    """Build the stacked grayscale OCR page in memory without PNG encoding.

    Returns ``(stacked_or_None_if_blank, out_w, out_h, top, bottom, n_stacks)``
    or None when the input image/region is invalid.
    """
    if frame_bgr is None or frame_bgr.size == 0:
        return None
    height, width = frame_bgr.shape[:2]
    if width <= 0 or height <= 0:
        return None
    top, bottom = region if region else (0.0, 1.0)
    top, bottom = max(0.0, min(top, 1.0)), max(0.0, min(bottom, 1.0))
    if bottom - top <= 0.01:
        return None
    band_h = max(2, int(round(height * (bottom - top))) // 2 * 2)
    band_y = min(int(round(height * top)), height - band_h)
    is_full_band = (bottom - top) > 0.45
    out_w = FULL_FRAME_READ_WIDTH if is_full_band else READ_WIDTH
    out_h = max(2, int(round(band_h * out_w / width)) // 2 * 2)
    cropped = frame_bgr[band_y:band_y + band_h, 0:width]
    gray = cropped if cropped.ndim == 2 else cv2.cvtColor(cropped, cv2.COLOR_BGR2GRAY)
    if not has_text_stroke_signal(gray):
        return None, out_w, out_h, top, bottom, 0
    interp = cv2.INTER_AREA if out_w < width else cv2.INTER_CUBIC
    plain = cv2.resize(gray, (out_w, out_h), interpolation=interp)
    inverted = 255 - plain
    bright_mask = plain >= BRIGHT_INK_LEVEL
    if int(np.count_nonzero(bright_mask)) >= max(64, int(plain.size * _BRIGHT_INK_MIN_RATIO)):
        ink = np.where(bright_mask, 0, 255).astype(np.uint8)
        stacked = np.vstack((plain, inverted, ink))
        n_stacks = 3
    else:
        stacked = np.vstack((plain, inverted))
        n_stacks = 2
    return stacked, out_w, out_h, top, bottom, n_stacks


def build_ocr_page_png(
    frame_bgr: np.ndarray, region: Optional[Tuple[float, float]] = None,
) -> Optional[Tuple[bytes, int, int, float, float]]:
    """Build the 3-way stacked grayscale OCR PNG in memory (plain, inverted, bright-ink)."""
    if frame_bgr is None or frame_bgr.size == 0:
        return None
    height, width = frame_bgr.shape[:2]
    if width <= 0 or height <= 0:
        return None
    top, bottom = region if region else (0.0, 1.0)
    top, bottom = max(0.0, min(top, 1.0)), max(0.0, min(bottom, 1.0))
    if bottom - top <= 0.01:
        return None
    band_h = max(2, int(round(height * (bottom - top))) // 2 * 2)
    band_y = min(int(round(height * top)), height - band_h)
    out_w = READ_WIDTH
    out_h = max(2, int(round(band_h * out_w / width)) // 2 * 2)
    cropped = frame_bgr[band_y:band_y + band_h, 0:width]
    gray = cropped if cropped.ndim == 2 else cv2.cvtColor(cropped, cv2.COLOR_BGR2GRAY)
    interp = cv2.INTER_AREA if out_w < width else cv2.INTER_CUBIC
    plain = cv2.resize(gray, (out_w, out_h), interpolation=interp)
    inverted = 255 - plain
    ink = np.where(plain >= BRIGHT_INK_LEVEL, 0, 255).astype(np.uint8)
    stacked = np.vstack((plain, inverted, ink))
    ok, encoded = cv2.imencode(".png", stacked, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        return None
    return encoded.tobytes(), out_w, out_h, top, bottom


def read_frame_words_from_image(
    frame_bgr: np.ndarray, region: Optional[Tuple[float, float]] = None,
) -> Optional[List[ScreenWord]]:
    """OCR a pre-decoded BGR frame without spawning ffprobe, ffmpeg, or (when libtesseract is present) tesseract."""
    try:
        built = build_ocr_page_gray(frame_bgr, region)
        if built is None:
            return None
        stacked, out_w, out_h, top, bottom, n_stacks = built
        if stacked is None or n_stacks == 0:
            return []
        max_idx = max(0, n_stacks - 1)
        if _tesseract_tsv is _DEFAULT_TESSERACT_TSV:
            tsv = ocr_gray_tsv(stacked)
            if tsv is not None:
                return _parse_stacked_words(tsv, out_w, out_h, top, bottom, max_stack_index=max_idx)
            # CLI fallback using zero-compression PGM instead of PNG.
            pgm = f"P5\n{stacked.shape[1]} {stacked.shape[0]}\n255\n".encode("ascii") + np.ascontiguousarray(stacked).tobytes()
            return _parse_stacked_words(_tesseract_tsv(pgm), out_w, out_h, top, bottom, max_stack_index=max_idx)
        ok, encoded = cv2.imencode(".png", stacked, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            return None
        return _parse_stacked_words(_tesseract_tsv(encoded.tobytes()), out_w, out_h, top, bottom, max_stack_index=max_idx)
    except Exception as exc:  # noqa: BLE001 - unknown is an answer; the caller keeps its default
        logger.debug("Screen text unavailable from frame (%s)", exc)
        return None


def read_frame_words_cached(
    video_path: Path,
    seconds: float,
    region: Optional[Tuple[float, float]] = None,
    *,
    frame_bgr: Optional[np.ndarray] = None,
) -> Optional[List[ScreenWord]]:
    """Stat-keyed singleflight cached OCR read for a video frame at ``seconds``."""
    cache_enabled = _frame_png is _ffmpeg_frame_png and _tesseract_tsv is _DEFAULT_TESSERACT_TSV
    sig = _ocr_file_sig(video_path) if cache_enabled else None
    if sig is None:
        if frame_bgr is not None:
            return read_frame_words_from_image(frame_bgr, region)
        return read_frame_words(video_path, seconds, region)

    key = _ocr_cache_key(sig, seconds, region)
    while True:
        hit, val = _ocr_cache_lookup(key)
        if hit:
            return val
        with _OCR_LOCK:
            wait_ev = _OCR_INFLIGHT.get(key)
            if wait_ev is None:
                my_ev = threading.Event()
                _OCR_INFLIGHT[key] = my_ev
                break
        wait_ev.wait(timeout=60.0)

    try:
        if frame_bgr is not None:
            words = read_frame_words_from_image(frame_bgr, region)
        else:
            words = read_frame_words(video_path, seconds, region)
        _ocr_cache_store(key, words)
        return words
    finally:
        with _OCR_LOCK:
            ev = _OCR_INFLIGHT.pop(key, None)
            if ev is not None:
                ev.set()


def read_frame_words(
    video_path: Path, seconds: float, region: Optional[Tuple[float, float]] = None,
) -> Optional[List[ScreenWord]]:
    """Words on the frame at ``seconds``, or None when the frame cannot be read.

    ``region`` (top, bottom as fractions of the height) reads only that band,
    enlarged, which is how small subtitles become legible. The frame is read
    three ways, stacked into one page for one OCR run: as it is, inverted (light
    text on footage, dark text on a card) and with only its bright pixels kept
    as ink (heavy white or yellow display captions with outlines and shadows,
    which the OCR garbles otherwise). A word found more than once counts once.
    """
    # Fast path: grab the frame in-process with OpenCV (skips ffprobe + ffmpeg spawns)
    # whenever _frame_png has not been monkeypatched by a test.
    if _frame_png is _ffmpeg_frame_png:
        try:
            path = Path(video_path)
            if path.is_file():
                capture = open_video(path)
                try:
                    if capture.isOpened():
                        capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(seconds)) * 1000.0)
                        ok, frame_bgr = capture.read()
                        if ok and frame_bgr is not None and frame_bgr.size > 0:
                            return read_frame_words_from_image(frame_bgr, region)
                finally:
                    capture.release()
        except Exception as exc:  # noqa: BLE001 - fall back to ffmpeg
            logger.debug("Fast OpenCV OCR grab failed at %.2fs (%s); falling back to ffmpeg", seconds, exc)

    try:
        from .ffmpeg import ffprobe_video_size

        width, height = ffprobe_video_size(video_path)
        if width <= 0 or height <= 0:
            return None
        top, bottom = region if region else (0.0, 1.0)
        top, bottom = max(0.0, min(top, 1.0)), max(0.0, min(bottom, 1.0))
        if bottom - top <= 0.01:
            return None
        band_h = max(2, int(round(height * (bottom - top))) // 2 * 2)
        band_y = min(int(round(height * top)), height - band_h)
        out_w = READ_WIDTH
        out_h = max(2, int(round(band_h * out_w / width)) // 2 * 2)
        page = (
            f"crop={width}:{band_h}:0:{band_y},scale={out_w}:{out_h}:flags=bicubic,format=gray,"
            "split=3[plain][copy][bright];[copy]negate[inverted];"
            f"[bright]lut=y='if(gte(val,{BRIGHT_INK_LEVEL}),0,255)'[ink];"
            "[plain][inverted][ink]vstack=inputs=3"
        )
        return _parse_stacked_words(_tesseract_tsv(_frame_png(video_path, seconds, page)), out_w, out_h, top, bottom)
    except Exception as exc:  # noqa: BLE001 - unknown is an answer; the caller keeps its default
        logger.debug("Screen text unavailable at %.2fs of %s (%s)", seconds, video_path, exc)
        return None


class FrameReader:
    """Reads frames of one clip, each moment once, up to a budget.

    Moments are rounded to ``READ_GRID_SECONDS`` so a plan built twice (on sampled cuts, then on exact ones)
    reads the same frames. Past the budget a moment that was not read is unknown (None), and callers keep
    their no-OCR default.
    """

    def __init__(
        self,
        video_path: Path,
        budget: int = MAX_FRAME_READS,
        read=read_frame_words,
        *,
        time_mapper=None,
    ):
        self.video_path = video_path
        self.budget = budget
        self._read = read
        self._time_mapper = time_mapper
        self._frames: dict = {}

    def _source_time(self, key: float) -> float:
        return float(self._time_mapper(key)) if self._time_mapper is not None else key

    @staticmethod
    def _quantize(moment: float) -> float:
        return round(round(float(moment) / READ_GRID_SECONDS) * READ_GRID_SECONDS, 3)

    def prefetch(self, moments: Sequence[float]) -> None:
        """Read multiple moments in parallel, reusing one VideoCapture when possible.

        Preserves grid rounding, the per-clip budget, and first-seen budget
        allocation order so layout decisions stay identical to serial reads.
        """
        if self.budget <= 0 or not moments:
            return
        keys: List[float] = []
        seen: set = set()
        for moment in moments:
            key = self._quantize(moment)
            if key in self._frames or key in seen:
                continue
            seen.add(key)
            keys.append(key)
            if len(keys) >= self.budget:
                break
        if not keys:
            return
        self.budget -= len(keys)

        grabbed: dict[float, Optional[np.ndarray]] = {}
        use_cache = self._read is read_frame_words and _frame_png is _ffmpeg_frame_png and _tesseract_tsv is _DEFAULT_TESSERACT_TSV
        uncached_keys: List[float] = []
        if use_cache:
            sig = _ocr_file_sig(self.video_path)
            for key in keys:
                if sig is not None:
                    hit, cached_val = _ocr_cache_lookup(_ocr_cache_key(sig, self._source_time(key), None))
                    if hit:
                        self._frames[key] = cached_val
                        continue
                uncached_keys.append(key)
        else:
            uncached_keys = list(keys)

        if not uncached_keys:
            return

        if self._read is read_frame_words and _frame_png is _ffmpeg_frame_png:
            try:
                path = Path(self.video_path)
                if path.is_file():
                    source_times = {key: max(0.0, self._source_time(key)) for key in uncached_keys}
                    missing_keys: List[float] = []
                    # Soft reuse of any warm ClipFramePack (when PR #660 is active): zero VideoCapture opens/seeks.
                    lookup_fn = None
                    try:
                        from . import frame_pack as _fp

                        lookup_fn = getattr(_fp, "lookup_cached_frame_at", None)
                    except ImportError:
                        lookup_fn = None
                    for key in uncached_keys:
                        cached_fr = lookup_fn(path, source_times[key]) if lookup_fn is not None else None
                        if cached_fr is not None:
                            grabbed[key] = cached_fr
                        else:
                            missing_keys.append(key)
                    if missing_keys:
                        capture = open_video(path)
                        try:
                            if capture.isOpened():
                                missing_times = {key: source_times[key] for key in missing_keys}
                                frames_at = grab_frames_at(capture, list(missing_times.values()))
                                for key, src_t in missing_times.items():
                                    frame_bgr = frames_at.get(src_t)
                                    if frame_bgr is not None:
                                        grabbed[key] = frame_bgr
                        finally:
                            capture.release()
            except Exception as exc:  # noqa: BLE001 - fall back to self._read per frame
                logger.debug("Batch OpenCV OCR grab failed (%s); falling back per frame", exc)
                grabbed.clear()

        # Frame-diff deduplication: static/near-identical grabbed frames reuse one OCR result.
        unique_keys: List[float] = []
        dup_of: dict[float, float] = {}
        thumbs: List[Tuple[float, np.ndarray]] = []
        for key in uncached_keys:
            frame_bgr = grabbed.get(key)
            thumb = dedup_thumb(frame_bgr) if frame_bgr is not None else None
            if thumb is None:
                unique_keys.append(key)
                continue
            matched_key = next((prev_key for prev_key, prev in thumbs if same_picture(thumb, prev)), None)
            if matched_key is not None:
                dup_of[key] = matched_key
            else:
                thumbs.append((key, thumb))
                unique_keys.append(key)

        def _one(key: float) -> Tuple[float, Optional[List[ScreenWord]]]:
            src_t = self._source_time(key)
            frame_bgr = grabbed.get(key)
            if use_cache:
                return key, read_frame_words_cached(self.video_path, src_t, None, frame_bgr=frame_bgr)
            if frame_bgr is not None:
                return key, read_frame_words_from_image(frame_bgr)
            return key, self._read(self.video_path, src_t)

        workers = min(6, max(1, os.cpu_count() or 4), len(unique_keys))
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for key, words in pool.map(_one, unique_keys):
                    self._frames[key] = words
        else:
            for key in unique_keys:
                _, words = _one(key)
                self._frames[key] = words

        sig = _ocr_file_sig(self.video_path) if use_cache else None
        for dup_key, src_key in dup_of.items():
            words = self._frames.get(src_key)
            self._frames[dup_key] = list(words) if words is not None else None
            if sig is not None and words is not None:
                _ocr_cache_store(_ocr_cache_key(sig, self._source_time(dup_key), None), words)

    def __call__(self, moment: float) -> Optional[List[ScreenWord]]:
        key = self._quantize(moment)
        if key not in self._frames:
            if self.budget <= 0:
                return None
            self.budget -= 1
            src_t = self._source_time(key)
            if self._read is read_frame_words and _frame_png is _ffmpeg_frame_png and _tesseract_tsv is _DEFAULT_TESSERACT_TSV:
                self._frames[key] = read_frame_words_cached(self.video_path, src_t, None)
            else:
                self._frames[key] = self._read(self.video_path, src_t)
        return self._frames[key]


def content_tokens(words: Sequence[ScreenWord]) -> set:
    """The words of a read that identify what is written (three letters or more, lower case)."""
    return {
        token.lower()
        for word in words
        for token in _WORD.findall(word.text)
        if len(token) >= 3
    }


def _same_place(a: ScreenWord, b: ScreenWord) -> bool:
    overlap_x = min(a.right, b.right) - max(a.left, b.left)
    overlap_y = min(a.bottom, b.bottom) - max(a.top, b.top)
    return overlap_x > 0.5 * min(a.right - a.left, b.right - b.left) and overlap_y > 0.5 * min(a.height, b.height)


def text_lines(words: Sequence[ScreenWord]) -> List[List[ScreenWord]]:
    """``words`` grouped into lines, top to bottom, each left to right."""
    lines: List[List[ScreenWord]] = []
    for word in sorted(words, key=lambda w: (w.centre_y, w.left)):
        for line in lines:
            reference = line[0]
            if abs(word.centre_y - reference.centre_y) <= LINE_TOLERANCE * max(word.height, reference.height):
                line.append(word)
                break
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w.left) for line in lines]


def words_outside(words: Sequence[ScreenWord], left: float, right: float) -> List[ScreenWord]:
    """Words a crop keeping columns ``left``-``right`` (0-1) would cut or lose."""
    return [word for word in words if word.left < left or word.right > right]

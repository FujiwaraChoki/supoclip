"""Takes burned-in captions out of a picture letter by letter.

``caption_paint.paint_filter`` blurs the whole box around a line, and on a face or a sharp background that is a smudge as
wide as the line. Here only the letters themselves go, with their outline and shadow: found in every frame by their hard
edges, and filled from the picture right beside each stroke. Where the picture is as busy as the letters the edges run
together, and the patch becomes the soft box it used to be. Words on a plate of their own go with the plate."""

from __future__ import annotations

import subprocess
from functools import cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .caption_paint import PAD_X, PAD_Y, PaintBox
from .common import logger

EDGES = (75.0, 48.0, 48.0)      # of a letter, by brightness and by the two colours
STROKE = 0.28                   # of the line height: edges this close are the two sides of one stroke
SPECK = 0.08                    # ... and what is smaller than this is no letter
AROUND = 0.22                   # ... of outline and shadow
FILLS = (1.6, 0.7, 0.3, 0.12)   # of the line height: how far away the picture comes from that fills a letter, the nearest last
ENOUGH = 3.0                    # a third of the surroundings being picture is enough for the nearer fill
SOFT = 0.04                     # of the line height: the edge of the patch
BUSY = 0.7                      # of the box is letters: all of it goes
ROOM = 0.15                     # line heights around the words in which a piece begins that belongs to them
PLATE_LEVEL = 14.0              # between the letters of a plate all is one colour ...
PLATE_OTHER = 26.0              # ... and around it is another
REACH = 2.5                     # line heights of picture around the boxes that the fill may come from
TIMEOUT = 600
_DILATE_3X3 = np.ones((3, 3), np.uint8)
# One thread each for the crop/overlay decoders and filtergraphs avoids spawning a team per side
# while libx264 keeps its configured worker pool from build_intermediate_video_encode_args.
_DECODE_THREADS = "1"
_FILTER_THREADS = "1"


@cache
def _ellipse(size: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))


def _gaussian_pad(sigma: float) -> int:
    """Half-width (plus margin) of OpenCV's default float32 Gaussian kernel for ``sigma``."""
    return (int(round(sigma * 8.0 + 1.0)) | 1) // 2 + 2


def letters(part: np.ndarray, line: float) -> np.ndarray:
    """Where the letters are in ``part`` (YUV), 0 or 1, with their outline; ``line`` is the height of the text in pixels."""
    soft = cv2.GaussianBlur(part, (0, 0), max(0.8, 0.02 * line)).astype(np.float32)
    edge = np.zeros(part.shape[:2], bool)
    for channel, least in enumerate(EDGES):
        edge |= cv2.magnitude(cv2.Sobel(soft[..., channel], cv2.CV_32F, 1, 0), cv2.Sobel(soft[..., channel], cv2.CV_32F, 0, 1)) > least

    def round_(share: float) -> np.ndarray:
        return _ellipse(max(3, int(share * line)) | 1)

    found = cv2.morphologyEx(edge.astype(np.uint8), cv2.MORPH_CLOSE, round_(STROKE))
    found = cv2.dilate(cv2.morphologyEx(found, cv2.MORPH_OPEN, round_(SPECK)), round_(AROUND))
    # The box has room around the line. A lock of hair that hangs into that is no letter.
    left, above = int((PAD_X - ROOM) * line), int((PAD_Y - ROOM) * line)
    inner = (slice(max(0, above), max(1, len(found) - above)), slice(max(0, left), max(1, found.shape[1] - left)))
    if found[inner].mean() > BUSY:
        return np.ones_like(found)
    count, pieces = cv2.connectedComponents(found)
    keep = np.zeros(count, np.uint8)
    keep[pieces[inner]] = 1
    keep[0] = 0
    return keep[pieces]


def on_a_plate(area: np.ndarray, box: Tuple[int, int, int, int], mask: np.ndarray, line: float) -> bool:
    """Whether the words in ``box`` (x0, y0, x1, y1) stand on a plate: one colour between them, and another around it."""
    x0, y0, x1, y1 = box
    inset = int(0.5 * line)
    inner, free = area[y0 + inset:y1 - inset, x0 + inset:x1 - inset], mask[y0 + inset:y1 - inset, x0 + inset:x1 - inset] == 0
    if inner.size == 0 or free.sum() < 40:
        return False
    between = inner[free].astype(np.float32)
    colour = np.median(between, axis=0)
    out = max(3, int(0.3 * line))
    ring = np.concatenate([piece.reshape(-1, 3) for piece in (area[max(0, y0 - out):y0, x0:x1], area[y1:y1 + out, x0:x1]) if piece.size] or [between])
    return bool(np.percentile(np.abs(between - colour).max(axis=1), 75) <= PLATE_LEVEL and np.abs(np.median(ring.astype(np.float32), axis=0) - colour).max() >= PLATE_OTHER)


class _FillScratch:
    """Reusable flat float32 buffers so per-frame blur/resize calls avoid large mmap page faults."""

    def __init__(self, max_pixels: int = 0) -> None:
        self._cap = 0
        self._f1 = (np.empty(0, np.float32), np.empty(0, np.float32), np.empty(0, np.float32))
        self._f3 = (np.empty(0, np.float32), np.empty(0, np.float32), np.empty(0, np.float32), np.empty(0, np.float32))
        if max_pixels > 0:
            self._ensure(max_pixels)

    def _ensure(self, pixels: int) -> None:
        if pixels > self._cap:
            self._cap = pixels
            self._f1 = tuple(np.empty(pixels, np.float32) for _ in range(3))
            self._f3 = tuple(np.empty(pixels * 3, np.float32) for _ in range(4))

    def f1(self, slot: int, height: int, width: int) -> np.ndarray:
        self._ensure(height * width)
        return self._f1[slot][: height * width].reshape(height, width)

    def f3(self, slot: int, height: int, width: int) -> np.ndarray:
        self._ensure(height * width)
        return self._f3[slot][: height * width * 3].reshape(height, width, 3)

    def clear(self) -> None:
        self._cap = 0
        self._f1 = ()
        self._f3 = ()


def _filled_roi(
    area: np.ndarray, mask: np.ndarray, line: float, scratch: _FillScratch
) -> Tuple[Tuple[int, int, int, int], np.ndarray, np.ndarray]:
    """Filled patch and alpha strictly on the active (``laid > 0``) bounding box, matching the full-area fill within 1/255 on all laid pixels."""
    height, width = mask.shape
    m_rows, m_cols = np.nonzero(mask.any(axis=1))[0], np.nonzero(mask.any(axis=0))[0]
    if m_rows.size == 0 or m_cols.size == 0:
        return (0, 0, 0, 0), np.empty((0, 0, 3), np.uint8), np.empty((0, 0), np.uint8)

    sigma_over = max(0.8, SOFT * line)
    p_over = _gaussian_pad(sigma_over)
    oy0, oy1 = max(0, int(m_rows[0]) - p_over), min(height, int(m_rows[-1]) + 1 + p_over)
    ox0, ox1 = max(0, int(m_cols[0]) - p_over), min(width, int(m_cols[-1]) + 1 + p_over)
    over_sub = cv2.GaussianBlur(
        cv2.dilate(mask[oy0:oy1, ox0:ox1], _DILATE_3X3).astype(np.float32),
        (0, 0),
        sigma_over,
    )
    np.clip(over_sub, 0.0, 1.0, out=over_sub)
    over_sub *= 255.0
    laid_sub = over_sub.astype(np.uint8)

    nz_y, nz_x = np.nonzero(laid_sub.any(axis=1))[0], np.nonzero(laid_sub.any(axis=0))[0]
    if nz_y.size == 0 or nz_x.size == 0:
        return (0, 0, 0, 0), np.empty((0, 0, 3), np.uint8), np.empty((0, 0), np.uint8)
    ly0, ly1 = int(nz_y[0]), int(nz_y[-1]) + 1
    lx0, lx1 = int(nz_x[0]), int(nz_x[-1]) + 1
    my0, my1 = oy0 + ly0, oy0 + ly1
    mx0, mx1 = ox0 + lx0, ox0 + lx1
    ah, aw = my1 - my0, mx1 - mx0

    keep_src = scratch.f1(0, height, width)
    np.subtract(1.0, mask, out=keep_src, dtype=np.float32)
    pic_src = scratch.f3(0, height, width)
    np.copyto(pic_src, area)
    pic_src *= keep_src[..., None]

    up_pic = scratch.f3(1, height, width)
    up_w = scratch.f1(1, height, width)
    out = scratch.f3(2, ah, aw)
    tmp = scratch.f3(3, ah, aw)
    sure = scratch.f1(2, ah, aw)
    first = True

    for share in FILLS:
        # A wide blur of a small copy is the same blur.
        small = max(1, int(share * line / 3))
        size = (max(2, width // small), max(2, height // small))
        sigma = share * line / small
        if size == (width, height):
            pad = _gaussian_pad(sigma)
            py0, py1 = max(0, my0 - pad), min(height, my1 + pad)
            px0, px1 = max(0, mx0 - pad), min(width, mx1 + pad)
            ph, pw = py1 - py0, px1 - px0
            weight_p = scratch.f1(1, ph, pw)
            pic_p = scratch.f3(1, ph, pw)
            cv2.GaussianBlur(keep_src[py0:py1, px0:px1], (0, 0), sigma, dst=weight_p)
            cv2.GaussianBlur(pic_src[py0:py1, px0:px1], (0, 0), sigma, dst=pic_p)
            sy0, sy1, sx0, sx1 = my0 - py0, my1 - py0, mx0 - px0, mx1 - px0
            weight = weight_p[sy0:sy1, sx0:sx1]
            near = pic_p[sy0:sy1, sx0:sx1] / np.maximum(weight, 1e-4)[..., None]
        else:
            keep = cv2.resize(keep_src, size, interpolation=cv2.INTER_AREA)
            picture = cv2.resize(pic_src, size, interpolation=cv2.INTER_AREA)
            weight_s = cv2.GaussianBlur(keep, (0, 0), sigma)
            near_s = cv2.GaussianBlur(picture, (0, 0), sigma) / np.maximum(weight_s, 1e-4)[..., None]
            cv2.resize(near_s, (width, height), dst=up_pic, interpolation=cv2.INTER_LINEAR)
            cv2.resize(weight_s, (width, height), dst=up_w, interpolation=cv2.INTER_LINEAR)
            near = up_pic[my0:my1, mx0:mx1]
            weight = up_w[my0:my1, mx0:mx1]
        if first:
            np.copyto(out, near)
            first = False
        else:
            np.multiply(weight, ENOUGH, out=sure)
            np.clip(sure, 0.0, 1.0, out=sure)
            sure3 = sure[..., None]
            np.multiply(near, sure3, out=tmp)
            np.subtract(1.0, sure3, out=sure3)
            out *= sure3
            out += tmp

    np.clip(out, 0.0, 255.0, out=out)
    return (my0, my1, mx0, mx1), out.astype(np.uint8), laid_sub[ly0:ly1, lx0:lx1]


def filled(area: np.ndarray, mask: np.ndarray, line: float) -> Tuple[np.ndarray, np.ndarray]:
    """``area`` with the picture beside it where ``mask`` is, and how much of that is laid over the original, 0 to 255."""
    height, width = mask.shape
    (my0, my1, mx0, mx1), pic_roi, laid_roi = _filled_roi(area, mask, line, _FillScratch(height * width))
    picture = np.zeros((height, width, 3), np.uint8)
    laid = np.zeros((height, width), np.uint8)
    if my1 > my0 and mx1 > mx0:
        picture[my0:my1, mx0:mx1] = pic_roi
        laid[my0:my1, mx0:mx1] = laid_roi
    return picture, laid


def _steady(video_path: Path) -> Optional[str]:
    """The frame rate of a video whose frames can be counted, or None."""
    done = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate,avg_frame_rate,pix_fmt,start_time",
                           "-of", "default=nw=1", str(video_path)], capture_output=True, text=True, timeout=60, check=True).stdout
    told: Dict[str, str] = dict(row.split("=", 1) for row in done.splitlines() if "=" in row)

    def rate(text: str) -> float:
        over, _, under = text.partition("/")
        return float(over) / float(under or 1)

    try:
        steady = abs(rate(told["r_frame_rate"]) / rate(told["avg_frame_rate"]) - 1) < 0.002 and abs(float(told.get("start_time") or 0)) < 0.005
    except (KeyError, ValueError, ZeroDivisionError):
        return None
    return told["r_frame_rate"] if steady and told.get("pix_fmt") in ("yuv420p", "yuvj420p", "yuv444p", "yuv422p") else None


def paint_letters(video_path: Path, boxes: Sequence[PaintBox], width: int, height: int, target: Path) -> bool:
    """Writes ``video_path`` to ``target`` without the words in ``boxes``. False when it cannot be done this way."""
    from .ffmpeg import build_intermediate_video_encode_args

    rate = _steady(video_path)
    if rate is None or not boxes:
        return False
    line = float(np.median([box.line for box in boxes])) * height
    if line < 8:
        return False
    reach = REACH * line
    left, right = (int(v) // 2 * 2 for v in (max(0, min(b.x0 for b in boxes) * width - reach), min(width, max(b.x1 for b in boxes) * width + reach)))
    top, bottom = (int(v) // 2 * 2 for v in (max(0, min(b.y0 for b in boxes) * height - reach), min(height, max(b.y1 for b in boxes) * height + reach)))
    wide, tall = right - left, bottom - top
    if wide < 16 or tall < 16:
        return False
    over, _, under = rate.partition("/")
    fps = float(over) / float(under or 1)
    # Brightness and colours as they are in the file: no matrix, no range, nothing that could shift them.
    reader = subprocess.Popen([
        "ffmpeg", "-v", "error", "-nostdin", "-threads", _DECODE_THREADS, "-i", str(video_path),
        "-map", "0:v:0", "-filter_threads", _FILTER_THREADS,
        "-vf", f"crop={wide}:{tall}:{left}:{top}",
        "-pix_fmt", "yuv444p", "-fps_mode", "passthrough", "-f", "rawvideo", "-",
    ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    writer = subprocess.Popen([
        "ffmpeg", "-v", "error", "-y", "-nostdin", "-threads", _DECODE_THREADS, "-i", str(video_path),
        "-threads", _DECODE_THREADS, "-f", "rawvideo", "-pix_fmt", "yuva444p", "-s", f"{wide}x{tall}",
        "-r", rate, "-i", "-", "-filter_threads", _FILTER_THREADS, "-filter_complex_threads", _FILTER_THREADS,
        "-filter_complex", f"[0:v][1:v]overlay={left}:{top}:eof_action=pass:format=auto,format=yuv420p[painted]",
        "-map", "[painted]", "-map", "0:a?", *build_intermediate_video_encode_args(), "-c:a", "copy", str(target),
    ], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = wide * tall * 3
    plates: Dict[PaintBox, bool] = {}
    nothing = np.zeros((4, tall, wide), np.uint8)
    nothing_view = memoryview(nothing)
    patch = np.zeros((4, tall, wide), np.uint8)
    patch_view = memoryview(patch)
    dirty: Optional[Tuple[int, int, int, int]] = None
    scratch = _FillScratch(wide * tall)
    last_box_end = max(b.end for b in boxes)

    def read() -> Optional[np.ndarray]:
        raw = reader.stdout.read(size)
        if len(raw) != size:
            return None
        planes = np.frombuffer(raw, np.uint8).reshape(3, tall, wide)
        return cv2.merge((planes[0], planes[1], planes[2]))

    def mask_of(frame: np.ndarray, number: int) -> Optional[np.ndarray]:
        found = None
        for box in boxes:
            if not box.start - 0.5 / fps <= number / fps <= box.end + 0.5 / fps:
                continue
            x0, x1 = max(0, int(box.x0 * width) - left), min(wide, int(np.ceil(box.x1 * width)) - left)
            y0, y1 = max(0, int(box.y0 * height) - top), min(tall, int(np.ceil(box.y1 * height)) - top)
            if x1 - x0 < 4 or y1 - y0 < 4:
                continue
            found = np.zeros((tall, wide), np.uint8) if found is None else found
            part = letters(np.ascontiguousarray(frame[y0:y1, x0:x1]), box.line * height)
            if box not in plates and part.any():
                whole = np.zeros((tall, wide), np.uint8)
                whole[y0:y1, x0:x1] = part
                plates[box] = box.whole or on_a_plate(frame, (x0, y0, x1, y1), whole, box.line * height)
            found[y0:y1, x0:x1] |= np.ones_like(part) if plates.get(box) else part
        return found

    stopped_early = False
    try:
        waiting: List[Tuple[np.ndarray, Optional[np.ndarray]]] = []
        before: Optional[np.ndarray] = None
        number = 0

        def write(frame: np.ndarray, masks: Sequence[Optional[np.ndarray]]) -> None:
            nonlocal dirty
            there = [mask for mask in masks if mask is not None]
            if not there or masks[1] is None:
                writer.stdin.write(nothing_view)
                return
            # A letter that flies in or fades is found in one frame and missed in the next.
            mask = np.maximum.reduce(there)
            if not mask.any():
                writer.stdin.write(nothing_view)
                return
            rows, columns = np.nonzero(mask.any(axis=1))[0], np.nonzero(mask.any(axis=0))[0]
            y0, y1, x0, x1 = max(0, rows[0] - int(reach)), rows[-1] + int(reach), max(0, columns[0] - int(reach)), columns[-1] + int(reach)
            (my0, my1, mx0, mx1), pic_roi, laid_roi = _filled_roi(frame[y0:y1, x0:x1], mask[y0:y1, x0:x1], line, scratch)
            if dirty is not None:
                dy0, dy1, dx0, dx1 = dirty
                patch[:, dy0:dy1, dx0:dx1] = 0
            if my1 > my0 and mx1 > mx0:
                py0, py1, px0, px1 = y0 + my0, y0 + my1, x0 + mx0, x0 + mx1
                patch[0, py0:py1, px0:px1], patch[1, py0:py1, px0:px1], patch[2, py0:py1, px0:px1] = cv2.split(pic_roi)
                patch[3, py0:py1, px0:px1] = laid_roi
                dirty = (py0, py1, px0, px1)
                writer.stdin.write(patch_view)
            else:
                dirty = None
                writer.stdin.write(nothing_view)

        while True:
            if number > 0 and number / fps > last_box_end + 0.5 / fps:
                # Past the final box no more overlay pixels can be non-zero; overlay's eof_action=pass handles the tail.
                frame = None
                stopped_early = True
            else:
                frame = read()
            if frame is not None:
                waiting.append((frame, mask_of(frame, number)))
                number += 1
            if len(waiting) == 2 or (frame is None and waiting):
                now, mask = waiting.pop(0)
                write(now, (before, mask, waiting[0][1] if waiting else None))
                before = mask
            if frame is None and not waiting:
                break
        if stopped_early:
            # One trailing blank frame keeps the last painted patch active when video PTS lands slightly past the nominal frame grid.
            writer.stdin.write(nothing_view)
        writer.stdin.close()
        # Release per-frame buffers before waiting on the tail encode so concurrent jobs do not hold them.
        scratch.clear()
        nothing_view.release()
        patch_view.release()
        del write, patch, nothing, before, waiting
        if stopped_early and reader.poll() is None:
            reader.stdout.close()
            reader.terminate()
            try:
                reader.wait(timeout=5)
            except subprocess.TimeoutExpired:
                reader.kill()
                reader.wait()
        good = writer.wait(timeout=TIMEOUT) == 0 and (stopped_early or reader.wait(timeout=30) == 0) and number > 0 and target.exists()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        logger.warning("letter_paint_failed error=%s", type(exc).__name__)
        good = False
    finally:
        for process in (reader, writer):
            if process.poll() is None:
                process.kill()
                process.wait()
        if not reader.stdout.closed:
            reader.stdout.close()
    if not good:
        target.unlink(missing_ok=True)
        return False
    logger.info("Burned-in words taken out letter by letter: %d lines, %d frames, %d on plates", len(boxes), number, sum(plates.values()))
    return True

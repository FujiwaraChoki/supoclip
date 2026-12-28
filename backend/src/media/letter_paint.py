"""Takes burned-in captions out of a picture letter by letter.

``caption_paint.paint_filter`` blurs the whole box around a line, and on a face or a sharp background that is a smudge as
wide as the line. Here only the letters themselves go, with their outline and shadow: found in every frame by their hard
edges, and filled from the picture right beside each stroke. Where the picture is as busy as the letters the edges run
together, and the patch becomes the soft box it used to be. Words on a plate of their own go with the plate."""

from __future__ import annotations

import subprocess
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


def letters(part: np.ndarray, line: float) -> np.ndarray:
    """Where the letters are in ``part`` (YUV), 0 or 1, with their outline; ``line`` is the height of the text in pixels."""
    soft = cv2.GaussianBlur(part, (0, 0), max(0.8, 0.02 * line)).astype(np.float32)
    edge = np.zeros(part.shape[:2], bool)
    for channel, least in enumerate(EDGES):
        edge |= cv2.magnitude(cv2.Sobel(soft[..., channel], cv2.CV_32F, 1, 0), cv2.Sobel(soft[..., channel], cv2.CV_32F, 0, 1)) > least

    def round_(share: float) -> np.ndarray:
        size = max(3, int(share * line)) | 1
        return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))

    found = cv2.morphologyEx(edge.astype(np.uint8), cv2.MORPH_CLOSE, round_(STROKE))
    found = cv2.dilate(cv2.morphologyEx(found, cv2.MORPH_OPEN, round_(SPECK)), round_(AROUND))
    # The box has room around the line. A lock of hair that hangs into that is no letter.
    left, above = int((PAD_X - ROOM) * line), int((PAD_Y - ROOM) * line)
    inside = found[max(0, above):max(1, len(found) - above), max(0, left):max(1, found.shape[1] - left)]
    if inside.mean() > BUSY:
        return np.ones_like(found)
    _, pieces = cv2.connectedComponents(found)
    kept = np.unique(pieces[max(0, above):max(1, len(found) - above), max(0, left):max(1, found.shape[1] - left)])
    return np.isin(pieces, kept[kept > 0]).astype(np.uint8)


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


def filled(area: np.ndarray, mask: np.ndarray, line: float) -> Tuple[np.ndarray, np.ndarray]:
    """``area`` with the picture beside it where ``mask`` is, and how much of that is laid over the original, 0 to 255."""
    height, width = mask.shape
    out: Optional[np.ndarray] = None
    for share in FILLS:
        # A wide blur of a small copy is the same blur.
        small = max(1, int(share * line / 3))
        size = (max(2, width // small), max(2, height // small))
        keep = cv2.resize(1.0 - mask.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        picture = cv2.resize(area.astype(np.float32) * (1.0 - mask[..., None].astype(np.float32)), size, interpolation=cv2.INTER_AREA)
        sigma = share * line / small
        weight = cv2.GaussianBlur(keep, (0, 0), sigma)
        near = cv2.GaussianBlur(picture, (0, 0), sigma) / np.maximum(weight, 1e-4)[..., None]
        near, weight = (cv2.resize(x, (width, height), interpolation=cv2.INTER_LINEAR) for x in (near, weight))
        if out is None:
            out = near
        else:
            sure = np.clip(weight * ENOUGH, 0, 1)[..., None]
            out = out * (1 - sure) + near * sure
    over = cv2.GaussianBlur(cv2.dilate(mask, np.ones((3, 3), np.uint8)).astype(np.float32), (0, 0), max(0.8, SOFT * line))
    return np.clip(out, 0, 255).astype(np.uint8), (np.clip(over, 0, 1) * 255).astype(np.uint8)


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
    reader = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-i", str(video_path), "-map", "0:v:0", "-vf", f"crop={wide}:{tall}:{left}:{top}",
                               "-pix_fmt", "yuv444p", "-fps_mode", "passthrough", "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    writer = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(video_path), "-f", "rawvideo", "-pix_fmt", "yuva444p", "-s", f"{wide}x{tall}",
                               "-r", rate, "-i", "-", "-filter_complex", f"[0:v][1:v]overlay={left}:{top}:eof_action=pass:format=auto,format=yuv420p[painted]",
                               "-map", "[painted]", "-map", "0:a?", *build_intermediate_video_encode_args(), "-c:a", "copy", str(target)],
                              stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = wide * tall * 3
    plates: Dict[PaintBox, bool] = {}
    nothing = np.zeros((4, tall, wide), np.uint8)

    def read() -> Optional[np.ndarray]:
        raw = reader.stdout.read(size)
        return np.frombuffer(raw, np.uint8).reshape(3, tall, wide).transpose(1, 2, 0) if len(raw) == size else None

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

    try:
        waiting: List[Tuple[np.ndarray, Optional[np.ndarray]]] = []
        before: Optional[np.ndarray] = None
        number = 0

        def write(frame: np.ndarray, masks: Sequence[Optional[np.ndarray]]) -> None:
            there = [mask for mask in masks if mask is not None]
            if not there or masks[1] is None:
                writer.stdin.write(nothing.tobytes())
                return
            # A letter that flies in or fades is found in one frame and missed in the next.
            mask = np.maximum.reduce(there)
            if not mask.any():
                writer.stdin.write(nothing.tobytes())
                return
            rows, columns = np.nonzero(mask.any(axis=1))[0], np.nonzero(mask.any(axis=0))[0]
            y0, y1, x0, x1 = max(0, rows[0] - int(reach)), rows[-1] + int(reach), max(0, columns[0] - int(reach)), columns[-1] + int(reach)
            picture, laid = filled(frame[y0:y1, x0:x1], mask[y0:y1, x0:x1], line)
            patch = nothing.copy()
            patch[:3, y0:y1, x0:x1], patch[3, y0:y1, x0:x1] = picture.transpose(2, 0, 1), laid
            writer.stdin.write(patch.tobytes())

        while True:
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
        writer.stdin.close()
        good = writer.wait(timeout=TIMEOUT) == 0 and reader.wait(timeout=30) == 0 and number > 0 and target.exists()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        logger.warning("letter_paint_failed error=%s", type(exc).__name__)
        good = False
    finally:
        for process in (reader, writer):
            if process.poll() is None:
                process.kill()
                process.wait()
        reader.stdout.close()
    if not good:
        target.unlink(missing_ok=True)
        return False
    logger.info("Burned-in words taken out letter by letter: %d lines, %d frames, %d on plates", len(boxes), number, sum(plates.values()))
    return True

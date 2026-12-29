"""Black bars baked into a source are not picture.

A 2.39:1 film look inside a 16:9 file carries black bars at the top and bottom of every frame. Planned
as picture, they shrink a fitted frame to a quarter of the screen, come back as black bands in a
full-height crop and as a stripe between stacked panels, and they darken the blurred fill.

The bars are measured once per clip and the layout is planned on the picture between them. The plan
starts with the crop that removes them, so it still applies to the uncropped source cut: the clip
studio replays it unchanged.
"""

from __future__ import annotations

import re
import subprocess
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..edit_fx import env as fx_env
from . import keyframes
from .capture import key_picture, open_video
from .common import logger
from .ffmpeg import (
    build_analysis_range_args,
    build_intermediate_video_encode_args,
    ffprobe_duration,
    run_ffmpeg_command,
)

PROBE_FRAMES = 10
# A pixel is black at or below this (0-255); a row is black when all of its pixels are. Bars are
# true black (0-3 after decoding, a little more with compression noise). The dark background of a
# code editor or a dark-mode page is 15-30 and is picture.
BLACK_ROW_MAX = 10
# A row belongs to a bar when it is black in this share of the frames that show a picture at all ...
BAR_ROW_SUPPORT = 0.8
# ... and in nearly all of the rest holds no more than a line of text: at most this share of its
# pixels is lit (a subtitle written into the bar), in this share of the frames. A shot of the same
# video without bars fills those rows with picture and keeps them.
BAR_TEXT_MAX_LIT = 0.45
BAR_TEXT_SUPPORT = 0.95
# A channel logo or watermark sits in a bar for the whole clip: the same pixels, lit at the same
# level (within this, 0-255) in this share of the frames, over at most this share of a row. Those
# pixels count as black. Anything that moves or changes there is picture: a speaker's head in front
# of a black stage lights as little of a row as a logo does, and it is what the clip is about.
BAR_LOGO_MAX_LIT = 0.25
BAR_LOGO_STEADY = 16
BAR_LOGO_SUPPORT = 0.9
# A bar ends where the picture begins: in the first rows of picture next to it (this share of the
# height) at least this share of the pixels is lit, in this share of the frames. Black that fades
# into the picture is the dark of the scene itself (a stage, a night sky). Left in, it does not show.
BAR_EDGE_ROWS_FRAC = 0.03
BAR_EDGE_MIN_LIT = 0.5
BAR_EDGE_SUPPORT = 0.5
# Bars of the same height (within this share of the frame) are one letterbox: the edge of one is
# enough for both.
BAR_TWIN_FRAC = 0.015
# Frames darker than this on average say nothing about bars (a fade, a night shot).
DARK_FRAME_MEAN = 14.0
# A bar is at least this share of the height; smaller strips are encoder padding or a soft edge.
MIN_BAR_FRAC = 0.04
# The bars together are at least this share, and leave at least half of the frame as picture.
MIN_BARS_FRAC = 0.08
MIN_PICTURE_FRAC = 0.5
# Removing the bars makes every crop tighter (a full-height crop of a shorter picture is narrower).
# The largest faces of the clip stay at most this share of the height the layout is planned on: a
# close-up keeps as much of its bars as that takes, a wide shot loses them all.
MAX_FACE_FRAC = 0.45
FACE_PROBE_W = 640
# A face box ends a little outside the face; this share of its height may lie in a bar.
FACE_IN_BAR_MIN = 0.15


def static_marks(frames: np.ndarray) -> np.ndarray:
    """(h, w) mask of what never changes on black: a channel logo or watermark.

    A pixel of a mark is lit at one level in nearly every frame, and a mark takes a small part of
    a row. The mask reaches one pixel further: the soft edge of a mark flickers around black.
    """
    median = np.median(frames, axis=0)
    steady = (frames > BLACK_ROW_MAX) & (np.abs(frames.astype(np.int16) - median) <= BAR_LOGO_STEADY)
    mark = steady.mean(axis=0) >= BAR_LOGO_SUPPORT
    mark &= (mark.mean(axis=1) <= BAR_LOGO_MAX_LIT)[:, None]
    return cv2.dilate(mark.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)


def _picture_meets_bar(lit_share: np.ndarray, rows: slice) -> bool:
    """Whether the picture next to a bar reaches across the frame in ``rows``, in enough frames."""
    edge = lit_share[:, rows]
    return bool(edge.size) and float((edge.max(axis=1) >= BAR_EDGE_MIN_LIT).mean()) >= BAR_EDGE_SUPPORT


def bars_from_frames(frames: np.ndarray) -> Optional[Tuple[float, float]]:
    """(top, bottom) bar heights as fractions of the frame height, from grey frames (n, h, w), or None.

    A bar row is black in most frames, apart from a logo that never changes and a line of text now
    and then. The source's own subtitles written into a bar go with it (the clip gets its own
    captions), and so does a watermark; a shot without bars in the same clip keeps its picture, and
    with it the bars of the other shots. A bar ends on the edge of the picture; the dark background
    of a scene, with or without a person in front of it, is not a bar.
    """
    if frames.ndim != 3 or len(frames) < 3:
        return None
    lit = frames[frames.reshape(len(frames), -1).mean(axis=1) > DARK_FRAME_MEAN]
    if len(lit) < 3:
        return None
    height = lit.shape[1]
    picture = lit > BLACK_ROW_MAX
    beside_marks = picture & ~static_marks(lit)
    mostly_black = (~beside_marks.any(axis=2)).mean(axis=0) >= BAR_ROW_SUPPORT
    text_at_most = (beside_marks.mean(axis=2) <= BAR_TEXT_MAX_LIT).mean(axis=0) >= BAR_TEXT_SUPPORT
    black = mostly_black & text_at_most
    top = 0
    while top < height and black[top]:
        top += 1
    bottom = 0
    while bottom < height - top and black[height - 1 - bottom]:
        bottom += 1
    top_frac = top / height if top / height >= MIN_BAR_FRAC else 0.0
    bottom_frac = bottom / height if bottom / height >= MIN_BAR_FRAC else 0.0
    if top_frac + bottom_frac < MIN_BARS_FRAC or 1.0 - top_frac - bottom_frac < MIN_PICTURE_FRAC:
        return None
    lit_share = picture.mean(axis=2)
    edge_rows = max(2, int(round(height * BAR_EDGE_ROWS_FRAC)))
    top_edge = bool(top_frac) and _picture_meets_bar(lit_share, slice(top, top + edge_rows))
    bottom_edge = bool(bottom_frac) and _picture_meets_bar(
        lit_share, slice(height - bottom - edge_rows, height - bottom))
    if top_frac and bottom_frac and abs(top_frac - bottom_frac) <= BAR_TWIN_FRAC:
        top_edge = bottom_edge = top_edge or bottom_edge
    elif fx_env.aim_enabled() and bottom_edge and not top_edge and top_frac > bottom_frac:
        top_frac, top_edge = bottom_frac, True          # the dark of the hall begins right under the upper bar: it is as tall as the lower one
    elif fx_env.aim_enabled() and top_edge and not bottom_edge and bottom_frac > top_frac:
        bottom_frac, bottom_edge = top_frac, True
    top_frac = top_frac if top_edge else 0.0
    bottom_frac = bottom_frac if bottom_edge else 0.0
    if top_frac + bottom_frac < MIN_BARS_FRAC:
        return None
    return top_frac, bottom_frac


FLAT_MOST = 24                   # grey level: a band of one flat grey up to here is a bar as well, though it is not black ...
FLAT_VARIES = 3                  # ... when nothing in it, in any frame, is farther from that grey
TWINS = 0.03                     # of the height that the bars of one letterbox differ at most
TWIN_LIT = (0.9, 0.3)            # of the rows beside one of them is lit, and at least so much beside the other: a dark gown, but no dark stage


def _letterboxed(frames: np.ndarray, top: float, bottom: float) -> bool:
    """Whether bars of one height meet a picture that reaches from side to side, above and below. Then no face stands in them:
    the detector guesses the rest of one that the edge cuts off."""
    if not top or not bottom or abs(top - bottom) > TWINS:
        return False
    height = frames.shape[1]
    lit = (frames[frames.reshape(len(frames), -1).mean(axis=1) > DARK_FRAME_MEAN] > FLAT_MOST).mean(axis=2)
    first, last, rows = round(top * height), height - round(bottom * height), max(2, round(height * BAR_EDGE_ROWS_FRAC))
    if not len(lit):
        return False
    more, less = sorted((float(np.percentile(edge.max(axis=1), 100 * (1 - BAR_ROW_SUPPORT))) for edge in (lit[:, first:first + rows], lit[:, last - rows:last])), reverse=True)
    return more >= TWIN_LIT[0] and less >= TWIN_LIT[1]


def flat_bars(frames: np.ndarray) -> Optional[Tuple[float, float]]:
    """(top, bottom) of a letterbox in a very dark grey instead of black, the same in every frame, or None."""
    if frames.ndim != 3 or len(frames) < 3:
        return None
    height = frames.shape[1]
    level = float(np.median(np.concatenate([frames[:, :2], frames[:, -2:]], axis=1)))
    if level > FLAT_MOST:
        return None
    flat = (np.abs(frames.astype(np.int16) - level) <= FLAT_VARIES).all(axis=(0, 2))
    top, bottom = (height if rows.all() else int(np.argmin(rows)) for rows in (flat, flat[::-1]))
    bars = top / height, bottom / height
    if min(bars) < MIN_BAR_FRAC or 1 - sum(bars) < MIN_PICTURE_FRAC or not _letterboxed(frames, *bars):
        return None
    return bars


THIN_BLACK = 6                   # grey level that no pixel of a thin border passes
THIN_LEAST = 0.008               # of the height
THIN_FRAMES = 0.2                # of the frames that have it


def thin_border(frames: np.ndarray) -> Optional[Tuple[float, float]]:
    """(top, bottom) of a border too thin for a letterbox: rows of pure black that end on a lit picture. One camera of
    several is enough: the other shots do not miss so few rows."""
    lit = frames[frames.reshape(len(frames), -1).mean(axis=1) > DARK_FRAME_MEAN] if frames.ndim == 3 and len(frames) else frames
    if len(lit) < 3:
        return None
    height = lit.shape[1]
    dark = lit.max(axis=2) <= THIN_BLACK
    share = (lit > BLACK_ROW_MAX).mean(axis=2)

    def rows(dark: np.ndarray, share: np.ndarray) -> float:
        counts = np.where(dark.all(axis=1), height, np.argmin(dark, axis=1))
        thin = [int(count) for count, row in zip(counts, share)
                if max(1, THIN_LEAST * height) <= count < MIN_BARS_FRAC * height and row[count:count + 3].max() >= BAR_EDGE_MIN_LIT]
        return float(np.median(thin)) / height if len(thin) >= THIN_FRAMES * len(lit) else 0.0

    top, bottom = rows(dark, share), rows(dark[:, ::-1], share[:, ::-1])
    return (top, bottom) if top or bottom else None


def probe_frames(
    input_path: Path,
    duration: float,
    probe_h: int,
    *,
    clip_start: float = 0.0,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    count: int = PROBE_FRAMES,
) -> np.ndarray:
    """A few small colour frames (n, h, w, 3) spread over the clip, fetched via one VideoCapture seek pass."""
    from .source_captions import _clip_moment_to_source_time

    def _source_time(moment: float) -> float:
        if keep_ranges and len(keep_ranges) >= 2:
            return _clip_moment_to_source_time(
                moment, keep_ranges=keep_ranges, output_offsets=output_offsets
            )
        return clip_start + moment

    frames: List[np.ndarray] = []
    capture = open_video(input_path)
    try:
        if capture.isOpened():
            for index in range(count):
                at = _source_time(duration * (index + 0.5) / count)
                capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, at) * 1000.0)
                ok, frame = capture.read()
                if ok and frame is not None and frame.size > 0:
                    resized = cv2.resize(frame, (FACE_PROBE_W, probe_h), interpolation=cv2.INTER_AREA)
                    frames.append(resized)
    finally:
        capture.release()
    if len(frames) >= 3:
        return np.stack(frames)

    # Fallback to ffmpeg seeks when OpenCV cannot decode the container.
    size = FACE_PROBE_W * probe_h * 3
    frames = []
    for index in range(count):
        at = _source_time(duration * (index + 0.5) / count)
        try:
            result = subprocess.run(
                ["ffmpeg", "-v", "error", "-an", "-sn", "-threads", "2", "-ss", f"{at:.3f}", "-i", str(input_path), "-frames:v", "1",
                 "-vf", f"scale={FACE_PROBE_W}:{probe_h}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
                capture_output=True, timeout=60,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0 and len(result.stdout) >= size:
            frames.append(np.frombuffer(result.stdout[:size], dtype=np.uint8).reshape(probe_h, FACE_PROBE_W, 3))
    return np.stack(frames) if frames else np.empty((0, probe_h, FACE_PROBE_W, 3), dtype=np.uint8)


_DEFAULT_PROBE_FRAMES = probe_frames


def face_rows(frames: np.ndarray) -> List[List[Tuple[float, float]]]:
    """Per frame, the (top, bottom) rows of every face found, as shares of the frame height."""
    from .face_detection import open_yunet_detector

    if not len(frames):
        return []
    detector = open_yunet_detector()
    if detector is None:
        return []
    found: List[List[Tuple[float, float]]] = []
    for frame in frames:
        try:
            faces = detector.detect(np.ascontiguousarray(frame))
        except Exception:  # noqa: BLE001 - no faces known for this frame
            continue
        found.append([
            (float(face[1]) / frame.shape[0], (float(face[1]) + float(face[3])) / frame.shape[0]) for face in faces
        ])
    return found


def largest_face_height(frames: np.ndarray, faces: Optional[List[List[Tuple[float, float]]]] = None) -> float:
    """Height of the clip's large faces as a share of the frame height (0 without faces).

    The 90th percentile of the largest face per frame: one stray detection does not decide, the
    close-ups of the clip do. ``faces`` are the ``face_rows`` of the frames when already known.
    """
    if faces is None:
        faces = face_rows(frames)
    heights = [max(bottom - top for top, bottom in frame) for frame in faces if frame]
    return float(np.percentile(heights, 90)) if heights else 0.0


def bars_without_faces(
    top: int, bottom: int, height: int, faces: List[List[Tuple[float, float]]]
) -> Tuple[int, int]:
    """The bars that hold no face. Nobody stands in a black bar: where a face reaches into the rows
    measured as one (by more than ``FACE_IN_BAR_MIN`` of its height), they are picture and stay."""
    for frame in faces:
        for face_top, face_bottom in frame:
            reach = FACE_IN_BAR_MIN * (face_bottom - face_top)
            if face_top * height + reach * height < top:
                top = 0
            if face_bottom * height - reach * height > height - bottom:
                bottom = 0
    return top, bottom


def bars_that_keep_faces_whole(top: int, bottom: int, height: int, face_frac: float) -> Optional[Tuple[int, int]]:
    """How much of the bars to remove so the clip's large faces stay at most ``MAX_FACE_FRAC`` of the
    planned height. ``face_frac`` is their height as a share of the full frame. None when what is left
    to remove is not worth a crop."""
    picture = height - top - bottom
    wanted = min(float(height), face_frac * height / MAX_FACE_FRAC)
    if wanted > picture and top + bottom > 0:
        keep = wanted - picture
        share = keep / (top + bottom)
        top = int(top * (1 - share) // 2 * 2)
        bottom = int(bottom * (1 - share) // 2 * 2)
    if top + bottom < MIN_BARS_FRAC * height / 2:
        return None
    return top, bottom


# A news channel's bar: a band low in the picture that stands still while everything above it changes.
# Its headline and its colours fill the row; the pictures behind it come and go.
TICKER_FRAMES = 32
TICKER_STEADY = 18               # grey levels a pixel of the bar may move
TICKER_SUPPORT = 0.8             # share of the frames in which it does not move more
TICKER_ROW = 0.5                 # share of a row that stands still, for a row of the bar
TICKER_PICTURE_MOST = 0.15       # ... and at most, on average, of a row above it
TICKER_FROM = 0.68               # share of the height where a bar can begin
TICKER_HEIGHT = (0.06, 0.3)      # of the bar and what is left of the picture under it
TICKER_THIRD = 0.3               # share of each third of its width that stands still: a game's hotbar is narrower
TICKER_BLACK = 24                # grey level below which an area is empty, such as beside the last tile of a video call
THIRD_LINE = 0.45                # of the width: a headline that wide which never moves ...
THIRD_ROW = 0.85                 # ... on rows of which so much stands still ...
THIRD_PICTURE = 0.9              # ... under a picture that does move, though it is one studio, seen from one camera
TICKER_FACE_AIMED = 0.95         # the same where a large face gets a wider window
TICKER_FACE_MOST = 0.62          # of the picture that is left: a face as large as that keeps the whole frame


def _bgr_to_grey(frames: np.ndarray) -> np.ndarray:
    """Exact uint8 channel mean without allocating a float64 copy of the probe stack."""
    if frames.dtype == np.uint8 and frames.ndim == 4 and frames.shape[3] == 3:
        return (frames.sum(axis=3, dtype=np.uint16) // 3).astype(np.uint8)
    return frames.mean(axis=3).astype(np.uint8)


def _steady_rows(frames: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-pixel median, steady pixel mask, and steady share per row."""
    median = np.median(frames, axis=0)
    steady = (np.abs(frames.astype(np.int16) - median) <= TICKER_STEADY).mean(axis=0) >= TICKER_SUPPORT
    return median, steady, steady.mean(axis=1)


def _ticker_from_steady(median: np.ndarray, steady: np.ndarray, rows: np.ndarray) -> Optional[float]:
    height = len(rows)
    first = int(height * TICKER_FROM)
    if float(rows[int(height * 0.05):int(height * 0.6)].mean()) > TICKER_PICTURE_MOST:
        return None
    still = np.nonzero(rows[first:] >= TICKER_ROW)[0]
    if len(still) < TICKER_HEIGHT[0] * height * 0.6:
        return None
    top = first + int(still[0])
    band = rows[top:first + int(still[-1]) + 1]
    if len(band) < TICKER_HEIGHT[0] * height or float((band >= TICKER_ROW * 0.6).mean()) < 0.7:
        return None
    bar = np.s_[top:first + int(still[-1]) + 1]
    if any(float(part.mean()) < TICKER_THIRD for part in np.array_split(steady[bar], 3, axis=1)):
        return None
    if float((median[bar][steady[bar]] < TICKER_BLACK).mean()) > 0.5:
        return None
    share = (height - top) / height
    return share if share <= TICKER_HEIGHT[1] else None


def ticker_from_frames(frames: np.ndarray) -> Optional[float]:
    """Share of the height to cut at the bottom for a bar that stands there all the time, from grey frames, or None."""
    if frames.ndim != 3 or len(frames) < 12:
        return None
    # The median of a changing picture is a grey nobody showed; of a bar it is the bar.
    return _ticker_from_steady(*_steady_rows(frames))


def _headline_min_y(rows: np.ndarray) -> Optional[float]:
    """Lowest row fraction where ``headline_bar`` can begin given per-row steadiness, or None if impossible."""
    height = len(rows)
    if height <= 0 or float(rows[int(height * 0.05):int(height * 0.6)].mean()) > THIRD_PICTURE:
        return None
    start, end = int(TICKER_FROM * height), int(height * 0.97)
    if end <= start:
        return None
    steady = rows[start:end] >= THIRD_ROW
    suffix_hits = np.cumsum(steady[::-1], dtype=np.int64)[::-1]
    suffix_lens = np.arange(end - start, 0, -1, dtype=np.float64)
    valid = np.nonzero(suffix_hits / suffix_lens >= 0.9)[0]
    if not len(valid):
        return None
    return max(TICKER_FROM, (start + int(valid[0])) / height)


def _headline_bar_from_rows(rows: np.ndarray, lines: Sequence[Sequence[Sequence[float]]]) -> Optional[float]:
    height = len(rows)
    if float(rows[int(height * 0.05):int(height * 0.6)].mean()) > THIRD_PICTURE:
        return None
    wide = [line for shown in lines for line in shown if line[2] - line[0] >= THIRD_LINE and line[1] >= TICKER_FROM]
    wide = [line for line in wide if sum(any(_same_place(line, other) for other in shown) for shown in lines) >= TICKER_SUPPORT * len(lines)]
    if not wide:
        return None
    top = int(min(line[1] for line in wide) * height)
    if float((rows[top:int(height * 0.97)] >= THIRD_ROW).mean()) < 0.9:
        return None
    while top > TICKER_FROM * height and rows[top - 1] >= THIRD_ROW:
        top -= 1
    share = (height - top) / height
    return share if share <= SUBTITLE_MOST else None


def headline_bar(frames: np.ndarray, lines: Sequence[Sequence[Sequence[float]]]) -> Optional[float]:
    """``ticker_from_frames`` for a bar under somebody who sits in one studio all the time, where most of the picture
    stands still as well: a headline across the frame gives it away. ``lines`` are the text lines of each grey frame."""
    if frames.ndim != 3 or len(frames) < 12:
        return None
    _, _, rows = _steady_rows(frames)
    return _headline_bar_from_rows(rows, lines)


def _ticker(pack: Any, height: int, *, colour: Optional[np.ndarray] = None) -> int:
    """Rows of a news bar to cut at the bottom, in source pixels (even). 0 without one."""
    if colour is None:
        colour = pack.sample_uniform_bgr(TICKER_FRAMES)
    grey = _bgr_to_grey(colour)
    share: Optional[float] = None
    if grey.ndim == 3 and len(grey) >= 12:
        median, steady, rows = _steady_rows(grey)
        share = _ticker_from_steady(median, steady, rows)
        if share is None and fx_env.aim_enabled():
            min_y = _headline_min_y(rows)
            if min_y is not None:
                lines = _text_lines(colour, headline=True, min_y=min_y)
                if lines:
                    share = _headline_bar_from_rows(rows, lines)
    if share is None:
        return 0
    # Where the shots are aimed, a large face gets a wider window instead of a cut one.
    if largest_face_height(colour, face_rows(colour)) > (TICKER_FACE_AIMED if fx_env.aim_enabled() else TICKER_FACE_MOST) * (1 - share):
        return 0
    # Its upper edge is soft, or slanted.
    return int((share + 0.008) * height // 2 * 2)


# Subtitles that belong to the video, low in the picture. Painted over they leave a smear across a phone; without
# their strip the picture is a little closer, and the clip's own captions are the only ones.
SUBTITLE_FROM = 0.7              # share of the height below which their lines stand
SUBTITLE_LINE = (0.028, 0.12)    # height of one
SUBTITLE_SHARE = 0.6             # of the frames show one
SUBTITLE_CENTRED = 0.07          # of the width that the middle of a line may be off
SUBTITLE_ONLY = 0.85             # share of the lines down there that have to be centred: a table's are not
SUBTITLE_VARIES = 0.05           # how much their widths differ: a label is always as wide
SUBTITLE_STILL = (0.012, 0.4, 0.8)       # a line within this much of the same place in this share of the frames is a sign, a
                                 # logo. In the middle it takes more frames: a subtitle can stay up for ten seconds
SUBTITLE_MOST = 0.32             # of the height that may go
SUBTITLE_FACES = 0.2             # of the frames in which a face needs the rows, for them to stay
SUBTITLE_CROP_LEAST = 300        # pixels an upright crop of what is left has at least


def _same_place(one: Sequence[float], other: Sequence[float]) -> bool:
    return all(abs(a - b) <= SUBTITLE_STILL[0] for a, b in zip(one[:4], other[:4]))


def _blocks(lines: Sequence[Sequence[float]]) -> List[List[Sequence[float]]]:
    """Lines that stand directly under each other."""
    blocks: List[List[Sequence[float]]] = []
    for line in sorted(lines, key=lambda one: one[1]):
        last = blocks[-1][-1] if blocks else None
        if last and line[1] - last[3] < 0.6 * (line[3] - line[1]) and min(line[2], last[2]) > max(line[0], last[0]):
            blocks[-1].append(line)
        else:
            blocks.append([line])
    return blocks


def _low_line(line: Sequence[float]) -> bool:
    return ((line[1] + line[3]) / 2 >= SUBTITLE_FROM
            and SUBTITLE_LINE[0] <= line[3] - line[1] <= SUBTITLE_LINE[1])


def subtitles_from_lines(frames: Sequence[Sequence[Sequence[float]]]) -> Optional[float]:
    """Share of the height to cut at the bottom for subtitles, from the text lines of each frame (fractions), or None."""
    low = [[line for line in lines if _low_line(line)] for lines in frames]
    # A channel's logo or the plate on a desk stands among the subtitles and never moves.
    still = [line for lines in low for line in lines
             if sum(any(_same_place(line, other) for other in others) for others in low)
             >= SUBTITLE_STILL[2 if abs((line[0] + line[2]) / 2 - 0.5) <= SUBTITLE_CENTRED else 1] * len(low)]
    low = [[line for line in lines if not any(_same_place(line, other) for other in still)] for lines in low]
    # The second line of one can begin where the first does: what stands in the middle is both together.
    found = [block for lines in low for block in _blocks(lines)]
    middle = [block for block in found if abs((min(x[0] for x in block) + max(x[2] for x in block)) / 2 - 0.5) <= SUBTITLE_CENTRED]
    centred = [line for block in middle for line in block]
    if len(frames) < 12 or not centred or len(centred) < SUBTITLE_ONLY * sum(map(len, found)):
        return None
    if sum(any(line in centred for line in lines) for lines in low) < SUBTITLE_SHARE * len(frames):
        return None
    if float(np.std([line[2] - line[0] for line in centred])) < SUBTITLE_VARIES:
        return None
    share = 1.0 - float(np.percentile([line[1] for line in centred], 5)) + 0.012
    return share if share <= SUBTITLE_MOST else None


def faces_need_rows(faces: Sequence[Sequence[Tuple[float, float]]], share: float) -> bool:
    """Whether cutting ``share`` of the height at the bottom takes a piece of a face, or leaves one too large. In a few
    frames only it is a mistake of the detector, such as a face seen in a drawing."""
    def needs(top: float, bottom: float) -> bool:
        return bottom - top > TICKER_FACE_MOST * (1 - share) or bottom - (1 - share) > FACE_IN_BAR_MIN * (bottom - top)

    return sum(any(needs(*face) for face in frame) for frame in faces) >= SUBTITLE_FACES * max(1, len(faces))


def _possible_headline(line: Sequence[float], min_y: float = TICKER_FROM) -> bool:
    # The headline itself may first appear later. Count even a shorter line
    # that could match it under _same_place, allowing slack on both edges.
    margin = SUBTITLE_STILL[0] + 1e-9
    return line[1] >= min_y - margin and line[2] - line[0] >= THIRD_LINE - 2 * margin


def _possible_subtitle_frame(lines: Sequence[Sequence[float]]) -> bool:
    """Whether ``lines`` can form any centred block in ``subtitles_from_lines``."""
    low = [line for line in lines if _low_line(line)]
    return (
        bool(low)
        and min(line[0] for line in low) <= 0.5 + SUBTITLE_CENTRED
        and max(line[2] for line in low) >= 0.5 - SUBTITLE_CENTRED
    )


def _text_lines(colour: np.ndarray, *, headline: bool = False, min_y: float = TICKER_FROM) -> List[List[Sequence[float]]]:
    """Read until even a line on every remaining frame could no longer make a bar."""
    from .caption_paint import detect_text_in_frame, join_pieces

    total = len(colour)
    required = (TICKER_SUPPORT if headline else SUBTITLE_SHARE) * total
    max_support = total
    found: List[List[Sequence[float]]] = []
    cand_frames: List[List[Sequence[float]]] = []
    span = 2.0 * SUBTITLE_STILL[0] + 1e-9
    for frame in colour:
        lines = join_pieces(detect_text_in_frame(frame), frame.shape[1] / frame.shape[0])
        found.append(lines)
        if headline:
            cands = [line for line in lines if _possible_headline(line, min_y)]
            if not cands:
                max_support -= 1
                if max_support < required:
                    return []
            else:
                cand_frames.append(cands)
            rem = total - len(found)
            if rem < required:
                # Any headline H matching >= required frames must match >= (required - rem) seen frames.
                # By the triangle inequality, all lines matching H lie within 2 * SUBTITLE_STILL[0] of each other.
                need_seen = required - rem
                best_seen = 0
                for frame_cands in cand_frames:
                    for ref in frame_cands:
                        hits = sum(
                            1 for other_cands in cand_frames
                            if any(all(abs(a - b) <= span for a, b in zip(ref[:4], other[:4])) for other in other_cands)
                        )
                        if hits > best_seen:
                            best_seen = hits
                            if best_seen >= need_seen:
                                break
                    if best_seen >= need_seen:
                        break
                if best_seen < need_seen:
                    return []
        else:
            if not _possible_subtitle_frame(lines):
                max_support -= 1
                if max_support < required:
                    return []
    return found


def _subtitles(pack: Any, height: int, known: float = 0.0, *, colour: Optional[np.ndarray] = None) -> int:
    """Rows to cut at the bottom for the video's own subtitles, in source pixels (even). 0 without any. ``known`` is the
    share of the height they stand on where they have been read already."""
    if colour is None:
        colour = pack.sample_uniform_bgr(TICKER_FRAMES)
    lines = _text_lines(colour)
    share = subtitles_from_lines(lines) or known or None
    if lines:
        logger.info("Subtitle strip: %s of the height, text in %d of %d frames", share and round(share, 3), sum(map(bool, lines)), len(lines))
    if share is None or height * (1 - share) * 9 / 16 < SUBTITLE_CROP_LEAST:
        return 0
    if faces_need_rows(face_rows(colour), share):
        logger.info("Subtitles stay: faces need the rows they stand on")
        return 0
    return int(share * height // 2 * 2)


RECORDING_FRAMES = 24            # looks at a whole recording
SCAN_SECONDS = 360               # longer recordings rarely have few enough keyframes for just 24 looks
RECORDING_SAME = 0.5             # of them end on the same rows, above and below
CLIP_SAME = 0.7                  # of the looks at the clip are black there
IN_BAR_MOST = 0.02               # of the pixels in a bar of the recording are lit in a clip that has the same bar
_recording_lock = threading.Lock()


def _recording_frames(path: Path, duration: float, probe_h: int) -> np.ndarray:
    """``probe_frames`` of a whole recording: the key frame of each part of it, a tenth of the work, or the frame in the middle of one without."""
    reach, size = duration / RECORDING_FRAMES / 2, FACE_PROBE_W * probe_h * 3
    times = [duration * (index + 0.5) / RECORDING_FRAMES for index in range(RECORDING_FRAMES)]
    batch = {}
    if fx_env.fleece_job() and 0 < duration <= SCAN_SECONDS:
        batch = keyframes.read(path, times, reach, FACE_PROBE_W, bgr_height=probe_h)
    frames, film = [], None
    try:
        for at in times:
            found = batch.get(at)
            if at not in batch:
                found = key_picture(path, at, reach, ["-vf", f"scale={FACE_PROBE_W}:{probe_h}:flags=area", "-pix_fmt", "bgr24", "-f", "rawvideo"])
            if found is not None and len(found[1]) == size:
                frames.append(np.frombuffer(found[1], np.uint8).reshape(probe_h, FACE_PROBE_W, 3))
                continue
            film = film or open_video(path)
            film.set(cv2.CAP_PROP_POS_MSEC, at * 1000.0)
            ok, frame = film.read()
            if ok and frame is not None and frame.size > 0:
                frames.append(cv2.resize(frame, (FACE_PROBE_W, probe_h), interpolation=cv2.INTER_AREA))
    finally:
        if film is not None:
            film.release()
    return np.stack(frames) if frames else np.empty((0, probe_h, FACE_PROBE_W, 3), dtype=np.uint8)


@lru_cache(maxsize=8)
def _bars_of_recording(path: Path, changed: float, width: int, height: int) -> Optional[Tuple[float, float]]:
    """The letterbox of a whole recording, as shares of the height. A film keeps its bars from the first minute to the last."""
    frames = _recording_frames(path, ffprobe_duration(path), max(2, int(round(height * FACE_PROBE_W / width / 2)) * 2))
    if len(frames) < RECORDING_FRAMES / 2:
        return None
    grey = frames.mean(axis=3).astype(np.uint8)
    bars = bars_from_frames(grey)
    if not bars or abs(bars[0] - bars[1]) > TWINS:
        return None
    # The picture begins and ends on the very same rows again and again, in dark scenes and light ones.
    lit = (grey > BLACK_ROW_MAX).mean(axis=2) > IN_BAR_MOST
    ends = [(int(np.argmax(rows)), int(np.argmax(rows[::-1]))) for rows in lit if rows.any()]
    same = [all(abs(end / grey.shape[1] - bar) <= BAR_TWIN_FRAC for end, bar in zip(pair, bars)) for pair in ends]
    return bars if sum(same) >= RECORDING_SAME * len(frames) else None


def _bars_as_everywhere(grey: np.ndarray, recording: Path, width: int, height: int) -> Optional[Tuple[Tuple[float, float], np.ndarray]]:
    """The recording's letterbox, where this clip is black there as well, and in which of the looks: in a dark scene nobody sees where its picture ends."""
    if grey.ndim == 3 and len(grey):
        rows, cols = grey.shape[1], grey.shape[2]
        min_bar = int(MIN_BAR_FRAC * rows)
        max_bar_rows = int((1.0 - MIN_PICTURE_FRAC) * rows) + 1
        if min_bar > 0 and cols > 0:
            # Every valid recording letterbox covers at least the outer MIN_BAR_FRAC rows at top and bottom
            # and at most (1 - MIN_PICTURE_FRAC) of the frame in total; skip probing the recording when the
            # clip's own outer edges are already too lit to reach CLIP_SAME.
            outer_lit = (
                (grey[:, :min_bar] > BLACK_ROW_MAX).sum(axis=(1, 2))
                + (grey[:, rows - min_bar:] > BLACK_ROW_MAX).sum(axis=(1, 2))
            )
            if float((outer_lit <= IN_BAR_MOST * max_bar_rows * cols).mean()) < CLIP_SAME:
                return None
    try:
        # One at a time: the clips of a recording begin together, and all but the first find the answer there.
        with _recording_lock:
            bars = _bars_of_recording(recording, recording.stat().st_mtime, width, height)
    except Exception as exc:  # noqa: BLE001 - then only the clip itself is asked
        logger.warning("recording_bars_failed error=%s", type(exc).__name__)
        return None
    if not bars:
        return None
    rows = grey.shape[1]
    top, bottom = int(bars[0] * rows), int(bars[1] * rows)
    held = np.concatenate([grey[:, :top], grey[:, rows - bottom:]], axis=1) > BLACK_ROW_MAX
    black = held.mean(axis=(1, 2)) <= IN_BAR_MOST
    return (bars, black) if float(black.mean()) >= CLIP_SAME else None      # a shot or two may be taller than the rest of the film


def detect_letterbox(
    input_path: Path,
    width: int,
    height: int,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    captions_below: float = 0.0,
    recording: Optional[Path] = None,
) -> Optional[Tuple[int, int]]:
    """(top, bottom) rows of black bar, of a news channel's bar, or of subtitles, to remove, in source pixels (even), or
    None. ``captions_below``: the share of the height at the bottom on which the video's own captions were read.
    ``recording``: the whole video the clip comes from."""
    if width < 16 or height < 16:
        return None
    duration = float(clip_duration) if clip_duration is not None else ffprobe_duration(input_path)
    if duration <= 0:
        return None
    probe_h = max(2, int(round(height * FACE_PROBE_W / width / 2)) * 2)
    colour: Optional[np.ndarray] = None
    pack: Any = None
    ticker_colour: Optional[np.ndarray] = None
    if probe_frames is _DEFAULT_PROBE_FRAMES and Path(input_path).is_file():
        from .frame_pack import get_clip_frame_pack

        pack = get_clip_frame_pack(
            input_path,
            clip_start=clip_start,
            clip_duration=clip_duration if not (keep_ranges and len(keep_ranges) >= 2) else None,
            keep_ranges=keep_ranges,
            output_offsets=output_offsets,
            create=True,
        )
        if pack is not None and pack.count >= 3:
            colour = pack.sample_uniform_bgr(PROBE_FRAMES)
            if fx_env.aim_enabled():
                ticker_colour = pack.sample_uniform_bgr(TICKER_FRAMES)
                bar = _ticker(pack, height, colour=ticker_colour)
            else:
                bar = 0
            if bar:
                logger.info("News bar at the bottom: %d px", bar)
                return 0, bar
    if colour is None:
        probe_kwargs: dict = {}
        if keep_ranges and len(keep_ranges) >= 2:
            probe_kwargs["keep_ranges"] = keep_ranges
            if output_offsets is not None:
                probe_kwargs["output_offsets"] = output_offsets
        elif clip_start:
            probe_kwargs["clip_start"] = clip_start
        colour = probe_frames(input_path, duration, probe_h, **probe_kwargs)
    if not len(colour):
        return None
    grey = _bgr_to_grey(colour)
    bars = bars_from_frames(grey) or (flat_bars(grey) if fx_env.aim_enabled() else None)
    sure = _bars_as_everywhere(grey, Path(recording), width, height) if recording is not None else None
    if sure and (bars is None or abs(bars[0] - bars[1]) > TWINS):
        bars = sure[0]
    if bars is None and not fx_env.aim_enabled():
        return None
    if bars is None:
        if pack is None:
            logger.warning("No frames to look for subtitles in (%.1f s)", duration)
        try:
            strip = _subtitles(pack, height, captions_below, colour=ticker_colour) if pack is not None and pack.count >= 3 else 0
        except Exception as exc:  # noqa: BLE001 - then they are painted out
            logger.warning("subtitle_strip_failed error=%s", type(exc).__name__)
            return None
        if strip:
            logger.info("Subtitles at the bottom: %d px", strip)
        # One probe row of margin: the edge is soft after scaling.
        thin = thin_border(grey) if fx_env.aim_enabled() else None
        above, below = (int((part + 1 / grey.shape[1]) * height // 2 * 2) if part else 0 for part in thin or (0.0, 0.0))
        return (above, max(strip, below)) if strip or above or below else None
    # One probe row of margin into the picture: the bar's edge is soft after scaling.
    actual_h = max(1, int(colour.shape[1]))
    margin = height / actual_h
    top = int((bars[0] * height + margin) // 2 * 2) if bars[0] else 0
    bottom = int((bars[1] * height + margin) // 2 * 2) if bars[1] else 0
    if height - top - bottom < 16:
        return None
    faces = face_rows(colour)
    if sure and abs(sum(bars) - sum(sure[0])) <= TWINS:
        # Nobody stands in the bars of a film. The detector guesses the rest of a head that the edge cuts off; only a shot without bars has one there.
        faces = [[] if black else found for found, black in zip(faces, sure[1])]
    if not (fx_env.aim_enabled() and _letterboxed(grey, *bars)):
        top, bottom = bars_without_faces(top, bottom, height, faces)
    elif largest_face_height(colour, faces) <= TICKER_FACE_AIMED * (1 - sum(bars)):
        return top, bottom          # a large face gets a wider window, and not a piece of the bars
    return bars_that_keep_faces_whole(top, bottom, height, largest_face_height(colour, faces))


def cropped_copy(
    input_path: Path,
    destination: Path,
    width: int,
    height: int,
    top: int,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> bool:
    """The clip without its bars, for the layout analysis. Audio is not needed there."""
    crop_vf = f"crop={width}:{height}:0:{top}"
    if keep_ranges and len(keep_ranges) >= 2:
        in_args, flt_args = build_analysis_range_args(
            input_path, keep_ranges, crop_vf, output_offsets
        )
        cmd = [
            "ffmpeg", "-y", *in_args, "-an", *flt_args,
            *build_intermediate_video_encode_args(),
            str(destination),
        ]
    elif clip_duration is not None:
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{max(0.0, clip_start):.3f}",
            "-t", f"{clip_duration:.3f}",
            "-i", str(input_path), "-an", "-vf", crop_vf,
            *build_intermediate_video_encode_args(),
            str(destination),
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-i", str(input_path), "-an", "-vf", crop_vf,
            *build_intermediate_video_encode_args(),
            str(destination),
        ]
    result = run_ffmpeg_command(cmd)
    return result.returncode == 0 and destination.exists()


_INPUT = re.compile(r"\[0:v\]")


def plan_on_picture(video_filter: str, mode: str, width: int, height: int, top: int) -> str:
    """``video_filter`` (planned on the picture between the bars) as a plan for the whole frame.

    A simple chain gets the crop in front. A graph reads its input through ``[0:v]``; every such
    read is pointed at the cropped picture instead.
    """
    crop = f"crop={width}:{height}:0:{top}"
    if mode != "complex":
        return f"{crop},{video_filter}"
    reads = len(_INPUT.findall(video_filter))
    if reads == 0:
        logger.warning("Layout graph does not read [0:v]; keeping the letterbox bars")
        return video_filter
    if reads == 1:
        return f"[0:v]{crop}[lbx0];" + _INPUT.sub("[lbx0]", video_filter)
    labels: List[str] = [f"[lbx{index}]" for index in range(reads)]
    counter = iter(labels)
    return f"[0:v]{crop},split={reads}{''.join(labels)};" + _INPUT.sub(lambda _m: next(counter), video_filter)

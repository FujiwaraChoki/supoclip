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
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np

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
    top_frac = top_frac if top_edge else 0.0
    bottom_frac = bottom_frac if bottom_edge else 0.0
    if top_frac + bottom_frac < MIN_BARS_FRAC:
        return None
    return top_frac, bottom_frac


def probe_frames(
    input_path: Path,
    duration: float,
    probe_h: int,
    *,
    clip_start: float = 0.0,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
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
    capture = cv2.VideoCapture(str(input_path))
    try:
        if capture.isOpened():
            for index in range(PROBE_FRAMES):
                at = _source_time(duration * (index + 0.5) / PROBE_FRAMES)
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
    for index in range(PROBE_FRAMES):
        at = _source_time(duration * (index + 0.5) / PROBE_FRAMES)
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


def detect_letterbox(
    input_path: Path,
    width: int,
    height: int,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> Optional[Tuple[int, int]]:
    """(top, bottom) rows of black bar to remove from the clip, in source pixels (even), or None."""
    if width < 16 or height < 16:
        return None
    duration = float(clip_duration) if clip_duration is not None else ffprobe_duration(input_path)
    if duration <= 0:
        return None
    probe_h = max(2, int(round(height * FACE_PROBE_W / width / 2)) * 2)
    colour: Optional[np.ndarray] = None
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
    grey = colour.mean(axis=3).astype(np.uint8)
    bars = bars_from_frames(grey)
    if bars is None:
        return None
    # One probe row of margin into the picture: the bar's edge is soft after scaling.
    actual_h = max(1, int(colour.shape[1]))
    margin = height / actual_h
    top = int((bars[0] * height + margin) // 2 * 2) if bars[0] else 0
    bottom = int((bars[1] * height + margin) // 2 * 2) if bars[1] else 0
    if height - top - bottom < 16:
        return None
    faces = face_rows(colour)
    top, bottom = bars_without_faces(top, bottom, height, faces)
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

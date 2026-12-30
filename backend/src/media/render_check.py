"""Looks at a finished 9:16 clip before it is delivered, repairs a render that is plainly wrong once, and keeps a clip
that stays wrong from carrying a very high score.

This is for the standard engine. A clip with Fleece's graphics has its own last look (``media.final_look``) and never
comes here (``wanted``). Everything is local: about two dozen small frames of the finished file and of the same moments
of the source, the bundled face detector and the framing report of the render. No model is asked.

What counts as wrong is always relative to the source or to the layout the render was told to draw, so a dark scene, a
video without a camera, a masked streamer or a podcast is never held against a clip:

- ``webcam_missing``: a bordered camera inset (or the camera a layout made a panel for) shows a face in the source, and
  the clip shows none at the same moments. ``webcam_cut``: it shows that face cut by the edge of the picture or panel.
- ``duplicate_panels``: two stacked panels show the same part of the source, or the "camera" above a game is a second
  piece of the game.
- ``tiny_picture``: a fitted shot whose own black bars leave a small picture in the middle of the blur.
- ``text_over_face``: captions lie across eyes, nose or mouth for most of the time somebody is seen, although another
  row was free.

``render_checked`` draws a clip, looks, and draws it at most once more with the fault designed out. The second take is
kept only when fewer faults are left. Nothing here fails a render: when a look or a repair cannot be made, the clip
that was drawn is delivered.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..clip_source_map import _read_payload, clip_source_map_path
from ..edit_fx import env as fx_env
from . import gaming_layout as gl
from .ffmpeg import clip_thumbnail_path, rendered_ranges_duration, round_to_even
from .framing_report import foreground

logger = logging.getLogger(__name__)

SAMPLES = 24
MOST_FPS, LEAST_SECONDS = 3.0, 4.0
SOURCE_WIDTH = 960                  # what ``gaming_layout`` measures camera borders on
CLIP_SIZE = (432, 768)
READ_SECONDS = 60
CANVAS = (1080, 1920)

Row = Sequence[float]               # x, y, w, h, score, then eyes, nose and mouth corners as x, y pairs
Box = Tuple[float, float, float, float]

# Camera
LEAST_SEEN = 6                      # samples with the face in the source, or nothing is said about it
MISSING_SHARE, CUT_SHARE = 0.7, 0.5
EDGE = 0.012                        # of the picture: a feature this close to its edge was cut there
HOST_FACE, HOST_SHARE = 1.5, 0.3    # a face this much wider than the inset's, this often: the inset is not the subject
# Panels
SAME_PART = 0.6                     # of the smaller crop
SAME_LOOK, SAME_SHARE = 0.6, 0.6
FALSE_CAMERA_FACES = 0.15
FALSE_CAMERA_MOTION, FALSE_CAMERA_LEVELS = 0.8, 14.0
# Small picture
TINY_AREA, TINY_SHARE = 0.2, 0.5
BAR_LEVEL, BAR_STEP, PICTURE_LEVEL = 28.0, 20.0, 45.0
WHOLE_CLIP = 0.8
ASKED_FOR = frozenset({"explicit_fit", "gallery"})
# Text
INK = 60                            # grey levels between the clip and its picture without text
OTHER_PICTURE = 0.3                 # this much of it differs: a cutaway or an effect, not text
TITLE_SECONDS = 4.3                 # the hook title has its own check (``clip_checks``)
FACE_WIDTH, FACE_COVERED, COVERED_SHARE = 0.15, 0.3, 0.5
CAPTION_ROWS = (0.80, 0.76, 0.84, 0.72, 0.68, 0.64, 0.60, 0.56)
ROW_HALF, ROW_FREE = 0.05, 0.1

# The highest score a clip with one fault left, and with several, can have. The task page colours 60 and 80.
ONE_FAULT, MORE_FAULTS = 55, 40
SCORES = ("hook_score", "engagement_score", "value_score", "shareability_score")
TOTAL = "virality_score"


def enabled() -> bool:
    """``RENDER_CHECK=off`` is the operator's brake: clips are delivered as they were drawn."""
    return os.getenv("RENDER_CHECK", "on").strip().lower() != "off"


def wanted(report: Optional[Mapping[str, Any]]) -> bool:
    layout = (report or {}).get("vertical_layout") or {}
    return (enabled() and not fx_env.fleece_job() and bool(layout.get("video_filter"))
            and (layout.get("framing") or {}).get("output_format") in ("vertical", "vertical_split"))


# --------------------------------------------------------------------------- frames


@dataclass
class Look:
    """The same moments of the finished clip and of its source."""
    times: List[float]
    clip: np.ndarray
    source: np.ndarray
    size: Tuple[int, int]           # of the source, in pixels
    duration: float
    faces_there: List[List[Row]] = field(default_factory=list)

    @property
    def scale(self) -> float:
        return self.size[0] / self.source.shape[2]

    def within(self, start: float, end: float) -> List[int]:
        return [i for i, t in enumerate(self.times) if start <= t < end]


def _read(command: Sequence[str], width: int, height: int) -> np.ndarray:
    done = subprocess.run(command, capture_output=True, timeout=READ_SECONDS)
    if done.returncode:
        raise RuntimeError("could not read frames")
    size = width * height * 3
    count = len(done.stdout) // size
    return np.frombuffer(done.stdout[:count * size], np.uint8).reshape(count, height, width, 3)


def _slice(keep_ranges: Sequence[Tuple[float, float]], output_offsets: Optional[Sequence[float]], duration: float) -> Dict[str, Any]:
    if len(keep_ranges) == 1:
        return {"clip_start": keep_ranges[0][0], "clip_duration": duration}
    return {"keep_ranges": list(keep_ranges), "output_offsets": list(output_offsets) if output_offsets is not None else None}


def faces_in(frames: np.ndarray) -> List[List[Row]]:
    """The faces of each frame with their features. Raises where there is no detector: then nothing can be said."""
    from .face_detection import open_yunet_detector

    detector = open_yunet_detector()
    if detector is None:
        raise RuntimeError("no face detector")
    return [list(detector.detect(frame, landmarks=True)) for frame in frames]


def take_look(clip: Path, video: Path, keep_ranges: Sequence[Tuple[float, float]], output_offsets: Optional[Sequence[float]],
              layout: Mapping[str, Any]) -> Optional[Look]:
    if output_offsets is not None and len(output_offsets) == len(keep_ranges):
        duration = float(output_offsets[-1]) + keep_ranges[-1][1] - keep_ranges[-1][0]
    else:
        duration = rendered_ranges_duration(list(keep_ranges))
    if duration < LEAST_SECONDS:
        return None
    fps = min(MOST_FPS, SAMPLES / duration)
    width, height = int(layout["width"]), int(layout["height"])
    small = round_to_even(min(SOURCE_WIDTH, width))
    tall = round_to_even(max(2, round(small * height / width)))
    source = _read(gl._window_decode_command(video, f"fps={fps:.5f},scale={small}:{tall}", "bgr24",
                                             **_slice(keep_ranges, output_offsets, duration)), small, tall)
    finished = _read(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-skip_loop_filter", "all", "-i", str(clip), "-an", "-sn",
                      "-vf", f"fps={fps:.5f},scale={CLIP_SIZE[0]}:{CLIP_SIZE[1]}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], *CLIP_SIZE)
    count = min(len(source), len(finished))
    if count < LEAST_SEEN:
        return None
    return Look([i / fps for i in range(count)], finished[:count], source[:count], (width, height), duration)


# --------------------------------------------------------------------------- the four faults


@dataclass
class Fault:
    name: str
    layout: Optional[Dict[str, Any]] = None     # the layout that does not have it
    caption_y: Optional[float] = None


def _part(frame: np.ndarray, panel: Sequence[float], canvas: Tuple[int, int] = CANVAS) -> np.ndarray:
    height, width = frame.shape[:2]
    x, y, w, h = (panel[0] * width / canvas[0], panel[1] * height / canvas[1], panel[2] * width / canvas[0], panel[3] * height / canvas[1])
    return frame[int(round(y)):int(round(y + h)), int(round(x)):int(round(x + w))]


def _is_cut(face: Row, width: int, height: int, panel: bool) -> bool:
    points = list(zip(face[5:15:2], face[6:15:2]))
    dx, dy = max(1.0, EDGE * width), max(1.0, EDGE * height)
    return any(x <= dx or x >= width - 1 - dx or panel and (y <= dy or y >= height - 1 - dy) for x, y in points)


def _shown(faces: Sequence[Row], width: int, height: int, panel: bool) -> str:
    if not faces:
        return "missing"
    return "cut" if _is_cut(max(faces, key=lambda face: face[2] * face[3]), width, height, panel) else "whole"


def _camera_fault(shown: Sequence[str]) -> Optional[str]:
    if len(shown) < LEAST_SEEN:
        return None
    missing, cut = shown.count("missing") / len(shown), shown.count("cut") / len(shown)
    if missing >= MISSING_SHARE:
        return "webcam_missing"
    return "webcam_cut" if cut >= CUT_SHARE or missing + cut >= MISSING_SHARE else None


def _centre_in(face: Row, rect: Sequence[float], slack: float = 0.0) -> bool:
    x, y = face[0] + face[2] / 2, face[1] + face[3] / 2
    dx, dy = slack * rect[2], slack * rect[3]
    return rect[0] - dx <= x <= rect[0] + rect[2] + dx and rect[1] - dy <= y <= rect[1] + rect[3] + dy


def _corner_camera(evidence: gl.FrameEvidence, box: Box, boxes: Sequence[Sequence[Box]]) -> Optional[gl.Rect]:
    """A keyed-out streamer in the corner of a screen recording has no camera border.

    Require a small moving face in nearly every sample, surrounded by persistent screen
    detail. A logo, a passing face and an ordinary speaker do not qualify.
    """
    h, w = evidence.shape
    x, y, fw, fh = box
    cx, cy = (x + fw / 2) / w, (y + fh / 2) / h
    if (min(cx, 1 - cx) > 0.18 or min(cy, 1 - cy) > 0.25 or not 0.03 <= fw / w <= 0.10
            or not gl.is_alive(evidence, box)):
        return None
    present = sum(any(0.6 * fw <= other[2] <= 1.5 * fw and _centre_in(other, box, 0.6)
                      for other in faces) for faces in boxes)
    if (present < 0.85 * len(boxes) or np.mean(evidence.persist >= gl.HUD_PERSISTENCE) < 0.05):
        return None
    return gl.virtual_camera_rect(box, w, h)


def _inset(look: Look, near: Optional[Sequence[float]] = None) -> Optional[Tuple[gl.Rect, Box, List[int]]]:
    """The camera inset of the source: its rectangle and usual face (source pixels), and the samples it is seen in.

    Its borders or a persistent keyed-out head are visible while the picture around it moves. A person on a stage, a guest in a wide shot or a
    portrait on a wall has no such rectangle in a moving picture."""
    height, width = look.source.shape[1:3]
    boxes = [[tuple(face[:4]) for face in faces] for faces in look.faces_there]
    tracks = [track for track in gl.fixed_face_tracks(boxes, width, height) if track.presence >= gl.FACECAM_MIN_PRESENCE]
    if near is not None:
        tracks = [track for track in tracks if _centre_in(track.box, near, 0.25)]
    if not tracks:
        return None
    box = tracks[0].box
    evidence = gl.measure_frames(look.source, look.times)
    rect = gl.find_facecam_rect(evidence, box)
    keyed = rect is None and near is None and gl.gaming_layout_mode() == "auto"
    if keyed:
        rect = _corner_camera(evidence, box, boxes)
    if rect is None or rect.w < gl.FACECAM_MIN_WIDTH * width or rect.area > gl.FACECAM_MAX_AREA * width * height:
        return None
    around = np.ones((height, width), bool)
    around[rect.y:rect.y2, rect.x:rect.x2] = False
    # Maps and menus move little. Only a live head over persistent screen details
    # qualifies for the lower motion threshold.
    if float(evidence.change[around].mean()) < gl.PATIENT_OUTSIDE_CHANGE * (0.5 if keyed else 1):
        return None
    # The border itself is not wanted in the picture.
    s, trim = look.scale, gl.FACECAM_INSET
    whole = gl.Rect(*(int(round(v * s)) for v in (rect.x + trim, rect.y + trim, rect.w - 2 * trim, rect.h - 2 * trim)))
    seen = list(tracks[0].samples)
    if keyed:
        # A head that shifts sideways can form two tracks in the same corner.
        seen = [i for i, faces in enumerate(boxes) if any(_centre_in(face, box, 0.6) for face in faces)]
    return whole, tuple(v * s for v in box), seen


def _with_camera(look: Look, camera: gl.Rect, face: Box) -> Optional[Dict[str, Any]]:
    """The camera above the picture, drawn by the layout that streams have. None where the operator has it switched off."""
    if gl.gaming_layout_mode() != "auto":
        return None
    profile = gl.GamingProfile(*look.size, is_gaming=True, reason="render_check", facecam=camera, face=face)
    return gl.build_gaming_layout(profile, look.duration)


def _cover(look: Look, centre: float) -> Dict[str, Any]:
    """One full-height crop around ``centre`` (source pixels)."""
    width, height = look.size
    crop_w = gl.clamp_even(round(height * CANVAS[0] / CANVAS[1]), 2, width)
    x = gl.clamp_even(int(round(centre - crop_w / 2)), 0, width - crop_w)
    tall = round_to_even(height)
    return {"kind": "crop", "mode": "complex", "caption_y": None,
            "video_filter": f"[0:v]crop={crop_w}:{tall}:{x}:0,scale={CANVAS[0]}:{CANVAS[1]}:flags=lanczos,setsar=1[vout]",
            "foregrounds": [foreground(0, look.duration, "cover", "render_check", CANVAS[1], [x, 0, crop_w, tall])]}


def camera_fault(look: Look, layout: Mapping[str, Any]) -> Optional[Fault]:
    height, width = look.clip.shape[1:3]
    rows = [row for row in layout["framing"].get("shots") or [] if row.get("facecam") and row.get("facecam_panel")]
    if rows:
        shown = []
        for row in rows:
            rect = [v / look.scale for v in row["facecam"]]
            seen = [i for i in look.within(row["start"], row["end"]) if any(_centre_in(face, rect, 0.25) for face in look.faces_there[i])]
            panels = [_part(look.clip[i], row["facecam_panel"]) for i in seen]
            shown += [_shown(faces, panel.shape[1], panel.shape[0], True) for faces, panel in zip(faces_in(panels) if panels else [], panels)]
        name = _camera_fault(shown)
        if name is None:
            return None
        found = _inset(look, [v / look.scale for v in rows[0]["facecam"]]) if len({tuple(row["facecam"]) for row in rows}) == 1 else None
        whole = not (layout["framing"].get("gaming") or {}).get("fallback_ranges")
        return Fault(name, _with_camera(look, found[0], found[1]) if found and whole else None)
    found = _inset(look)
    if found is None:
        return None
    camera, face, seen = found
    hosts = sum(any(other[2] * look.scale >= HOST_FACE * face[2] for other in look.faces_there[i]) for i in range(len(look.times)))
    if hosts >= HOST_SHARE * len(look.times):
        return None
    name = _camera_fault([_shown(faces, width, height, False) for faces in faces_in(look.clip[seen])])
    return Fault(name, _with_camera(look, camera, face)) if name else None


def _overlap(a: Sequence[float], b: Sequence[float]) -> Optional[Tuple[float, float, float, float]]:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) < SAME_PART * min(a[2] * a[3], b[2] * b[3]):
        return None
    return x0, y0, x1 - x0, y1 - y0


def _alike(frame: np.ndarray, shared: Sequence[float], crops: Sequence[Sequence[float]], panels: Sequence[Sequence[float]]) -> float:
    """How alike the two panels show the part of the source both crops hold."""
    seen = []
    for crop, panel in zip(crops, panels):
        sx, sy = panel[2] / crop[2], panel[3] / crop[3]
        part = _part(frame, (panel[0] + (shared[0] - crop[0]) * sx, panel[1] + (shared[1] - crop[1]) * sy, shared[2] * sx, shared[3] * sy))
        if min(part.shape[:2]) < 8:
            return 0.0
        grey = cv2.resize(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY), (48, 48), interpolation=cv2.INTER_AREA).astype(np.float32)
        seen.append(grey - grey.mean())
    size = float(np.linalg.norm(seen[0]) * np.linalg.norm(seen[1]))
    return float((seen[0] * seen[1]).sum()) / size if size > 1 else 0.0


def _motion(frames: Sequence[np.ndarray], panel: Sequence[float]) -> float:
    small = [cv2.resize(_part(frame, panel), (32, 24), interpolation=cv2.INTER_AREA).astype(np.float32) for frame in frames]
    return float(np.mean([np.abs(b - a).mean() for a, b in zip(small, small[1:])])) if len(small) > 1 else 0.0


HALVES = ((0, 0, CANVAS[0], CANVAS[1] // 2), (0, CANVAS[1] // 2, CANVAS[0], CANVAS[1] // 2))


def panel_fault(look: Look, layout: Mapping[str, Any]) -> Optional[Fault]:
    gaming = layout["framing"].get("gaming") or {}
    if gaming.get("call") or gaming.get("commented"):
        return None             # whoever speaks above everybody: meant to be seen twice
    seconds, centre, game = 0.0, look.size[0] / 2, False
    for row in layout["framing"].get("shots") or []:
        at = look.within(row["start"], row["end"])
        if len(at) < 3 or row.get("reason") == "game_comparison":
            continue
        if row.get("facecam") and row.get("facecam_panel"):
            crops, panels = [row["facecam"], row["crop"]], [row["facecam_panel"], row["gameplay_panel"]]
            tops = [_part(look.clip[i], panels[0]) for i in at]
            faces = sum(bool(found) for found in faces_in(tops)) / len(at)
            if faces >= FALSE_CAMERA_FACES:
                continue        # somebody is in it, also one cut out of the game's own picture
            frames = [look.clip[i] for i in at]
            top, below = (_motion(frames, panel) for panel in panels)
            if len(at) >= LEAST_SEEN and top >= max(FALSE_CAMERA_LEVELS, FALSE_CAMERA_MOTION * below):
                seconds, game = seconds + row["end"] - row["start"], True
                continue
        elif row.get("kind") == "pair" and len(row.get("panels") or ()) == 2 or row.get("reason") == "call_seam" and len(row.get("panels") or ()) == 2:
            crops, panels = row["panels"], HALVES
        else:
            continue
        shared = _overlap(*crops)
        if shared and sum(_alike(look.clip[i], shared, crops, panels) >= SAME_LOOK for i in at) >= SAME_SHARE * len(at):
            seconds += row["end"] - row["start"]
            centre, game = shared[0] + shared[2] / 2, bool(row.get("facecam"))
    if seconds < TINY_SHARE * look.duration:
        return None
    # One picture in place of two of the same. A layout that is right for the rest of the clip is left alone.
    if seconds < WHOLE_CLIP * look.duration:
        return Fault("duplicate_panels")
    alone = gl.GamingProfile(*look.size, is_gaming=True, reason="render_check")
    return Fault("duplicate_panels", gl.build_gaming_layout(alone, look.duration) if game else _cover(look, centre))


def _picture_in(frames: np.ndarray) -> Optional[Tuple[float, float, float, float]]:
    """The part (x, y, w, h as shares) that is not black bars all the time, when straight bars take a quarter or more."""
    brightest = frames.max(axis=3).max(axis=0).astype(np.float32)
    if brightest.shape[0] < 16 or brightest.shape[1] < 16:
        return None
    spans = []
    for axis in (0, 1):
        line = np.percentile(brightest, 97, axis=axis)
        lit = np.flatnonzero(line >= BAR_LEVEL)
        if not len(lit):
            return None         # dark from end to end: a night scene, not bars
        first, last = int(lit[0]), int(lit[-1])
        for bar, edge in ((first > 1, min(last, first + 3)), (last < len(line) - 2, max(first, last - 3))):
            if bar and line[edge] < BAR_LEVEL + BAR_STEP:
                return None     # it fades out: a dark room, not the edge of a picture
        spans.append((first / len(line), (last + 1 - first) / len(line)))
    (x, w), (y, h) = spans
    inside = brightest[int(y * len(brightest)):int((y + h) * len(brightest)), int(x * brightest.shape[1]):int((x + w) * brightest.shape[1])]
    return (x, y, w, h) if w * h <= 0.75 and float(np.median(inside)) >= PICTURE_LEVEL else None


def tiny_fault(look: Look, layout: Mapping[str, Any]) -> Optional[Fault]:
    seconds, found = 0.0, []
    for row in layout["framing"].get("shots") or []:
        crop = row.get("crop")
        if row.get("kind") != "fit" or row.get("reason") in ASKED_FOR or not crop or not all(isinstance(v, (int, float)) for v in crop):
            continue
        at = look.within(row["start"], row["end"])
        if len(at) < 3:
            continue
        tall = row["foreground_height"]
        part = np.stack([_part(look.clip[i], (0, (CANVAS[1] - tall) / 2, CANVAS[0], tall)) for i in at])
        picture = _picture_in(part[:, 2:-2])
        if picture and picture[2] * picture[3] * tall / CANVAS[1] < TINY_AREA:
            seconds += row["end"] - row["start"]
            found.append([crop[0] + picture[0] * crop[2], crop[1] + picture[1] * crop[3], picture[2] * crop[2], picture[3] * crop[3]])
    if seconds < TINY_SHARE * look.duration:
        return None
    x0, y0 = min(p[0] for p in found), min(p[1] for p in found)
    x1, y1 = max(p[0] + p[2] for p in found), max(p[1] + p[3] for p in found)
    return Fault("tiny_picture", _enlarged(look, (x0, y0, x1 - x0, y1 - y0)) if seconds >= WHOLE_CLIP * look.duration else None)


def _enlarged(look: Look, picture: Sequence[float]) -> Dict[str, Any]:
    """The picture between the bars as large as the phone allows, whole."""
    from .reframing import build_full_frame_filter

    width, height = look.size
    w, h = gl.clamp_even(int(picture[2]), 2, width), gl.clamp_even(int(picture[3]), 2, height)
    x, y = gl.clamp_even(int(round(picture[0])), 0, width - w), gl.clamp_even(int(round(picture[1])), 0, height - h)
    graph = build_full_frame_filter().replace("[0:v]", "[rc_in]")
    return {"kind": "fit", "mode": "complex", "caption_y": 0.80,
            "video_filter": f"[0:v]crop={w}:{h}:{x}:{y},setsar=1[rc_in];{graph}",
            "foregrounds": [foreground(0, look.duration, "fit", "render_check", CANVAS[0] * h / w, [x, y, w, h])]}


def _core(face: Row) -> Box:
    """Eyes to mouth, with a little around them."""
    xs, ys = face[5:15:2], face[6:15:2]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    return min(xs) - 0.15 * w, min(ys) - 0.15 * h, 1.3 * w, 1.3 * h


def text_fault(look: Look, layout: Mapping[str, Any], report: Mapping[str, Any]) -> Optional[Fault]:
    from .layout_check import drawn

    if report.get("source_captions") in ("mask", "suppress") or report.get("applied_warp") or layout.get("segments"):
        return None     # painted rows, no captions of ours, another clock, or rows that change with the shots
    fps = 1 / (look.times[1] - look.times[0])
    plain = drawn(layout["video_filter"], layout["mode"], look.source, fps, *look.size)
    if plain is None:
        return None
    if len(plain) > 1.5 * len(look.source):     # the layout makes its own frame rate
        plain = plain[[min(len(plain) - 1, round(i * len(plain) / len(look.source))) for i in range(len(look.source))]]
    height, width = plain.shape[1:3]
    count = min(len(plain), len(look.clip))
    faces = [[face for face in found if face[2] >= FACE_WIDTH * width] for found in faces_in(plain[:count])]
    judged, covered, cores = 0, 0, []
    for i in range(count):
        if not faces[i]:
            continue
        cores.append([_core(face) for face in faces[i]])
        if look.times[i] < TITLE_SECONDS:
            continue
        clip = cv2.resize(look.clip[i], (width, height), interpolation=cv2.INTER_AREA)
        ink = (cv2.absdiff(clip, plain[i]).max(axis=2) > INK).astype(np.uint8)
        if ink.mean() > OTHER_PICTURE:
            continue
        judged += 1
        block = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((5, 9), np.uint8))
        shares = []
        for x, y, w, h in cores[-1]:
            part = block[max(0, int(y)):int(y + h) + 1, max(0, int(x)):int(x + w) + 1]
            shares.append(float(part.mean()) if part.size else 0.0)
        covered += max(shares) >= FACE_COVERED
    if judged < LEAST_SEEN or covered < COVERED_SHARE * judged:
        return None
    band = report.get("source_caption_band")

    def taken(row: float) -> float:
        if band and row - ROW_HALF < band[1] and row + ROW_HALF > band[0]:
            return 1.0
        return sum(any(y < (row + ROW_HALF) * height and y + h > (row - ROW_HALF) * height for _, y, _, h in some) for some in cores) / len(cores)

    row = next((row for row in CAPTION_ROWS if taken(row) <= ROW_FREE), None)
    # A face that fills the frame leaves no other row: that is the shot, not a fault.
    return Fault("text_over_face", caption_y=row) if row is not None else None


def faults(clip: Path, video: Path, keep_ranges: Sequence[Tuple[float, float]], output_offsets: Optional[Sequence[float]],
           report: Mapping[str, Any]) -> List[Fault]:
    """What is wrong with the finished clip. A check that cannot run says nothing."""
    layout = report["vertical_layout"]
    look = take_look(clip, video, keep_ranges, output_offsets, layout)
    if look is None:
        return []
    look.faces_there = faces_in(look.source)
    checks: List[Tuple[str, Callable[[], Optional[Fault]]]] = [("text", lambda: text_fault(look, layout, report))]
    if not layout["framing"].get("source_letterbox"):       # its rows are measured inside the picture between the bars
        checks = [("camera", lambda: camera_fault(look, layout)), ("panels", lambda: panel_fault(look, layout)),
                  ("tiny", lambda: tiny_fault(look, layout)), *checks]
    found = []
    for name, check in checks:
        try:
            fault = check()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Render check %s could not run (%s)", name, type(exc).__name__)
            continue
        if fault is not None:
            found.append(fault)
    return found


# --------------------------------------------------------------------------- one repair


def replayed(layout: Mapping[str, Any]) -> Callable[..., Tuple[str, str, Optional[float]]]:
    """A stand-in for ``build_vertical_filter_plan`` that answers with ``layout``."""
    def plan(*_args: Any, report: Optional[Dict[str, Any]] = None, **_kwargs: Any) -> Tuple[str, str, Optional[float]]:
        if report is not None:
            report.update({key: layout[key] for key in ("kind", "foregrounds", "hook_center_y", "gaming", "camera_boxes")
                           if layout.get(key) is not None})
            report["fixed_layout"] = True
        return layout["video_filter"], layout["mode"], layout.get("caption_y")
    return plan


def render_checked(
    render: Callable[..., bool],
    clip_path: Path,
    report: Dict[str, Any],
    *,
    video_path: Path,
    keep_ranges: Sequence[Tuple[float, float]],
    output_offsets: Optional[Sequence[float]] = None,
) -> bool:
    """``render(path, report, **changes)`` draws the clip. The one that is left at ``clip_path``, described by
    ``report``, is the first take, or a second one with fewer faults."""
    if not render(clip_path, report):
        return False
    if not wanted(report) or not clip_path.is_file():
        return True
    started = time.monotonic()
    again = clip_path.with_name(f"{clip_path.stem}_again.mp4")
    try:
        found = faults(clip_path, video_path, keep_ranges, output_offsets, report)
        # A failed retry must leave the first take's findings and score cap intact.
        names = [fault.name for fault in found]
        report["vertical_layout"]["framing"]["render_check"] = {
            "found": names, "left": names, "repaired": False}
        left, repaired = found, False
        change = next(({"layout": fault.layout} for fault in found if fault.layout), None) or next(
            ({"caption_override": {"position_y": fault.caption_y}} for fault in found if fault.caption_y is not None), None)
        if change:
            other: Dict[str, Any] = {}
            if render(again, other, **change) and again.is_file() and wanted(other):
                still = faults(again, video_path, keep_ranges, output_offsets, other)
                if len(still) < len(found):
                    os.replace(again, clip_path)
                    if clip_thumbnail_path(again).is_file():
                        os.replace(clip_thumbnail_path(again), clip_thumbnail_path(clip_path))
                    else:
                        clip_thumbnail_path(clip_path).unlink(missing_ok=True)
                    report.clear()
                    report.update(other)
                    left, repaired = still, True
                    report["vertical_layout"]["framing"]["render_check"] = {
                        "found": names, "left": [fault.name for fault in left], "repaired": True}
        logger.info("Render checked", extra={
            "render_check_found": names, "render_check_left": [fault.name for fault in left], "render_check_repaired": repaired,
            "render_check_ms": round((time.monotonic() - started) * 1000)})
    except Exception as exc:  # noqa: BLE001 - there is a clip, and it is delivered
        logger.warning("Render check failed (%s)", type(exc).__name__)
    finally:
        again.unlink(missing_ok=True)
        clip_thumbnail_path(again).unlink(missing_ok=True)
    return True


# --------------------------------------------------------------------------- scores


def capped(scores: Mapping[str, Any], faults_left: int) -> Dict[str, int]:
    """``scores`` with a total no higher than a clip with this many faults may have, and parts that add up to it.
    Capping twice changes nothing."""
    total = int(scores.get(TOTAL) or 0)
    most = ONE_FAULT if faults_left == 1 else MORE_FAULTS
    if faults_left < 1 or total <= most:
        return {}
    parts = [max(0, int(scores.get(key) or 0)) for key in SCORES]
    if not sum(parts):
        return {TOTAL: most}
    exact = [part * most / sum(parts) for part in parts]
    down = [int(value) for value in exact]
    for index in sorted(range(len(parts)), key=lambda i: down[i] - exact[i])[:most - sum(down)]:
        down[index] += 1
    return {TOTAL: most, **dict(zip(SCORES, down))}


def calibrated(segment: Dict[str, Any], report: Mapping[str, Any]) -> Dict[str, Any]:
    """The segment with the scores its finished clip deserves. What the analysis gave stays in the clip's sidecar, so a
    later render without the fault gets it back (``scores_before``); the analysis itself, which is cached, is not touched."""
    framing = ((report or {}).get("vertical_layout") or {}).get("framing") or {}
    checked = framing.get("render_check")
    lower = capped(segment, len(checked["left"])) if checked else {}
    if not lower:
        return segment
    checked["scores_before"] = {key: int(segment.get(key) or 0) for key in (TOTAL, *SCORES)}
    return {**segment, **lower}


def scores_before(clip: Mapping[str, Any], clip_path: Path) -> Dict[str, int]:
    """The scores a stored ``clip`` had before its render was found wanting; {} when they were not lowered, or changed since."""
    layout = _read_payload(clip_source_map_path(clip_path)).get("vertical_layout")
    framing = layout.get("framing") if isinstance(layout, dict) else None
    checked = framing.get("render_check") if isinstance(framing, dict) else None
    if not isinstance(checked, dict):
        return {}
    before = checked.get("scores_before")
    if not isinstance(before, dict) or not isinstance(checked.get("left"), list):
        return {}
    lower = capped(before, len(checked["left"]))
    if not lower or any(int(clip.get(key) or 0) != value for key, value in lower.items()):
        return {}
    return {key: int(before.get(key) or 0) for key in (TOTAL, *SCORES)}

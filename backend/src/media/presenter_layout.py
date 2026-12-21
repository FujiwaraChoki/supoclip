"""Keep a presenter's demonstration and face visible together in portrait."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Sequence

import cv2
import numpy as np

from .common import FACE_PRESENCE_MIN_AREA
from .ffmpeg import clamp_even

if TYPE_CHECKING:
    from .scene_context import SceneEvidence

Box = tuple[float, float, float, float]


def distant_subject(frame: np.ndarray, detector) -> tuple[float | None, Box | None]:
    """Look for a lone speaker too small to enter the regular face tracks."""
    height, width = frame.shape[:2]
    detail = cv2.resize(frame, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    found = detector.detect(detail)
    if len(found) != 1:
        return None, None
    x, y, w, h, score = found[0]
    if (score < .72 or w < 9 or h < 12 or not .08 < y / (2 * height) < .65
            or w * h >= 4 * width * height * FACE_PRESENCE_MIN_AREA):
        return None, None
    center = (x + w / 2) / (2 * width)
    return center, _backdrop(frame, center)


def _backdrop(frame: np.ndarray, center: float) -> Box | None:
    """Find a broad field of colour beside the speaker on a wide stage.

    A person often obscures the edge of the screen. This weaker evidence
    can only widen a crop, never produce an enlarged slide or a face panel.
    """
    height, width = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    x = int((.68 if center < .5 else .32) * width)
    radius = int(.11 * width)
    area = hsv[int(.35 * height):int(.68 * height):3, x-radius:x+radius:3]
    colors = area[(area[:, :, 1] > 70) & (area[:, :, 2] > 45), 0]
    if not len(colors) or len(colors) < .32 * area.shape[0] * area.shape[1]:
        return None
    hue, saturation, value = cv2.split(hsv)
    delta = cv2.absdiff(hue, float(np.bincount(colors).argmax()))
    mask = ((saturation > 54) & (value > 23) & ((delta < 22) | (delta > 158))).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        left, top, w, h = cv2.boundingRect(contour)
        if (.28 * width < w < .8 * width and .28 * height < h < .85 * height
                and 1.1 < w / h < 2.5 and cv2.contourArea(contour) > .52 * w * h
                and left <= x <= left + w and abs((left + w / 2) / width - center) > .18):
            return left / width, top / height, w / width, h / height
    return None


def find_display(edges: np.ndarray, center: float) -> Box | None:
    """Find a detailed, nearly rectangular display opposite a single face."""
    h, w = edges.shape
    if .35 < center < .65:
        return None
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, rw, rh = cv2.boundingRect(contour)
        if not (.32 * w < rw < .73 * w and .35 * h < rh < .82 * h and 1.15 < rw / rh < 2.1):
            continue
        if (x < .01 * w or x + rw > .99 * w or y < .02 * h or y + rh > .95 * h
                or x - .09 * w < center * w < x + rw + .09 * w):
            continue
        hull = cv2.convexHull(contour)
        if cv2.contourArea(hull) < .8 * rw * rh:
            continue
        quad = cv2.approxPolyDP(hull, .024 * cv2.arcLength(hull, True), True)
        if len(quad) != 4 or cv2.contourArea(quad) < .76 * rw * rh:
            continue
        inset = max(2, int(.05 * rh))
        inner = edges[y+inset:y+rh-inset, x+inset:x+rw-inset]
        if .012 < cv2.countNonZero(inner) / inner.size < .19:
            return x / w, y / h, rw / w, rh / h
    return None


@dataclass(frozen=True)
class Presentation:
    start: float
    end: float
    display: Box
    face: Box


def presentations(
    context: Sequence[SceneEvidence], faces: Sequence[tuple[float, Sequence[Box]]],
    cuts: list[float], duration: float, width: int, height: int,
) -> list[Presentation]:
    """Require a steady board and presenter for several seconds within one shot."""
    if not context or not faces or width <= 0 or height <= 0:
        return []
    boxes = {t: box[0] for t, box in faces if len(box) == 1}
    result = []
    group = []

    def flush() -> None:
        if not group:
            return
        start, end = group[0].time, group[-1].time
        if end - start >= 2.5 and len(group) >= max(7, 2 * (end - start)):
            board = np.median([s.display for s in group], axis=0)
            people = np.array([boxes[s.time] for s in group]) / [width, height, width, height]
            # Reject a board wider than the upper panel can accommodate
            # even when the entire height of the source is used.
            if (board[2] * width <= height * 1080 / 840
                    and np.ptp(people[:, 0]) < .09 and np.ptp(people[:, 1]) < .12):
                left = max((c for c in cuts if c <= start), default=0.)
                right = min((c for c in cuts if c > end), default=duration)
                result.append(Presentation(left if start - left < .5 else start, min(right, end + .33),
                                           tuple(board), tuple(np.median(people, axis=0))))
        group.clear()

    for sample in context:
        if group and (sample.time - group[-1].time > .85 or sample.face_count > 1
                      or any(group[-1].time < c <= sample.time for c in cuts)):
            flush()
        if sample.display is None or sample.distant_center is not None or sample.time not in boxes:
            continue
        if group and np.max(np.abs(np.subtract(sample.display, group[0].display))) > .04:
            flush()
        group.append(sample)
    flush()
    return result if len(result) <= 4 else []


def _crop(cx: float, cy: float, w: float, h: float, width: int, height: int) -> str:
    cw = clamp_even(round(w), 2, width)
    ch = clamp_even(round(h), 2, height)
    x = clamp_even(round(cx - cw / 2), 0, width - cw)
    y = clamp_even(round(cy - ch / 2), 0, height - ch)
    return f"crop={cw}:{ch}:{x}:{y}"


def compose(base: str, windows: list[Presentation], width: int, height: int) -> str:
    """Overlay only the verified windows. The normal edit continues underneath."""
    streams = "".join(f"[board{i}][person{i}]" for i in range(len(windows)))
    graph = [f"[0:v]split={1 + len(windows) * 2}[normal]{streams}",
             base.replace("[0:v]", "[normal]").replace("[vout]", "[page0]")]
    for i, window in enumerate(windows):
        x, y, w, h = window.display
        # Leave space below the board for a label or legend.
        bw = max(1.1 * w * width, h * height * 1.12 * 1080 / 840)
        bw = min(bw, height * 1080 / 840)
        bh = bw * 840 / 1080
        cy = min((y + .61 * h) * height, y * height + bh / 2)
        board = _crop((x + w / 2) * width, cy, bw, bh, width, height)
        fx, fy, fw, fh = window.face
        size = min(height, max(height * .5, fh * height * 4.8))
        person = _crop((fx + fw / 2) * width, (fy + fh / 2) * height + size * .14, size, size, width, height)
        enabled = f"gte(t,{window.start:.3f})*lt(t,{window.end:.3f})"
        graph.extend([
            f"[board{i}]{board},scale=1080:840:flags=lanczos,setsar=1[slide{i}]",
            f"[person{i}]{person},scale=1080:1080:flags=lanczos,setsar=1[host{i}]",
            f"[slide{i}][host{i}]vstack=inputs=2[pair{i}]",
            f"[page{i}][pair{i}]overlay=0:0:enable='{enabled}'[page{i+1}]",
        ])
    graph[-1] = graph[-1].replace(f"[page{len(windows)}]", "[vout]")
    return ";".join(graph)

"""Keep a presenter's demonstration and face visible together in portrait."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Sequence

import cv2
import numpy as np

from .ffmpeg import clamp_even

if TYPE_CHECKING:
    from .scene_context import SceneEvidence

Box = tuple[float, float, float, float]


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
        if sample.display is None or sample.time not in boxes:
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

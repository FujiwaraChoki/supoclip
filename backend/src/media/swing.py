"""The camera swings over to somebody, and the crop goes with it.

The plan has one place for the crop before such a swing and one after it. Between the two the crop stood still, lost who it showed,
and jumped. How far the picture has moved can be measured from one frame to the next: the crop moves by the same share."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..context_pool import ContextPool

logger = logging.getLogger(__name__)

FPS = 25
SIZE = (192, 108)
AROUND = 1.2                 # seconds before and after the change of place that are looked at
JUMP = 0.05                  # of the picture's width: a smaller change of place is seen by nobody
SAME = 0.4                   # of the jump: how far it may be from the way the camera went
SURE = 0.25                  # the least two frames in a row have to be alike once one is moved. After a cut they are not
STILL = 0.04                 # of the way: before and after it the camera has stopped
MOST = 16                    # changes of place looked at in one clip
READ_SECONDS = 30

Key = Tuple[float, float]


def _pictures(path: Path, start: float, seconds: float) -> np.ndarray:
    wide, tall = SIZE
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-threads", "2",
                          "-i", str(path), "-an", "-sn", "-vf", f"fps={FPS}:start_time=0,scale={wide}:{tall}", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
                         capture_output=True, timeout=READ_SECONDS, check=False).stdout
    return np.frombuffer(raw, np.uint8, count=len(raw) // (wide * tall) * wide * tall).reshape(-1, tall, wide).astype(np.float32)


def went(pictures: np.ndarray) -> Optional[np.ndarray]:
    """How far everything has moved to the right since the first picture, 0-1 of the width. None where there is a cut."""
    if len(pictures) < 4:
        return None
    window = cv2.createHanningWindow(SIZE, cv2.CV_32F)
    way = [0.0]
    for one, other in zip(pictures, pictures[1:]):
        (across, _), alike = cv2.phaseCorrelate(one, other, window)
        if alike < SURE:
            return None
        way.append(way[-1] + across / SIZE[0])
    return np.array(way)


def ride(way: np.ndarray, start: float, before: float, after: float, width: int) -> Optional[List[Key]]:
    """Keyframes ``(time, left edge)`` that take the crop from ``before`` to ``after`` (pixels) as the camera goes, or None where it does not go there."""
    total = float(way[-1] - way[0])
    jump = (after - before) / width
    if abs(total - jump) > SAME * abs(jump):
        return None
    share = np.clip((way - way[0]) / total, 0, 1)
    first = max(0, int(np.argmax(share > STILL)) - 1)
    last = min(len(share) - 1, len(share) - int(np.argmax(share[::-1] < 1 - STILL)))
    if last <= first:
        return None
    keys = [(start + i / FPS, before + (after - before) * float(share[i])) for i in range(first, last + 1)]
    return [(keys[0][0], before), *keys[1:-1], (keys[-1][0], after)]


def _left(shot: Dict[str, Any], t: float, width: int, crop_w: int) -> float:
    path = shot.get("path")
    left = float(np.interp(t, [k[0] for k in path], [k[1] for k in path])) if path else shot["x"] * width - crop_w / 2
    return min(max(left, 0.0), float(width - crop_w))


def with_swings(path: Path, plan: Sequence[Dict[str, Any]], width: int, crop_w: int, to_source: Callable[[float], float]) -> List[Dict[str, Any]]:
    """``plan`` whose crops go along where the camera swings from the place of the one to the place of the next."""
    out = [dict(shot) for shot in plan]

    def still(shot: Dict[str, Any]) -> bool:
        return shot["kind"] == "cover" and "x" in shot and not shot.get("game") and not shot.get("inner_picture")

    places = []
    for number, (one, other) in enumerate(zip(out, out[1:])):
        at = one["end"]
        if not still(one) or not still(other) or abs(other["start"] - at) > 0.05 or abs(_left(other, at, width, crop_w) - _left(one, at, width, crop_w)) < JUMP * width:
            continue
        start, end = max(one["start"], at - AROUND), min(other["end"], at + AROUND)
        # Across a join of two stretches nothing is one movement.
        if end - start >= 0.3 and abs((to_source(end - 0.02) - to_source(start)) - (end - 0.02 - start)) < 0.06:
            places.append((number, start, end))
    places = places[:MOST]
    if not places:
        return out
    with ContextPool(3, thread_name_prefix="swing") as pool:
        ways = list(pool.map(lambda place: went(_pictures(path, to_source(place[1]), place[2] - place[1])), places))
    for (number, start, end), way in zip(places, ways):
        one, other = out[number], out[number + 1]
        keys = ride(way, start, _left(one, start, width, crop_w), _left(other, end, width, crop_w), width) if way is not None else None
        if keys is None:
            continue
        at = one["end"]
        middle = float(np.interp(at, [k[0] for k in keys], [k[1] for k in keys]))
        before = [k for k in (one.get("path") or [(one["start"], _left(one, one["start"], width, crop_w))]) if k[0] < keys[0][0]]
        after = [k for k in (other.get("path") or []) if k[0] > keys[-1][0]]
        if keys[0][0] < at:
            one["path"] = [*before, *(k for k in keys if k[0] < at), (at, middle)]
        if keys[-1][0] > at:
            other["path"] = [(at, middle), *(k for k in keys if k[0] > at), *(after or [(other["end"], _left(other, other["end"], width, crop_w))])]
        logger.info("swing at=%.2f from=%.2f to=%.2f pixels=%.0f", at, keys[0][0], keys[-1][0], keys[-1][1] - keys[0][1])
    return out

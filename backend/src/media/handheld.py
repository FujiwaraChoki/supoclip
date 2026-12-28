"""A crop that stays on somebody while the camera swings.

The model says about every second who a shot is about (``media/aim.py``). A camera held in a hand turns further than that in
between, and the largest face is often the back of a listener. How far the camera turned is measured twelve times a second,
on what does not move by itself (``swings``). Every face is then followed from sample to sample: it is looked for where the
camera has moved it, also while it is out of the picture. The people in the model's box are kept in the middle of the crop
until it names others, and what is no person stays where the camera's turning puts it."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

SWING_FPS, SWING_WIDTH = 12.0, 320           # of the frames the camera's turning is measured on
CORNERS, CORNERS_LEAST = 160, 12
AGREE = 0.35                 # of the followed corners move together, or nothing is known about the camera
NEAR = 0.07                  # of the width: how far from where it is expected a face is found
ALIKE = 1.7                  # times as large, at most, from one sample to the next
GONE = 1.6                   # seconds somebody is remembered for without being seen
APART = 0.7                  # seconds between two samples past which nothing is linked
KNOWN = 0.6                  # of the looks have somebody in their box
MOVES = 0.05                 # of the width: somebody who moves less is served by the looks alone
STRAIGHT = 0.012             # of the width: a path that bends less than this is drawn as a line
LEAP = 0.12                  # of the width between two people: the crop jumps
THING_LEAP = 0.45            # ... and between two things
TWO_FIT = 0.85               # of the crop: two heads further apart are cut at its edges
FACE_NEAR = 0.5              # seconds from a look to a sample that shows the face it is about
ROOM = 0.02                  # of the width, on both sides of a face

Look = Tuple[float, float, float]            # time, left and right of the box (0-1)
Spot = Tuple[float, float, bool]             # middle and width of a face (0-1), and whether it was seen


@dataclass(frozen=True)
class Swings:
    """How far the picture has moved to the right since the start of the clip, 0-1 of its width, at every one of ``times``."""

    times: np.ndarray
    moved: np.ndarray

    def at(self, t: Any) -> Any:
        return np.interp(t, self.times, self.moved)


STILL = Swings(np.array([0.0]), np.array([0.0]))


def swings(frames: Sequence[np.ndarray], fps: float) -> Swings:
    """Followed on corners: most of a picture is no person, and what walks through it does not move like the rest."""
    grey = [cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame for frame in frames]
    moved = [0.0]
    for before, after in zip(grey, grey[1:]):
        moved.append(moved[-1] + _step(before, after))
    return Swings((np.arange(len(grey)) + 0.5) / fps, np.array(moved))


def _step(before: np.ndarray, after: np.ndarray) -> float:
    corners = cv2.goodFeaturesToTrack(before, CORNERS, 0.01, 6)
    if corners is None or len(corners) < CORNERS_LEAST:
        return 0.0
    there, found, _ = cv2.calcOpticalFlowPyrLK(before, after, corners, None, winSize=(21, 21), maxLevel=4)
    kept = found.reshape(-1) == 1
    if kept.sum() < CORNERS_LEAST:
        return 0.0
    matrix, same = cv2.estimateAffinePartial2D(corners[kept], there[kept], method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if matrix is None or same.sum() < max(CORNERS_LEAST, AGREE * len(corners)):
        return 0.0          # a cut, a blur, a crowd that waves
    height, width = before.shape[:2]
    return float(matrix[0, 0] * width / 2 + matrix[0, 1] * height / 2 + matrix[0, 2] - width / 2) / width


def followed(faces: Sequence[Tuple[float, Sequence[Any]]], width: int, swung: Swings = STILL) -> Tuple[List[float], List[Dict[int, Spot]]]:
    """Times, and for each of them where everybody is."""
    times: List[float] = []
    rows: List[Dict[int, Spot]] = []
    last_seen: Dict[int, float] = {}
    count = 0
    for t, there in faces:
        found = [((f[0] + f[2] / 2) / width, f[2] / width) for f in there]
        known = {who: spot for who, spot in rows[-1].items() if t - last_seen[who] <= GONE} if rows and t - times[-1] <= APART else {}
        shift = float(swung.at(t) - swung.at(times[-1])) if known else 0.0
        # Somebody the camera follows stays where they are in the picture.
        pairs = sorted((off + 0.5 * abs(spot[1] - w), who, i) for who, spot in known.items() for i, (x, w) in enumerate(found)
                       if (off := min(abs(spot[0] + shift - x), abs(spot[0] - x) + 0.01)) <= NEAR and max(spot[1], w) <= ALIKE * min(spot[1], w))
        row: Dict[int, Spot] = {}
        taken = set()
        for _, who, i in pairs:
            if who not in row and i not in taken:
                row[who] = (*found[i], True)
                taken.add(i)
                last_seen[who] = t
        for who, spot in known.items():
            row.setdefault(who, (spot[0] + shift, spot[1], False))
        for i, spot in enumerate(found):
            if i not in taken:
                row[count] = (*spot, True)
                last_seen[count] = t
                count += 1
        times.append(t)
        rows.append(row)
    return times, rows


def _wanted(looks: Sequence[Look], times: Sequence[float], rows: Sequence[Dict[int, Spot]]) -> List[Tuple[float, Optional[frozenset]]]:
    """Of every look the people in its box."""
    out: List[Tuple[float, Optional[frozenset]]] = []
    for t, left, right in looks:
        at = min(range(len(times)), key=lambda i: abs(times[i] - t))
        inside = [who for who, spot in rows[at].items() if spot[2] and left - 0.01 <= spot[0] <= right + 0.01] if abs(times[at] - t) <= 0.4 else []
        out.append((t, frozenset(inside) or None))
    # A look that names nobody, or somebody else for a single look, does not turn the crop.
    for i in range(1, len(out) - 1):
        if out[i][1] != out[i - 1][1] and out[i - 1][1] is not None and out[i - 1][1] == out[i + 1][1]:
            out[i] = (out[i][0], out[i - 1][1])
    return out


def _straight(points: List[Tuple[float, float]], least: float) -> List[Tuple[float, float]]:
    """The points a line through them needs to stay within ``least`` of all of them."""
    if len(points) < 3:
        return points
    (t0, a), (t1, b) = points[0], points[-1]
    off = [abs(y - (a + (b - a) * (t - t0) / max(t1 - t0, 1e-6))) for t, y in points[1:-1]]
    worst = max(range(len(off)), key=off.__getitem__)
    if off[worst] <= least:
        return [points[0], points[-1]]
    return _straight(points[:worst + 2], least)[:-1] + _straight(points[worst + 1:], least)


def path(looks: Sequence[Look], faces: Sequence[Tuple[float, Sequence[Any]]], start: float, end: float, width: int,
         crop_w: int, joins: Sequence[float] = (), swung: Swings = STILL) -> Optional[List[Tuple[float, float]]]:
    """``(time, left edge)`` of a crop that keeps what the looks are about, or None where the looks do as well. At one of the
    ``joins`` something was cut out of the shot: nobody is followed over it."""
    share, edges = crop_w / width, [start, *sorted(at for at in joins if start < at < end), end]
    pieces: List[Tuple[float, List[Tuple[float, float]]]] = []       # from when on, and where the middle of the crop is
    asked = named = 0
    for a, b in zip(edges, edges[1:]):
        times, rows = followed([(t, there) for t, there in faces if a <= t < b], width, swung)
        mine = sorted(look for look in looks if a <= look[0] < b)
        wanted = _wanted(mine, times, rows) if times else []
        people = sum(who is not None for _, who in wanted)
        asked, named = asked + len(mine), named + people
        points = _points(mine, wanted, times, rows, share, swung)
        for n, piece in enumerate(points):
            pieces.append((a if n == 0 else (points[n - 1][-1][0] + piece[0][0]) / 2, piece))
    if asked < 3 or not pieces:
        return None
    steady = named < KNOWN * asked
    if steady and np.ptp(swung.at(np.linspace(start, end, 60))) < MOVES:
        return None
    keys: List[Tuple[float, float]] = []
    for n, (begins, piece) in enumerate(pieces):
        begins = start if n == 0 else begins
        ends = end if n == len(pieces) - 1 else pieces[n + 1][0] - 0.01
        if ends <= begins:
            continue
        at = np.unique(np.concatenate([[begins, ends], [t for t, _ in piece if begins < t < ends], np.arange(begins, ends, 1 / SWING_FPS)]))
        keys += _straight([(float(t), min(max(float(x), share / 2), 1 - share / 2)) for t, x in zip(at, _between(at, piece, swung))], STRAIGHT)
    if max(x for _, x in keys) - min(x for _, x in keys) < MOVES:
        return None
    return [(round(t, 3), min(max(x * width - crop_w / 2, 0.0), float(width - crop_w))) for t, x in keys]


def _between(at: np.ndarray, piece: Sequence[Tuple[float, float]], swung: Swings) -> np.ndarray:
    """The middle of the crop at the times ``at``. Between two points that the turning camera explains, it turns as well. A camera
    that follows somebody turns, too, and they stay where they are in the picture."""
    times, middles = np.array([t for t, _ in piece]), np.array([x for _, x in piece])
    turned, moved = swung.at(times), swung.at(at)
    out = np.interp(at, times, middles)
    room = np.interp(at, times, middles - turned) + moved
    for i in range(len(times) - 1):
        if abs(middles[i] + turned[i + 1] - turned[i] - middles[i + 1]) < abs(middles[i] - middles[i + 1]):
            inside = (at >= times[i]) & (at <= times[i + 1])
            out[inside] = room[inside]
    return out


def _points(looks: Sequence[Look], wanted: Sequence[Tuple[float, Optional[frozenset]]], times: Sequence[float],
            rows: Sequence[Dict[int, Spot]], share: float, swung: Swings) -> List[List[Tuple[float, float]]]:
    """Where the middle of the crop is at which time, in one piece for as long as it does not jump: at every sample that shows
    whoever the nearest look is about, and at every look about something without a face, or with its face turned away."""
    marks: List[Tuple[float, float, Optional[frozenset]]] = []
    about = Counter(who for _, people in wanted for who in people or ())
    for t, row in zip(times, rows):
        people = min(wanted, key=lambda look: abs(look[0] - t))[1] if wanted else None
        spots = [row[who] for who in people or () if who in row and row[who][2]]
        if not spots:
            continue
        left, right = min(x - w / 2 for x, w, _ in spots) - ROOM, max(x + w / 2 for x, w, _ in spots) + ROOM
        if right - left > TWO_FIT * share:      # two heads that do not fit: whoever the shot is about most
            x, w, _ = row[max((who for who in people or () if who in row and row[who][2]), key=lambda who: (about[who], row[who][1]))]
            left, right = x - w / 2, x + w / 2
        marks.append((t, (left + right) / 2, people))
    seen = [t for t, _, _ in marks]
    marks += [(t, (left + right) / 2, None) for t, left, right in looks if not any(abs(t - at) <= FACE_NEAR for at in seen)]
    marks.sort(key=lambda mark: mark[0])
    room = [x - float(swung.at(t)) for t, x, _ in marks]
    # A box that disagrees with both of its neighbours was misread.
    kept = [i for i in range(len(marks)) if marks[i][2] or not (0 < i < len(marks) - 1 and abs(room[i - 1] - room[i + 1]) < LEAP / 2 and abs(room[i] - room[i - 1]) > LEAP)]
    pieces: List[List[Tuple[float, float]]] = []
    for n, i in enumerate(kept):
        before = kept[n - 1]
        same = n > 0 and marks[i][2] == marks[before][2]
        if n == 0 or abs(room[i] - room[before]) > (THING_LEAP if same or not (marks[i][2] and marks[before][2]) else LEAP):
            pieces.append([])
        pieces[-1].append(marks[i][:2])
    return pieces

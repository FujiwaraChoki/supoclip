"""Where a full-height crop goes in a shot with people but no one close subject.

A crowd, a table, a handheld walk: the crop used to stand still where the largest face was on the median
sample. In a moving shot that is a place, not a person. The largest face is somebody else every few
seconds and the camera carries all of them across the frame, so the still crop ends up on the floor, on a
shoulder, or between two people.

``people_path`` looks at the whole shot at once. Every sample scores each position of the crop by the
faces it would show whole, and moving the crop costs something, so it stays put while it shows people,
follows them when the camera or they move, and changes to other people only when that is worth the move.
The result goes through the same eased trajectory as the tracked crop. A shot that a still crop serves
nearly as well gets the still crop.

Faces are weighed by size against the largest in the sample. A portrait on the wall or somebody far behind
the people in the shot counts for little beside them, and in full when it is all there is.
"""

from bisect import bisect_left
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

Box = Tuple[float, float, float, float]
FaceFrame = Tuple[float, Sequence[Box]]
Key = Tuple[float, float]

# Positions of the crop that are compared, and samples and share of the shot that must show a face.
POSITIONS = 97
MIN_SAMPLES = 4
MIN_FACE_RATE = 0.4
# Cost of moving the crop by its own width, in samples that show the most prominent face whole.
MOVE_COST = 3.0
# Reward for centring the people shown, against showing them at all.
CENTRE_WEIGHT = 0.3
# A face two thirds the height of the largest counts a fifth of it: showing it too is not worth pushing the
# larger one to the edge of the crop.
SIZE_POWER = 4
# Room between a face and the crop's edge, as a share of the crop.
FACE_MARGIN = 0.05
# A face cut off by the frame (its box touches the left or right edge) is half a person.
EDGE_FRAC = 0.015
EDGE_WEIGHT = 0.35
# A moving crop must show this much more than the best still one.
MIN_GAIN = 0.12
# Longest stretch without a face that the crop is led across; past it, it waits where it is.
MAX_BRIDGE_SECONDS = 1.5


def fresh_samples(samples: Sequence[FaceFrame]) -> List[FaceFrame]:
    """``samples`` without the ones that repeat the faces before them.

    The analysis detects faces on every second frame of a calm stretch and repeats the boxes in between. In
    a moving shot the repeated boxes are where the faces were, not where they are.
    """
    kept: List[FaceFrame] = []
    for t, faces in samples:
        if kept and faces and list(kept[-1][1]) == list(faces):
            continue
        kept.append((t, faces))
    return kept


def _scores(samples: Sequence[FaceFrame], centres: np.ndarray, width: int, crop_w: float) -> np.ndarray:
    """Per sample (rows) and crop centre (columns), how much of the people the crop shows."""
    scores = np.zeros((len(samples), len(centres)), dtype=np.float64)
    for row, (_, faces) in enumerate(samples):
        if not faces:
            continue
        largest = max(box[3] for box in faces)
        shown = np.zeros(len(centres))
        strength = np.zeros(len(centres))
        weighted = np.zeros(len(centres))
        for x, _, w, h in faces:
            weight = (h / largest) ** SIZE_POWER
            if x < width * EDGE_FRAC or x + w > width * (1 - EDGE_FRAC):
                weight *= EDGE_WEIGHT
            distance = np.abs(centres - (x + w / 2))
            inside = crop_w * (0.5 - FACE_MARGIN) - w / 2
            # In full while the face is whole with room beside it, nothing once its middle is on the edge.
            part = np.clip((crop_w / 2 - distance) / max(crop_w / 2 - inside, 1.0), 0.0, 1.0) * weight
            shown += part
            # The crop is centred on the prominent ones among the people it shows.
            strength += part * weight
            weighted += part * weight * (x + w / 2)
        middle = np.divide(weighted, strength, out=np.zeros_like(shown), where=strength > 0)
        off = np.clip(np.abs(centres - middle) / (crop_w / 2), 0.0, 1.0)
        scores[row] = shown * (1 - CENTRE_WEIGHT * off ** 2)
    return scores


def _best_path(scores: np.ndarray, move: np.ndarray) -> np.ndarray:
    """Column per row with the largest total score, less the cost of the moves (dynamic programming)."""
    rows, columns = scores.shape
    total = scores[0].copy()
    came = np.zeros((rows, columns), dtype=np.int32)
    for row in range(1, rows):
        options = total[None, :] - move          # [to, from]
        came[row] = options.argmax(axis=1)
        total = options[np.arange(columns), came[row]] + scores[row]
    path = np.empty(rows, dtype=np.int32)
    path[-1] = int(total.argmax())
    for row in range(rows - 1, 0, -1):
        path[row - 1] = came[row][path[row]]
    return path


def people_path(
    samples: Sequence[FaceFrame], start: float, end: float, width: int, crop_w: int,
) -> Optional[Union[float, List[Key]]]:
    """The left edge of a ``crop_w``-wide crop over ``start``-``end`` that keeps the shot's people in view.

    Seconds and source pixels. A number is a still crop, a list of (time, left edge) an eased movement. None
    when too few samples show anyone to say.
    """
    from .reframing import build_crop_trajectory, trajectory_has_movement

    limit = width - crop_w
    seen = fresh_samples([(t, faces) for t, faces in samples if start <= t < end])
    faced = [sample for sample in seen if sample[1]]
    if limit <= 0 or len(faced) < MIN_SAMPLES or len(faced) < MIN_FACE_RATE * len(seen):
        return None
    centres = np.linspace(crop_w / 2, width - crop_w / 2, POSITIONS)
    scores = _scores(faced, centres, width, crop_w)
    move = np.abs(centres[:, None] - centres[None, :]) * (MOVE_COST / crop_w)
    path = _best_path(scores, move)
    rows = np.arange(len(faced))
    still = int(scores.sum(axis=0).argmax())
    still_score = float(scores[:, still].sum())
    if float(scores[rows, path].sum()) < still_score * (1 + MIN_GAIN):
        return float(centres[still] - crop_w / 2)
    times = [t for t, _ in faced]
    wanted = centres[path]
    track = []
    for t, _ in seen:
        after = bisect_left(times, t)
        if after < len(times) and times[after] == t:
            track.append((t, float(wanted[after]), 0.0))
        elif 0 < after < len(times) and times[after] - times[after - 1] <= MAX_BRIDGE_SECONDS:
            track.append((t, float(np.interp(t, times, wanted)), 0.0))
        else:
            track.append((t, None, 0.0))
    keys = build_crop_trajectory(track, width, crop_w, smooth_time=0.6)
    if not trajectory_has_movement(keys, crop_w):
        return float(centres[still] - crop_w / 2)
    return [(start, keys[0][1]), *[(t, x) for t, x in keys if start < t < end], (end, keys[-1][1])]


def follow_people(
    plan: Sequence[Dict[str, Any]], samples: Sequence[FaceFrame], cuts: Sequence[float], width: int, crop_w: int,
) -> List[Dict[str, Any]]:
    """The scene plan with its ``cover`` shots placed on their people (``people_path``).

    A cover entry can span several camera shots; each is placed by itself. ``x`` is the crop's centre (0-1)
    where it is still. Where it moves, ``path`` holds its keyframes and ``x`` their middle. Shots that show
    nobody keep the place the scene plan gave them, and so do shots somebody looked at (``media.aim``).
    """
    placed: List[Dict[str, Any]] = []
    for shot in plan:
        if shot["kind"] != "cover" or shot.get("aimed"):
            placed.append(dict(shot))
            continue
        bounds = [shot["start"], *sorted(c for c in cuts if shot["start"] < c < shot["end"]), shot["end"]]
        found = [(a, b, people_path(samples, a, b, width, crop_w)) for a, b in zip(bounds, bounds[1:])]
        if all(path is None for _, _, path in found):
            placed.append(dict(shot))
            continue
        for a, b, path in found:
            part = {**shot, "start": a, "end": b}
            if isinstance(path, list):
                lefts = [left for _, left in path]
                part.update(path=path, x=(float(np.median(lefts)) + crop_w / 2) / width)
            elif path is not None:
                part["x"] = (path + crop_w / 2) / width
            last = placed[-1] if placed else None
            if (last and a > shot["start"] and "path" not in part and "path" not in last
                    and abs(last["x"] - part["x"]) < 1e-3):
                last["end"] = b
            else:
                placed.append(part)
    return placed

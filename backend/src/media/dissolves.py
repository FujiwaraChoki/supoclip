"""Where one shot melts into the next.

A cut is found by the jump it makes. A dissolve makes none: every picture is a little more of the next scene, and a short that ends
in one shows two scenes over each other in its last half second."""

from __future__ import annotations

from typing import List, Sequence, Tuple

import cv2
import numpy as np

FPS = 25
SIZE = (64, 36)
LENGTHS = tuple(range(5, 26))        # pictures a dissolve lasts, or what is there of it
DIFFERENT = 14.0                     # grey levels between its two ends, on average
ALIKE = 7.0                          # ... and where both are of the same room, or it is not over yet: then the mix has to be exact
MIXED, MIXED_ALIKE = 0.16, 0.1       # of that: what the mix of the two leaves unexplained
STEADY = 0.2                         # how far the share of the next shot may be from growing evenly
DIMMED = 0.35                        # of it: with less left once the light is evened out, one picture only gets darker or brighter
PLAIN = 7.0                          # grey levels: a picture with less in it is black or white. That is a fade


def _only_the_light(one: np.ndarray, other: np.ndarray, apart: float) -> bool:
    slope = float(((one - one.mean()) * (other - other.mean())).mean() / one.var())
    return float(np.abs(other - other.mean() - slope * (one - one.mean())).mean()) < DIMMED * apart


def melting(pictures: np.ndarray, lengths: Sequence[int] = LENGTHS) -> List[Tuple[int, int]]:
    """``(last picture of the one shot, first of the next)`` for every dissolve in ``pictures``, grey ones at ``FPS``."""
    found: List[Tuple[float, int, int]] = []
    for length in lengths:
        for at in range(len(pictures) - length):
            one, other = pictures[at], pictures[at + length]
            step = other - one
            apart = float(np.abs(step).mean())
            if apart < ALIKE or one.std() < PLAIN or other.std() < PLAIN:
                continue
            between = pictures[at + 1:at + length] - one
            share = (between * step).sum(axis=(1, 2)) / float((step * step).sum())
            uneven = np.abs(share - np.arange(1, length) / length)
            if uneven.max() > STEADY:
                continue
            left = np.abs(between - share[:, None, None] * step).mean(axis=(1, 2)) / apart
            if left.max() <= (MIXED if apart >= DIFFERENT else MIXED_ALIKE) and not _only_the_light(one, other, apart):
                found.append((float(left.mean() + uneven.mean()) - 0.006 * length, at, at + length))
    kept: List[Tuple[int, int]] = []
    for _, first, last in sorted(found):
        if all(last <= a or first >= b for a, b in kept):
            kept.append((first, last))
    return sorted(kept)


def melted_edge(frames: np.ndarray, fps: float, most: float) -> int:
    """How many of the first ``frames`` belong to a dissolve that is still going on, or to the shot before it. 0 where there is
    none, or where it takes more than ``most`` seconds. The other end: hand the frames over backwards."""
    if fps <= 0 or len(frames) < 4:
        return 0
    at = np.unique(np.round(np.arange(0, len(frames) / fps, 1 / FPS) * fps).astype(int))
    at = at[at < len(frames)]
    small = np.stack([cv2.resize(frames[i].astype(np.float32), SIZE, interpolation=cv2.INTER_AREA) for i in at])
    edges = [last for first, last in melting(small) if last / FPS <= most]
    return int(at[max(edges)]) if edges else 0

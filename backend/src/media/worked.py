"""Where on a screen the work is done.

A code editor, a terminal or a page somebody writes on fills a wide picture and is read in one part of it. Shown whole on a
phone, its letters are too small. What changes from one second to the next, typing, a selection, the next line of ink, tells
which part that is."""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple

import cv2
import numpy as np

CHANGED = 40                 # levels between two looks
RIM = 0.07                   # of the height, above and below: menus and status bars
ALL_OF_IT = 0.12             # of the picture changes: another page, a scroll, a camera that moves
FEWEST = 4                   # looks at which something was done
HOLDS = 0.85                 # of what was done is in the part
ROOM = 0.04                  # of the width on either side of it
INK = 90                     # levels from the ground: letters
GAP = 0.03                   # of the width between two words of one line
EDGE = 0.012                 # of the width: air between where a line begins and the edge
BLACK = 24                   # levels: nothing is lighter in a black bar
BAR = 0.015                  # of the width, on both sides
CUT_MOST = 0.2               # of the looks a changing line may be cut through


def _marks(rows: np.ndarray, reach: int) -> List[List[int]]:
    found: List[List[int]] = []
    for at in rows:
        if found and at - found[-1][1] <= reach:
            found[-1][1] = int(at)
        else:
            found.append([int(at), int(at)])
    return found


def _frame_diff_max(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if a.dtype == np.uint8 and a.ndim == 3 and a.shape[2] == 3:
        d = cv2.absdiff(a, b)
        return cv2.max(cv2.max(d[:, :, 0], d[:, :, 1]), d[:, :, 2])
    return np.abs(a.astype(np.int16) - b.astype(np.int16)).reshape(a.shape[0], a.shape[1], -1).max(axis=2)


def _lines(picture: np.ndarray, changed: np.ndarray) -> List[Tuple[float, float]]:
    """From where to where the written lines go in which something changed."""
    width, found = picture.shape[1], []
    for top, bottom in _marks(np.flatnonzero(changed.sum(axis=1) >= 2), 2):
        if not 3 <= bottom - top <= 0.15 * len(picture):
            continue
        strip = picture[top:bottom + 1]
        if strip.dtype == np.uint8 and strip.ndim == 3 and strip.shape[2] == 3:
            q = strip >> 4
            packed = (q[:, :, 0].astype(np.uint16) << 8) | (q[:, :, 1].astype(np.uint16) << 4) | q[:, :, 2]
            top_bin = int(np.bincount(packed.ravel(), minlength=4096).argmax())
            bg = ((top_bin >> 8) * 16 + 8, ((top_bin >> 4) & 15) * 16 + 8, (top_bin & 15) * 16 + 8, 0)
            d = cv2.absdiff(strip, bg)
            away = cv2.max(cv2.max(d[:, :, 0], d[:, :, 1]), d[:, :, 2])
        else:
            part = strip.astype(np.int16)
            coarse, counts = np.unique((part // 16).reshape(-1, part.shape[2]), axis=0, return_counts=True)
            away = np.abs(part - (coarse[counts.argmax()] * 16 + 8)).max(axis=2)
        ink = (away > INK).sum(axis=0) >= 2
        here = changed[top:bottom + 1].any(axis=0)
        found += [(a / width, (b + 1) / width) for a, b in _marks(np.flatnonzero(ink | here), int(GAP * width)) if here[a:b + 1].sum() >= 4]
    return found


def done_between(before: np.ndarray, now: np.ndarray) -> Optional[Tuple[float, float]]:
    """From where to where, across, a screen changed between two looks. None when nothing did, or all of it."""
    rim = int(RIM * len(now))
    changed = _frame_diff_max(now[rim:-rim], before[rim:-rim]) > CHANGED
    if changed.sum() < 12 or changed.mean() > ALL_OF_IT:
        return None
    columns = np.flatnonzero(changed) % now.shape[1]
    low, high = np.percentile(columns, (10, 90))
    return float(low + 0.5) / now.shape[1], float(high + 0.5) / now.shape[1]


def done_at(before: np.ndarray, now: np.ndarray) -> Optional[float]:
    """The middle of that."""
    span = done_between(before, now)
    return sum(span) / 2 if span else None


def between_bars(looks: Sequence[np.ndarray]) -> Tuple[float, float]:
    """From where to where the picture goes: a narrower recording stands between two black bars."""
    lit = np.flatnonzero(np.max([look.max(axis=(0, 2)) for look in looks], axis=0) > BLACK)
    if not len(lit):
        return 0.0, 1.0
    width = looks[0].shape[1]
    left, right = int(lit[0]) / width, (int(lit[-1]) + 1) / width
    return (left, right) if min(left, 1 - right) >= BAR else (0.0, 1.0)


def _done(looks: Sequence[np.ndarray]) -> Optional[Tuple[int, int, List[List[Tuple[float, float]]]]]:
    """``(first column, how many)`` of the narrowest part that holds most of the work, and the lines changed at each look."""
    done, lines, moved = [], [], 0
    for before, now in zip(looks, looks[1:]):
        changed = _frame_diff_max(before, now) > CHANGED
        rim = int(RIM * len(changed))
        changed[:rim] = changed[len(changed) - rim:] = False
        if changed.mean() > ALL_OF_IT:
            moved += 1
        elif changed.sum() >= 8:
            columns = changed.sum(axis=0).astype(float)
            done.append(columns / columns.sum())     # a second in which a page fills up counts no more than one with a word
            lines.append(_lines(now, changed))
    if len(done) < FEWEST or moved > 0.2 * len(looks):
        return None
    held = np.concatenate([[0.0], np.cumsum(np.mean(done, axis=0))])
    width = len(held) - 1
    ends = np.searchsorted(held, held[:-1] + HOLDS)
    size, first = min((int(end) - start, start) for start, end in enumerate(ends) if end <= width)
    return first, size, lines


def where(looks: Sequence[np.ndarray]) -> Optional[Tuple[float, float]]:
    """From where to where the work is done, in shares of the width."""
    found = _done(looks)
    return found and (found[0] / looks[0].shape[1], (found[0] + found[1]) / looks[0].shape[1])


_UNSET: Any = object()


def part(
    looks: Sequence[np.ndarray],
    levels: Sequence[float],
    *,
    done: Any = _UNSET,
    bars: Optional[Tuple[float, float]] = None,
) -> Optional[Tuple[float, float]]:
    """``(size, left edge)`` of the part of the width in which the work is done, the size being one of ``levels``. None when
    it is done all over the picture. ``looks``: pictures of one shot, about a second apart."""
    found = _done(looks) if done is _UNSET else done
    if found is None:
        return None
    (first, size, lines), width = found, looks[0].shape[1]
    begins, ends = between_bars(looks) if bars is None else bars
    for level in levels:
        if level < size / width + 2 * ROOM or level > ends - begins:
            continue
        # It has room to spare, and slides to where it cuts the fewest of the lines.
        middle, slack = (first + size / 2) / width - level / 2, (level - size / width) / 2
        spots = [min(max(middle + slack * step / 8, begins), ends - level) for step in range(-8, 9)]

        def cut(left: float) -> int:
            """Looks in which a line is cut through; twice as bad where it begins, which is read first."""
            return sum(max([2 * (a < left + EDGE and left > begins) or b > left + level for a, b in there if min(b, left + level) - max(a, left) > 0.05], default=0)
                       for there in lines)

        left = min(spots, key=lambda at: (cut(at), abs(at - middle)))
        if cut(left) <= CUT_MOST * len(lines):
            return level, left
    return None

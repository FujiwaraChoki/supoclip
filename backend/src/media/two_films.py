"""Two films next to each other in one picture: a split screen of a race, a duel, a before and after.

Whoever cuts such a screen wants both seen. Whole, it is a strip on a phone, and a crop follows one of the two or the bar
between them. The left film goes on top instead, the right one below it, each as wide as the phone.

The edges are straight, stand at the same place in every look, and mirror each other around the middle of the picture.
"""

from __future__ import annotations

from typing import List, NamedTuple, Optional, Sequence, Tuple

import cv2
import numpy as np

Box = Tuple[float, float, float, float]
Panel = Tuple[Tuple[float, float, float, float], Tuple[int, int, int, int], Tuple[()]]

LOOKS = 3                    # at least: a second of film
STEP = 9                     # levels of a colour from one side of an edge to the other
ROWS = (0.15, 0.85)          # of the height: a title may stand over the edge above and below
EDGE = 0.8                   # of those rows show it ...
WIDE, PLAIN, BARRED = 10, 0.2, 0.7   # ... and on both sides of a bar this many columns wide with nothing on it
CLEARER = 0.85               # ... or both of its sides together, where one is faint
BORDER = 0.5                 # ... on the outside, once it is known that there are two films
THIN = 0.05                  # of the width: a border that may be seen on one side only
SEAM = 0.92                  # ... and where the films touch, without a bar between them
BAR = 0.08                   # of the width: the bar, at most
MIRRORED = 0.008             # of the width: how far the two sides of it may be from the middle
QUIET = 0.5                  # of the lines around it, all but a tenth: an edge stands alone, or it is one of a grid or a page
LIVE = 6                     # levels from look to look ...
LIVE_SHARE = 0.06            # ... in so much of both, or it is a menu and not a film
LEAST = 0.55                 # of the height: a film
PANEL = (1080, 960)
TOPS = (960, 880, 1040, 800, 1120, 720, 1200)    # heights of the upper half: the film that needs more gets it
UNEVEN = 0.4                 # what the last of them costs
CUT, CUT_LOW = 0.35, 0.5     # of a film's width may go to fill its part of the phone, and of its height
HEAD = (0.35, 0.15)          # of a face's height that stays in the picture above and below it
APART, LOST = 20, 2.0        # levels; what it costs to lose all of what moves in the looks where most is lost
LINE_ROOM = 0.15             # of a line's height, around it
CUT_BODY = 3.0               # what it costs to cut all of what has to be seen, from head to foot
CUT_FACE, CROSSING, CUT_LINE, CUT_TOP = 4.0, 3.0, 0.1, 0.3      # what it costs to cut a face, to show writing that runs over both films, to cut a line,
                             # and to begin at the lower end, where heads are lost
HEAD_FIRST = 2.0             # times as much, where it is the head: feet may go
INSET = 0.006                # of the width left out at the edges, which are soft


class Films(NamedTuple):
    left: Box
    right: Box


def _absdiff_max_channel(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if a.dtype == np.uint8 and a.ndim == 4 and a.shape[3] == 3:
        n, h, w, c = a.shape
        d = cv2.absdiff(a.reshape(n * h, w, c), b.reshape(n * h, w, c))
        return cv2.max(cv2.max(d[:, :, 0], d[:, :, 1]), d[:, :, 2]).reshape(n, h, w)
    return np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=3)


def _percentile_ge(arr: np.ndarray, q: float, thresh: float) -> np.ndarray:
    """Exact ``np.percentile(arr, q, axis=0) >= thresh`` without full sort."""
    n = arr.shape[0]
    pos = (q / 100.0) * (n - 1)
    lo = int(pos)
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    ge = (arr >= thresh).sum(axis=0)
    if lo == hi or frac == 0.0:
        return ge >= n - lo
    out = ge >= n - lo
    ambig = ge == n - hi
    if ambig.any():
        sub = np.partition(arr[:, ambig], (lo, hi), axis=0)
        a, b = sub[lo].astype(np.float64), sub[hi].astype(np.float64)
        # Match NumPy's _lerp formula exactly.
        interp = b - (1.0 - frac) * (b - a) if frac >= 0.5 else a + frac * (b - a)
        out[ambig] = interp >= thresh
    return out


def _lines(looks: np.ndarray) -> np.ndarray:
    """(height, width): where the picture changes from one column to the next in most looks."""
    step = _absdiff_max_channel(looks[:, :, 2:], looks[:, :, :-2])
    return np.pad(_percentile_ge(step, 30, STEP), ((0, 0), (1, 1)))


def _moves(looks: np.ndarray) -> np.ndarray:
    return _absdiff_max_channel(looks[1:], looks[:-1])


def _rows(looks: np.ndarray, a: int, b: int) -> Tuple[float, float]:
    """From where to where the film between the columns ``a`` and ``b`` runs, where a border stands above and below it."""
    height = looks.shape[1]
    step = _absdiff_max_channel(looks[:, 2:, a:b], looks[:, :-2, a:b])
    line = _percentile_ge(step, 30, STEP).mean(axis=1)
    quarter = height // 5
    top = int(np.argmax(line[:quarter]))
    low = len(line) - 1 - int(np.argmax(line[::-1][:quarter]))
    return ((top + 2) / height if line[top] >= EDGE else 0.0), ((low + 1) / height if line[low] >= EDGE else 1.0)


def find(frames: Sequence[np.ndarray]) -> Optional[Films]:
    """The two films in all of ``frames`` (small, in colour), or None."""
    if len(frames) < LOOKS:
        return None
    looks = np.stack(frames)
    _, height, width = looks.shape[:3]
    lines = _lines(looks[:, int(ROWS[0] * height):int(ROWS[1] * height)])
    line = lines.mean(axis=0)
    # An edge may lie between two columns.
    line = np.maximum(line, np.maximum(np.roll(line, 1), np.roll(line, -1)))
    middle, best = (width - 1) / 2, None
    for half in np.arange(0, BAR / 2 * width, 0.5):
        for off in np.arange(-MIRRORED * width, MIRRORED * width + 0.1, 0.5):
            a, b = int(round(middle + off - half)), int(round(middle + off + half))
            sure = min(line[a], line[b])
            plain = b - a >= WIDE and line[a + 4:b - 3].max() <= PLAIN
            # Beside a dark stage one side of the bar is fainter; the other makes up for it.
            plain = plain or b - a >= WIDE and line[a] + line[b] >= 2 * CLEARER
            if sure >= (BARRED if plain else EDGE if b - a > 3 else SEAM) and (best is None or sure > best[0] + 0.02):
                best = sure, a, b
    if best is None:
        return None
    _, a, b = best
    # A coloured bar with soft sides has more than the two edges: all of it goes.
    bar = [x for x in range(int(middle - BAR / 2 * width), int(middle + BAR / 2 * width) + 1) if line[x] >= EDGE]
    a, b = min([a, *bar]), max([b, *bar])
    around = np.r_[line[int(0.1 * width):max(1, a - 5)], line[b + 6:int(0.9 * width)]]
    if np.percentile(around, 90) > QUIET:
        return None
    moves = _moves(looks) >= LIVE
    if min(np.median(moves[:, :, side].mean(axis=(1, 2))) for side in (slice(None, a), slice(b, None))) < LIVE_SHARE:
        return None
    # A border on the outside is the same on both sides. Next to a dark film one of its edges may be lost.
    outer = [(line[x] + line[width - 1 - x]) / 2 if min(line[x], line[width - 1 - x]) >= BORDER or x <= THIN * width and max(line[x], line[width - 1 - x]) >= EDGE
             else 0.0 for x in range(int(0.12 * width))]
    x = int(np.argmax(outer))
    side = (x + 1) / width if outer[x] else 0.0
    films = []
    for low, high in ((side, a / width), ((b + 1) / width, 1 - side)):
        top, bottom = _rows(looks, int(low * width) + 2, int(high * width) - 2)
        if bottom - top < LEAST:
            return None
        films.append((low + (INSET if low else 0.0), top, high - (INSET if high < 1 else 0.0), bottom))
    return Films(*films)


def _worst(shares: Sequence[float]) -> float:
    """Of the looks in which most is lost: somebody who stands up does so once."""
    return float(np.mean(sorted(shares)[-max(1, len(shares) // 5):]))


def panels(films: Films, frames: Sequence[np.ndarray], faces: Sequence[Sequence[float]], lines: Sequence[Sequence[float]],
           width: int, height: int, bodies: Optional[Sequence[Tuple[float, float]]] = None) -> Optional[Tuple[Panel, Panel]]:
    """((crop, place, ()), the same) in pixels: the left film above, the right one below. ``faces``: (x, y, w, h) in pixels of the
    source; ``lines``: (x0, y0, x1, y1) of what is written, 0-1 of the picture; ``bodies``: for each film, from where to where down
    the picture the people in it are. None where too much of a film would go."""
    looks = np.stack(frames)
    # What stands out from the usual picture, look by look: somebody who gets up is taller for a moment.
    apart = np.abs(looks.astype(np.int16) - np.median(looks, axis=0).astype(np.int16)).max(axis=3) >= APART
    for x0, y0, x1, y1 in (line[:4] for line in lines):
        # A subtitle that changes is no movement.
        apart[:, max(0, int(y0 * looks.shape[1]) - 2):int(y1 * looks.shape[1]) + 3, max(0, int(x0 * looks.shape[2]) - 2):int(x1 * looks.shape[2]) + 3] = False
    best = None
    for top in TOPS:
        spent, blocks, begins = UNEVEN * abs(top - PANEL[1]) / (TOPS[-1] - PANEL[1]), [], 0
        for number, tall in enumerate((top, 2 * PANEL[1] - top)):
            found = _placed(films, number, tall, apart, faces, lines, bodies[number] if bodies else None, width, height)
            if found is None:
                break
            spent += found[0]
            blocks.append((found[1], (0, begins, PANEL[0], tall), ()))
            begins += tall
        if len(blocks) == 2 and (best is None or spent < best[0] - 0.01):
            best = spent, blocks
    return (best[1][0], best[1][1]) if best else None


def _placed(films: Films, number: int, tall: int, apart: np.ndarray, faces: Sequence[Sequence[float]], lines: Sequence[Sequence[float]],
            body: Optional[Tuple[float, float]], width: int, height: int) -> Optional[Tuple[float, Tuple[int, int, int, int]]]:
    """What is lost, and the crop of a film for a panel that is ``tall``."""
    x0, y0, x1, y1 = films[number]
    seam = (films.left[2] + films.right[0]) / 2
    room_w, room_h = (x1 - x0) * width, (y1 - y0) * height
    w = min(room_w, room_h * PANEL[0] / tall)
    h = w * tall / PANEL[0]
    if w / room_w < 1 - CUT or h / room_h < 1 - CUT_LOW:
        return None
    part = apart[:, int(y0 * apart.shape[1]):int(y1 * apart.shape[1]), int(x0 * apart.shape[2]):int(x1 * apart.shape[2])]
    upright = h < room_h
    profile = part.sum(axis=2 if upright else 1).astype(float)
    # A few moving pixels are no movement.
    profile[profile.sum(axis=1) < 0.005 * part[0].size] = 0.0
    size, room = (h, room_h) if upright else (w, room_w)
    own = [f for f in faces if x0 * width <= f[0] + f[2] / 2 <= x1 * width and y0 * height <= f[1] + f[3] / 2 <= y1 * height]

    def cost(at: float) -> float:
        a, b = (int(round(v / room * profile.shape[1])) for v in (at, at + size))
        lost = (profile[:, :a].sum(axis=1) + profile[:, b:].sum(axis=1)) / np.maximum(profile.sum(axis=1), 1.0)
        spent = float(lost.mean()) + LOST * _worst(lost)
        low = (y0 * height if upright else x0 * width) + at
        cut = []
        for f in own:
            a, b = (f[1] - HEAD[0] * f[3], f[1] + (1 + HEAD[1]) * f[3]) if upright else (f[0], f[0] + f[2])
            cut.append((max(0.0, low - a) + max(0.0, b - low - size)) / max(b - a, 1.0))
        if cut:
            spent += CUT_FACE * _worst(cut)
        if upright:
            spent += CUT_TOP * at / max(room - size, 1.0)
            if body:
                a, b = max(body[0], y0) * height, min(body[1], y1) * height
                spent += CUT_BODY * (HEAD_FIRST * max(0.0, low - a) + max(0.0, b - low - size)) / max(b - a, 1.0)
            for line in lines:
                a, b = line[1] * height, line[3] * height
                a, b = a - LINE_ROOM * (b - a), b + LINE_ROOM * (b - a)
                seen = max(0.0, min(b, low + size) - max(a, low)) / max(b - a, 1.0)
                if line[0] < seam - 0.02 and line[2] > seam + 0.02:
                    spent += CROSSING * (0.5 + seen / 2 if seen > 0.02 else 0.0)
                elif x0 <= (line[0] + line[2]) / 2 <= x1 and 0.05 < seen < 0.95:
                    spent += CUT_LINE
        return spent

    lost, at = min((round(cost(float(v)), 3), float(v)) for v in np.linspace(0.0, room - size, 25))
    x, y = x0 * width + (0 if upright else at), y0 * height + (at if upright else 0)
    return lost, (int(x + 1) // 2 * 2, int(y + 1) // 2 * 2, int(w) // 2 * 2, int(h) // 2 * 2)


def highest(films: Films, frames: Sequence[np.ndarray]) -> List[int]:
    """For each film, the look in which most is going on in its upper half: a lifter stands upright for one second of ten, and
    whoever sees only the others thinks that he crouches."""
    looks = np.stack(frames)
    apart = np.abs(looks.astype(np.int16) - np.median(looks, axis=0).astype(np.int16)).max(axis=3) >= APART
    found = []
    for x0, y0, x1, y1 in films:
        middle = int((y0 + y1) / 2 * apart.shape[1])
        found.append(int(apart[:, int(y0 * apart.shape[1]):middle, int(x0 * apart.shape[2]):int(x1 * apart.shape[2])].sum(axis=(1, 2)).argmax()))
    return found


def middles(films: Films, frames: Sequence[np.ndarray]) -> Tuple[float, float]:
    """Where in the picture (0-1 of the width) something moves in the left film, and in the right one."""
    moves = _moves(np.stack(frames)) >= LIVE
    found = []
    for x0, _, x1, _ in films:
        columns = moves[:, :, int(x0 * moves.shape[2]):int(x1 * moves.shape[2])].sum(axis=(0, 1))
        share = float((columns * np.arange(len(columns))).sum() / max(columns.sum(), 1)) / len(columns) if columns.sum() else 0.5
        found.append(x0 + (x1 - x0) * share)
    return found[0], found[1]

"""A speaker with words beside them, on a phone.

Shown whole, such a shot is a strip between two blurred bands. The words get a panel of their own above the speaker, both as
wide as the screen; and words that only repeat what is being said are not needed next to captions that say it too."""

from __future__ import annotations

import re
from typing import Any, List, Optional, Sequence, Tuple

import numpy as np

Box = Tuple[float, float, float, float]             # (x0, y0, x1, y1), 0-1 of the picture
Panel = Tuple[Tuple[int, int, int, int], Tuple[int, int, int, int], tuple]      # as a block of media/slides.py

LINE_LEAST = 0.05             # of the height: a line of a title
ABOVE = 0.8                   # what begins lower is a subtitle
BELOW_LEAST = 0.03            # of the height: a line of a passage that runs under the speaker
UNDER = (0.55, 0.3)           # such a passage begins below this, and is at most this tall
UNDER_PANEL = (180, 700)      # height of its panel
UNDER_LEAST = 0.68            # of the height the speaker's panel shows: closer than that and it is blurred
UNDER_ROOM = 0.02             # of the height between its first line and what the speaker's panel shows
PLATE_LEVELS = 12             # of a colour: how flat the box is that a passage is written on
PLATE_WIDE = 0.55             # of a row is that colour
PLATE_TALL = (0.12, 0.42)     # of the height
PLATE_APART = 40              # levels between the box and what stands above it
BANNER_WIDE, SIGN_WIDE = 0.5, 0.35     # of the width: a line of a banner under the speaker, and what hangs on the wall behind them
PLATE_LINE = 0.3              # of the width: its longest line, at least
LOOKS = 16
STEADY = 0.12                 # of the looks, and two at least: a line seen less often is in motion or a mistake
ASTRAY = 0.22                 # of the panel's width: a speaker whose face comes this near its edge is followed
PAGE_ROWS = 3                 # lines one below the other
CLEAR = 0.012                 # of the width between the words and the crop
MARGIN = 0.03                 # of the width around the words
PANEL = (520, 860)            # height of the panel with the words, of 1920
PICTURE_PANEL = 1000          # ... and the same for a photo, at most
PICTURE_EDGE = 0.008          # of the width that is left out at a photo's edges, where its box is not exact
PICTURE_CUT = 0.25            # of it may go to fill the panel
PICTURE_HEAD = 0.3            # of what is cut from a tall photo, this much goes at the top
BODY = (2.3, 3.6)             # heights of the face that the speaker's panel shows
HEAD = 0.36                   # where the middle of the face stands in it
HOPS = (0.15, 0.2)            # the largest face is elsewhere by this share of the width, in more than this share of the looks: an audience
ASIDE = 0.3                   # of the panel's width: at least this much on either side of the middle of the face
SPOKEN = 0.6                  # of the words


def _words(text: Any) -> List[str]:
    return [word for word in (re.sub(r"[\W_]+", "", part).casefold() for part in str(text or "").split()) if word]


def spoken(title: Any, said: str) -> bool:
    words, heard = _words(title), set(_words(said))
    return bool(words) and sum(word in heard for word in words) >= SPOKEN * len(words)


def _union(boxes: Sequence[Box]) -> Box:
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def on_a_plate(frame: np.ndarray) -> bool:
    """Whether a passage stands in a box of one colour across the lower part of the picture: a verse, a quote. Its words cannot
    be painted out like subtitles; what would be left is the empty box."""
    from .caption_paint import detect_text_in_frame, join_pieces

    height, width = frame.shape[:2]
    top = int(0.45 * height)
    rows = frame[top:].astype(np.int16)
    colours = np.median(rows, axis=1)
    flat = (np.abs(rows - colours[:, None]).max(axis=2) <= PLATE_LEVELS).mean(axis=1) >= PLATE_WIDE
    best, begin, last = (0, 0), None, 0
    for y in range(len(rows)):
        if not flat[y]:
            continue
        if begin is None or y - last > 0.05 * height or np.abs(colours[y] - colours[begin]).max() > PLATE_LEVELS:
            begin = y
        last = y
        best = max(best, (y + 1 - begin, begin))
    tall, begin = best
    if not PLATE_TALL[0] * height <= tall <= PLATE_TALL[1] * height:
        return False
    # What is above it, past a frame around the box.
    above = frame[max(0, top + begin - int(0.09 * height)):max(1, top + begin - int(0.05 * height))].astype(np.int16)
    if (np.abs(above - colours[begin]).max(axis=2) > PLATE_APART).mean() < 0.7:
        return False
    low, high = (top + begin) / height - 0.01, (top + begin + tall) / height + 0.01
    return any(low <= (line[1] + line[3]) / 2 <= high and line[2] - line[0] >= PLATE_LINE
               for line in join_pieces(detect_text_in_frame(frame), width / height))


def _rows(lines: Sequence[Box]) -> int:
    rows: List[float] = []
    for line in sorted(lines, key=lambda b: b[1]):
        if not rows or line[1] - rows[-1] > 0.6 * (line[3] - line[1]):
            rows.append(line[1])
    return len(rows)


def speaker(faces: Sequence[Tuple[float, Sequence[Any]]], start: float, end: float, width: int, height: int) -> Optional[Box]:
    """The face of the one who speaks in a shot. None when it is somebody else every time."""
    people = [max(there, key=lambda f: f[2] * f[3]) for t, there in faces if start <= t <= end and len(there)]
    if len(people) < 2:
        return None
    middles = [(face[0] + face[2] / 2) / width for face in people]
    if sum(abs(b - a) > HOPS[0] for a, b in zip(middles, middles[1:])) > HOPS[1] * (len(middles) - 1):
        return None
    x, y, w, h = (float(np.median([face[i] for face in people])) for i in range(4))
    return x / width, y / height, (x + w) / width, (y + h) / height


def words_and_face(frames: Sequence[np.ndarray], times: Sequence[float], faces: Sequence[Tuple[float, Sequence[Any]]],
                   start: float, end: float, width: int, height: int) -> Optional[Tuple[Box, Box, int]]:
    """Where the big words stand during a shot, where the speaker's face is, and how many lines there are."""
    from .caption_paint import detect_text_in_frame, join_pieces

    edge = min(0.2, 0.1 * (end - start))
    looks = [i for i, t in enumerate(times) if start + edge <= t <= end - edge]
    looks = looks[::max(1, len(looks) // LOOKS)]
    if len(looks) < 2:
        return None
    seen = [[line for line in join_pieces(detect_text_in_frame(frames[i]), width / height)
             if line[3] - line[1] >= (LINE_LEAST if line[1] < UNDER[0] else BELOW_LEAST)] for i in looks]

    lines = []
    for line in [line for frame in seen for line in frame]:
        middle = (line[1] + line[3]) / 2
        # Lines come one after the other, and grow word by word: what counts is where most looks end.
        same = [[o for o in other if abs((o[1] + o[3]) / 2 - middle) < 0.03 and min(o[2], line[2]) > max(o[0], line[0])] for other in seen]
        if sum(map(bool, same)) >= max(2, STEADY * len(seen)):
            alike = [o for other in same for o in other]
            lines.append(tuple(float(np.percentile([o[i] for o in alike], 20 if i < 2 else 80)) for i in range(4)))
    if not any(line[1] < ABOVE for line in lines):
        return None
    face = speaker(faces, start, end, width, height)
    if not lines or face is None:
        return None
    # A page on one side of the speaker, and on the other a single line: the sign on the studio's wall.
    left, right = [b for b in lines if b[2] <= face[0]], [b for b in lines if b[0] >= face[2]]
    if len(left) + len(right) == len(lines) and min(_rows(left), _rows(right)) == 1 and max(_rows(left), _rows(right)) >= PAGE_ROWS:
        lines = max(left, right, key=_rows)
    # A banner under the speaker, and above it only signs on the studio's wall.
    top = min((b[1] for b in lines if b[2] - b[0] >= BANNER_WIDE and b[1] >= max(UNDER[0], face[3])), default=None)
    low = [b for b in lines if top is not None and b[1] >= top - BELOW_LEAST]
    if low and all(b[2] - b[0] <= SIGN_WIDE for b in lines if b not in low):
        lines = low
    return _union(lines), face, _rows(lines)


def clear_of(words: Box, face: Box, share: float) -> bool:
    """Whether the full-height crop around the face shows nothing of the words."""
    middle = min(max((face[0] + face[2]) / 2, share / 2), 1 - share / 2)
    return words[2] <= middle - share / 2 - CLEAR or words[0] >= middle + share / 2 + CLEAR


def _under(words: Box, face: Box, width: int, height: int) -> Optional[Tuple[Panel, Panel]]:
    """A passage that runs under the speaker: the speaker above, close, and the passage below as wide as the screen."""
    x0, x1 = max(0.0, words[0] - MARGIN) * width, min(1.0, words[2] + MARGIN) * width
    pad = 0.6 * MARGIN * width
    y0, y1 = max(0.0, words[1] * height - pad), min(float(height), words[3] * height + pad)
    low_h = int(min(max(1080 * (y1 - y0) / (x1 - x0), UNDER_PANEL[0]), UNDER_PANEL[1])) // 2 * 2
    w = x1 - x0
    h = w * low_h / 1080
    if h > height - y0 + pad:
        return None
    y = min(y0 - (h - (y1 - y0)) / 2, height - h)
    top_h = 1920 - low_h
    face_h, middle = (face[3] - face[1]) * height, (face[0] + face[2]) / 2 * width
    # Down to the passage, and from there up as far as the panel's shape asks for.
    body = min(max(BODY[1] * face_h, UNDER_LEAST * height), (words[1] - UNDER_ROOM) * height, min(middle, width - middle) / ASIDE * top_h / 1080)
    if body < 1.5 * face_h:
        return None
    bw = body * 1080 / top_h
    bx = min(max(middle - bw / 2, 0), width - bw)
    by = min(max((face[1] + face[3]) / 2 * height - HEAD * body, 0), (words[1] - UNDER_ROOM) * height - body)
    even = lambda *values: tuple(int(v) // 2 * 2 for v in values)       # noqa: E731
    return (even(bx, by, bw, body), (0, 0, 1080, top_h), ()), (even(x0, y, w, h), (0, top_h, 1080, low_h), ())


def runs_under(words: Box, face: Box) -> bool:
    return words[1] >= max(UNDER[0], face[3]) and words[3] - words[1] <= UNDER[1]


def following(blocks: Tuple[Panel, Panel], words: Box, face: Box, faces: Sequence[Tuple[float, Sequence[Any]]],
              start: float, end: float, width: int, board: bool = False) -> Tuple[Panel, Panel]:
    """``blocks`` with a speaker who walks kept in their panel: its left edge becomes ``(time, left)`` keyframes."""
    from .aim import _path

    under = runs_under(words, face)
    speaker, text = blocks if under else blocks[::-1]
    (x, y, w, h), place, paint = speaker
    middles = [(t, (lead[0] + lead[2] / 2) / width) for t, there in faces if start <= t <= end and len(there)
               for lead in [max(there, key=lambda f: f[2] * f[3])]]
    if len(middles) < 2 or sum(x + ASTRAY * w <= m * width <= x + (1 - ASTRAY) * w for _, m in middles) >= 0.97 * len(middles):
        return blocks
    path = _path(middles, start, end, width, w)
    low, high = (0.0, width - w) if under or board else (0.0, (words[0] - CLEAR) * width - w) if words[0] >= face[2] else ((words[2] + CLEAR) * width, width - w)
    if not isinstance(path, list):
        path = [(start, path)]
    moved = ((tuple((round(t, 3), round(min(max(left, low), max(low, high)), 1)) for t, left in path), y, w, h), place, paint)
    return (moved, text) if under else (text, moved)


def _filled(picture: Box, width: int, height: int, cut: float) -> Optional[Tuple[Tuple[float, float, float, float], int]]:
    """The crop and the height of a panel that shows a picture and nothing around it, or None where more than ``cut`` of it would go."""
    x, y, w, h = (picture[0] + PICTURE_EDGE) * width, picture[1] * height + PICTURE_EDGE * width, (picture[2] - picture[0] - 2 * PICTURE_EDGE) * width, (picture[3] - picture[1]) * height - 2 * PICTURE_EDGE * width
    if w <= 0 or h <= 0:
        return None
    top_h = int(min(max(1080 * h / w, PANEL[0]), PICTURE_PANEL)) // 2 * 2
    shown_w, shown_h = min(w, h * 1080 / top_h), min(h, w * top_h / 1080)
    if shown_w < (1 - cut) * w or shown_h < (1 - cut) * h:
        return None
    # A portrait has its head in the upper half.
    return (x + (w - shown_w) / 2, y + PICTURE_HEAD * (h - shown_h), shown_w, shown_h), top_h


def panels(words: Box, face: Box, width: int, height: int, cut: float = 0.0, filled: bool = False, board: bool = False) -> Optional[Tuple[Panel, Panel]]:
    """The words above, the speaker below, or None where one cannot be shown without a piece of the other. Of a picture that is
    taller than the panel, up to ``cut`` of its height may go. ``filled``: a photo, which fills its panel to the edges where it can.
    ``board``: they stand in the speaker's room, on a board that may be behind them in their own panel."""
    if runs_under(words, face):
        return _under(words, face, width, height)
    right = words[0] >= face[2] + CLEAR
    if not right and words[2] > face[0] - CLEAR:
        return None
    side = (face[2] + CLEAR, 1.0) if right else (0.0, face[0] - CLEAR)
    room = (side[1] - side[0]) * width
    wide, tall = (words[2] - words[0] + 2 * MARGIN) * width, min((words[3] - words[1]) * height + 2 * MARGIN * width, height)
    wide = min(wide, room)
    if (words[2] - words[0]) * width > wide:
        return None
    top_h = int(min(max(1080 * tall / wide, PANEL[0]), PANEL[1])) // 2 * 2
    # The panel's shape around the words: wider or taller than they need, but not past the speaker or the picture.
    w = max(wide, tall * 1080 / top_h)
    tight = _filled(words, width, height, max(cut, PICTURE_CUT)) if filled else None
    if tight is None and w > room * 1.02 and room * top_h / 1080 < tall * (1 - cut):
        return None
    w = min(w, room, height * 1080 / top_h)
    h = w * top_h / 1080
    x = min(max((words[0] + words[2]) / 2 * width - w / 2, side[0] * width), side[1] * width - w)
    y = min(max((words[1] + words[3]) / 2 * height - h / 2, 0), height - h)
    if cut:
        # What is written under a picture is not cut through, where there is room above it.
        y = max(0.0, min(y, words[3] * height + CLEAR * width - h))
    if tight:
        (x, y, w, h), top_h = tight

    low_h = 1920 - top_h
    middle, face_h = (face[0] + face[2]) / 2 * width, (face[3] - face[1]) * height
    left_edge, right_edge = (0.0, float(width)) if board else (0.0, (words[0] - CLEAR) * width) if right else ((words[2] + CLEAR) * width, float(width))
    # The face need not stand in the middle: beside big words it moves over.
    bw = min(min(BODY[1] * face_h, height) * 1080 / low_h, right_edge - left_edge, (middle - left_edge) / ASIDE, (right_edge - middle) / ASIDE)
    body = bw * low_h / 1080
    if body < BODY[0] * face_h and body < (0.8 if tight else 0.9) * height:
        return None
    if body < face_h * 1.5:
        return None
    bx = min(max(middle - bw / 2, left_edge), right_edge - bw)
    by = min(max((face[1] + face[3]) / 2 * height - HEAD * body, 0), height - body)
    even = lambda *values: tuple(int(v) // 2 * 2 for v in values)       # noqa: E731
    return (even(x, y, w, h), (0, 0, 1080, top_h), ()), (even(bx, by, bw, body), (0, top_h, 1080, low_h), ())

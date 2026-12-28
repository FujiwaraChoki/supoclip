"""Film beside a panel of one colour with a few big words on it: a quiz question next to a street interview.

Shown whole on a phone, it is mostly the panel, and the film is a strip. Cropped, one of the two is cut through. The words go
on top instead, on their own colour, and the film below them as wide as the screen.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from .common import logger

LOOKS = 24
FLAT = 14                     # levels a pixel may differ from the colour of the panel
PANEL_FLAT = 0.6              # of a column of the panel is that colour: the rest is writing
PANEL_SHARE = 0.9             # of those columns, up to the edge of the film
WIDE = (0.3, 0.66)            # of the picture: the panel
FILM_FLAT = 0.35              # of the film may happen to have that colour ...
FILM_ROWS = 0.75              # ... and in this share of its rows, at the top and at the bottom too, it is something else
SEAM = 0.4                    # of the rows change from one column to the next where the two meet
LINE_LEAST = 0.045            # of the height: a line of the words. A name or a logo is smaller
LINE_WIDE = (0.03, 0.6)        # ... unless it is at least this tall and goes over this much of the panel
LINES_MOST = 5
NAME_FROM = 0.8               # of the height: a name or a logo stands below this ...
NAME_WIDE = 0.65              # ... and is this much shorter than the widest line of the words
WORDS_TALL = 0.62             # of the height, at most
SEEN = 0.15                   # of the looks: a line seen less often is flying in
ROOM = (72, 48)               # pixels around the words on the phone, left and right, above and below
CAPTION_Y = 0.72              # over the film, below the faces
STRIP = (340, 640)            # height of the words' part, of 1920


class Beside(NamedTuple):
    panel: Tuple[float, float]              # from where to where, 0-1 of the width
    film: Tuple[float, float]
    colour: Tuple[int, int, int]            # blue, green, red
    words: Tuple[float, float, float, float]


def panel_beside(frames: np.ndarray) -> Optional[Tuple[Tuple[float, float], Tuple[float, float], np.ndarray]]:
    """The panel, the film, and the colour of the panel, from small colour frames (n, h, w, 3)."""
    if frames.ndim != 4 or len(frames) < 4:
        return None
    count, height, width = frames.shape[:3]
    for left in (True, False):
        edge = frames[:, :, :max(2, width // 50)] if left else frames[:, :, -max(2, width // 50):]
        colour = np.median(edge.reshape(-1, 3), axis=0)
        flat = np.abs(frames.astype(np.int16) - colour).max(axis=3) <= FLAT            # (n, h, w)
        columns = np.median(flat.mean(axis=1), axis=0)                                  # of a usual frame
        columns = columns if left else columns[::-1]
        # The film begins where most rows leave the colour from one column to the next.
        steps = columns[:-2] - columns[2:]
        first, last = int(WIDE[0] * width), int(WIDE[1] * width)
        seam = first + int(np.argmax(steps[first:last]))
        if steps[seam] < SEAM:
            continue
        seam += 1
        if (columns[:seam - 1] >= PANEL_FLAT).mean() < PANEL_SHARE:
            continue
        film = flat[:, :, seam + 2:] if left else flat[:, :, :width - seam - 2]
        rows = np.median(film.mean(axis=2), axis=0) <= 1 - FILM_FLAT
        tenth = max(1, height // 10)
        if film.mean() > FILM_FLAT or min(rows.mean(), rows[:tenth].mean(), rows[-tenth:].mean()) < FILM_ROWS:
            continue
        share = seam / width
        return ((0.0, share), (share, 1.0), colour) if left else ((1 - share, 1.0), (0.0, 1 - share), colour)
    return None


def _together(lines: Sequence[Sequence[float]], panel: float) -> List[Sequence[float]]:
    """The lines without a name or a logo: something short at the very bottom, also where nothing else is written on the ``panel``."""
    widest = max([line[2] - line[0] for line in lines if line[1] < NAME_FROM] or [panel])
    return [line for line in lines if not (line[1] >= NAME_FROM and line[2] - line[0] < NAME_WIDE * widest)]


def words_on(frames: Sequence[np.ndarray], panel: Tuple[float, float]) -> Optional[Tuple[float, float, float, float]]:
    """Where the big words stand on the panel in the course of the clip: (x0, y0, x1, y1), 0-1 of the picture."""
    from .caption_paint import detect_text_in_frame, join_pieces

    aspect, across = frames[0].shape[1] / frames[0].shape[0], panel[1] - panel[0]

    def large(line: Sequence[float]) -> bool:
        return line[3] - line[1] >= LINE_LEAST or line[3] - line[1] >= LINE_WIDE[0] and line[2] - line[0] >= LINE_WIDE[1] * across

    seen = [[line for line in join_pieces(detect_text_in_frame(frame), aspect)
             if panel[0] - 0.01 <= line[0] and line[2] <= panel[1] + 0.01 and large(line)] for frame in frames]

    def same(one: Sequence[float], other: Sequence[float]) -> bool:
        return all(abs(a - b) <= 0.02 for a, b in zip(one[:4], other[:4]))

    kept = [[line for line in lines if sum(any(same(line, other) for other in others) for others in seen) >= max(2, SEEN * len(seen))] for lines in seen]
    lines = _together([line for frame in kept for line in frame], across)
    if not lines or max(sum(line in lines for line in frame) for frame in kept) > LINES_MOST:
        return None
    box = tuple(float(pick(line[i] for line in lines)) for i, pick in enumerate((min, min, max, max)))
    return box if box[3] - box[1] <= WORDS_TALL else None  # type: ignore[return-value]


def find(frames: np.ndarray) -> Optional[Beside]:
    found = panel_beside(frames)
    if found is None:
        return None
    panel, film, colour = found
    words = words_on(list(frames), panel)
    return Beside(panel, film, tuple(int(c) for c in colour), words) if words else None  # type: ignore[arg-type]


def layout(beside: Beside, width: int, height: int) -> Dict[str, Any]:
    """The filter graph, and what goes where, in pixels: [[crop, place], ...] with the words first."""
    def even(value: float) -> int:
        return int(value) // 2 * 2

    # A pixel or two of the soft edge between the two stays out of the film.
    film_x0, film_x1 = beside.film[0] * width + (4 if beside.film[0] else 0), beside.film[1] * width - (4 if beside.film[1] < 1 else 0)
    film_w = film_x1 - film_x0
    top_h = even(min(max(1920 - 1080 * height / film_w, STRIP[0]), STRIP[1]))
    low_h = 1920 - top_h
    crop_w = min(film_w, height * 1080 / low_h)
    crop_h = min(height, crop_w * low_h / 1080)
    film = (even(film_x0 + (film_w - crop_w) / 2 + 1), even((height - crop_h) / 2), even(crop_w), even(crop_h))

    pad = 0.012 * width
    x0, x1 = max(beside.panel[0] * width, beside.words[0] * width - pad), min(beside.panel[1] * width, beside.words[2] * width + pad)
    y0, y1 = max(0.0, beside.words[1] * height - pad), min(float(height), beside.words[3] * height + pad)
    words = (even(x0), even(y0), even(x1 - x0), even(y1 - y0))
    scale = min((1080 - 2 * ROOM[0]) / words[2], (top_h - 2 * ROOM[1]) / words[3])
    size = even(words[2] * scale), even(words[3] * scale)
    place = even((1080 - size[0]) / 2), even((top_h - size[1]) / 2)
    blue, green, red = beside.colour
    graph = (
        f"[0:v]split=2[sp_a][sp_b];"
        f"[sp_a]crop={words[2]}:{words[3]}:{words[0]}:{words[1]},scale={size[0]}:{size[1]}:flags=lanczos,"
        f"pad=1080:{top_h}:{place[0]}:{place[1]}:color=0x{red:02x}{green:02x}{blue:02x},setsar=1[sp_top];"
        f"[sp_b]crop={film[2]}:{film[3]}:{film[0]}:{film[1]},scale=1080:{low_h}:flags=lanczos,setsar=1[sp_low];"
        "[sp_top][sp_low]vstack=inputs=2[vout]")
    return {"video_filter": graph, "top": top_h, "caption_y": CAPTION_Y, "crops": [list(words), list(film)]}


def choose(input_path: Path, width: int, height: int, **slice_kwargs: Any) -> Optional[Dict[str, Any]]:
    """The layout for this clip, or None where it shows no such thing."""
    from .frame_pack import get_clip_frame_pack

    if width < 1.5 * height:
        return None
    pack = get_clip_frame_pack(input_path, create=True, **slice_kwargs)
    if pack is None or pack.count < 4:
        return None
    beside = find(pack.sample_uniform_bgr(LOOKS))
    if beside is None:
        return None
    found = layout(beside, width, height)
    logger.info("Words beside a film: panel %.2f-%.2f, words %s, strip %d px", *beside.panel, [round(v, 2) for v in beside.words], found["top"])
    return found

"""Colours, letter heights and outlines read from a frame's pixels, near where and what the model said they are."""

from __future__ import annotations

from typing import Optional, Sequence

import cv2
import numpy as np

SAME_COLOUR = 30.0          # CIELAB distance within which a pixel can be the colour the model named
LEAST_PIXELS = 60
# Em fractions of the fonts a look can have: capitals, small letters, tall small letters, below the line.
PROPORTIONS = {
    "Anton": (0.86, 0.733, 0.86, 0.123), "Archivo Black": (0.688, 0.528, 0.725, 0.197),
    "Poppins": (0.705, 0.561, 0.74, 0.268), "Inter": (0.728, 0.546, 0.728, 0.204),
    "Montserrat": (0.7, 0.517, 0.742, 0.194), "Rubik": (0.7, 0.52, 0.71, 0.19),
    "Instrument Serif": (0.72, 0.516, 0.743, 0.205),
}


def lab(colours: np.ndarray) -> np.ndarray:
    """BGR bytes as CIELAB, any shape that ends in 3."""
    flat = np.asarray(colours, dtype=np.float32).reshape(-1, 1, 3) / 255
    return cv2.cvtColor(flat, cv2.COLOR_BGR2LAB).reshape(np.shape(colours))


def bgr(colour: str) -> np.ndarray:
    return np.array([int(colour[index:index + 2], 16) for index in (5, 3, 1)], dtype=np.uint8)


def difference(one: str, other: str) -> float:
    """How different two hex colours look: 0 the same, 20 clearly another shade, 100 black and white."""
    a, b = lab(np.stack([bgr(one), bgr(other)]))
    return float(np.linalg.norm(a - b))


def near(image: np.ndarray, colour: str, reach: float = SAME_COLOUR) -> np.ndarray:
    return np.linalg.norm(lab(image) - lab(bgr(colour)), axis=-1) < reach


def exact_colour(crops: Sequence[np.ndarray], said: str) -> str:
    """The colour most pixels near ``said`` have, or ``said`` when hardly any are near it."""
    pixels = [crop[near(crop, said)] for crop in crops if crop.size]
    found = np.concatenate(pixels) if pixels else np.empty((0, 3), np.uint8)
    if len(found) < LEAST_PIXELS:
        return said.upper()
    bins, counts = np.unique(found >> 4, axis=0, return_counts=True)
    usual = (bins[counts.argmax()].astype(np.int16) << 4) + 8
    close = found[(np.abs(found.astype(np.int16) - usual) <= 14).all(axis=1)]
    blue, green, red = (int(value) for value in np.median(close, axis=0))
    if min(red, green, blue) >= 243:        # compression leaves white and black a little off
        return "#FFFFFF"
    if max(red, green, blue) <= 14:
        return "#000000"
    return f"#{red:02X}{green:02X}{blue:02X}"


def _letters(line: np.ndarray, colours: Sequence[str]) -> tuple[np.ndarray, list[tuple[int, int]]]:
    """The pixels of the letters on a crop around one line of text, and the rows from top to bottom of each."""
    ink = np.logical_or.reduce([near(line, colour) for colour in colours]).astype(np.uint8)
    _count, labels, stats, _centres = cv2.connectedComponentsWithStats(ink, connectivity=8)
    rows = line.shape[0]
    # Specks are the picture, and what runs over the edge of the crop is as well.
    pieces = [index for index, (_left, top, _wide, tall, area) in enumerate(stats)
              if index and tall >= 0.25 * rows and area >= 12 and top > 0 and top + tall < rows]
    return np.isin(labels, pieces), [(int(stats[index][1]), int(stats[index][1] + stats[index][3])) for index in pieces]


def letters_height(line: np.ndarray, colours: Sequence[str]) -> Optional[int]:
    """Pixels from the top of the tallest letter to the bottom of the lowest."""
    _ink, pieces = _letters(line, colours)
    return max(bottom for _top, bottom in pieces) - min(top for top, _bottom in pieces) if pieces else None


def font_size(font: str, text: str, height: float) -> float:
    """The font size at which ``text`` in ``font`` is ``height`` tall."""
    capital, small, tall, below = PROPORTIONS[font]
    if not any("a" <= letter.lower() <= "z" for letter in text):
        return height / (capital if any(letter.isdigit() for letter in text) else 0.9)
    above = max(small, capital if any(letter.isupper() or letter.isdigit() for letter in text) else 0,
                tall if any(letter in "bdfhklt" for letter in text) else 0)
    return height / (above + (below if any(letter in "gjpqyQ" for letter in text) else 0))


def outline_width(line: np.ndarray, letters: Sequence[str], outline: str) -> int:
    """Pixels of ``outline`` colour around letters of these colours. 0 when they have none."""
    ink, pieces = _letters(line, letters)
    if not pieces:
        return 0
    distance = cv2.distanceTransform((~ink).astype(np.uint8), cv2.DIST_L2, 5)
    dark, width = near(line, outline), 0
    for ring in range(2, max(4, line.shape[0] // 4)):       # the first pixel is where the two colours mix
        here = (distance > ring - 0.5) & (distance <= ring + 0.5)
        if here.sum() < LEAST_PIXELS or dark[here].mean() < 0.7:
            break
        width = ring
    return width

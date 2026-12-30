"""Where the burned-in title goes when a person's head is in its place.

The hook title's home is the top of the frame. A full-height crop of a speaker framed against the top edge puts
the eyes there, and the title sat on them for its four seconds. The rule is the one Dynamic edits already draw
with (fx-core ``hook.ts`` ``placeHook``), so both renders agree:

- the title stays at the top unless it would cover a head there for more than a moment;
- then it goes right beneath that head, when there is room: clear of the captions and of every other head, and
  no lower than ``BENEATH_MAX``. Here it may also sit a little higher, as low as the captions allow, when the
  head is then clear (a large head in the upper tile of a stacked call);
- when that only holds until a camera cut, the title is judged on its opening shot and leaves at the cut (never
  before ``MIN_SHOWN_SECONDS``);
- without room it takes the place, over the whole height it may use, that hides least of any face (hair and chest
  before eyes and mouth), a size smaller when that clears one; it stays at the top when nowhere is clearly better.

A head counts as covered by its box, or by its eyes or mouth alone: a title across the eyes of a close-up hides only
a small share of the face.

``heads_in_composed_picture`` looks at the picture the layout actually composes (crop, pan, zoom, stack), so the
rule needs no knowledge of the layout that made it. ``place_title`` is pure.

``keep_clear`` is the last word on a classic clip (one without Fleece's graphics): it holds the place found above
against every moment of the title's time, also a short one, and against text the source burned in and the platforms'
own controls. A title with no clear place leaves before the face comes, or is not shown at all.

A place the layout chose (a stacked seam, a camera panel's edge) is a home like the top: it is left only when the
title would cover a face there. A position the user chose (a studio offset) never comes through here.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# (x, y, w, h) as fractions of the output frame.
Head = Tuple[float, float, float, float]
# (clip seconds, the heads in the picture then).
HeadSample = Tuple[float, Sequence[Head]]

# == fx-core HOOK_PLACE (frontend/src/lib/fx/core/hook.ts). Heights are fractions of the frame height.
MIN_HEAD = 0.05             # smaller faces are people in the background
COVER_SHARE = 0.18          # a head is covered when the title hides more than this share of its box ...
COVERED_SAMPLES = 0.25      # ... in at least this share of the samples
GAP = 0.02                  # between a chin and the title, and between the title and the captions
CUT_JUMP = 0.1              # the main head moving this far between two samples is a camera cut
MIN_SHOWN_SECONDS = 2.2     # a title that leaves at a camera cut still shows this long
BENEATH_MAX = 0.64          # a title beneath a head ends no lower than this
# Not in fx-core: stepping below text the source burned in may take the title this low (captions permitting).
BELOW_TEXT_MAX = 0.70

# Parts of a face, as height fractions of the detector's box (brow to chin).
EYES = (0.28, 0.50)
LOWER_FACE = (0.50, 0.92)
FEATURE_SHARE = 0.30        # a face is covered too when this share of its eyes, or of its nose and mouth, is hidden
ON_FACE = 0.5               # ... or when this share of the title lies between brow and chin (a face larger than it)
HAIR = 0.35                 # the hair above the box, as a share of its height
HEAD_SHARE = 0.22           # at the top, a title also leaves a head whose hair and forehead it hides this much of
# The least-covered place (``_least_covered``). Costs are per sample; 1 is a hidden pair of eyes.
COST = {"eyes": 1.0, "lower": 0.8, "face": 0.4, "hair": 0.12, "on_face": 0.5}
TEXT_COST = 0.25            # over text the source burned in
SEAM_COST = 0.04            # across the seam of stacked panels
AWAY_COST = 0.05            # per frame height away from home
SMALLER_COST = 0.06         # a smaller title has to earn it
CLEAR_COST = 0.08           # a place this cheap hides nothing that matters
MIN_GAIN = 0.10             # the title leaves its home only for a place at least this much cheaper
SMALLER = 0.8
TOP_MIN = 0.11              # the platforms' own controls are above and below these heights
BOTTOM_MAX = 0.80
STEP = 0.01

# ``keep_clear``
CLOSE_FPS = 8.0             # a head that moves is looked at this often
EYES_CLEAR = 0.10           # share of a pair of eyes a title may touch
MIN_READ_SECONDS = 1.5      # a title that has to leave early is shown this long, or not at all
LEAVE_BEFORE = 0.125        # ... and is gone this long before the face is under it
HUD_COST = 0.10             # over the largest covered share of an element of a game's display
MARGIN_COST = 1.0           # per frame height below ``BOTTOM_MAX``, for a layout that may go there
# Where a camera panel's face is taken to be when the detector saw none in it: (x, y, w, h) of the panel.
PANEL_HEAD = (0.25, 0.05, 0.50, 0.80)
CLOSE_UP = 0.5              # a head found only in the reduced picture is at least this tall

PROBE_FPS = 4.0
PROBE_READ_FPS = 8.0        # frames composed for it: enough that a cut stays within an eighth of a second
PROBE_SIZE = (360, 640)     # the composed 9:16 picture, scaled down for the detector


@dataclass(frozen=True)
class TitlePlacement:
    """``top`` is the title block's top edge (height fraction); ``end`` when it leaves (clip seconds)."""
    top: float
    slot: str               # "top" (its home) | "beneath" | "clear"
    end: float
    scale: float = 1.0      # of the title's size


def _covered_share(card: Head, head: Head) -> float:
    """Share of ``head`` hidden by ``card`` (both in fractions of the same frame, so the same as in pixels)."""
    x0, y0 = max(card[0], head[0]), max(card[1], head[1])
    x1, y1 = min(card[0] + card[2], head[0] + head[2]), min(card[1] + card[3], head[1] + head[3])
    if x1 <= x0 or y1 <= y0 or head[2] <= 0 or head[3] <= 0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / (head[2] * head[3])


def _feature_share(card: Head, head: Head, part: Tuple[float, float]) -> float:
    """Share of one part of a face (``EYES``, ``LOWER_FACE``) hidden by ``card``."""
    return _covered_share(card, (head[0], head[1] + part[0] * head[3], head[2], (part[1] - part[0]) * head[3]))


def _on_face(card: Head, head: Head) -> float:
    """Share of the title's height that lies between a face's brow and chin, times the share of its width reached."""
    top, bottom = head[1] + EYES[0] * head[3], head[1] + LOWER_FACE[1] * head[3]
    rows = max(0.0, min(card[1] + card[3], bottom) - max(card[1], top)) / card[3]
    return rows * max(0.0, min(card[0] + card[2], head[0] + head[2]) - max(card[0], head[0])) / head[2]


def covers(card: Head, head: Head) -> bool:
    """Whether a title there hides a face: a good share of it, its eyes, its mouth, or the middle of a large one."""
    return (_covered_share(card, head) > COVER_SHARE
            or _feature_share(card, head, EYES) > FEATURE_SHARE
            or _feature_share(card, head, LOWER_FACE) > FEATURE_SHARE
            or _on_face(card, head) > ON_FACE)


def _on_features(card: Head, head: Head) -> bool:
    """Stricter than ``covers``, for ``keep_clear``: the eyes hardly touched, and nose and mouth measured where they are,
    in the middle of the face. A short title on the mouth of a face as wide as the frame hides little of its width."""
    x, y, w, h = head
    return (_feature_share(card, (x + 0.1 * w, y, 0.8 * w, h), EYES) > EYES_CLEAR
            or _on_face(card, (x + 0.3 * w, y, 0.4 * w, h)) > ON_FACE)


def _with_hair(head: Head) -> Head:
    return (head[0], head[1] - HAIR * head[3], head[2], (1 + HAIR) * head[3])


def _cost(card: Head, heads: Sequence[Head]) -> float:
    """What a title there hides of the worst-off face in one sample."""
    return max((max(
        COST["on_face"] * _on_face(card, head),
        COST["eyes"] * _feature_share(card, head, EYES)
        + COST["lower"] * _feature_share(card, head, LOWER_FACE)
        + COST["face"] * _covered_share(card, head)
        + COST["hair"] * _covered_share(card, (head[0], head[1] - HAIR * head[3], head[2], HAIR * head[3])))
        for head in heads), default=0.0)


def _people(samples: Sequence[HeadSample], start: float, end: float) -> List[Tuple[float, List[Head]]]:
    out = []
    for t, heads in samples:
        if t < start - 0.2 or t > end + 0.2:
            continue
        out.append((min(max(float(t), start), max(start, end - 1e-3)),
                    [tuple(float(v) for v in head[:4]) for head in heads if len(head) >= 4 and head[3] >= MIN_HEAD]))
    return sorted(out, key=lambda sample: sample[0])


def head_cuts(samples: Sequence[HeadSample], aspect: float = 9 / 16) -> List[float]:
    """Camera cuts as the heads show them: the largest head jumps, changes size, appears or goes."""
    def main(heads: Sequence[Head]) -> Optional[Head]:
        return max(heads, key=lambda head: head[3], default=None)

    cuts: List[float] = []
    for (_t0, before), (t1, after) in zip(samples, samples[1:]):
        a, b = main(before), main(after)
        if a is None and b is None:
            continue
        if (a is None or b is None
                or abs(a[1] + a[3] / 2 - b[1] - b[3] / 2) > CUT_JUMP
                or abs(a[0] + a[2] / 2 - b[0] - b[2] / 2) * aspect > CUT_JUMP
                or max(a[3], b[3]) > 1.5 * min(a[3], b[3])):
            cuts.append(t1)
    return cuts


def place_title(
    samples: Sequence[HeadSample],
    *,
    home_top: float,
    block_width: float,
    block_height: float,
    start: float,
    end: float,
    caption_top: Optional[float] = None,
    cuts: Sequence[float] = (),
    avoid: Sequence[Tuple[float, float]] = (),
    caption_rows: Sequence[Tuple[float, float]] = (),
    seams: Sequence[float] = (),
    smaller: Sequence[float] = (),
    leave_hair: bool = True,
    aspect: float = 9 / 16,
) -> TitlePlacement:
    """Where a title block of ``block_width`` x ``block_height`` (frame fractions, centred) goes.

    ``samples`` are the heads in the composed picture while the title shows; ``caption_top`` is the top edge of
    the highest caption line shown in that time. ``cuts`` are cuts known from elsewhere (a change of caption row).
    ``avoid`` are rows (top, bottom) holding text the source burned in: beneath a head the title goes below such
    rows when there is room, and over them rather than back onto the face when there is not.

    ``caption_rows`` (top, bottom) are the rows of our own captions in that time: with them the title may also go
    below the captions; without them everything from ``caption_top`` down is taken. ``seams`` are the heights where
    stacked panels meet. ``smaller`` are the sizes (fractions) the title may shrink to for a clear place.
    ``leave_hair``: a title over the hair and forehead goes beneath the head too, when there is room (off for a title
    on a panel seam, which is meant to sit between two heads).
    """
    stay = TitlePlacement(home_top, "top", end)
    people = _people(samples, start, end)
    if not people or block_height <= 0 or block_width <= 0:
        return stay
    x = (1.0 - min(1.0, block_width)) / 2

    def card(top: float) -> Head:
        return (x, top, min(1.0, block_width), block_height)

    def covered(top: float, until: float, hair: bool = False) -> Tuple[List[Head], bool]:
        shown = [heads for t, heads in people if t < until]
        hits = [[head for head in heads if covers(card(top), head)
                 or (hair and _covered_share(card(top), _with_hair(head)) > HEAD_SHARE)] for heads in shown]
        hits = [heads for heads in hits if heads]
        return [head for heads in hits for head in heads], bool(shown) and len(hits) >= COVERED_SAMPLES * len(shown)

    def below_text(top: float) -> float:
        for text_top, text_bottom in sorted(avoid):
            if top + block_height + GAP > text_top and top < text_bottom + GAP:
                top = text_bottom + GAP
        return top

    every_cut = sorted({*cuts, *head_cuts(people, aspect)}, reverse=True)
    ends = [end] + [cut for cut in every_cut if cut - start >= MIN_SHOWN_SECONDS and cut < end - 0.1]
    # Fine at home but for a last shot that puts a face under it: it leaves at that cut.
    for cut in reversed(ends[1:]):
        last = [any(covers(card(home_top), head) for head in heads) for t, heads in people if t >= cut]
        if len(last) >= 2 and all(last) and not covered(home_top, cut)[1]:
            stay = TitlePlacement(home_top, "top", cut)
            break
    if not covered(home_top, end, leave_hair)[1]:
        return stay

    def lowest(limit: float) -> float:
        return limit if caption_top is None else min(limit, caption_top - GAP)

    for until in ends:
        heads, hidden = covered(home_top, until, leave_hair)
        if not hidden:
            continue        # this shot alone would not have moved it
        top = max(head[1] + head[3] for head in heads) + GAP
        stepped = below_text(top)
        candidates = [(top, BENEATH_MAX)] if stepped == top else [(stepped, BELOW_TEXT_MAX), (top, BENEATH_MAX)]
        # Not in fx-core: a large head leaves no room between its chin and the captions (the upper tile of a
        # stacked call). The title then sits as low as the captions allow, where it only touches the chin.
        raised = lowest(BENEATH_MAX) - block_height
        shown = [_cost(card(raised), heads) for t, heads in people if t < until]
        if home_top < raised < top and sum(shown) <= (CLEAR_COST + SMALLER_COST) * len(shown):
            candidates.append((raised, BENEATH_MAX))
        for candidate, limit in candidates:
            if candidate + block_height <= lowest(limit) + 1e-9 and not covered(candidate, until)[1]:
                return TitlePlacement(candidate, "beneath", until)
    if not covered(home_top, end)[1]:
        return stay         # only hair: not worth a smaller or a shorter title
    taken = list(caption_rows) or ([(caption_top, 1.0)] if caption_top is not None else [])
    return _least_covered(people, home_top=home_top, width=block_width, height=block_height, ends=ends, taken=taken,
                          text=avoid, seams=seams, smaller=smaller) or stay


def _least_covered(
    people: Sequence[Tuple[float, Sequence[Head]]],
    *,
    home_top: float,
    width: float,
    height: float,
    ends: Sequence[float],
    taken: Sequence[Tuple[float, float]],
    text: Sequence[Tuple[float, float]],
    seams: Sequence[float],
    smaller: Sequence[float],
) -> Optional[TitlePlacement]:
    """The place that hides least of the faces, clear of our captions (``taken``); None when home is as good."""
    def cost(top: float, scale: float, until: float) -> float:
        w, h = min(1.0, width * scale), height * scale
        card = ((1.0 - w) / 2, top, w, h)
        shown = [heads for t, heads in people if t < until]
        if not shown:
            return float("inf")
        return (sum(_cost(card, heads) for heads in shown) / len(shown)
                + TEXT_COST * any(top < bottom and top + h > start for start, bottom in text)
                + SEAM_COST * any(top < seam < top + h for seam in seams)
                + AWAY_COST * abs(top - home_top) + (SMALLER_COST if scale < 1.0 else 0.0))

    def best(until: float) -> Optional[Tuple[float, float, float]]:
        options = []
        for scale in (1.0, *smaller):
            h = height * scale
            for step in range(int((BOTTOM_MAX - h - TOP_MIN) / STEP + 1e-6) + 1):
                top = TOP_MIN + step * STEP
                if not any(top < bottom + GAP and top + h > start - GAP for start, bottom in taken):
                    options.append((cost(top, scale, until), top, scale))
        return min(options, default=None)

    whole = best(ends[0])
    if whole is None or whole[0] > CLEAR_COST:
        # Clear until a camera cut is better than half clear for the whole time.
        for until in ends[1:]:
            if cost(home_top, 1.0, until) <= CLEAR_COST:
                return TitlePlacement(home_top, "top", until)
            shot = best(until)
            if (shot is not None and shot[0] <= CLEAR_COST + SMALLER_COST
                    and cost(home_top, 1.0, until) - shot[0] >= MIN_GAIN):
                return TitlePlacement(shot[1], "clear", until, shot[2])
    if whole is None or cost(home_top, 1.0, ends[0]) - whole[0] < MIN_GAIN:
        return None
    return TitlePlacement(whole[1], "clear", ends[0], whole[2])


@dataclass(frozen=True)
class TitleClearance:
    """What a classic clip's title keeps off besides faces and our own captions. Passing one asks for ``keep_clear``."""
    hud: Tuple[Head, ...] = ()      # elements of a game's display, frame fractions
    camera_rows: Tuple[Tuple[float, float], ...] = ()


def keep_clear(
    samples: Sequence[HeadSample],
    placed: TitlePlacement,
    *,
    block_width: float,
    block_height: float,
    start: float,
    taken: Sequence[Tuple[float, float]] = (),
    shared: Sequence[Tuple[float, float]] = (),
    text: Sequence[Tuple[float, float]] = (),
    hud: Sequence[Head] = (),
    seams: Sequence[float] = (),
    smaller: Sequence[float] = (),
    bottom: float = BOTTOM_MAX,
) -> Optional[TitlePlacement]:
    """``placed`` when it is clear for as long as it shows, else the nearest place that is; None when there is none.

    ``place_title`` lets a face be covered for up to a quarter of the time, and keeps the title at home when nowhere is
    better. Here a face under the title in two samples counts, wherever it came from. In order: a place that is clear
    until the end (a size smaller if need be), the place that stays clear longest, no title.

    ``taken`` are the rows of our captions and ``text`` the source's own, which a title never covers. ``shared`` are
    caption rows that wait while the title has them: only ``placed`` may be on those. ``bottom`` is how low the
    title may end; below ``BOTTOM_MAX`` it is among the platforms' controls and goes there only for a clear place.
    """
    people = _people([sample for sample in samples if sample[0] < placed.end], start, placed.end)

    def card(top: float, scale: float) -> Head:
        w = min(1.0, block_width * scale)
        return ((1.0 - w) / 2, top, w, block_height * scale)

    def clear_until(at: Head) -> float:
        hits = [t for t, heads in people
                if any(covers(at, head) or _on_features(at, head) for head in heads)]
        return placed.end if len(hits) < 2 else hits[0] - LEAVE_BEFORE      # one sample is as likely a detector slip

    def on_rows(at: Head, rows: Sequence[Tuple[float, float]], gap: float) -> bool:
        return any(at[1] < low + gap - 1e-6 and at[1] + at[3] > high - gap + 1e-6 for high, low in rows)

    def hides_hud(at: Head) -> float:
        return max((_covered_share(at, box) for box in hud), default=0.0)

    there = card(placed.top, placed.scale)
    # Its home may be a row of the game's display: the layout knows, and pastes what it can once the title has gone.
    if (clear_until(there) >= placed.end and not on_rows(there, [*taken, *text], 0.0)
            and there[1] + there[3] <= BOTTOM_MAX + 1e-6 and (placed.slot == "top" or not hides_hud(there))):
        return placed

    def cost(at: Head, scale: float, until: float) -> float:
        shown = [heads for t, heads in people if t < until]
        return (sum(_cost(at, heads) for heads in shown) / max(1, len(shown))
                + HUD_COST * hides_hud(at)
                + SEAM_COST * any(at[1] < seam < at[1] + at[3] for seam in seams)
                + AWAY_COST * abs(at[1] - placed.top) + (SMALLER_COST if scale < 1.0 else 0.0)
                + MARGIN_COST * max(0.0, at[1] + at[3] - BOTTOM_MAX))

    options = []
    for scale in (1.0, *smaller):
        height = block_height * scale
        tops = [TOP_MIN + step * STEP for step in range(int((bottom - height - TOP_MIN) / STEP + 1e-6) + 1)]
        for top in (placed.top, *tops):
            at = card(top, scale)
            if at[1] + at[3] > bottom + 1e-6 or on_rows(at, [*taken, *shared, *text], GAP):
                continue
            until = clear_until(at)
            options.append((until, cost(at, scale, until), top, scale))
    if not options:
        return None
    longest = max(until for until, *_ in options)
    if longest < placed.end and longest - start < MIN_READ_SECONDS:
        return None
    # Among places that last (nearly) as long, the one that hides least and is nearest.
    until, _, top, scale = min((o for o in options if o[0] >= longest - (0.0 if longest >= placed.end else 0.25)
                                and (o[0] >= placed.end or o[0] - start >= MIN_READ_SECONDS)),
                               key=lambda o: o[1:])
    home = placed.slot == "top" and top == placed.top and scale == 1.0
    return TitlePlacement(top, "top" if home else "clear", until, scale)


def with_camera_panels(
    samples: Optional[Sequence[HeadSample]],
    panels: Sequence[Tuple[float, float, Head]],
    end: float,
) -> List[HeadSample]:
    """``samples`` with a head in every camera panel, also where the detector saw none.

    A streamer's camera is small, dark and half turned away: the detector misses the face there, now and then or all
    the time, and a title on it looks as bad. ``panels`` are (start, end, box as frame fractions) from the layout. A
    panel without a head in one sample gets the one found there nearest in time, or ``PANEL_HEAD``.
    """
    looked = list(samples or [(index / PROBE_FPS, []) for index in range(max(1, int(round(end * PROBE_FPS))))])
    for shown_from, shown_to, box in panels:
        def inside(head: Head) -> bool:
            x, y = head[0] + head[2] / 2, head[1] + head[3] / 2
            return (head[3] >= MIN_HEAD and box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3])

        found = [(t, head) for t, heads in looked if shown_from <= t < shown_to for head in heads if inside(head)]
        assumed = (box[0] + PANEL_HEAD[0] * box[2], box[1] + PANEL_HEAD[1] * box[3],
                   PANEL_HEAD[2] * box[2], PANEL_HEAD[3] * box[3])
        for index, (t, heads) in enumerate(looked):
            if shown_from <= t < shown_to and not any(inside(head) for head in heads):
                nearest = min(found, key=lambda item: abs(item[0] - t))[1] if found else assumed
                looked[index] = (t, [*heads, nearest])
    return looked


def _close_up(picture: np.ndarray, detect: Callable[[np.ndarray], Sequence[Sequence[float]]]) -> List[Sequence[float]]:
    """Faces too large for the detector (they reach past the frame): found in the picture at half its size."""
    height, width = picture.shape[:2]
    small = cv2.resize(picture, (width // 2, height // 2), interpolation=cv2.INTER_AREA)
    left, top = width // 4, height // 4
    padded = np.zeros_like(picture)
    padded[top:top + small.shape[0], left:left + small.shape[1]] = small
    return [((face[0] - left) * 2, (face[1] - top) * 2, face[2] * 2, face[3] * 2)
            for face in detect(padded) if face[3] * 2 >= CLOSE_UP * height]


def title_above_row(
    samples: Sequence[HeadSample],
    *,
    row_top: float,
    block_width: float,
    block_height: float,
    start: float,
    end: float,
) -> Optional[float]:
    """The top edge of a title set just above a caption row, or None when that is no place for it.

    A stacked two-shot has one clear row, the seam, and both the title and the captions want it. The title used
    to take it and the captions waited four seconds on the lower person's collar, then jumped. Here the captions
    keep the seam from the first word and the title sits on top of them, in the upper panel beneath its speaker,
    as long as it covers no head there. None without samples (nothing is known about the picture).
    """
    people = _people(samples, start, end)
    top = row_top - GAP - block_height
    if not people or block_height <= 0 or top < 0:
        return None
    card = ((1.0 - min(1.0, block_width)) / 2, top, min(1.0, block_width), block_height)
    hits = sum(any(covers(card, head) for head in heads) for _t, heads in people)
    return None if hits >= COVERED_SAMPLES * len(people) else top


def _probe_graph(video_filter: str, mode: str, tail: str, source: str = "[0:v]") -> str:
    """The layout's own graph with ``tail`` on its output, reading ``source``.

    Only ``PROBE_READ_FPS`` frames a second are composed, and not sharpened: composing at full size and rate is most
    of what a look costs. Layouts move with the time (``t``), not the frame number; one that counts frames
    (``zoompan``) is composed whole."""
    if "zoompan" not in video_filter:
        from .common import OUTPUT_FPS, UPSCALE_SHARPEN_FILTER

        rate = f"fps={PROBE_READ_FPS:g}"
        video_filter = video_filter.replace(UPSCALE_SHARPEN_FILTER, "null").replace(f"fps={OUTPUT_FPS}", rate)
        return f"{source}{rate}[tprobe];" + _composed_graph(video_filter, mode, tail, "[tprobe]")
    return _composed_graph(video_filter, mode, tail, source)


def _composed_graph(video_filter: str, mode: str, tail: str, source: str) -> str:
    if mode != "complex":
        return f"{source}{video_filter},{tail}[title_probe]"
    graph = video_filter
    if source != "[0:v]":
        reads = graph.count("[0:v]")
        if reads > 1:
            labels = [f"[tprobe{i}]" for i in range(reads)]
            fresh = iter(labels)
            graph = f"{source}split={reads}{''.join(labels)};" + re.sub(r"\[0:v\]", lambda _m: next(fresh), graph)
        else:
            graph = graph.replace("[0:v]", source)
    return f"{graph};[vout]{tail}[title_probe]"


def heads_in_composed_picture(
    video_path: Path,
    video_filter: str,
    mode: str,
    end: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    size: Tuple[int, int] = PROBE_SIZE,
    fps: float = PROBE_FPS,
    close_ups: bool = False,
    detect: Optional[Callable[[np.ndarray], Sequence[Sequence[float]]]] = None,
) -> List[HeadSample]:
    """The heads in the first ``end`` seconds of the picture ``video_filter`` composes, ``fps`` times a second.

    Runs the layout's own graph on that stretch only (the slicing arguments are the render's), so crops, pans,
    zooms and stacked panels are all accounted for. ``detect`` returns (x, y, w, h, ...) boxes in a BGR frame's
    pixels; YuNet by default. ``close_ups`` looks again, at half the size, where it saw nobody. [] when no detector
    is available. Raises when ffmpeg fails.
    """
    from .ffmpeg import build_analysis_range_args, resolve_ffmpeg_threads

    if detect is None:
        from .face_detection import open_yunet_detector

        detector = open_yunet_detector()
        if detector is None:
            return []
        detect = detector.detect
    width, height = size
    seconds = max(0.5, float(end))
    frames = max(1, int(round(seconds * fps)))
    tail = f"fps={fps:g},scale={width}:{height}:flags=bilinear,format=bgr24"
    threads = ["-threads", str(resolve_ffmpeg_threads())]
    if keep_ranges and len(keep_ranges) >= 2:
        in_args, range_filter = build_analysis_range_args(video_path, keep_ranges, "", output_offsets)
        graph = f"{range_filter[1]};{_probe_graph(video_filter, mode, tail, '[aout]')}"
        command = ["ffmpeg", "-v", "error", "-nostdin", *in_args, "-an", "-sn", *threads]
    else:
        seek: List[str] = []
        if clip_duration is not None:
            seek = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{min(float(clip_duration), seconds + 0.5):.3f}"]
        else:
            seek = ["-t", f"{seconds + 0.5:.3f}"]
        graph = _probe_graph(video_filter, mode, tail)
        command = ["ffmpeg", "-v", "error", "-nostdin", *seek, "-i", str(video_path), "-an", "-sn", *threads]
    command += ["-filter_complex", graph, "-map", "[title_probe]", "-frames:v", str(frames), "-f", "rawvideo", "-"]
    result = subprocess.run(command, capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-500:])
    size = width * height * 3
    data = np.frombuffer(result.stdout, dtype=np.uint8)
    pictures = data[:len(data) // size * size].reshape(-1, height, width, 3)
    samples: List[HeadSample] = []
    for index, picture in enumerate(pictures):
        heads = [
            (float(face[0]) / width, float(face[1]) / height, float(face[2]) / width, float(face[3]) / height)
            for face in (detect(picture) or (_close_up(picture, detect) if close_ups else ()))
        ]
        samples.append((index / fps, heads))
    return samples

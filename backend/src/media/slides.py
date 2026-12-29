"""Slides and drawings with a plain background, set anew for a phone.

A drawing beside three lines of text is as wide as the screen, so an upright frame shows it as a strip between two blurred
bands, too small to read. On a plain background nothing ties the two together: like an editor would, the drawing and the text
are taken apart and stand above each other, as large as they fit, on the same background."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .caption_paint import detect_text_in_frame, join_pieces
from .motion_crop import pan_curve

logger = logging.getLogger(__name__)

CANVAS = (1080, 1920)
PLAIN = 5                     # levels of a colour that the background may be off its own colour
PLAIN_SHARE = 0.985           # of the pixels that are nearly the background's colour are exactly it: a gradient is not plain
NEARLY = 24                   # levels: more than that away from the background is drawn or written
EMPTY_LEAST = 0.3             # of the picture is background, or it is none
BORDER_PLAIN = 0.55           # of the picture's edge
SPECK = 0.00012               # of the picture: less than that is noise
APART = 0.007                 # of the width between two things that can be taken apart
PARAGRAPH = 1.3               # line heights between two lines of one text, at most
MOST_PARTS = 40
OTHERS = 8                    # pieces of other things painted over in one cut-out
THING = 0.08                  # of the width and of the height that a thing has at least
AROUND = 0.012                # room around a thing, of the width
TOUCHES = 0.006               # a thing this close to the picture's edge is cut off by it
TOP, BOTTOM = 150, 1190       # of the canvas: the captions stand below ...
LOW = 1760                    # ... or across what reaches down to here, where the things would be small otherwise
SIDE = 36
GAP = 56
LARGER = 1.25                 # than the strip, or it is not worth it
MAGNIFIED = 3.4               # times the source's pixels, at most
STILL_LEVELS, STILL_SHARE = 24, 0.004      # a recording that is one picture: levels a pixel moves by, share of those that do
COVER_TOP, COVER_BOTTOM, COVER_SIDE = 290, 1190, 90      # of the canvas, for that picture
COVER_DARK = 0.25             # of its own mean colour behind it, where it has no plain edge
SHORTEST = 0.7                # seconds
MOST = 10                     # slides of one clip
LOOKS = 24                    # of one shot

Pixels = Tuple[int, int, int, int]                      # x, y, width, height
Block = Tuple[Pixels, Pixels, Tuple[Pixels, ...]]       # in the source, on the canvas, and what to paint over in the first


@dataclass(frozen=True)
class Slide:
    start: float
    end: float
    colour: Tuple[int, int, int]        # red, green, blue
    blocks: Tuple[Block, ...]
    cover: bool = False                 # the one picture of the whole recording


def _away_colour(frame: np.ndarray, colour_i: Tuple[int, int, int, int]) -> np.ndarray:
    if frame.dtype == np.uint8 and frame.ndim == 3 and frame.shape[2] == 3:
        d = cv2.absdiff(frame, colour_i)
        return cv2.max(cv2.max(d[:, :, 0], d[:, :, 1]), d[:, :, 2])
    return np.abs(frame.astype(np.int16) - np.array(colour_i[:3], dtype=np.int16)).max(axis=2)


def _background(frames: np.ndarray) -> Optional[np.ndarray]:
    """The one colour that surrounds what the frames show, or None."""
    edge = np.concatenate([frames[:, :2].reshape(-1, 3), frames[:, -2:].reshape(-1, 3), frames[:, :, :2].reshape(-1, 3), frames[:, :, -2:].reshape(-1, 3)])
    q = edge >> 2
    levels = q[:, 0].astype(np.int32) + (q[:, 1].astype(np.int32) << 6) + (q[:, 2].astype(np.int32) << 12)
    top_level = int(np.bincount(levels).argmax())
    most = edge[levels == top_level]
    colour = np.median(most, axis=0)
    if (np.abs(edge - colour).max(axis=1) <= PLAIN).mean() < BORDER_PLAIN:
        return None
    colour_i = (int(colour[0]), int(colour[1]), int(colour[2]), 0)
    near_total = 0
    plain_total = 0
    total = frames.shape[0] * frames.shape[1] * frames.shape[2]
    for frame in frames:
        away = _away_colour(frame, colour_i)
        near_total += int(np.count_nonzero(away <= NEARLY))
        plain_total += int(np.count_nonzero(away <= PLAIN))
    if near_total / total < EMPTY_LEAST or plain_total < PLAIN_SHARE * near_total * 0.97:
        return None
    return colour


Share = Tuple[float, float, float, float]       # (x0, y0, x1, y1), 0-1 of the picture


@dataclass(frozen=True)
class Thing:
    box: Share                      # with some room around it
    cut: Tuple[bool, bool, bool, bool]          # by the picture's left, top, right and bottom edge
    others: Tuple[Share, ...] = ()              # parts of the box where something else reaches in


def _bounds(marked: np.ndarray) -> Optional[Tuple[int, int, int, int]]:
    columns, rows = np.nonzero(marked.any(axis=0))[0], np.nonzero(marked.any(axis=1))[0]
    return (int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1) if len(columns) else None


def _thing(mine: np.ndarray, marked: np.ndarray) -> Optional[Thing]:
    """What ``mine`` marks, cut out so that nothing else of ``marked`` is seen with it. None when that cannot be done."""
    height, width = marked.shape
    bounds = _bounds(mine)
    if bounds is None or bounds[2] - bounds[0] < THING * width or bounds[3] - bounds[1] < THING / 2 * height:
        return None
    x0, y0, x1, y1 = bounds
    foreign = marked & ~mine
    for room in (AROUND, AROUND / 2, 0.0):
        side, above = round(room * width), round(2 * room * height)
        a, b, c, d = max(0, x0 - side), max(0, y0 - above), min(width, x1 + side), min(height, y1 + above)
        inside = foreign[b:d, a:c]
        count, _, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(inside.astype(np.uint8), np.ones((3, max(3, int(0.03 * width))), np.uint8)))
        others = []
        for left, top, w, h, _ in stats[1:count]:
            if mine[b + top:b + top + h, a + left:a + left + w].any():
                break
            others.append(((a + left) / width, (b + top) / height, (a + left + w) / width, (b + top + h) / height))
        else:
            if len(others) <= OTHERS:
                return Thing((a / width, b / height, c / width, d / height),
                             (x0 <= TOUCHES * width, y0 <= TOUCHES * height, x1 >= (1 - TOUCHES) * width, y1 >= (1 - TOUCHES) * height), tuple(others))
    return None


def _paragraphs(lines: Sequence[Share]) -> List[Share]:
    """Lines of text that stand under each other, as one box."""
    found: List[Share] = []
    for line in sorted(lines, key=lambda box: box[1]):
        for i, (x0, y0, x1, y1) in enumerate(found):
            tall = line[3] - line[1]
            if line[1] - y1 < PARAGRAPH * tall and min(x1, line[2]) - max(x0, line[0]) > 0.3 * min(x1 - x0, line[2] - line[0]):
                found[i] = min(x0, line[0]), min(y0, line[1]), max(x1, line[2]), max(y1, line[3])
                break
        else:
            found.append(tuple(line))       # type: ignore[arg-type]
    return found


def _things(marked: np.ndarray, lines: Sequence[Share] = ()) -> List[List[Thing]]:
    """Ways to take what is marked apart. The first leaves it in one piece, the others part it into two. ``lines`` of text
    stay whole."""
    height, width = marked.shape
    reach = max(1, int(APART * width))
    count, labels, stats, centres = cv2.connectedComponentsWithStats(
        cv2.dilate(marked.astype(np.uint8), np.ones((reach, reach), np.uint8)), connectivity=8)
    labels = np.where(marked, labels, 0)
    real = [i for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= SPECK * width * height]
    # Every letter is a part of its own until its paragraph takes it in.
    group: Dict[int, int] = {i: i for i in real}
    for number, (x0, y0, x1, y1) in enumerate(_paragraphs(lines), start=count):
        for i in real:
            left, top, w, h, _ = stats[i]
            within = (min(x1 * width, left + w) - max(x0 * width, left)) * (min(y1 * height, top + h) - max(y0 * height, top))
            if within > 0.5 * w * h and min(x1 * width, left + w) > max(x0 * width, left):
                group[i] = number
    names = sorted(set(group.values()))
    masks = {name: np.isin(labels, [i for i in real if group[i] == name]) for name in names[:MOST_PARTS]}
    if not masks or len(names) > MOST_PARTS:
        return []
    marked = np.logical_or.reduce(list(masks.values()))
    whole = _thing(marked, marked)
    ways: List[List[Thing]] = [[whole]] if whole else []
    middles = {name: ((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2) for name, mask in masks.items() if (bounds := _bounds(mask))}
    for axis in (0, 1):
        order = sorted(middles, key=lambda name: middles[name][axis])
        for at in range(1, len(order)):
            pair = [_thing(np.logical_or.reduce([masks[name] for name in names]), marked) for names in (order[:at], order[at:])]
            if all(pair):
                ways.append([thing for thing in pair if thing])
    return ways


def _within(part: Share, source: Pixels, width: int, height: int) -> Pixels:
    """A part of the picture as pixels of a cut-out."""
    x, y = max(0, int(part[0] * width) - source[0]), max(0, int(part[1] * height) - source[1])
    return x, y, max(2, min(source[2] - x, int((part[2] - part[0]) * width) + 2)), max(2, min(source[3] - y, int((part[3] - part[1]) * height) + 2))


def _set(things: Sequence[Thing], width: int, height: int, bottom: int = BOTTOM) -> Optional[Tuple[float, List[Block]]]:
    """The things above each other, as large as they fit: (the smallest scale, where each goes). None when a thing that the
    picture's edge cuts off would hang in the air."""
    if any(thing.cut[1] or (thing.cut[0] and thing.cut[2]) for thing in things) or sum(thing.cut[3] for thing in things) > 1:
        return None
    things = sorted(things, key=lambda thing: (thing.cut[3], thing.box[3] - thing.box[1] if bottom == LOW else 0))   # what stands on the edge stands on the edge
    standing = things[-1].cut[3]
    boxes = [(x0 * width, y0 * height, (x1 - x0) * width, (y1 - y0) * height) for x0, y0, x1, y1 in (thing.box for thing in things)]
    room = (CANVAS[1] if standing else bottom) - TOP - GAP * (len(things) - 1)
    widest = [min(MAGNIFIED, (CANVAS[0] - SIDE * (1 if thing.cut[0] or thing.cut[2] else 2)) / box[2]) for thing, box in zip(things, boxes)]
    small, large = 0.0, MAGNIFIED
    for _ in range(30):
        middle = (small + large) / 2
        if sum(box[3] * min(middle, most) for box, most in zip(boxes, widest)) <= room:
            small = middle
        else:
            large = middle
    scales = [min(small, most) for most in widest]
    spare = room - sum(box[3] * scale for box, scale in zip(boxes, scales))
    at = TOP + spare * (0.4 if standing else 0.5)
    blocks: List[Block] = []
    for thing, (x, y, w, h), scale in zip(things, boxes, scales):
        source = (int(x) // 2 * 2, int(y) // 2 * 2, int(w) // 2 * 2, int(h) // 2 * 2)
        out_w, out_h = int(source[2] * scale) // 2 * 2, int(source[3] * scale) // 2 * 2
        left = 0 if thing.cut[0] else CANVAS[0] - out_w if thing.cut[2] else (CANVAS[0] - out_w) // 2
        blocks.append((source, (left, CANVAS[1] - out_h if thing.cut[3] else int(at), out_w, out_h),
                       tuple(_within(part, source, width, height) for part in thing.others)))
        at += out_h + GAP
    return min(scales), blocks


def slide_of(frames: np.ndarray, start: float, end: float, width: int, height: int, strip: float) -> Optional[Slide]:
    """A shot set anew, or None. ``strip`` is how much the strip magnifies it."""
    colour = _background(frames)
    if colour is None:
        return None
    colour_i = (int(colour[0]), int(colour[1]), int(colour[2]), 0)
    marked = np.zeros(frames.shape[1:3], dtype=bool)
    for frame in frames:
        marked |= _away_colour(frame, colour_i) > NEARLY
    lines = [line for frame in (frames[-1], frames[len(frames) // 2]) for line in join_pieces(detect_text_in_frame(frame), width / height)]
    things = _things(marked, lines)
    for bottom in (BOTTOM, LOW):
        scale, blocks = max((found for way in things if (found := _set(way, width, height, bottom))), key=lambda way: way[0], default=(0.0, []))
        if scale >= LARGER * strip:
            break
    else:
        return None
    blue, green, red = (int(round(v)) for v in colour)
    return Slide(start, end, (red, green, blue), tuple(blocks))


def slides_of(plan: Sequence[Dict[str, Any]], cuts: Sequence[float], frames: Sequence[np.ndarray], times: Sequence[float],
              width: int, height: int) -> List[Slide]:
    """The shots of ``plan`` that stand small in the frame and can be set anew."""
    found: List[Slide] = []
    for shot in plan:
        if shot["kind"] != "fit":
            continue
        if shot.get("stack"):
            found.append(Slide(shot["start"], shot["end"], (0, 0, 0), tuple(shot["stack"])))        # media/titles.py
            continue
        edges = [shot["start"], *(c for c in cuts if shot["start"] + 0.05 < c < shot["end"] - 0.05), shot["end"]]
        window = shot.get("window")
        strip = CANVAS[0] / (width * (window[0] if window else 1.0))
        for start, end in zip(edges, edges[1:]):
            looks = [i for i, t in enumerate(times) if start + 0.12 <= t <= end - 0.12]
            if end - start < SHORTEST or len(looks) < 2 or len(found) >= MOST:
                continue
            looks = looks[::max(1, len(looks) // LOOKS)]
            slide = slide_of(np.stack([frames[i] for i in looks]), start, end, width, height, strip)
            if slide:
                found.append(slide)
    return found


def cover_of(frames: Sequence[np.ndarray], duration: float, width: int, height: int) -> Optional[Slide]:
    """The one picture that a recording shows from start to end, the cover of a podcast, whole and above the captions.
    None when anything moves."""
    if len(frames) < 4:
        return None
    looks = np.stack([frames[int(i)] for i in np.linspace(0, len(frames) - 1, min(LOOKS, len(frames))).round()])
    # By the triangle inequality, if every look is within STILL_LEVELS of the median on all but STILL_SHARE
    # of pixels, any two looks can differ by more than 2 * STILL_LEVELS on at most 2 * STILL_SHARE of pixels.
    for other in (looks[len(looks) // 2], looks[-1]):
        if looks.dtype == np.uint8 and looks.ndim == 4 and looks.shape[3] == 3:
            d = cv2.absdiff(looks[0], other)
            far = cv2.max(cv2.max(d[:, :, 0], d[:, :, 1]), d[:, :, 2]) > 2 * STILL_LEVELS
        else:
            far = np.abs(looks[0].astype(np.float32) - other.astype(np.float32)).max(axis=2) > 2 * STILL_LEVELS
        if float(far.mean()) > 2 * STILL_SHARE:
            return None
    typical = np.median(looks, axis=0)
    # A counter or a small wave may move. Somebody who sits still does more than that.
    moved = np.abs(looks.astype(np.float32) - typical).max(axis=3) > STILL_LEVELS
    if moved.mean(axis=(1, 2)).max() > STILL_SHARE:
        return None
    colour = _background(looks)
    if colour is None:
        colour = typical.reshape(-1, 3).mean(axis=0) * COVER_DARK
    scale = min((CANVAS[0] - 2 * COVER_SIDE) / width, (COVER_BOTTOM - COVER_TOP) / height)
    out_w, out_h = int(width * scale / 2) * 2, int(height * scale / 2) * 2
    blue, green, red = (int(min(max(round(float(v)), 0), 255)) for v in colour)
    whole = (0, 0, width // 2 * 2, height // 2 * 2)
    place = ((CANVAS[0] - out_w) // 2, COVER_TOP + (COVER_BOTTOM - COVER_TOP - out_h) // 2, out_w, out_h)
    return Slide(0.0, float(duration), (red, green, blue), ((whole, place, ()),), cover=True)


def with_slides(graph: str, mode: str, slides: Sequence[Slide]) -> Tuple[str, str]:
    """The filter with the slides laid over it while they last."""
    if not slides:
        return graph, mode
    inner = graph if mode == "complex" else f"[0:v]{graph}[vout]"
    reads = inner.count("[0:v]")
    for i in range(reads):
        inner = inner.replace("[0:v]", f"[sl_in{i}]", 1)
    parts = [f"[0:v]split={reads + len(slides)}" + "".join(f"[sl_in{i}]" for i in range(reads)) + "".join(f"[sl_s{i}]" for i in range(len(slides))),
             inner.replace("[vout]", "[sl_b0]")]
    for i, slide in enumerate(slides):
        colour = "0x%02X%02X%02X" % slide.colour
        count = len(slide.blocks)
        parts.append(f"[sl_s{i}]trim=start={slide.start:.3f}:end={slide.end:.3f},split={count + 1}[sl_g{i}]"
                     + "".join(f"[sl_p{i}_{n}]" for n in range(count)))
        parts.append(f"[sl_g{i}]scale=1080:1920:flags=fast_bilinear,drawbox=x=0:y=0:w=iw:h=ih:color={colour}:t=fill,setsar=1[sl_c{i}_0]")
        for n, ((x, y, w, h), (left, top, out_w, out_h), others) in enumerate(slide.blocks):
            paint = "".join("drawbox=x={}:y={}:w={}:h={}:color={}:t=fill,".format(*other, colour) for other in others)
            if not isinstance(x, (int, float)):        # keyframes, see media/titles.py
                x = f"'{pan_curve(x)}'"
            parts.append(f"[sl_p{i}_{n}]crop={w}:{h}:{x}:{y},{paint}scale={out_w}:{out_h}:flags=lanczos,setsar=1[sl_q{i}_{n}]")
            parts.append(f"[sl_c{i}_{n}][sl_q{i}_{n}]overlay={left}:{top}[sl_c{i}_{n + 1}]")
        out = "[vout]" if i == len(slides) - 1 else f"[sl_b{i + 1}]"
        parts.append(f"[sl_b{i}][sl_c{i}_{count}]overlay=0:0:eof_action=pass:enable='gte(t,{slide.start:.3f})*lt(t,{slide.end:.3f})'{out}")
    return ";".join(parts), "complex"

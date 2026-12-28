"""Name plates and banners of the wide video that the upright crop cuts through.

A name plate stands in a lower corner of the wide picture, and the crop keeps the empty end of it, or half of a name. The
finished layout is drawn small and a vision model says where such a rest is seen; the crop then goes a little closer, above
it or beside it, for as long as it is there. A face that fills the phone leaves no room for that: the picture above the rest is drawn on over it, mirrored and soft."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, List, Mapping, Optional, Sequence, Tuple

import cv2
import numpy as np

from .near import Near
from .vision import ask

logger = logging.getLogger(__name__)

EVERY = 1.0                  # seconds between two looks
MOST_LOOKS = 40
IN_A_ROW = 8                 # pictures on one sheet
LEVELS = (1.06, 1.12, 1.18, 1.25, 1.33, 1.42)      # each that is used is a branch of the filter graph
SHARP = 3.4                  # times: a source pixel is never made larger than this
ROOM = 0.02                  # of the height, between the crop and what it leaves out
BESIDE = 0.03                # of the width
LITTLE = 1.18                # for something small at the side or at the top the crop goes no closer than this
LITTLE_AT_MOST = 1.33        # ... unless the picture would have to be drawn on
HIGHER = 0.08                # of the height: more than this the model is not wrong about where it begins
HAIR = 0.1                   # of a face may go at its top
SAME = 14.0                  # grey levels: the picture within the rest's box is still the same
FADES = 0.6                  # seconds: it flies in before it stands, and out after
SHORTEST = 0.7
STAYS = 1.6                  # seconds: a shorter piece of the shot beside it goes closer as well
FACE_MOST = 0.48             # of the closer crop: captions need a place that is not on the face
FACE_IN = 0.8                # of the width of a face stays in the closer crop
DRAWN_ON = 0.7               # of the height: a rest that begins lower than this
MOST_DRAWN = 3               # each is a branch of the filter graph
CHIN = 0.12                  # of a face may go at its bottom: the mouth stays
LINES_RARE = 0.35            # of the pictures have lines of text that a crop cuts: less are no subtitles, but a title now and then
EDGE_ABOVE, EDGE_BELOW = 0.07, 0.03         # of the height, around where the model says that a rest begins
BANNER_WIDE = 0.8            # of the width
BANNER_SAME = 12.0           # grey levels
EDGE_LEAST = 7.0             # grey levels from one row to the next
EDGE_STRONG = 25.0           # ... for one more row of it, above

SYSTEM = """A wide video was cut upright for phones: the sides are gone. Graphics that were laid over the wide video, in most cases a name plate, \
a banner, a ticker, a channel's logo or a caption in a lower corner, may be cut through by that: only the empty end of a plate is left, a piece of a \
coloured strip, half of a name, the rest of a word. You get numbered pictures of the phone, one after the other.
List every graphic of the video that is cut through at the left or right edge, so that a viewer sees a senseless rest. \
"from" and "to": the first and the last picture in which it is there. "x0", "x1", "y0", "y1": where it is on the phone's picture, 0 to 1000, with its \
whole plate, strip or shadow. "what": what is seen of it. "kind": "subtitle" for lines of what is being said or its translation, which change \
every few seconds; "asks" for a button, sticker or banner that asks the viewer to subscribe, like, share or follow; "other" for everything else.
One that "asks" is listed in every case, also when it can be seen whole: it covers the picture and belongs to another place.
Not listed: any other graphic that can be seen whole, with all of its words; things that were filmed (a sign, a shirt, a table, a microphone, a screen or a \
poster in the room, a stage); the display of a video game; slides, web pages, programs and drawings that are the picture themselves; blurred areas. \
When there is none, the list is empty: that is so for most videos."""
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["rests"],
    "properties": {"rests": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["what", "kind", "laid_over", "cut", "from", "to", "x0", "x1", "y0", "y1"],
        "properties": {"what": {"type": "string"}, "kind": {"type": "string", "enum": ["subtitle", "asks", "other"]}, "laid_over": {"type": "boolean", "description": "A graphic laid over the film, nothing that was filmed."},
                       "cut": {"type": "string", "enum": ["left", "right", "both", "no"], "description": "The edge of the picture that cuts it."},
                       **{key: {"type": "integer"} for key in ("from", "to", "x0", "x1", "y0", "y1")}}}}},
}


@dataclass(frozen=True)
class Over:
    """For how long, and from which height on (0-1), the bottom of the picture is drawn on."""
    start: float
    end: float
    top: float


def _sheet(pictures: Sequence[np.ndarray], first: int) -> bytes:
    tiles = []
    for number, picture in enumerate(pictures, first):
        head = np.full((26, picture.shape[1], 3), 255, np.uint8)
        cv2.putText(head, str(number), (6, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 0), 2)
        tiles += [np.vstack([head, picture]), np.full((picture.shape[0] + 26, 8, 3), 255, np.uint8)]
    return cv2.imencode(".jpg", np.hstack(tiles[:-1]), [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def stands(phone: np.ndarray, seen: Tuple[int, int], box: Tuple[float, float, float, float], low: int, high: int) -> Tuple[int, int]:
    """First and last picture, within ``low`` and ``high``, in which what is in ``box`` looks as in the ones it was ``seen`` in."""
    h, w = phone.shape[1:3]
    x0, x1, y0, y1 = int(box[0] * w), max(int(np.ceil(box[1] * w)), int(box[0] * w) + 4), int(box[2] * h), max(int(np.ceil(box[3] * h)), int(box[2] * h) + 3)
    part = phone[low:high + 1, y0:y1, x0:x1].astype(np.int16)
    known = np.median(part[seen[0] - low:seen[1] - low + 1], axis=0)
    same = [float(np.median(np.abs(picture - known))) <= SAME for picture in part]
    first, last = seen
    while first > low and same[first - 1 - low]:
        first -= 1
    while last < high and same[last + 1 - low]:
        last += 1
    return first, last


def begins(phone: np.ndarray, box: Tuple[float, float, float, float], first: int, last: int,
           least: float = EDGE_LEAST) -> float:
    """Where the rest in ``box`` really begins, 0-1 of the height: at the first straight edge about where it was said to."""
    h, w = phone.shape[1:3]
    x0, x1 = int(box[0] * w), max(int(np.ceil(box[1] * w)), int(box[0] * w) + 6)
    picks = phone[np.unique(np.linspace(first, last, 9).astype(int)), :, x0:x1].astype(np.float32)
    low, high = max(1, int((box[2] - EDGE_ABOVE) * h)), min(h - 1, int(np.ceil((box[2] + EDGE_BELOW) * h)))
    if high < low:
        return max(0.0, box[2]) if least == EDGE_LEAST else 1.0      # at the very top
    # The film behind it moves, the edge stays: the same step, in the same direction, in most pictures. A part of the columns
    # is enough: a scoreboard is higher at one end, letters stand apart.
    step = np.percentile(np.abs(np.median(picks[:, low:high + 1] - picks[:, low - 1:high], axis=0)).max(axis=2), 75, axis=1)
    if step.max() < least:
        return box[2] - ROOM if least == EDGE_LEAST else 1.0
    return min(box[2], (low + int(np.nonzero(step >= max(least, 0.35 * step.max()))[0][0]) - 1) / h)


def same_banner(phone: np.ndarray, box: Tuple[float, float, float, float], top: float, known: Tuple[int, int], other: Tuple[int, int]) -> bool:
    """Whether the banner that stands in the ``known`` pictures below ``top`` also stands in the ``other`` ones: the same colours from
    row to row, and the same straight upper edge. Its words are cut elsewhere, so they do not count."""
    if box[1] - box[0] < BANNER_WIDE or top < DRAWN_ON - ROOM:
        return False
    around = (box[0], box[1], min(top + EDGE_BELOW, box[3]), box[3])
    edge, there = begins(phone, around, *known, EDGE_STRONG), begins(phone, around, *other, EDGE_STRONG)
    if edge >= 1 or abs(edge - there) > ROOM / 2:
        return False
    h = phone.shape[1]
    rows = slice(int(max(edge, there) * h) + 2, max(int(box[3] * h), int(edge * h) + 5))

    def colours(span: Tuple[int, int]) -> np.ndarray:
        picks = np.unique(np.linspace(span[0], span[1], 5).astype(int))
        return np.median(phone[picks, rows].astype(np.float32), axis=(0, 2))

    return bool(np.abs(colours(known) - colours(other)).mean() <= BANNER_SAME)


def without(box: Tuple[float, float, float, float], cut: str, faces: Sequence[Sequence[Tuple[float, float, float, float]]],
            sharpest: float, little: float = LITTLE) -> Optional[Tuple[float, float, float]]:
    """``(level, x, y)`` of the widest closer crop without what is in ``box`` (x0, x1, y0, y1) that holds the ``faces`` (x, y, w, h,
    0-1) of every look, or nothing. It ends above the box, begins under it, or leaves out the side with it."""
    boxes = [face for look in faces for face in look if face[3] >= 0.6 * max(other[3] for other in look)]
    left, right, head, chin = 0.5, 0.5, 0.0, 0.0
    if boxes:
        left, right = float(np.median([b[0] for b in boxes])), float(np.median([b[0] + b[2] for b in boxes]))
        head, chin = float(np.percentile([b[1] for b in boxes], 20)), float(np.percentile([b[1] + b[3] for b in boxes], 80))
    x0, x1, y0, y1 = box
    for level in LEVELS:
        size = 1 / level
        if level > sharpest:
            break
        most, middle = 1 - size, (left + right) / 2 - size / 2
        where = [(0.0, most, 0.0, y0 - ROOM - size)]         # from and to for x, from and to for y
        if level <= little:
            where.append((0.0, most, y1 + ROOM, most))
        if level <= little and cut in ("left", "right"):
            where.append((x1 + BESIDE, most, 0.0, most) if cut == "left" else (0.0, x0 - BESIDE - size, 0.0, most))
        for x_low, x_high, y_low, y_high in where:
            if x_low > x_high or y_low > y_high:
                continue
            x = min(max(middle, x_low), x_high)
            # Room above the head, where there is some; without a face the crop stays near the middle of the picture.
            y = min(max(head - 0.12 * size if boxes else most / 2, y_low), y_high)
            if (chin - head) / size > FACE_MOST:
                continue
            if boxes and (chin - CHIN * (chin - head) > y + size or head + HAIR * (chin - head) < y):
                continue
            if all(min(bx + bw, x + size) - max(bx, x) >= FACE_IN * min(bw, 1.0) for bx, _, bw, _ in boxes):
                return level, round(x, 4), round(y, 4)
    return None


def drawn_on(top: float, faces: Sequence[Sequence[Tuple[float, float, float, float]]]) -> bool:
    """Whether the picture can end at ``top``: low, and under every mouth."""
    return top - ROOM / 2 >= DRAWN_ON and all(y + (1 - CHIN) * h <= top for look in faces for _, y, _, h in look)


def with_over(graph: str, mode: str, places: Sequence[Over]) -> Tuple[str, str]:
    """The filter that continues the picture above ``top`` down to the bottom while ``places`` last: mirrored, so that nothing jumps at
    the edge, and blurred. (A few rows drawn out to a fifth of the height were streaks.)"""
    if not places:
        return graph, mode
    inner = graph if mode == "complex" else f"[0:v]{graph}[vout]"
    parts = [inner.replace("[vout]", "[dr_0]")]
    for i, place in enumerate(places):
        y = int((place.top - ROOM / 2) * 1920) // 2 * 2
        tall = 1920 - y
        parts.append(f"[dr_{i}]split=2[dr_a{i}][dr_b{i}]")
        parts.append(f"[dr_b{i}]crop=1080:{tall}:0:{y - tall},vflip,scale=270:{max(32, tall // 8 * 2)}:flags=bilinear,format=yuv420p,"
                     f"boxblur=9:2:5:2,scale=1080:{tall}:flags=bilinear,setsar=1[dr_c{i}]")
        parts.append(f"[dr_a{i}][dr_c{i}]overlay=0:{y}:enable='gte(t,{place.start:.3f})*lt(t,{place.end:.3f})'"
                     + ("[vout]" if i == len(places) - 1 else f"[dr_{i + 1}]"))
    return ";".join(parts), "complex"


def find(phone: np.ndarray, fps: float, shots: Sequence[Tuple[float, float]], height: int,
         detect: Callable[[np.ndarray], Sequence[Sequence[float]]], *, key: str, model: str, said: bool = True) -> Tuple[List[Near], List[Over]]:
    """Where the crop goes closer, and where the bottom is drawn on instead. ``phone``: the small pictures of the finished layout, ``shots`` those that fill the phone with
    one crop, from cut to cut. ``said``: subtitles are left to the captions; where nobody speaks, a line of text is a graphic like any other."""
    spans = [(int(np.ceil(a * fps)), min(len(phone), int(np.ceil(b * fps))) - 1, a, b) for a, b in shots if b - a >= SHORTEST]
    spans = [span for span in spans if span[1] > span[0]]
    if not spans:
        return [], []
    step = max(EVERY, sum(b - a for *_, a, b in spans) / MOST_LOOKS)
    looks: List[Tuple[int, int]] = []
    for number, (first, last, a, b) in enumerate(spans):
        count = max(1, round((b - a) / step))
        looks += [(number, int(round(first + (last - first) * (i + 0.5) / count))) for i in range(count)]
    looks = looks[:MOST_LOOKS + 12]
    sheets = [_sheet([phone[at] for _, at in looks[i:i + IN_A_ROW]], i + 1) for i in range(0, len(looks), IN_A_ROW)]
    answer = ask(SYSTEM, sheets, SCHEMA, key, model)
    found: List[Near] = []
    over: List[Over] = []
    told: List[Any] = []

    def leave_out(rest: Mapping[str, Any], box: Tuple[float, float, float, float], number: int, mine: Sequence[int]) -> float:
        """Finds the crop for one shot in which the rest was seen in the pictures ``mine``. Returns where it begins."""
        first, last, a, b = spans[number]
        begin, end = stands(phone, (mine[0], mine[-1]), box, first, last)
        start, stop = max(a, begin / fps - FADES), min(b, (end + 1) / fps + FADES)
        start, stop = a if start - a < STAYS else start, b if b - stop < STAYS else stop
        at = range(max(first, int(np.ceil(start * fps))), min(last, int(stop * fps)) + 1)
        h, w = phone.shape[1:3]
        faces = [[(x / w, y / h, fw / w, fh / h) for x, y, fw, fh in (face[:4] for face in detect(phone[i]))] for i in at[::max(1, len(at) // 8)]]
        top = begins(phone, box, begin, end)
        for _ in range(2):          # a scoreboard has rows, and the model may have seen the lowest
            top = min(top, begins(phone, (*box[:2], top - EDGE_BELOW, box[3]), begin, end, EDGE_STRONG))
        # A sticker is one plain piece, seen well: what begins above it is the film.
        top = max(top, box[2] - (ROOM if rest["kind"] == "asks" else HIGHER))
        place: Any = without((*box[:2], top, box[3]), rest["cut"], faces, SHARP * height / 1920)
        if place is None and drawn_on(top, faces):
            # Closer than such a small thing is worth, and still better than a covered piece of the picture.
            place = without((*box[:2], top, box[3]), rest["cut"], faces, SHARP * height / 1920, LITTLE_AT_MOST)
        free = not any(shot.start < stop and start < shot.end for shot in [*found, *over])
        if place and free:
            found.append(Near(round(start, 3), round(stop, 3), *place))
        elif free and len(over) < MOST_DRAWN and drawn_on(top, faces):
            over.append(Over(round(start, 3), round(stop, 3), round(top, 4)))
            place = "drawn on"
        told.append((rest["what"][:50], rest["cut"], box, (round(start, 1), round(stop, 1)), round(top, 3), place))
        return top

    seen: set = set()
    banners: List[Tuple[Any, ...]] = []
    rests = answer.get("rests") or []
    lined = {at for rest in rests if rest["kind"] == "subtitle" for at in range(rest["from"], rest["to"] + 1)}
    said = said and len(lined) > LINES_RARE * len(looks)
    for rest in rests:
        box = tuple(rest[k] / 1000 for k in ("x0", "x1", "y0", "y1"))
        if rest["kind"] == "asks" and rest["cut"] == "no":
            rest = {**rest, "cut": "both"}
        if not rest["laid_over"] or rest["cut"] == "no" or rest["kind"] == "subtitle" and said \
                or not (1 <= rest["from"] <= rest["to"] <= len(looks) and box[0] < box[1] and box[2] < box[3]):
            told.append((rest["what"][:50], rest["cut"], box, "left alone"))
            continue
        for number in range(len(spans)):
            mine = [at for shot, at in looks[rest["from"] - 1:rest["to"]] if shot == number]
            if mine:
                seen.add(number)
                banners.append((rest, box, leave_out(rest, box, number, mine), (mine[0], mine[-1])))
    # A news banner stands under one shot after the other, and the model names some of them.
    for number, (first, last, *_) in enumerate(spans):
        rest, box, top = next(((rest, box, top) for rest, box, top, known in banners if number not in seen and same_banner(phone, box, top, known, (first, last))), (None, None, 0.0))
        if rest is not None:
            leave_out({**rest, "what": "also: " + rest["what"], "cut": "both"}, (*box[:2], top, box[3]), number, [first, last])
    logger.info("leftovers looks=%d cost_usd=%s found=%s", len(looks), answer.get("cost"), told)
    return found, over


def filled(described: Mapping[str, Any], cuts: Sequence[float], duration: float) -> List[Tuple[float, float]]:
    """The stretches, from cut to cut, in which one crop fills the phone: no panels, and no wide picture between blurred bars."""
    if described.get("kind") not in ("crop", "compositor", "interview", "solo"):
        return []
    shots = [(float(row["start"]), float(row["end"]), row.get("kind") in ("face", "cover", "single", "crop") and row.get("foreground_share", 1.0) > 0.98)
             for row in [*(described.get("foregrounds") or ()), *(described.get("interview_segments") or ())]]
    edges = {0.0, float(duration), *(float(cut) for cut in cuts), *(at for start, end, _ in shots for at in (start, end))}
    inside = sorted(edge for edge in edges if 0 <= edge <= duration)
    return [(a, b) for a, b in zip(inside, inside[1:]) if not any(start < b - 0.02 and end > a + 0.02 for start, end, fills in shots if not fills)]

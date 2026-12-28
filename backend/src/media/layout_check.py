"""A look at what the phone really shows of a clip that was laid out in panels.

Panels are placed from face boxes: two people in one picture, a camera beside a game. A face in the audience, a source that
changes its picture under the panels, a fight with its commentators in a corner: the boxes are right and the phone shows hair,
an empty panel, or the wrong people. ``bad_shots`` draws the finished layout small and asks a vision model."""

from __future__ import annotations

import json
import logging
import subprocess
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import cv2
import numpy as np

from .vision import ask

logger = logging.getLogger(__name__)

PHONE = (180, 320)
WIDE = 284
LOOKS = 3                    # of a shot
MOST_SHOTS = 16
CAMERA_PART = 0.33           # of a phone picture's height that surely belongs to the camera above a game
PANEL_CHANGE = 14.0          # grey levels
PANEL_APART = 1.0            # seconds
SHORTEST = 0.4               # seconds: nobody notices a shorter one
SILENT_LEAST = 0.8           # ... a shot without a word that is shorter belongs to the talk around it
TIMEOUT_SECONDS = 90

SYSTEM = """You check how a wide video was laid out upright for phones. You get one sheet per shot with up to three moments of it, side by side. \
Above: the wide picture as it was filmed. Under it: what the phone shows at that moment, either one part of the picture or two or three parts stacked \
as panels. You also get what is said meanwhile.
A shot is bad when a viewer would take it for a mistake:
- a panel in which nobody matters: the audience, passers-by, the back or the hair of somebody, a wall, black, or the \
other tiles of a video call, cut through, under the one who speaks;
- a face cut through, so that its eyes or its mouth are missing, for most of the shot;
- the event is not on the phone while something beside it is: commentators or a small inset fill it and the fight, the play, the demonstration is \
cut off or gone; the speaker or the thing they show is gone;
- the same person in two panels;
- a panel with something that is not filmed in the place of a person: the portrait of a game's character, an avatar, an icon, a logo, a name plate, \
a piece of the scoreboard, blown up as if it were somebody's camera. Look closely: a drawn or rendered face that never changes is a portrait.
A shot is good when whoever speaks or acts can be seen well, even with something cut off at the edge, somebody seen from the side, or a listener in the \
other panel. A video game is allowed to be dark, and its player's camera belongs above it. Judge every shot on its own."""
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["shots"],
    "properties": {"shots": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["shot", "why", "good"],
        "properties": {"shot": {"type": "integer"}, "why": {"type": "string", "description": "What the phone shows, in at most 12 words."},
                       "good": {"type": "boolean"}}}}},
}

CHOICE_SYSTEM = """A wide video was laid out upright for phones in two ways, A and B. You get one sheet per shot with up to three moments of it, side by \
side. Above: the wide picture as it was filmed. Under it what the phone shows at that moment in layout A, and under that in layout B: one part of the \
picture, two or three parts stacked as panels, or a wider part between blurred bars. You also get what is said meanwhile.
Say for every shot which one a viewer is better off with. What counts, in this order:
- the event is seen: the fight, the play, the demonstration, the thing that is talked about. Commentators, a small inset, the audience or an empty part \
of the picture in its place lose, however large and sharp they are;
- whoever speaks is seen, with eyes and mouth;
- nothing looks like a mistake: a panel with nobody who matters, a face cut through, hair or backs of heads filling a panel, the same person twice;
- people are large on the phone, and the two who talk to each other are both seen.
"same" when there is little between them. Judge every shot on its own."""
CHOICE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["shots"],
    "properties": {"shots": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["shot", "why", "better"],
        "properties": {"shot": {"type": "integer"}, "why": {"type": "string", "description": "What decides it, in at most 12 words."},
                       "better": {"type": "string", "enum": ["A", "B", "same"]}}}}},
}


# Said about a layout in which the same person is meant to be seen twice.
CALL_NOTE = ("This is a video call: on top whoever speaks, large, and below whoever they talk to, in a wide picture. That both are "
             "shown and nobody else is meant that way and good. It is bad only when somebody else than the speaker is on top, or a face is cut through.")


def shots_of(described: Mapping[str, Any], cuts: Sequence[float], duration: float) -> List[Tuple[float, float]]:
    """The stretches in which the layout stays as it is and the source shows one shot."""
    edges = {0.0, float(duration), *(float(c) for c in cuts)}
    for row in described.get("interview_segments") or described.get("foregrounds") or ():
        edges |= {float(row["start"]), float(row["end"])}
    inside = sorted(edge for edge in edges if 0 <= edge <= duration)
    return [(a, b) for a, b in zip(inside, inside[1:]) if b - a >= SHORTEST]


def drawn(video_filter: str, mode: str, frames: Sequence[np.ndarray], fps: float, width: int, height: int) -> Optional[np.ndarray]:
    """``frames`` (small ones, ``fps`` a second) through the layout's own filter, as small phone pictures."""
    graph = video_filter if mode != "vf" else f"[0:v]{video_filter}[vout]"
    uses = graph.count("[0:v]")
    if not uses or "[vout]" not in graph:
        return None
    for index in range(uses):
        graph = graph.replace("[0:v]", f"[lc{index}]", 1)
    small = frames[0]
    head = f"[0:v]scale={width}:{height},setsar=1" + (f",split={uses}" if uses > 1 else "") + "".join(f"[lc{i}]" for i in range(uses))
    graph = f"{head};{graph};[vout]scale={PHONE[0]}:{PHONE[1]},format=bgr24[lcout]"
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-hide_banner", "-filter_complex_threads", "2", "-f", "rawvideo", "-pix_fmt", "bgr24",
         "-s", f"{small.shape[1]}x{small.shape[0]}", "-r", f"{fps:.6f}", "-i", "-", "-filter_complex", graph, "-map", "[lcout]",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
        input=b"".join(np.ascontiguousarray(frame).tobytes() for frame in frames), capture_output=True, timeout=TIMEOUT_SECONDS)
    size = PHONE[0] * PHONE[1] * 3
    count = len(done.stdout) // size
    if done.returncode or count < len(frames) * 0.9:
        logger.warning("layout_check_undrawn pictures=%d of=%d", count, len(frames))
        return None
    return np.frombuffer(done.stdout[:count * size], np.uint8).reshape(count, PHONE[1], PHONE[0], 3)


def _sheet(frames: Sequence[np.ndarray], phones: Sequence[np.ndarray], looks: Sequence[int]) -> bytes:
    tiles = []
    for look in looks:
        wide = frames[look]
        wide = cv2.resize(wide, (WIDE, round(wide.shape[0] * WIDE / wide.shape[1])), interpolation=cv2.INTER_AREA)
        rows = [wide]
        left = (WIDE - PHONE[0]) // 2
        for letter, phone in zip("AB", phones):
            under = np.full((PHONE[1] + 8, WIDE, 3), 255, np.uint8)
            under[8:, left:left + PHONE[0]] = phone[look]
            if len(phones) > 1:
                cv2.putText(under, letter, (12, 48), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 3)
            rows.append(under)
        tiles += [np.vstack(rows), np.full((sum(len(row) for row in rows), 10, 3), 255, np.uint8)]
    return cv2.imencode(".jpg", np.hstack(tiles[:-1]), [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def bad_shots(described: Mapping[str, Any], cuts: Sequence[float], frames: Sequence[np.ndarray], fps: float, duration: float,
              words: Sequence[Mapping[str, Any]], width: int, height: int, *, key: str, model: str,
              other: Optional[str] = None, note: str = "") -> List[Tuple[float, float]]:
    """The stretches of the clip in which the layout shows the wrong thing, or, with the filter graph of an ``other`` one, those
    in which that one is better."""
    if not len(frames) or not shots_of(described, cuts, duration):
        return []
    phone = drawn(described["video_filter"], described["mode"], frames, fps, width, height)
    if phone is None:
        return []
    if described.get("kind") == "gaming":
        cuts = [*cuts, *panel_changes(phone, fps)]
    shots = sorted(sorted(shots_of(described, cuts, duration), key=lambda shot: shot[0] - shot[1])[:MOST_SHOTS])
    second = drawn(other, "complex", frames, fps, width, height) if other else None
    phones = [phone] if second is None else [phone, second]
    parts: List[Any] = [note] if note else []
    for number, (start, end) in enumerate(shots, 1):
        first, last = int(np.ceil(start * fps)), min(min(map(len, phones)) - 1, int(np.ceil(end * fps)) - 1)
        looks = sorted({int(round(first + (last - first) * at)) for at in ((0.5,) if last - first < 2 else (0.12, 0.5, 0.88))}) if last >= first else []
        if not looks:
            continue
        said = " ".join(str(w.get("text") or "") for w in words if start <= (float(w["start"]) + float(w["end"])) / 2 < end)
        parts += [f"Shot {number}, {end - start:.1f} s. Said: {json.dumps(said, ensure_ascii=False)}", _sheet(frames, phones, looks)]
    if not any(isinstance(part, bytes) for part in parts):
        return []
    answer = ask(*((SYSTEM, parts, SCHEMA) if second is None else (CHOICE_SYSTEM, parts, CHOICE_SCHEMA)), key, model)
    bad = {item["shot"]: str(item.get("why") or "") for item in answer.get("shots") or []
           if isinstance(item, Mapping) and (item.get("good") is False or item.get("better") == "B")}
    logger.info("layout_checked kind=%s shots=%d bad=%s cost_usd=%s", described.get("kind"), len(shots),
                [(round(shots[n - 1][0], 1), why[:80]) for n, why in bad.items() if 1 <= n <= len(shots)], answer.get("cost"))
    return [shots[n - 1] for n in sorted(bad) if 1 <= n <= len(shots)]


def panel_changes(phone: Sequence[np.ndarray], fps: float) -> List[float]:
    """Seconds at which the camera above a game becomes another picture: another player, a name laid over it, no camera at all.
    The game below changes all the time and says nothing."""
    if len(phone) < 4:
        return []
    top = [cv2.resize(frame[8:round(len(frame) * CAMERA_PART)], (24, 16), interpolation=cv2.INTER_AREA).astype(np.float32).mean(axis=2) for frame in phone]
    change = np.array([np.abs(b - a).mean() for a, b in zip(top, top[1:])])
    least = max(PANEL_CHANGE, 3 * float(np.median(change)))
    out: List[float] = []
    for i in np.flatnonzero(change >= least):
        at = (int(i) + 1) / fps
        if not out or at - out[-1] >= PANEL_APART:
            out.append(at)
    return out


def silent_panels(described: Mapping[str, Any], cuts: Sequence[float], duration: float, words: Sequence[Mapping[str, Any]]) -> List[Tuple[float, float]]:
    """The shots of an interview's layout in which people are stacked in panels and nobody says a word: a dance, a fight, a crowd.
    Panels are for people who talk to each other."""
    if described.get("kind") != "interview":
        return []
    edges = [0.0, *sorted(float(cut) for cut in cuts if 0 < cut < duration), float(duration)]
    silent = [(a, b) for a, b in zip(edges, edges[1:])
              if b - a >= SILENT_LEAST and not any(float(w["end"]) > a + 0.05 and float(w["start"]) < b - 0.05 for w in words)]
    panels = [(float(row["start"]), float(row["end"])) for row in described.get("interview_segments") or () if row.get("kind") not in ("single", "fit")]
    return [(a, b) for a, b in shots_of(described, cuts, duration)
            if any(low - 0.01 <= a and b <= high + 0.01 for low, high in silent) and any(low - 0.01 <= a and b <= high + 0.01 for low, high in panels)]


def without(rows: Sequence[Mapping[str, Any]], gone: Sequence[Tuple[float, float]]) -> List[Dict[str, Any]]:
    """``rows`` (with ``start`` and ``end``) without the stretches ``gone``."""
    out: List[Dict[str, Any]] = []
    for row in rows:
        pieces = [(float(row["start"]), float(row["end"]))]
        for low, high in gone:
            pieces = [part for a, b in pieces for part in ((a, min(b, low)), (max(a, high), b)) if part[1] - part[0] > 0.01]
        out += [{**row, "start": a, "end": b} for a, b in pieces]
    return out

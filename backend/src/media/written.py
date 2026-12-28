"""What a film without a voice says in writing, said by our captions instead.

"PULL THE KNOT TO ONE SIDE" at the lower edge of a wide picture is a finger's breadth on a phone, and showing it whole makes a
strip of the picture around it. The lines are read, taken out of the picture letter by letter, and shown as captions, so
that the picture can be cut to what the hands do."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..edit_fx import env as fx_env
from .fleece import model_key
from .vision import ask

logger = logging.getLogger(__name__)

EVERY = 1.0                 # seconds between two looks
MOST_LOOKS = 48
LOOK_WIDTH = 640
LEAST_LINES = 2             # one line alone is a title
LEAST_WORDS = 6
WITH_TEXT = 0.25            # of the looks show writing, before anybody is asked
NEAR = 0.04                 # of the picture around the place the model gives
LATE = 1.2                  # seconds the model's look may be away from the writing
WORD_SECONDS = 0.42         # a word of a line that stands long enough
QUICKEST = 0.16
GAP = 0.04
FLASH = 2.0                 # seconds: writing of the lines' size that nobody read is the rest of one that a cut left behind
ALIKE = 1.3                 # ... in height, at most

SYSTEM = """You get pictures of a video in which nobody speaks, {every:.1f} seconds apart, in order and numbered. List the writing that was laid over the film afterwards \
to tell the viewer what is being done or what happened: instructions, explanations, captions, headings of steps.

One entry for every text, in the order they appear. A sentence on two or three rows at one place is one entry; the same text in several pictures is one entry, with the first and \
the last picture it can be read in. Text that builds up word by word or fades is written out whole.
"text": the words exactly as they are written, in their language and script, but in ordinary capitals ("Pull the knot to one side", also where the film writes everything in capitals).
"kind": "line" for a sentence or phrase that tells something; "heading" for the name of a step or a chapter ("KNOT TIE"); "other" for a logo, a channel's name, a web address, \
a call to subscribe, credits; "part" for a text whose beginning or end cannot be read in any picture, because the film was cut while it faded in or out ("away from you around the holder"): \
give what can be read of it, and never guess the rest.
"box": the place of all its rows, left, top, right, bottom, in thousandths of the picture.
Writing on things in the scene (a label on a bottle, a sign, a screen that is filmed, the display of a tool) is not listed. An empty list is a good answer."""

SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["texts"],
    "properties": {"texts": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["text", "kind", "first", "last", "box"],
        "properties": {"text": {"type": "string"}, "kind": {"type": "string", "enum": ["line", "heading", "part", "other"]},
                       "first": {"type": "integer"}, "last": {"type": "integer"},
                       "box": {"type": "array", "items": {"type": "integer"}}}}}},
}


def _looks(path: Path, duration: float) -> tuple[list[float], list[np.ndarray]]:
    from .capture import open_video

    count = int(np.clip(duration / EVERY, 4, MOST_LOOKS))
    times, frames, kept = [duration * (i + 0.5) / count for i in range(count)], [], []
    capture = open_video(path)
    try:
        for t in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, frame = capture.read()
            if ok and frame is not None:
                kept.append(t)
                frames.append(cv2.resize(frame, (LOOK_WIDTH, round(LOOK_WIDTH * frame.shape[0] / frame.shape[1])), interpolation=cv2.INTER_AREA))
    finally:
        capture.release()
    return kept, frames


def spread(text: str, start: float, end: float) -> list[dict[str, Any]]:
    """The words of a line that stands from ``start`` to ``end``, as if it were read out while it does: the last one stays."""
    words = text.split()
    if not words or end - start < 0.3:
        return []
    each = float(np.clip((end - start) / len(words), QUICKEST, WORD_SECONDS))
    room = (end - start) / (each * len(words))
    each *= min(1.0, room)
    timed = [{"text": word, "written": True, "start": start + i * each, "end": start + (i + 1) * each} for i, word in enumerate(words)]
    timed[-1]["end"] = end
    return timed


def captions(texts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The words of all lines: ``texts`` have a "text", a "start" and an "end". A line ends where the next begins, and ends as a sentence."""
    words: list[dict[str, Any]] = []
    ordered = sorted(texts, key=lambda line: (line["start"], line["end"]))
    for line, after in zip(ordered, [*ordered[1:], None]):
        text = " ".join(str(line["text"]).split())
        if text and text[-1].isalnum():
            text += "."
        words += spread(text, line["start"], min(line["end"], after["start"] - GAP) if after else line["end"])
    return words


def _within(box: Any, place: Sequence[float]) -> bool:
    x, y = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    return place[0] - NEAR <= x <= place[2] + NEAR and place[1] - NEAR <= y <= place[3] + NEAR


def placed(answer: Mapping[str, Any], times: Sequence[float], boxes: Sequence[Any]) -> tuple[list[dict[str, Any]], list[Any]]:
    """The lines with the times they really stand, and the boxes of all writing that goes."""
    lines, gone = [], []
    step = (times[-1] - times[0]) / max(1, len(times) - 1)
    for text in answer.get("texts") or []:
        place = [float(v) / 1000 for v in text.get("box") or []]
        first, last = int(text["first"]) - 1, int(text["last"]) - 1
        if text["kind"] == "other" or len(place) != 4 or not (0 <= first <= last < len(times)) or place[2] <= place[0] or place[3] <= place[1]:
            continue
        own = [box for box in boxes if _within(box, place) and box.end >= times[first] - LATE * step and box.start <= times[last] + LATE * step]
        if not own:
            continue
        gone += [box for box in own if box not in gone]
        if text["kind"] == "line":
            lines.append({"text": text["text"], "start": max(min(box.start for box in own), times[first] - step), "end": min(max(box.end for box in own), times[last] + step)})
    if gone:
        usual = float(np.median([box.line for box in gone]))
        gone += [box for box in boxes if box not in gone and box.end - box.start <= FLASH and usual / ALIKE <= box.line <= usual * ALIKE]
    return lines, gone


def take(path: Path) -> list[dict[str, Any]]:
    """Takes the lines out of the film at ``path`` and returns their words, timed. Nothing, and the film as it was, when it has none
    or when they cannot be taken out."""
    from .caption_paint import detect_text_in_frame, track_caption_boxes
    from .ffmpeg import ffprobe_duration, ffprobe_video_size
    from .letter_paint import paint_letters

    painted = path.with_name(path.stem + ".unwritten" + path.suffix)
    try:
        width, height = ffprobe_video_size(path)
        if width <= height:
            return []
        duration = ffprobe_duration(path)
        times, frames = _looks(path, duration)
        if len(frames) < 4 or sum(bool(detect_text_in_frame(frame)) for frame in frames) < WITH_TEXT * len(frames):
            return []
        parts: list[Any] = []
        for number, frame in enumerate(frames, start=1):
            parts += [f"Picture {number}", cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()]
        answer = ask(SYSTEM.format(every=duration / len(frames)), parts, SCHEMA, model_key(), fx_env.aim_model())
        boxes = track_caption_boxes(path, (0.0, 1.0), (0.0, 1.0), width, height, duration)
        lines, gone = placed(answer, times, boxes)
        words = captions(lines)
        logger.info("written lines=%d words=%d boxes=%d of=%d cost_usd=%s texts=%s", len(lines), len(words), len(gone), len(boxes), answer.get("cost"),
                    [line["text"][:40] for line in lines][:8])
        if len(lines) < LEAST_LINES or len(words) < LEAST_WORDS or not paint_letters(path, gone, width, height, painted):
            return []
        painted.replace(path)
        return words
    except Exception as exc:  # noqa: BLE001 - the film is shown with its own lines
        logger.warning("written_failed error=%s", type(exc).__name__)
        painted.unlink(missing_ok=True)
        return []

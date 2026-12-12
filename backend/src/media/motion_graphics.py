"""Transcript-timed graphics. Coordinates and easing match editor/motion-graphics.ts."""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_MOTION_CUES = 24
MOTION_MIN_SECONDS = 0.2


class MotionGraphic(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    id: str = Field(min_length=1, max_length=100)
    kind: Literal["counter", "trend", "list", "callout", "zoom"]
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    text: str = Field(max_length=36)

    @model_validator(mode="after")
    def valid_cue(self):
        if self.end - self.start < MOTION_MIN_SECONDS - 1e-9:
            raise ValueError("A motion graphic must last at least 0.2 seconds")
        if self.kind != "zoom" and not self.text.strip():
            raise ValueError("A motion graphic needs text")
        return self


def usable_motion_graphics(cues: list[dict], duration: float) -> list[dict]:
    """Validate optional stored placements and clip the last cue to the actual encode."""
    valid = []
    ids = set()
    for item in cues:
        try:
            cue = MotionGraphic.model_validate(item)
        except ValueError:
            continue
        cue.end = min(cue.end, duration)
        if cue.id in ids or cue.end - cue.start < MOTION_MIN_SECONDS - 1e-9:
            continue
        if any(other["start"] < cue.end and cue.start < other["end"] for other in valid):
            continue
        ids.add(cue.id)
        valid.append(cue.model_dump())
        if len(valid) == MAX_MOTION_CUES:
            break
    return sorted(valid, key=lambda cue: cue["start"])


def motion_zoom_filter(cues: list[dict], width: int, height: int) -> str:
    """Ease in and out on picture only. Normalize timestamps before zoompan's 1:1 frame mapping."""
    ramps = []
    for cue in cues:
        if cue["kind"] != "zoom":
            continue
        start, end = cue["start"], cue["end"]
        edge = min(0.24, (end - start) / 3)
        ramps.append(f"clip(min(it-{start:.5f},{end:.5f}-it)/{edge:.5f},0,1)")
    if not ramps:
        return ""
    progress = "+".join(ramps)
    return (
        f"fps=30,zoompan=z='1.09-0.09*pow(1-({progress}),2)':"
        f"x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d=1:s={width}x{height}:fps=30,setsar=1"
    )


def counter_text(text: str, progress: float) -> str:
    if progress >= 1:
        return text
    match = re.fullmatch(r"([^0-9]*)([0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})([^0-9]*)", text)
    if not match:
        return text
    prefix, digits, suffix = match.groups()
    value = math.floor(int(digits.replace(",", "")) * (1 - (1 - progress) ** 3) + 0.5)
    return prefix + (f"{value:,}" if "," in digits else str(value)) + suffix


def _rounded_rect(w: int, h: int, radius: int) -> str:
    r = min(radius, w // 2, h // 2)
    k = round(r * 0.448)
    return (
        f"m {r} 0 l {w-r} 0 b {w-k} 0 {w} {k} {w} {r} "
        f"l {w} {h-r} b {w} {h-k} {w-k} {h} {w-r} {h} "
        f"l {r} {h} b {k} {h} 0 {h-k} 0 {h-r} "
        f"l 0 {r} b 0 {k} {k} 0 {r} 0"
    )


def _frames(start: float, end: float):
    """Only key the short entrance and exit. A single event holds the settled pose."""
    span = end - start
    entrance, exit_time = min(0.48, span * 0.45), min(0.16, span * 0.25)
    times = [start + i / 30 for i in range(math.ceil(entrance * 30))]
    times.append(start + entrance)
    times.extend(end - i / 30 for i in range(math.ceil(exit_time * 30), -1, -1))
    for at, stop in zip(times, times[1:]):
        if stop - at > 0.005:
            yield at, stop, min(1.0, (at - start) / entrance + 1e-9), min(1.0, (end - at) / exit_time)


def graphic_events(
    cues: list[dict], width: int, height: int, font_family: str, caption_y: float,
) -> list[str]:
    """Emit libass vector shapes and type in the existing caption pass, without external media."""
    from .captions import ass_timestamp, caption_text_measurer, escape_ass_text, hex_to_ass_color

    events = []
    measure = caption_text_measurer(font_family, 100)
    unit = min(width, height) / 1080
    y = min(0.60 if height > width * 1.2 else 0.50, caption_y - 0.14) if caption_y >= 0.68 else 0.82
    ink = "#131422"
    for cue in cues:
        kind = cue["kind"]
        if kind == "zoom":
            continue
        label = " ".join(cue["text"].split())
        callout, counter = kind == "callout", kind == "counter"
        accent = "#D4FA65" if counter else "#C7B5FF" if kind == "list" else "#72EFCD"
        icon = 0 if counter or callout else 112
        max_text = min(1150, width / unit * 0.84) - icon - 100
        px = min(158 if counter else 124, max_text * 100 / max(1, measure(label)))
        w = max(190, measure(label) * px / 100 + icon + 100)
        h = max(138, px + 32)

        for at, stop, progress, fade in _frames(cue["start"], cue["end"]):
            opacity = min(1, progress * 5, fade)
            if opacity <= 0:
                continue
            cy = height * y + unit * (50 * (1 - min(1, progress * 2)) ** 3 + 15 * (1 - fade))
            times = f"{ass_timestamp(at)},{ass_timestamp(stop)}"
            alpha = round(255 * (1 - opacity))

            def draw(layer, x, y, color, tags, content):
                pos = f"{round(width / 2 + x * unit)},{round(cy + y * unit)}"
                events.append(
                    f"Dialogue: {layer},{times},Motion,,0,0,0,,"
                    f"{{\\pos({pos})\\c{hex_to_ass_color(color)}\\alpha&H{alpha:02X}&{tags}}}{content}"
                )

            def rect(layer, left, top, rw, rh, r, color):
                vector = _rounded_rect(max(1, round(rw * unit)), max(1, round(rh * unit)), round(r * unit))
                draw(layer, left, top, color, r"\an7\p1", vector)

            rect(2, -w / 2, -h / 2 + 8, w, h, 34, ink if callout else accent)
            rect(3, -w / 2, -h / 2, w, h, 34, "#FFE580" if callout else ink)
            left = -w / 2 + 48
            if kind == "trend":
                for i in range(4):
                    bar = (24 + 18 * i) * min(1, max(0.05, progress * 2 - i / 3))
                    rect(4, left + i * 22, 38 - bar, 15, bar, 6, accent)
            elif kind == "list":
                for i in range(3):
                    row = i * 28 - 34
                    length = (36 if i == 2 else 57) * min(1, max(0.05, progress * 2 - i / 2))
                    rect(4, left, row, 12, 12, 6, accent)
                    rect(4, left + 24, row, length, 12, 6, accent)
            text = counter_text(label, progress) if counter else label
            draw(5, icon / 2, 0, ink if callout else accent if counter else "#FFFFFF",
                 f"\\an5\\q2\\fs{px * unit:.2f}", escape_ass_text(text))
    return events

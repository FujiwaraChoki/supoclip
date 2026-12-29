"""The caption and title templates a learned look is drawn with (``edit_fx/own_look.py``, docs/learn-from-clips.md).

They are written for each clip out of the look's own values: numbers inside fixed ranges, ``#RRGGBB`` colours and names
from fixed lists. Nothing a person or a model wrote gets in here. Words reach the page through the engine's props, as
text, and the notes only go to the planner. Mirrored by ``frontend/src/lib/own-look-layout.ts``, which draws the preview:
change both.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from ..edit_fx.own_look import OwnCaptions, OwnLook, OwnTitle

CAPTIONS = "caption-own@1"
# The engine's own rules for the headline hang on the name "hook". A title that stays is no headline that leaves.
OPENING, STAYING = "hook@100", "hook-stays@1"

FRAME_HEIGHT = 1920
# The engine's box for captions, its narrowest line, and its boxes for scenes (fleece/src/layout/safe-areas.ts).
CAPTION_ROOM, CAPTION_WIDTH = 200, 820
REGIONS = {"top": 200, "center": 590, "bottom": 980}
REGION_HEIGHT = 540
# A title never comes closer to the edge of the frame than this.
EDGE = 40
INK, WHITE = "#0B0B10", "#FFFFFF"
YELLOW = "#FFD60A"
SHADOW = "drop-shadow(0 0.03em 0.05em rgb(0 0 0 / 0.6)) drop-shadow(0 0 0.24em rgb(0 0 0 / 0.4))"

# Width of a small and a capital letter, and the height a line box of the font fills, in em (fleece/fonts at weight 800).
_LETTERS: dict[str, tuple[float, float, float]] = {
    "Anton": (0.445, 0.454, 1.505), "Archivo Black": (0.599, 0.751, 1.088), "Poppins": (0.588, 0.662, 1.4),
    "Inter": (0.528, 0.665, 1.21), "Montserrat": (0.595, 0.721, 1.219), "Instrument Serif": (0.397, 0.477, 1.3),
    "Rubik": (0.579, 0.680, 1.185),
}
_CASE = {"as_spoken": "none", "upper": "uppercase", "lower": "lowercase"}
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")


def sources(look: OwnLook) -> dict[str, str]:
    """The templates of the look, by id, as a project takes them."""
    return {CAPTIONS: caption_template(look.captions), title_id(look.title): title_template(look.title)}


def room(line: OwnCaptions) -> dict[str, int]:
    """How much is on screen at once."""
    return {"maxWords": line.max_words, "maxChars": max_chars(line)}


def title_id(title: OwnTitle) -> str:
    return STAYING if title.stay else OPENING


def theme(look: OwnLook) -> dict[str, Any]:
    """Lists, charts and photos' cards in the same fonts and colours. Inter has the letters the other fonts lack."""
    line, title = look.captions, look.title
    accent = line.highlight_color if line.highlight != "none" else title.accent
    return {
        "name": "own", "look": "short",
        "fonts": {"display": _fonts(title.font), "body": _fonts(line.font)},
        "colors": {
            "accent": accent if accent and _luma(accent) >= 0.12 and accent.upper() != WHITE else YELLOW,
            "accent2": "#FF5A1F", "text": line.color if _luma(line.color) >= 0.45 else WHITE, "ink": INK,
            "surface": title.background if title.style == "card" else WHITE, "good": "#2BE06A", "bad": "#FF3B30",
        },
        "radius": 22, "stroke": 0, "uppercase": title.case == "upper", "motion": 1,
    }


def _fonts(font: str) -> str:
    if font not in _LETTERS:
        raise ValueError("not a font")
    return font if font == "Inter" else f"{font}, Inter"


# ----------------------------------------------------------------------------- colours

def _rgb(colour: str) -> tuple[int, int, int]:
    if not _HEX.fullmatch(colour):
        raise ValueError("not a colour")
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def _luma(colour: str) -> float:
    r, g, b = _rgb(colour)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio."""
    def luminance(colour: str) -> float:
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (v / 255 for v in _rgb(colour)))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


# White on a creator's green has 2.2 and is what they use; white on yellow has 1.4 and nobody can read it.
READABLE = 1.8


def on_box(colour: str, box: str) -> str:
    """The colour of text on ``box``: its own, or black or white where that would disappear."""
    if contrast(colour, box) >= READABLE:
        return colour
    return max((INK, WHITE), key=lambda other: contrast(other, box))


# ----------------------------------------------------------------------------- captions

def line_height(line: OwnCaptions) -> float:
    return 1.24 if line.highlight != "none" and line.highlight_style == "box" else 1.18


BOX_PAD = (0.16, 0.42)      # of the box behind the line, in em: above and below, left and right


def caption_lines(line: OwnCaptions) -> int:
    """Two, when two fit into the room captions have."""
    tall = 2 * line_height(line) + (2 * BOX_PAD[0] if line.background else 0)
    return 2 if tall * line.size <= CAPTION_ROOM else 1


def max_chars(line: OwnCaptions) -> int:
    """Letters that fit at the look's size, so that a caption is divided rather than shrunk."""
    small, capital, _ = _LETTERS[line.font]
    letter = 0.85 * (capital if line.case == "upper" else small) + 0.04
    room = (CAPTION_WIDTH - (2 * BOX_PAD[1] * line.size if line.background else 0)) / (letter * line.size)
    # Languages without spaces have no words to count, only letters.
    return int(max(6, min(120, 0.92 * room * caption_lines(line), max(10, 8 * line.max_words))))


def _em(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") + "em"


def caption_template(line: OwnCaptions) -> str:
    r, g, b = _rgb(line.background or WHITE)
    rules = [
        "width: fit-content; max-width: 100%" if line.background else "width: 100%",
        "word-break: keep-all; text-wrap: balance",
        f"font: 800 {int(line.size)}px/{line_height(line)} var(--font-body)",
        f"text-transform: {_CASE[line.case]}", f"color: {_colour(line.color)}",
    ]
    if line.outline:
        rules.append(f"-webkit-text-stroke: {_em(2 * line.outline / line.size)} {_colour(line.outline_color)}; paint-order: stroke fill; stroke-linejoin: round")
    if line.background:
        rules.append(f"padding: {_em(BOX_PAD[0])} {_em(BOX_PAD[1])}; border-radius: 0.28em; background: rgb({r} {g} {b} / {float(line.background_opacity):.2f})")
    elif line.shadow:
        rules.append(f"filter: {SHADOW}")
    lit, box = "", line.highlight_style == "box"
    if line.highlight != "none":
        name = ".on" if line.highlight == "spoken" else ".key"
        if box:
            rules.append("word-spacing: 0.1em")
            lit = (f"{name} {{ color: {_colour(on_box(line.color, line.highlight_color))}; -webkit-text-stroke: 0 }}\n"
                   f"  {name}::before {{ content: \"\"; position: absolute; z-index: -1; inset: 0.04em -0.13em; border-radius: 0.18em; background: {_colour(line.highlight_color)} }}")
        else:
            lit = f"{name} {{ color: {_colour(line.highlight_color)} }}"
    attributes = {"spoken": ' on="@item" off="@next"', "key": ' class-key="item.key"', "none": ""}[line.highlight]
    return f"""<template-info name="caption-own" version="1" kind="caption" min="0.05s" max="12s" regions="top center bottom"
  use="Captions the way one creator makes them." avoid="Anybody else's clips."></template-info>

<prop name="words" type="list" min="1" max="24" required lands>The words of this moment, in spoken order.
  <prop name="text" type="text" max="60" required>One word as it should be read.</prop>
  <prop name="key" type="boolean">An important word.</prop>
  <prop name="emoji" type="emoji">A picture of the word, right behind it.</prop>
</prop>

<example duration="1.2">{{ "props": {{ "words": [{{ "text": "this" }}, {{ "text": "is" }}, {{ "text": "how", "key": true }}] }}, "at": {{ "words.0": 0, "words.1": 0.3, "words.2": 0.6 }} }}</example>

<style>
  .line {{ {"; ".join(rules)} }}
  .word {{ {"position: relative; isolation: isolate; " if box else ""}display: inline-block }}
  {lit}
  .emoji {{ display: inline-block; font-size: 0.94em; line-height: 0.9; margin-left: 0.16em; -webkit-text-stroke: 0 }}
</style>

<scene>
  <p class="line" dir="auto" fit="{caption_lines(line)}"><span class="word" each="words"{attributes}>{{{{item.text}}}}<span class="emoji" if="item.emoji"> {{{{item.emoji}}}}</span></span></p>
</scene>
"""


def _colour(value: str) -> str:
    _rgb(value)
    return value


# ----------------------------------------------------------------------------- title

# Strips of a card lie over each other by this much of their padding, so that no hairline shows between them.
OVERLAP = 0.06


def title_region(title: OwnTitle) -> str:
    """The engine's box whose middle is closest to the title."""
    middle = title.position * FRAME_HEIGHT
    return min(REGIONS, key=lambda name: abs(REGIONS[name] + REGION_HEIGHT / 2 - middle))


def title_template(title: OwnTitle) -> str:
    # Its own font by name: with ``template_captions`` the theme is the caption template's.
    filled = _LETTERS[title.font][2]
    face = f'"{title.font}", "Inter", var(--font-display)'
    middle = round(title.position * FRAME_HEIGHT)
    top = middle - REGIONS[title_region(title)]
    rules = [
        f"position: absolute; left: 50%; top: {top}px; width: min(900px, 100%)",
        # Around its place, but whole: a title of three lines near the edge grows inwards.
        f"translate: -50% clamp({EDGE - middle}px, -50%, calc({FRAME_HEIGHT - EDGE - middle}px - 100%))",
        "text-wrap: balance; line-break: strict", f"text-transform: {_CASE[title.case]}", f"color: {_colour(title.color)}",
    ]
    strip = "display: inline"
    if title.style == "card":
        # One strip per line, like the apps' own: as tall as the font fills, so that they meet and cover nothing.
        tall = max(1.4, filled + 0.12)
        rules.append(f"font: 800 {int(title.size)}px/{tall - OVERLAP:.3f} {face}")
        strip += (f"; padding: {_em((tall - filled) / 2)} 0.4em; border-radius: 0.26em; background: {_colour(title.background)}"
                  "; box-decoration-break: clone")
    else:
        rules.append(f"font: 800 {int(title.size)}px/1.12 {face}")
        if title.style == "outline":
            edge = WHITE if _luma(title.color) < 0.45 else "#000000"
            rules.append(f"-webkit-text-stroke: 0.12em {edge}; paint-order: stroke fill; stroke-linejoin: round")
        rules.append(f"filter: {SHADOW}")
    name, version = title_id(title).split("@")
    lasts = 'min="0.5s" max="3600s"' if title.stay else 'min="1s" max="4s" verbatim'
    return f"""<template-info name="{name}" version="{version}" kind="scene" {lasts} regions="top center bottom"
  use="The title the way one creator makes it." avoid="Anybody else's clips."></template-info>

<prop name="before" type="text" max="200" required fact>The words up to the key, or all of them.</prop>
<prop name="key" type="text" max="60" fact>The word that counts.</prop>
<prop name="after" type="text" max="200" fact>The rest.</prop>
<prop name="joined" type="boolean" default="false">True in a script without spaces between words.</prop>

<example duration="2.8">{{ "props": {{ "before": "Nobody warned me about", "key": "the bill" }} }}</example>

<style>
  .title {{ {"; ".join(rules)} }}
  .strip {{ {strip} }}
  {_key_rule(title)}
</style>

<scene>
  <p class="title" dir="auto"{"" if title.stay else ' out="fade"'} fit="3"><span class="strip">{{{{before}}}}<span if="key"><span if="!joined"> </span><span class="key">{{{{key}}}}</span></span><span if="after"><span if="!joined"> </span>{{{{after}}}}</span></span></p>
</scene>
"""


def marks_key(title: OwnTitle) -> bool:
    """A yellow word on a white card cannot be read. The same yellow behind the word can."""
    return title.style == "card" and title.accent is not None and contrast(title.accent, title.background) < READABLE


def _key_rule(title: OwnTitle) -> str:
    if title.accent is None:
        return ".key { color: inherit }"
    if marks_key(title):
        return f".key {{ color: {_colour(on_box(title.color, title.accent))}; background: {_colour(title.accent)}; border-radius: 0.14em; padding: 0 0.12em; box-decoration-break: clone }}"
    return f".key {{ color: {_colour(title.accent)} }}"


def title_scenes(look: OwnLook, scenes: Sequence[Mapping[str, Any]], headline: str, split: Sequence[Mapping[str, Any]],
                 *, same_headline: bool = True) -> list[dict[str, Any]]:
    """``scenes`` with the title in the look's own template, or without one. The planner's scene is only read for which
    word it marked and how long the title stays, so a stored plan never brings another look back. ``split`` is the
    headline divided without a model."""
    def is_title(scene: Mapping[str, Any]) -> bool:
        return str(scene.get("template") or "").startswith("hook")

    rest = [dict(scene) for scene in scenes if not is_title(scene)]
    if not look.title.show or not headline.strip():
        return rest
    planned = next((scene for scene in scenes if is_title(scene)), None) if same_headline else None
    model = planned or next(iter(split), None)
    given = (model or {}).get("props") or {}
    props = {name: given[name] for name in ("before", "key", "after", "joined") if given.get(name)}
    if not props.get("before"):
        props = {"before": headline.strip()[:200]}
    # Read in a third of a second per word, like the engine's own.
    end = "@end" if look.title.stay else (planned or {}).get("end") or min(4.0, max(2.6, 1.0 + 0.3 * len(headline.split())))
    title = {"id": str((model or {}).get("id") or "opening"), "template": title_id(look.title), "start": 0,
             "end": round(end, 2) if isinstance(end, (int, float)) else end, "region": title_region(look.title), "props": props}
    return [title, *rest]

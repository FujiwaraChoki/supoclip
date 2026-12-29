"""The Fleece layer: captions, the headline and animated graphics, drawn over a clip SupoClip already framed.

SupoClip keeps deciding what the picture shows (crop, stacked speakers, zooms, B-roll, music, bleeps). Fleece
(``fleece/`` in this repository, SupoClip's own engine) draws one matching layer on top and brings the sounds of its
graphics. Two things run at the same time: the base render, and ``fleece plan``, where a small model picks the moments
worth a graphic. Then ``fleece analyze`` finds the faces in the finished base, so nothing covers them, and
``fleece render`` makes the clip.

Nothing here raises for a clip that Fleece cannot make: ``render_layer`` raises ``FleeceError`` and the caller goes on
with the ladder it had before (``video_utils._render_fx_ladder``).

A plan points at words ("@w12"). ``pack_plan`` stores it with the source times of those words, and ``unpack_plan`` puts
it on any later cut of the same footage, so a trim, a merge or a caption edit needs no second model call.
"""

from __future__ import annotations

import bisect
import json
import logging
import os
import re
import signal
import struct
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

import numpy as np

from ..context_pool import ContextPool
from ..edit_fx import env as fx_env
from ..edit_fx.censor import censored_words
from ..emoji_captions import normalize_token
from . import clearer, pictures, recording, tour, vision
from .common import OUTPUT_FPS
from .ffmpeg import build_layer_base_encode_args, ffprobe_video_size

logger = logging.getLogger(__name__)

PLAN_VERSION = 1
POLL_SECONDS = 0.1
STOP_GRACE_SECONDS = 8.0
ANALYZE_TIMEOUT_SECONDS = 180.0
# A stored word is the same spoken word when it starts this close to it in the source.
SAME_WORD_SECONDS = 0.06
# A caption word belongs to a spoken word that starts this close to it on the clip.
SAME_MOMENT_SECONDS = 0.3
# A title that would come later than this no longer opens the clip.
OPENING_SECONDS = 1.0
MAX_SCENES = 40
# A photo that stands still for two seconds looks like the video has stopped.
PICTURE_PUSH = 0.07
# After the last word, so that it can be taken in. Under the second number nobody misses it.
LAST_ROOM, HOLD_LEAST, HOLD_FADE = 0.45, 0.1, 0.03
# What is cut out of the recording for one picture: as long as the longest stays on screen.
OWN_FILM_SECONDS = 2.6
_WORD_REF = re.compile(r"@w(\d+)")
# What a small model needs and nothing else: the engine reads files that came with a user's video.
_PASSED_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "FONTCONFIG_PATH",
               "FONTCONFIG_FILE", "LD_LIBRARY_PATH", "SSL_CERT_FILE", "SSL_CERT_DIR", "FLEECE_CHROME", "FLEECE_NO_SANDBOX")

CAPTIONS_POP, CAPTIONS_BOX, CAPTIONS_CLEAN, CAPTIONS_TYPE = "caption-pop@1", "caption-box@1", "caption-clean@1", "caption-type@1"
CAPTIONS_GAME, CAPTIONS_SHORT = "caption-game@1", "caption-short@1"
# Nobody says what a film without a voice has in writing: two words at a time are a riddle there, a phrase in two lines is an instruction.
WRITTEN = {"maxWords": 6, "maxChars": 40}
# Yellow with a black edge reads on every game, which white on a white wall does not.
GAME_ACCENT = "#FFE81A"
# The headline has the letters of the captions, so that the clip has one voice.
GAME_LETTERS = {"fonts": {"display": "Rubik"}, "uppercase": False}
# Caption template of the task → (Fleece caption template, Fleece theme).
_LOOKS: dict[str, tuple[str, str]] = {
    "minimal": (CAPTIONS_CLEAN, "clean"),
    "podcast": (CAPTIONS_TYPE, "clean"),   # the one look with words of different sizes: only for who picks it
    "neon": (CAPTIONS_POP, "neon"),
    "decode_glitch": (CAPTIONS_POP, "neon"),
    "highlighter_swipe": (CAPTIONS_BOX, "bold"),
}
_SFX_VOLUME = {"subtle": 0.5, "bold": 0.8, "max": 0.9}
_FEEL = {
    "subtle": "calm: few graphics, only for the points that carry the clip",
    "bold": "energetic",
    "max": "as energetic as the talk allows",
}


class FleeceError(RuntimeError):
    """The layer could not be made. ``stage`` is setup, base, plan, analyze, render, check or cancelled."""

    def __init__(self, stage: str, detail: str) -> None:
        super().__init__(f"{stage}: {detail}")
        self.stage = stage


@dataclass(frozen=True)
class FleeceLook:
    """How the layer looks, from the task's caption template, colours and intensity."""

    captions: Optional[str]                      # a Fleece caption template, or None for a clip without captions
    theme: Any = "bold"                          # a built-in theme's name, or a whole theme
    position: str | float = "auto"
    sfx: float | bool = 0.8                      # volume of the graphics' own sounds, False for none
    feel: str = ""
    energy: str = "bold"                         # how often the picture changes its size: calm, bold or max
    pictures: bool = False                       # film and photos of what is talked about
    emojis: bool = False                         # emojis in the captions
    cards: bool = True                           # lists, comparisons and charts beside the headline


@dataclass(frozen=True)
class Recording:
    """The video the clip was cut from. Times are seconds in this file; the two functions lead to the original's and back."""

    path: Path
    used: Sequence[tuple[float, float]] = ()     # what the clip shows of it
    to_original: Callable[[float], float] = float
    to_local: Callable[[float], Optional[float]] = float
    starts: Sequence[float] = ()                 # where on the clip each of ``used`` begins


@dataclass(frozen=True)
class FleeceJob:
    """One clip's layer. Times are seconds on the clip; words also carry ``src_start`` in the source."""

    duration: float
    size: tuple[int, int]
    words: Sequence[Mapping[str, Any]]           # what captions show (edited text included), already on the clip
    spoken: Sequence[Mapping[str, Any]]          # what is said, with source times
    headline: str                                # "" for a clip without one
    look: FleeceLook
    bleeps: Sequence[tuple[float, float]] = ()
    text_band: Optional[tuple[float, float]] = None   # rows of text burned into the footage, as fractions
    highlight_chosen: bool = False               # the user picked the highlighted words
    stored: Optional[Mapping[str, Any]] = None   # a packed plan of an earlier render
    zooms: bool = True                           # cut between wider and closer sizes of the picture
    jumps: Sequence[float] = ()                  # where speech was cut out, on the clip
    fitted: Sequence[Mapping[str, Any]] = ()     # where it is shown small over a blurred copy: {start, end, picture: {x, y, w, h}}
    covered: Sequence[tuple[float, float]] = ()  # where B-roll already covers the picture
    recording: Optional[Recording] = None
    still: bool = False                          # one picture from start to end, such as the cover of a podcast
    panels: Sequence[Mapping[str, Any]] = ()     # where the picture is made of several: {start, end, face?: {x, y, w, h}}


@dataclass
class FleeceRender:
    plan: dict[str, Any]
    scenes: int
    dropped: int
    pictures: int
    reused: bool
    films: int = 0
    cost_usd: Optional[float] = None
    timings: dict[str, float] = field(default_factory=dict)
    duration: float = 0.0                        # of the finished clip, with the last picture held


# ----------------------------------------------------------------------------- whether

def model_key() -> str:
    from ..config import get_config

    return get_config().openai_api_key or ""


def model_env() -> dict[str, str]:
    """The key for a stage of the engine that asks a model (``_model_options`` says which and where)."""
    return {"FLEECE_MODEL_KEY": model_key()}


def available(stored: Optional[Mapping[str, Any]] = None) -> bool:
    """Fleece is switched on and installed here, and there is a plan or a model that can make one."""
    if not fx_env.fleece_enabled() or not fx_env.fleece_command():
        return False
    return bool(stored) or bool(model_key())


# ----------------------------------------------------------------------------- look

def _luma(color: Any) -> Optional[float]:
    text = str(color or "").strip().lstrip("#")
    if len(text) not in (6, 8):
        return None
    try:
        r, g, b = (int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return None
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def look_for(
    template_id: str,
    template: Mapping[str, Any],
    *,
    intensity: str,
    serious: bool,
    sfx: bool,
    captions: bool,
    font_color: Optional[str] = None,
    pinned_y: Optional[float] = None,
    gaming: bool = False,
    funny: bool = False,
) -> FleeceLook:
    """The Fleece caption style, theme and tone that match what the user picked."""
    # Loud is for who asks for it. Everybody else gets what the best clips of people who talk have: small, firm type.
    usual = (CAPTIONS_POP, "bold") if intensity == "max" and not serious else (CAPTIONS_SHORT, "short")
    style, theme_name = _LOOKS.get(template_id, usual)
    if gaming and style in (CAPTIONS_POP, CAPTIONS_SHORT):
        # A horror game is full of words that sound serious, and a stream is still a stream.
        serious = False
        style, theme_name = CAPTIONS_GAME, "bold"
        chosen = str(font_color or "").upper()[:7]
        template = {"highlight_color": font_color if chosen not in ("", "#FFFFFF") else GAME_ACCENT}
        font_color = None
    elif serious and style not in (CAPTIONS_TYPE, CAPTIONS_SHORT):
        style, theme_name = CAPTIONS_CLEAN, "clean"
    return FleeceLook(
        captions=style if captions else None,
        theme=_theme(theme_name, template, font_color, GAME_LETTERS if style == CAPTIONS_GAME else None),
        position="auto" if pinned_y is None else round(min(1.0, max(0.0, pinned_y)), 4),
        sfx=_SFX_VOLUME.get(intensity, 0.8) if sfx and not serious else False,
        feel="serious: calm and factual, few graphics, nothing playful" if serious else _FEEL.get(intensity, ""),
        energy="calm" if serious or intensity == "subtle" else "max" if intensity == "max" else "bold",
        # A photo would hide the game, and next to a grave subject it is the wrong one sooner or later.
        pictures=not serious and not gaming,
        emojis=not serious and (intensity == "max" or (gaming and intensity == "bold")),
        # The errands of a stand-up routine are no list to follow, and a card in front of a joke or a fight kills it.
        cards=not funny and not gaming,
    )


def _theme(name: str, template: Mapping[str, Any], font_color: Optional[str],
           letters: Optional[Mapping[str, Any]] = None) -> Any:
    """The built-in theme with the task's colours. Text stays readable: a dark one, made for a light card, is ignored."""
    colors: dict[str, str] = {}
    text = font_color or template.get("font_color")
    if (_luma(text) or 0) >= 0.45 and str(text).upper()[:7] != "#FFFFFF":
        colors["text"] = str(text)[:7]
    accent = template.get("highlight_color")
    if (_luma(accent) or 0) >= 0.12 and str(accent).upper()[:7] not in ("#FFFFFF", str(colors.get("text", "")).upper()):
        colors["accent"] = str(accent)[:7]
    if not colors and not letters:
        return name
    path = _themes_dir()
    try:
        theme = json.loads((path / f"{name}.json").read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        theme = None
    if not isinstance(theme, dict):
        return name
    if letters:
        theme = {**theme, **letters, "fonts": {**(theme.get("fonts") or {}), **letters["fonts"]}}
    return {**theme, "name": f"{name}-task", "look": name, "colors": {**(theme.get("colors") or {}), **colors}}


def _themes_dir() -> Optional[Path]:
    """``themes/`` of the installed engine: next to ``src/`` in a checkout and in the built package."""
    for part in reversed(fx_env.fleece_command()):
        path = Path(part)
        try:
            real = path.resolve(strict=True)
        except OSError:
            continue
        for parent in list(real.parents)[:4]:
            if (parent / "themes" / "bold.json").is_file():
                return parent / "themes"
    return None


# ----------------------------------------------------------------------------- words and plans

def project_words(words: Sequence[Mapping[str, Any]], duration: float) -> list[dict[str, Any]]:
    """Fleece's word list: in order, inside the clip, never empty. ``id`` leads back to the caller's word."""
    out: list[dict[str, Any]] = []
    for index, word in enumerate(words):
        text = str(word.get("text") or "").strip()
        try:
            start, end = float(word["start"]), float(word["end"])
        except (KeyError, TypeError, ValueError):
            continue
        start, end = max(0.0, start), min(duration, max(end, start + 0.02))
        if not text or start >= duration - 0.02 or end <= start:
            continue
        out.append({"text": text, "start": round(start, 3), "end": round(end, 3), "index": index})
    out.sort(key=lambda word: (word["start"], word["end"]))
    return out


def _for_engine(words: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{"text": word["text"], "start": word["start"], "end": word["end"]} for word in words]


def _refs(value: Any) -> set[int]:
    if isinstance(value, str):
        return {int(number) for number in _WORD_REF.findall(value)}
    if isinstance(value, Mapping):
        return set().union(*(_refs(item) for item in value.values())) if value else set()
    return set()


def _timing_refs(scene: Mapping[str, Any]) -> set[int]:
    return _refs(scene.get("start")) | _refs(scene.get("end")) | _refs(scene.get("at") or {})


def _renumbered(value: Any, moved: Mapping[int, int]) -> Any:
    if isinstance(value, str):
        return _WORD_REF.sub(lambda match: f"@w{moved[int(match.group(1))]}", value)
    if isinstance(value, Mapping):
        return {key: _renumbered(item, moved) for key, item in value.items()}
    return value


HEADLINE = "hook@1"


def is_headline(scene: Mapping[str, Any]) -> bool:
    return str(scene.get("template") or "").startswith("hook")


KEY_MOST = 14           # letters of the marked word of a title


def silent_opening(headline: str) -> list[dict[str, Any]]:
    """The title of a clip in which nobody speaks: there is no word to wait for, so no model has to look at it."""
    words = headline.split()
    marked = next((i for i in range(len(words) - 1, 0, -1) if 2 < len(words[i].strip(".,;:!?")) <= KEY_MOST), None)
    if marked is None:
        return []
    parts = {"before": " ".join(words[:marked]), "key": words[marked].rstrip(".,;:"), "after": " ".join(words[marked + 1:])}
    return [{"id": "opening", "template": HEADLINE, "start": 0, "end": round(min(4.0, max(2.6, 1.0 + 0.3 * len(words))), 2),
             "region": "auto", "props": {name: part for name, part in parts.items() if part}, "at": {"key": "0.8s"},
             "evidence": {"kind": "given", "text": headline.strip()}}]


def pack_plan(project: Mapping[str, Any], words: Sequence[Mapping[str, Any]], spoken: Sequence[Mapping[str, Any]],
              headline: str, *, same_list: bool = True) -> dict[str, Any]:
    """What the sidecar keeps: the scenes, and where each word they point at is in the source."""
    captions = project.get("captions") if isinstance(project.get("captions"), Mapping) else {}

    def source_times(word: Mapping[str, Any]) -> tuple[Optional[float], Optional[float]]:
        if same_list:
            return _source_times(spoken[word["index"]]) if word["index"] < len(spoken) else (None, None)
        near = min(spoken, key=lambda said: abs(float(said["start"]) - word["start"]), default=None)
        close = near is not None and abs(float(near["start"]) - word["start"]) <= SAME_MOMENT_SECONDS
        return _source_times(near) if close else (None, None)

    return {
        "version": PLAN_VERSION,
        "headline": headline,
        "words": [[word["text"], *source_times(word)] for word in words],
        "scenes": list(project.get("scenes") or [])[:MAX_SCENES],
        # The first sentence is a better opening than the headline, which is then left out.
        **({"opens_with_speech": True} if project.get("opens_with_speech") else {}),
        "highlight": list(captions.get("highlight") or []),
        "replace": dict(captions.get("replace") or {}),
        "punches": [punch["at"] for punch in project.get("punches") or [] if isinstance(punch, Mapping) and _refs(punch.get("at"))],
        "emojis": dict(captions.get("emojis") or {}),
        "sounds": [dict(sound) for sound in _sounds_of(project) if _refs(sound.get("at"))],
        "pictures": [
            {key: picture[key] for key in _PICTURE_KEYS if key in picture}
            for picture in project.get("pictures") or [] if _refs(picture.get("start")) and _refs(picture.get("end"))
        ],
    }


# What is kept of a photo: where it is, not the file.
_PICTURE_KEYS = ("id", "start", "end", "url", "credit", "subject", "enter", "film", "original")


def _sounds_of(project: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    audio = project.get("audio")
    sounds = audio.get("sounds") if isinstance(audio, Mapping) else None
    return [sound for sound in sounds or [] if isinstance(sound, Mapping)]


def _moved_items(items: Any, moved: Mapping[int, int], keys: Sequence[str]) -> list[dict[str, Any]]:
    """The photos or sounds whose words are all still there, at their new places."""
    return [
        {**item, **{key: _renumbered(item[key], moved) for key in keys}}
        for item in items or []
        if isinstance(item, Mapping) and all(_refs(item.get(key)) and _refs(item.get(key)) <= moved.keys() for key in keys)
    ]


def _source_times(word: Mapping[str, Any]) -> tuple[Optional[float], Optional[float]]:
    try:
        return round(float(word["src_start"]), 3), round(float(word["src_end"]), 3)
    except (KeyError, TypeError, ValueError):
        return None, None


def readable_plan(stored: Any) -> Optional[dict[str, Any]]:
    """A stored plan this version can use, else None (it is then made again)."""
    if not isinstance(stored, Mapping) or stored.get("version") != PLAN_VERSION:
        return None
    words, scenes = stored.get("words"), stored.get("scenes")
    if not isinstance(words, list) or not isinstance(scenes, list):
        return None
    if not all(isinstance(word, (list, tuple)) and len(word) == 3 for word in words):
        return None
    if not all(isinstance(scene, Mapping) and scene.get("template") and scene.get("id") for scene in scenes):
        return None
    return dict(stored)


def merge_plans(plans: Sequence[Any]) -> Optional[dict[str, Any]]:
    """The plan of clips joined end to end. Only the first one's headline still opens the clip."""
    merged: Optional[dict[str, Any]] = None
    for part, plan in enumerate(readable_plan(raw) for raw in plans):
        if plan is None:
            continue
        shift = len(merged["words"]) if merged else 0
        moved = {index: index + shift for index in range(len(plan["words"]))}
        if merged is None:
            merged = {**plan, "words": [], "scenes": [], "highlight": [], "replace": {}, "punches": [], "headline": "",
                      "emojis": {}, "sounds": [], "pictures": []}
        if part == 0:
            merged["headline"] = plan.get("headline") or ""
        merged["words"] = [*merged["words"], *plan["words"]]
        for scene in plan["scenes"]:
            if (part > 0 and is_headline(scene)) or not _timing_refs(scene) <= moved.keys():
                continue
            merged["scenes"].append({
                **scene, "id": f"p{part}{scene['id']}",
                **{key: _renumbered(scene[key], moved) for key in ("start", "end", "at") if key in scene},
            })
        merged["highlight"] += [_renumbered(ref, moved) for ref in plan.get("highlight") or [] if _refs(ref) <= moved.keys()]
        merged["punches"] += [_renumbered(ref, moved) for ref in plan.get("punches") or [] if _refs(ref) <= moved.keys()]
        merged["emojis"].update({
            _renumbered(ref, moved): emoji for ref, emoji in (plan.get("emojis") or {}).items() if _refs(ref) <= moved.keys()
        })
        merged["sounds"] += _moved_items(plan.get("sounds"), moved, ("at",))
        merged["pictures"] += [
            {**picture, "id": f"p{part}{picture.get('id')}"} for picture in _moved_items(plan.get("pictures"), moved, ("start", "end"))
        ]
        merged["replace"].update({
            _renumbered(ref, moved): text for ref, text in (plan.get("replace") or {}).items() if _refs(ref) <= moved.keys()
        })
    return merged


def _moved_words(stored: Mapping[str, Any], shown: Sequence[Mapping[str, Any]],
                 spoken: Sequence[Mapping[str, Any]], *, same_list: bool) -> dict[int, int]:
    """Word of the stored plan → word of this cut, by when it is said in the source."""
    starts = [(_source_times(word)[0], index) for index, word in enumerate(spoken)]
    heard: dict[float, int] = {}
    to_spoken: dict[int, int] = {}
    for old, (_text, start, _end) in enumerate(stored["words"]):
        if not isinstance(start, (int, float)):
            continue
        same = [index for source, index in starts if source is not None and abs(source - start) <= SAME_WORD_SECONDS]
        if not same:
            continue
        # A clip that opens with its best line says those words twice: the second mention stays the second.
        time_said = heard.get(start, 0)
        heard[start] = time_said + 1
        closest = min(abs(starts[index][0] - start) for index in same)
        same = [index for index in same if abs(starts[index][0] - start) <= closest + 1e-6]
        to_spoken[old] = same[min(time_said, len(same) - 1)]
    if same_list:
        by_index = {word["index"]: position for position, word in enumerate(shown)}
        return {old: by_index[new] for old, new in to_spoken.items() if new in by_index}
    moved: dict[int, int] = {}
    for old, new in to_spoken.items():
        start = float(spoken[new]["start"])
        near = min(range(len(shown)), key=lambda i: abs(shown[i]["start"] - start), default=None)
        if near is not None and abs(shown[near]["start"] - start) <= SAME_MOMENT_SECONDS:
            moved[old] = near
    return moved


def unpack_plan(stored: Mapping[str, Any], shown: Sequence[Mapping[str, Any]], spoken: Sequence[Mapping[str, Any]],
                *, headline: str, same_list: bool) -> dict[str, Any]:
    """The stored scenes on this cut. A scene goes when a word it needs was cut, or when the captions under it were
    rewritten: it would then show what the user just corrected."""
    moved = _moved_words(stored, shown, spoken, same_list=same_list)
    said = {normalize_token(str(word.get("text") or "")) for word in shown} if not same_list else set()

    def still_said(refs: set[int]) -> bool:
        """Whether the captions still have the words, as they were when this was made for them."""
        if same_list or not refs:
            return True
        return {normalize_token(str(stored["words"][index][0])) for index in range(min(refs), max(refs) + 1)} - {""} <= said

    scenes: list[dict[str, Any]] = []
    opening_end = 0.0
    for scene in stored["scenes"]:
        opening = is_headline(scene)
        if opening and not headline:
            continue
        refs = _timing_refs(scene)
        whole = refs <= moved.keys()
        if opening:
            if not whole or not refs or min(shown[moved[ref]]["start"] for ref in refs) > OPENING_SECONDS:
                # The words it was timed to are gone or no longer come first, but a title opens every cut.
                opening_end = min(4.0, max(2.6, 1.0 + 0.3 * len(headline.split())))
                scenes.append({**scene, "start": 0, "end": round(opening_end, 2), "at": {"key": "0.8s"}})
            else:
                scenes.append(_placed(scene, moved))
            continue
        if not whole or not refs:
            continue
        if not still_said(refs):
            continue
        placed = _placed(scene, moved)
        if min(shown[moved[ref]]["start"] for ref in refs) < opening_end + 0.1:
            continue
        scenes.append(placed)
    return {
        "scenes": scenes,
        **({"opens_with_speech": True} if stored.get("opens_with_speech") else {}),
        "punches": [{"at": _renumbered(ref, moved)} for ref in stored.get("punches") or [] if _refs(ref) <= moved.keys()],
        "audio": {"sounds": _moved_items(stored.get("sounds"), moved, ("at",))},
        "pictures": _moved_items(
            [p for p in stored.get("pictures") or [] if isinstance(p, Mapping) and still_said(_refs(p.get("start")) | _refs(p.get("end")))],
            moved, ("start", "end")),
        "captions": {
            "emojis": {
                _renumbered(ref, moved): emoji for ref, emoji in (stored.get("emojis") or {}).items()
                if _refs(ref) <= moved.keys() and still_said(_refs(ref))
            },
            "highlight": [_renumbered(ref, moved) for ref in stored.get("highlight") or [] if _refs(ref) <= moved.keys()],
            # An edited caption is already spelled the way the user wants it.
            "replace": {
                _renumbered(ref, moved): text for ref, text in (stored.get("replace") or {}).items()
                if same_list and _refs(ref) <= moved.keys()
            },
        },
    }


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _without_bleeped(planned: Mapping[str, Any], words: Sequence[Mapping[str, Any]],
                     censored: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """No graphic and no corrected caption spells out a word that is bleeped in this render. A stored plan can: it may
    have been made while nothing was bleeped."""
    bleeped = {
        normalize_token(str(word.get("text") or "")) for word, shown in zip(words, censored)
        if word.get("text") != shown.get("text")
    } - {""}
    if not bleeped:
        return dict(planned)

    def spells(value: Any) -> bool:
        return any(normalize_token(token) in bleeped for text in _strings(value) for token in re.split(r"[\s/-]+", text))

    captions = planned.get("captions")
    if isinstance(captions, Mapping) and isinstance(captions.get("replace"), Mapping):
        captions = {**captions, "replace": {ref: text for ref, text in captions["replace"].items() if not spells(text)}}
    return {
        **planned,
        "captions": captions,
        "scenes": [
            scene for scene in planned.get("scenes") or []
            if not isinstance(scene, Mapping) or is_headline(scene) or not spells(scene.get("props"))
        ],
    }


def _placed(scene: Mapping[str, Any], moved: Mapping[int, int]) -> dict[str, Any]:
    return {**scene, **{key: _renumbered(scene[key], moved) for key in ("start", "end", "at") if key in scene}}


# ----------------------------------------------------------------------------- the engine's processes

def _engine_env(scratch: Path, **extra: str) -> dict[str, str]:
    env = {name: os.environ[name] for name in _PASSED_ENV if os.environ.get(name)}
    # Its temporary files go into the job's own folder, so nothing stays behind when it has to be killed.
    return {**env, "TMPDIR": str(scratch), **extra}


def _session_members(session: int) -> list[int]:
    """Every process of a session. The image starts the engine through tini, which gives it a process group of its own,
    so the group of the process we started is not all of it."""
    found = []
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not entry.isdigit():
            continue
        try:
            stat = Path("/proc", entry, "stat").read_text()
        except OSError:
            continue
        fields = stat[stat.rfind(")") + 2:].split()   # state, parent, group, session
        if len(fields) > 3 and int(fields[3]) == session and fields[0] != "Z":
            found.append(int(entry))
    return found


def _kill_session(process: subprocess.Popen) -> None:
    """The processes it started before the one that collects them; twice, for one that was just being started."""
    for _ in range(2):
        for pid in sorted(_session_members(process.pid), key=lambda pid: pid == process.pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _stop(process: subprocess.Popen) -> None:
    """Ask the engine to stop, which takes its Chrome and FFmpeg along, then make sure of it."""
    if process.poll() is None:
        try:
            process.send_signal(signal.SIGTERM)
            process.wait(STOP_GRACE_SECONDS)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
    _kill_session(process)
    process.wait()


def _run(stage: str, arguments: Sequence[str], *, scratch: Path, timeout: float, cancelled: Callable[[], bool],
         env: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """One ``fleece`` command. Returns its JSON answer; raises ``FleeceError`` for anything else."""
    command = [*fx_env.fleece_command(), *arguments, "--json"]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=scratch,
                                       env=_engine_env(scratch, **(env or {})), start_new_session=True)
        except OSError as exc:
            raise FleeceError(stage, f"cannot start: {type(exc).__name__}") from exc
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if cancelled():
                    raise FleeceError("cancelled", stage)
                if time.monotonic() > deadline:
                    raise FleeceError(stage, f"timeout after {timeout:.0f}s")
                time.sleep(POLL_SECONDS)
        finally:
            _stop(process)
        out.seek(0)
        err.seek(0, os.SEEK_END)
        err.seek(max(0, err.tell() - 2000))
        raw, noise = out.read(), err.read()
    try:
        answer = json.loads(raw)
    except ValueError:
        logger.debug("fleece %s said: %s", stage, noise.decode("utf-8", "replace"))
        raise FleeceError(stage, f"exit {process.returncode} without an answer") from None
    if process.returncode != 0 or not isinstance(answer, dict) or not answer.get("ok"):
        raise FleeceError(stage, f"exit {process.returncode}: {_codes(answer)}")
    return answer


def _codes(answer: Any) -> str:
    """The names of what went wrong. The messages quote the transcript, which has no place in a log."""
    problems = answer.get("problems") if isinstance(answer, dict) else None
    found = [problem for problem in problems or [] if isinstance(problem, dict)]
    # Of a crash, where it happened, and nothing it says.
    places = [f"at {at[0]}" for problem in found if problem.get("code") == "unexpected"
              if (at := re.findall(r"([\w.-]+\.(?:ts|js|mjs):\d+)", str(problem.get("message"))))]
    return ", ".join([*sorted({str(problem.get("code")) for problem in found}), *places])[:200] or "unknown"


# ----------------------------------------------------------------------------- the layer

_slots_lock = threading.Lock()
_slots_taken = 0


@contextmanager
def _render_slot(cancelled: Callable[[], bool]) -> Iterator[None]:
    """One of the ``FLEECE_MAX_RENDERS`` places in this process. A worker renders many clips at once, each layer takes
    about 1.5 GB, and it is short next to the base: waiting costs little, and running out of memory costs every job."""
    global _slots_taken
    deadline = time.monotonic() + fx_env.fleece_render_timeout()
    while True:
        with _slots_lock:
            if _slots_taken < fx_env.fleece_max_renders():
                _slots_taken += 1
                break
        if cancelled():
            raise FleeceError("cancelled", "wait")
        if time.monotonic() > deadline:
            raise FleeceError("render", "no free place")
        time.sleep(POLL_SECONDS)
    try:
        yield
    finally:
        with _slots_lock:
            _slots_taken -= 1


def _base_project(job: FleeceJob, footage: Path, words: Sequence[Mapping[str, Any]], layout: str,
                  length: Optional[float] = None) -> dict[str, Any]:
    width, height = job.size
    return {
        "fleece": 1,
        "size": {"width": width, "height": height},
        "theme": job.look.theme,
        "sources": {"main": {"path": str(footage), "words": _for_engine(words)}},
        "clips": [{"from": 0, "to": round(length or job.duration, 3), "layout": layout}],
        "audio": {"sfx": job.look.sfx},
    }


def _write(path: Path, value: Any) -> Path:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


# Thinking counts as answer. A minute of quick talk took up to 9,000 tokens, which is where the limit used to be.
PLAN_MAX_TOKENS = 20_000


def _model_trouble(message: str) -> str:
    """Why the model gave no plan, in a word: its message may quote the transcript, which has no place in a log."""
    status = re.search(r"answered (\d{3})", message)
    if status:
        return f"http {status.group(1)}"
    known = {"ran out of tokens": "out of tokens", "refused": "refused", "empty answer": "empty answer",
             "not JSON": "not json", "timeout": "timeout", "could not be reached": "unreachable"}
    return next((short for part, short in known.items() if part in message), "unknown")


def _model_options() -> list[str]:
    return ["--model", fx_env.fleece_plan_model(), "--model-url", vision.OPENAI, "--effort", fx_env.fleece_plan_effort(), "--max-tokens", str(PLAN_MAX_TOKENS),
            "--model-timeout", "150"]


def _cost(answer: Mapping[str, Any]) -> Optional[float]:
    usage = answer.get("usage") or {}
    if isinstance(usage.get("costUsd"), (int, float)):
        return float(usage["costUsd"])
    return vision.dollars(fx_env.fleece_plan_model(), usage.get("inputTokens") or 0, usage.get("outputTokens") or 0) if usage else None


def _plan(job: FleeceJob, footage: Path, words: list[dict[str, Any]], root: Path, work: Path,
          cancelled: Callable[[], bool]) -> tuple[dict[str, Any], Optional[float]]:
    """Ask the model for the scenes, on the stitched footage: what the crop shows is not its business."""
    out = work / "planned.json"
    look = job.look
    shown, own, asked = _beside(job, footage, words, work, cancelled)
    own = own if shown else _own_moments(job, work, cancelled) if look.pictures else []
    wanted = look.pictures and bool(own or fx_env.picture_libraries())
    extras = [*(["--pictures", *(["--still"] if job.still else [])] if wanted else []), *(["--emojis"] if look.emojis and look.captions else []),
              *(["--sounds"] if look.sfx else []),
              *(["--recording", str(_write(work / "recording.json", [str(path) for _, path in own]))] if own and not shown else []),
              *(["--beside", str(_write(work / "beside.json", shown))] if shown else [])]
    if cancelled():
        raise FleeceError("cancelled", "plan")
    answer = _run(
        "plan",
        ["plan", str(_write(work / "ask.json", _base_project(job, footage, words, "fit"))), "-o", str(out),
         *_model_options(), *extras, f"--headline={job.headline}", *([f"--style={look.feel}"] if look.feel else []),
         "--media-root", str(root)],
        scratch=work, timeout=fx_env.fleece_plan_timeout(), cancelled=cancelled, env=model_env(),
    )
    failed = next((p for p in answer.get("problems") or [] if isinstance(p, dict) and p.get("code") == "model-failed"), None)
    if failed is not None:
        raise FleeceError("plan", f"model-failed ({_model_trouble(str(failed.get('message') or ''))})")
    try:
        project = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FleeceError("plan", f"unreadable plan: {type(exc).__name__}") from exc
    if answer.get("opensWithSpeech"):
        project["opens_with_speech"] = True
    cost = _cost(answer)
    cost = cost if asked is None else (cost or 0.0) + asked
    wishes = [wish for wish in answer.get("pictures") or [] if isinstance(wish, dict) and wish.get("id")]
    if shown:
        wishes = [{**wish, "chosen": True} for wish in wishes]
    if isinstance(seen := answer.get("footage"), dict):
        logger.info("fleece_footage kind=%s asked=%s kept=%d moments=%d", str(seen.get("kind"))[:20], seen.get("asked"), len(wishes), len(own))
    try:
        project["pictures"], picked = _photos(job, wishes, own, work, cancelled)
        cost = cost if picked is None else (cost or 0.0) + picked
    except FleeceError as exc:
        # The clip is good without them.
        if exc.stage == "cancelled":
            raise
        logger.warning("fleece_pictures_failed error=%s", str(exc)[:200])
        project["pictures"] = []
    return project, cost


def _beside(job: FleeceJob, footage: Path, words: Sequence[Mapping[str, Any]], work: Path,
            cancelled: Callable[[], bool]) -> tuple[list[dict[str, Any]], list[tuple[float, Path]], Optional[float]]:
    """Moments that lie over a view which goes on while the voice is somewhere else (``media.tour``), and where they are."""
    recorded = job.recording
    if recorded is None or not job.look.pictures or job.still or not fx_env.aim_enabled():
        return [], [], None
    try:
        shown, looks, cost = tour.beside(
            footage, words, lambda: recording.elsewhere(recorded.path, recorded.used, cancelled, closely=True),
            lambda at: None if cancelled() else recording.still(recorded.path, at, recorded.used), model_key(), fx_env.story_model())
    except Exception as exc:  # noqa: BLE001 - an extra never costs the graphics
        logger.warning("fleece_tour_failed error=%s", type(exc).__name__)
        return [], [], None
    return shown, _saved(looks, work / "tour") if shown else [], cost


def _own_moments(job: FleeceJob, work: Path, cancelled: Callable[[], bool]) -> list[tuple[float, Path]]:
    """Other moments of the recording: ``(second of the file, small picture)``. None is a good answer, too."""
    if job.recording is None:
        return []
    try:
        looks = recording.elsewhere(job.recording.path, job.recording.used, cancelled)
    except Exception as exc:  # noqa: BLE001 - an extra never costs the graphics
        logger.warning("fleece_recording_failed error=%s", type(exc).__name__)
        return []
    return _saved(looks, work / "recording")


def _saved(looks: Sequence[recording.Look], folder: Path) -> list[tuple[float, Path]]:
    folder.mkdir()
    out = []
    for index, look in enumerate(looks):
        path = folder / f"{index + 1}.jpg"
        path.write_bytes(look.jpeg)
        out.append((look.at, path))
    return out


# The model chooses among so many of the moments it named itself.
OWN_CHOICES = 3


def _photos(job: FleeceJob, wishes: Sequence[Mapping[str, Any]], own: Sequence[tuple[float, Path]], work: Path,
            cancelled: Callable[[], bool]) -> tuple[list[dict[str, Any]], Optional[float]]:
    """Look for the pictures the plan asks for, and have the model pick the right ones. Where they are, not the files."""
    def free(wish: Mapping[str, Any]) -> bool:
        return not any(float(wish["from"]) < end and float(wish["to"]) > start for start, end in job.covered)

    folder = work / "found"
    folder.mkdir()
    wishes = [wish for wish in wishes if free(wish)]
    found = pictures.find(wishes, folder, cancelled)
    if cancelled():
        raise FleeceError("cancelled", "pictures")
    choices: dict[str, list[tuple[dict[str, Any], Path, str]]] = {}
    for wish in wishes:
        # The user's own footage first: it is of the very thing, and it is theirs.
        named = [int(n) - 1 for n in wish.get("moments") or [] if isinstance(n, int) and 0 < n <= len(own)][:OWN_CHOICES]
        mine = [({"original": round(float(job.recording.to_original(own[i][0])), 3), "film": own[i][0]}, own[i][1],
                 f"another moment of this very video ({i + 1})") for i in named] if job.recording else []
        theirs = [({"url": photo.url, "credit": photo.credit, **({"film": photo.at} if photo.film else {})}, path, photo.title)
                  for photo, path in found.get(wish["id"], [])]
        if mine or theirs:
            choices[str(wish["id"])] = [*mine, *theirs]
    if not choices:
        logger.info("fleece_pictures wished=%d found=0 picked=0", len(wishes))
        return [], None
    asked = [
        {"id": wish["id"], "shows": wish["shows"], "named": bool(wish.get("named")), "said": wish.get("said") or "", **({"chosen": True} if wish.get("chosen") else {}),
         "found": [{"path": str(path), "title": title, "film": "film" in what} for what, path, title in choices[wish["id"]]]}
        for wish in wishes if wish["id"] in choices
    ]
    answer = _run("pick", ["pick", str(_write(work / "found.json", asked)), *(["--still"] if job.still else []), *_model_options()], scratch=work,
                  timeout=fx_env.fleece_plan_timeout(), cancelled=cancelled, env=model_env())
    picked = {str(choice.get("id")): choice for choice in answer.get("picked") or [] if isinstance(choice, dict)}
    logger.info("fleece_pictures wished=%d found=%d picked=%d left=%s", len(wishes), len(choices), len(picked),
                [str(wish["shows"])[:60] for wish in wishes if wish["id"] not in picked])
    out: list[dict[str, Any]] = []
    for wish in wishes:
        choice = picked.get(wish["id"])
        if choice is None:
            continue
        what = choices[wish["id"]][int(choice["index"])][0]
        out.append({
            "id": wish["id"], "start": wish["start"], "end": wish["end"], **what, "subject": choice["subject"],
            # Editors cut. In the loudest clips a picture now and then flies in, never one after the other.
            "enter": "slide" if job.look.energy == "max" and len(out) % 3 == 0 else "cut",
        })
    return out, _cost(answer)


def _media(job: FleeceJob, chosen: Sequence[Mapping[str, Any]], work: Path) -> list[dict[str, Any]]:
    """The engine's items for the pictures that could be fetched."""
    wanted: list[tuple[Mapping[str, Any], Path, Optional[float]]] = []
    ready: dict[int, bool] = {}
    for index, picture in enumerate(chosen[:MAX_SCENES]):
        film = picture.get("film")
        is_film = isinstance(film, (int, float))
        path = work / f"photo{index}.{'mp4' if is_film else 'jpg'}"
        wanted.append((picture, path, float(film) if is_film else None))
        if isinstance(picture.get("original"), (int, float)):
            # A moment of the recording. Another job may have a different part of it on its disk.
            subject = picture.get("subject") or {}
            ready[index] = any(
                _own_film(job, float(picture["original"]) + later, path)
                and not _empty(path, subject, frames=(samples := _sample_film_frames(path)))
                and not _slices_writing(path, subject, frames=samples)
                for later in ELSEWHERE_IN_IT
            )
    fetched = [i for i in range(len(wanted)) if i not in ready]
    saved = pictures.fetch_all([(str(wanted[i][0].get("url")), wanted[i][1], wanted[i][2]) for i in fetched]) if fetched else []
    ready.update((i, ok and not (wanted[i][2] is not None and pictures.subtitled(wanted[i][1]))) for i, ok in zip(fetched, saved))
    return [
        {**{key: picture[key] for key in ("id", "start", "end", "subject", "enter") if picture.get(key)}, "path": str(path),
         "fit": "auto", **({"push": PICTURE_PUSH} if film is None else {}),
         **({"credit": picture["credit"]} if picture.get("credit") else {})}
        for index, (picture, path, film) in enumerate(wanted) if ready.get(index)
    ]


# Seconds from the moment that was chosen. A camera that walks on may show a bare wall a second later.
ELSEWHERE_IN_IT = (0.0, -2.0, 2.0)
EMPTY_LOOKS = (0.2, 0.5, 0.8)
EMPTY_LEVELS = 11.0


def _sample_film_frames(film: Path) -> list[np.ndarray]:
    """Frames of ``film`` at ``EMPTY_LOOKS``, decoded once for both ``_empty`` and ``_slices_writing``."""
    import cv2

    video = cv2.VideoCapture(str(film))
    try:
        count, frames = int(video.get(cv2.CAP_PROP_FRAME_COUNT)), []
        for share in EMPTY_LOOKS:
            video.set(cv2.CAP_PROP_POS_FRAMES, int(count * share))
            ok, frame = video.read()
            if ok:
                frames.append(frame)
        return frames
    finally:
        video.release()


def _empty(film: Path, subject: Mapping[str, Any], *, frames: Optional[Sequence[np.ndarray]] = None) -> bool:
    """Whether the upright part around ``subject`` shows next to nothing most of the time: a wall, a door, a blur."""
    import cv2

    sampled = _sample_film_frames(film) if frames is None else frames
    seen = []
    for frame in sampled:
        height, width = frame.shape[:2]
        crop = min(width, round(height * 9 / 16))
        left = int(min(max((subject.get("x", 0.25) + subject.get("w", 0.5) / 2) * width - crop / 2, 0), width - crop))
        small = cv2.resize(cv2.cvtColor(frame[:, left:left + crop], cv2.COLOR_BGR2GRAY), (36, 64), interpolation=cv2.INTER_AREA)
        seen.append(float(small.std()) < EMPTY_LEVELS)
    return sum(seen) * 2 > len(seen)


SLICED_LINES = 2          # of writing that the edge of the crop goes through ...
SLICED_HEADLINE = 0.45    # ... or one, as wide as this: a news channel's headline, a chart with its notes
SLICED_REACH = 0.02       # of the width that a line goes on beyond the edge
SLICED_SHAPE = 0.85       # width by height of the widest cut-out a picture is shown in


def _slices_writing(film: Path, subject: Mapping[str, Any], *, frames: Optional[Sequence[np.ndarray]] = None) -> bool:
    """Whether the part around ``subject`` cuts through a page, a chart or a headline: half of its words tell nothing."""
    import cv2

    from .caption_paint import detect_text_in_frame, join_pieces

    sampled = _sample_film_frames(film) if frames is None else frames
    seen = []
    for frame in sampled:
        height, width = frame.shape[:2]
        crop = min(1.0, height * SLICED_SHAPE / width)
        left = min(max(subject.get("x", 0.25) + subject.get("w", 0.5) / 2 - crop / 2, 0.0), 1 - crop)
        small = cv2.resize(frame, (640, round(640 * height / width)), interpolation=cv2.INTER_AREA)
        cut = [x1 - x0 for x0, _, x1, _ in (line[:4] for line in join_pieces(detect_text_in_frame(small), width / height))
               if any(x0 < edge - SLICED_REACH and x1 > edge + SLICED_REACH for edge in (left, left + crop) if 0 < edge < 1)]
        seen.append(len(cut) >= SLICED_LINES or max(cut, default=0.0) >= SLICED_HEADLINE)
    return sum(seen) * 2 > len(seen)


def _own_film(job: FleeceJob, original: float, path: Path) -> bool:
    if job.recording is None:
        return False
    try:
        at = job.recording.to_local(original)
        if at is None:
            return False
        start = recording.steady_start(job.recording.path, at, OWN_FILM_SECONDS)
        return pictures.cut_film(job.recording.path, path, start, OWN_FILM_SECONDS + 0.2,
                                 pictures.without_bars(job.recording.path, start, OWN_FILM_SECONDS))
    except Exception as exc:  # noqa: BLE001 - an extra never costs the graphics
        logger.warning("fleece_recording_failed error=%s", type(exc).__name__)
        return False


def _faces(work: Path, base: Path, root: Path, band: Optional[tuple[float, float]],
           cancelled: Callable[[], bool]) -> dict[str, Any]:
    """Shots and faces of the finished base. Text burned into the footage counts as a face: nothing may cover it."""
    answer = _run("analyze", ["analyze", str(base), "--dir", str(work)], scratch=work,
                  timeout=ANALYZE_TIMEOUT_SECONDS, cancelled=cancelled)
    try:
        found = {key: json.loads(Path(answer["files"][key]).read_text(encoding="utf-8")) for key in ("shots", "faces")}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FleeceError("analyze", f"unreadable answer: {type(exc).__name__}") from exc
    if band is not None:
        top, bottom = max(0.0, band[0]), min(1.0, band[1])
        if bottom > top:
            box = {"x": 0.03, "y": round(top, 4), "w": 0.94, "h": round(bottom - top, 4), "id": "source-text"}
            found["faces"] = [{**sample, "faces": [*sample.get("faces", []), box]} for sample in found["faces"]]
    return found


WRITING_LOOKS = 40
WRITING_WIDTH = 480
WRITING_LINES = 60      # in one look
BUSY_STRIPS, BUSY_CELL, BUSY_EDGE = 32, 8, 12.0      # strips of the picture, pixels, levels of brightness
BUSY_USUAL = 0.35       # of a strip: any picture of the world has that much in it
MIN_GOP_SKIP_SECONDS = 0.6       # shorter skipped GOP tails cost more to reopen than to decode through
MAX_DECODE_SEGMENTS = 32         # upper bound on input handles in one multi-seek ffmpeg invocation
SUBJECT_WIDTH = 360
SUBJECT_JPEG_QUALITY = 85
_MP4_INDEX_SUFFIXES = frozenset({".mp4", ".m4v", ".mov"})


def _mp4_cfr_index(path: Path) -> Optional[tuple[list[int], int, float]]:
    """Sync-sample indices, total frame count, and FPS of a standard CFR MP4 video track, or None."""
    if path.suffix.lower() not in _MP4_INDEX_SUFFIXES:
        return None
    try:
        file_size = path.stat().st_size
        if file_size < 32:
            return None
        with path.open("rb") as fh:
            pos = 0
            moov = None
            while pos + 8 <= file_size:
                fh.seek(pos)
                header = fh.read(8)
                if len(header) < 8:
                    break
                size, box_type = struct.unpack(">I4s", header)
                header_len = 8
                if size == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        break
                    size = struct.unpack(">Q", ext)[0]
                    header_len = 16
                elif size == 0:
                    size = file_size - pos
                if size < header_len or pos + size > file_size:
                    break
                if box_type == b"moov":
                    if size - header_len > 32 * 1024 * 1024:
                        return None
                    moov = fh.read(size - header_len)
                    break
                pos += size
    except (OSError, struct.error):
        return None
    if not moov:
        return None

    def iter_boxes(start: int = 0, end: int = len(moov)) -> Iterator[tuple[bytes, int, int]]:
        cursor = start
        while cursor + 8 <= end:
            sz, btype = struct.unpack(">I4s", moov[cursor:cursor + 8])
            hlen = 8
            if sz == 1:
                if cursor + 16 > end:
                    break
                sz = struct.unpack(">Q", moov[cursor + 8:cursor + 16])[0]
                hlen = 16
            elif sz == 0:
                sz = end - cursor
            if sz < hlen or cursor + sz > end:
                break
            yield btype, cursor + hlen, cursor + sz
            cursor += sz

    for btype, _, _ in iter_boxes():
        if btype == b"mvex":
            return None

    for btype, ts, te in iter_boxes():
        if btype != b"trak":
            continue
        mdia = edts = None
        for b, s, e in iter_boxes(ts, te):
            if b == b"mdia":
                mdia = (s, e)
            elif b == b"edts":
                edts = (s, e)
        if not mdia:
            continue
        is_video, timescale, minf = False, 0, None
        for b, s, e in iter_boxes(mdia[0], mdia[1]):
            if b == b"hdlr" and e - s >= 12 and moov[s + 8:s + 12] == b"vide":
                is_video = True
            elif b == b"mdhd" and e - s >= 20:
                ver = moov[s]
                if ver == 0:
                    timescale = struct.unpack(">I", moov[s + 12:s + 16])[0]
                elif ver == 1 and e - s >= 28:
                    timescale = struct.unpack(">I", moov[s + 20:s + 24])[0]
            elif b == b"minf":
                minf = (s, e)
        if not is_video or timescale <= 0 or not minf:
            continue
        if edts:
            for b, s, e in iter_boxes(edts[0], edts[1]):
                if b == b"elst" and e - s >= 8:
                    ver = moov[s]
                    cnt = struct.unpack(">I", moov[s + 4:s + 8])[0]
                    if cnt != 1:
                        return None
                    if ver == 0 and e - s >= 20:
                        _, media_time = struct.unpack(">Ii", moov[s + 8:s + 16])
                    elif ver == 1 and e - s >= 28:
                        _, media_time = struct.unpack(">Qq", moov[s + 8:s + 24])
                    else:
                        return None
                    if media_time < 0 or media_time > timescale * 0.15:
                        return None
        stbl = next(((s, e) for b, s, e in iter_boxes(minf[0], minf[1]) if b == b"stbl"), None)
        if not stbl:
            continue
        stts = stss = None
        for b, s, e in iter_boxes(stbl[0], stbl[1]):
            if b == b"stts" and e - s >= 8:
                cnt = struct.unpack(">I", moov[s + 4:s + 8])[0]
                if s + 8 + cnt * 8 <= e:
                    stts = struct.unpack(f">{cnt * 2}I", moov[s + 8:s + 8 + cnt * 8])
            elif b == b"stss" and e - s >= 8:
                cnt = struct.unpack(">I", moov[s + 4:s + 8])[0]
                if s + 8 + cnt * 4 <= e:
                    stss = struct.unpack(f">{cnt}I", moov[s + 8:s + 8 + cnt * 4])
        if not stts:
            return None
        pairs = [(stts[i], stts[i + 1]) for i in range(0, len(stts), 2) if stts[i] > 0]
        if not pairs:
            return None
        total = sum(cnt for cnt, _ in pairs)
        main_delta = max(pairs, key=lambda pair: pair[0])[1]
        if main_delta <= 0 or sum(cnt for cnt, delta in pairs if delta != main_delta) > 2:
            return None
        fps = timescale / main_delta
        kfs = list(range(total)) if stss is None else [sample - 1 for sample in stss if 1 <= sample <= total]
        return (kfs, total, fps) if kfs else None
    return None


def _decode_multi_seeks(
    base: Path,
    times: Sequence[float],
    width: int,
    height: int,
    *,
    accurate: bool = True,
    scale_flags: str = "fast_bilinear",
) -> Optional[list[np.ndarray]]:
    """Decode one frame at each timestamp in ``times`` in a single ffmpeg process, or None on mismatch."""
    if not times:
        return []
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    filters: list[str] = []
    for index, ts in enumerate(times):
        seek = (
            ["-threads", "1", "-flags2", "fast", "-skip_loop_filter", "all", "-ss", f"{max(0.0, ts):.4f}"]
            if accurate
            else ["-threads", "1", "-noaccurate_seek", "-ss", f"{max(0.0, ts):.4f}"]
        )
        cmd += [*seek, "-i", str(base)]
        filters.append(f"[{index}:v:0]trim=end_frame=1,setpts=PTS-STARTPTS,scale={width}:{height}:flags={scale_flags}[v{index}]")
    if len(times) == 1:
        graph, pad = filters[0], "[v0]"
    else:
        concat = "".join(f"[v{i}]" for i in range(len(times))) + f"concat=n={len(times)}:v=1:a=0[out]"
        graph, pad = ";".join(filters) + ";" + concat, "[out]"
    cmd += ["-an", "-sn", "-filter_complex_threads", "1", "-filter_complex", graph,
            "-map", pad, "-fps_mode", "passthrough", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=120, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    size = width * height * 3
    if len(raw) != len(times) * size:
        return None
    return [np.frombuffer(raw, np.uint8, size, i * size).reshape(height, width, 3) for i in range(len(times))]


def _decode_frames_at(
    base: Path,
    times: Sequence[float],
    width: int,
    height: int,
    *,
    scale_flags: str = "fast_bilinear",
) -> Optional[list[np.ndarray]]:
    """Decode exact frames at ``times`` from a CFR MP4 in one GOP-pruned ffmpeg call, or None to fall back."""
    if not times:
        return []
    index = _mp4_cfr_index(base)
    if index is None:
        return None
    kfs, total, fps = index
    target_ns = [max(0, min(total - 1, int(round(max(0.0, ts) * fps)))) for ts in times]
    unique_ns = sorted(set(target_ns))
    gop_targets: dict[int, list[int]] = {}
    for n in unique_ns:
        gop = max(0, bisect.bisect_right(kfs, n) - 1)
        gop_targets.setdefault(gop, []).append(n)
    min_skip = int(round(MIN_GOP_SKIP_SECONDS * fps))
    segments: list[tuple[int, list[int]]] = []
    for gop in sorted(gop_targets):
        ns = gop_targets[gop]
        if segments and kfs[gop] - segments[-1][1][-1] < min_skip:
            segments[-1][1].extend(ns)
        else:
            segments.append((kfs[gop], list(ns)))
    while len(segments) > MAX_DECODE_SEGMENTS:
        merge_at = min(range(len(segments) - 1), key=lambda i: segments[i + 1][0] - segments[i][1][-1])
        segments[merge_at][1].extend(segments[merge_at + 1][1])
        del segments[merge_at + 1]

    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    filters: list[str] = []
    for si, (_kf, ns) in enumerate(segments):
        n0 = ns[0]
        ss_t = max(0.0, (n0 - 0.25) / fps)
        t_dur = (ns[-1] - n0 + 2.5) / fps
        cmd += ["-threads", "1", "-flags2", "fast", "-skip_loop_filter", "all",
                "-ss", f"{ss_t:.6f}", "-t", f"{t_dur:.6f}", "-i", str(base)]
        if len(ns) == 1:
            filters.append(f"[{si}:v:0]trim=end_frame=1,setpts=PTS-STARTPTS,scale={width}:{height}:flags={scale_flags}[v{si}]")
        else:
            expr = "+".join(f"eq(n\\,{n - n0})" for n in ns)
            filters.append(f"[{si}:v:0]select='{expr}',setpts=PTS-STARTPTS,scale={width}:{height}:flags={scale_flags}[v{si}]")
    if len(segments) == 1:
        graph, pad = filters[0], "[v0]"
    else:
        concat = "".join(f"[v{i}]" for i in range(len(segments))) + f"concat=n={len(segments)}:v=1:a=0[out]"
        graph, pad = ";".join(filters) + ";" + concat, "[out]"
    cmd += ["-an", "-sn", "-filter_complex_threads", "1", "-filter_complex", graph,
            "-map", pad, "-fps_mode", "passthrough", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=120, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    size = width * height * 3
    if len(raw) != len(unique_ns) * size:
        return None
    by_n = {n: np.frombuffer(raw, np.uint8, size, i * size).reshape(height, width, 3) for i, n in enumerate(unique_ns)}
    return [by_n[n] for n in target_ns]


def _busy(frame: Any) -> list[float]:
    """How much there is to see in every strip of a picture, from the top: 0 for a plain wall or a blurred copy, 1 for keys,
    buttons and other things that are detail all over."""
    tall, wide = frame.shape[0] // BUSY_CELL, frame.shape[1] // BUSY_CELL
    col_a, col_b = wide // 8, wide - wide // 8          # where captions stand
    if tall <= 0 or col_b <= col_a:
        return [0.0] * BUSY_STRIPS
    grey = frame[:tall * BUSY_CELL, col_a * BUSY_CELL:col_b * BUSY_CELL].mean(axis=2, dtype=np.float32)
    cells = grey.reshape(tall, BUSY_CELL, col_b - col_a, BUSY_CELL)
    detailed = cells.var(axis=(1, 3)) > (BUSY_EDGE * BUSY_EDGE)
    edges = np.linspace(0, tall, BUSY_STRIPS + 1).round().astype(int)
    rows = [detailed[a:b] for a, b in zip(edges, edges[1:])]
    return [round(max(0.0, float(row.mean()) - BUSY_USUAL) / (1 - BUSY_USUAL), 2) if row.size else 0.0 for row in rows]


COLOUR_LOOKS, COLOUR_WIDTH = 8, 160
COLOUR_LEAST = 8.0         # levels between a picture's colours: a black-and-white film has next to none, tinted or not
COLOUR_GREYS = 0.4         # of the picture is neither black nor white, as in a film and unlike a page of text


def _is_colourless_frames(frames: np.ndarray) -> bool:
    if not len(frames):
        return False
    pixels = frames.reshape(len(frames), -1, 3).astype(np.int16)
    # Red less green and blue less green: the same everywhere in a tinted film.
    apart = np.stack([pixels[..., 2] - pixels[..., 1], pixels[..., 0] - pixels[..., 1]], axis=-1)
    colour = (np.percentile(apart, 97, axis=1) - np.percentile(apart, 3, axis=1)).max(axis=1)
    grey_sum = pixels.sum(axis=2)
    return bool(np.percentile(colour, 80) < COLOUR_LEAST and ((grey_sum > 105) & (grey_sum < 645)).mean() >= COLOUR_GREYS)


def _colourless(base: Path, duration: float) -> bool:
    """Whether the footage is a black-and-white film. A photo of today in the middle of it, in colour or not, looks like a mistake."""
    try:
        width, height = ffprobe_video_size(base)
        tall = max(2, int(COLOUR_WIDTH * height / width / 2) * 2)
        sampled: Optional[list[np.ndarray]] = None
        if (index := _mp4_cfr_index(base)) is not None:
            kfs, _, fps = index
            inside = [kf / fps for kf in kfs if kf / fps < duration - 0.05]
            if len(inside) >= COLOUR_LOOKS:
                nudge = min(0.01, 0.25 / max(fps, 1.0))
                picks = [inside[int((i + 0.5) * len(inside) / COLOUR_LOOKS)] + nudge for i in range(COLOUR_LOOKS)]
                sampled = _decode_multi_seeks(base, picks, COLOUR_WIDTH, tall, accurate=False)
        if not sampled and duration > 4.0:
            span = max(duration, 1.0)
            picks = [(i + 0.5) * span / COLOUR_LOOKS for i in range(COLOUR_LOOKS)]
            sampled = _decode_multi_seeks(base, picks, COLOUR_WIDTH, tall, accurate=True)
        if sampled:
            return _is_colourless_frames(np.stack(sampled))
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-flags2", "fast", "-skip_loop_filter", "all",
             "-i", str(base), "-an", "-sn", "-vf",
             f"fps={COLOUR_LOOKS / max(duration, 1.0):.6f},scale={COLOUR_WIDTH}:{tall}:flags=fast_bilinear",
             "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
            capture_output=True, timeout=120, check=True).stdout
    except Exception as exc:  # noqa: BLE001 - the pictures then keep their colours
        logger.warning("fleece_colour_failed error=%s", type(exc).__name__)
        return False
    size = COLOUR_WIDTH * tall * 3
    frames = np.frombuffer(raw, np.uint8)[:len(raw) // size * size].reshape(-1, COLOUR_WIDTH * tall, 3)
    return _is_colourless_frames(frames)


def _writing_times(duration: float) -> tuple[float, list[float]]:
    step = max(1.0, duration / WRITING_LOOKS)
    if duration <= 0:
        return step, []
    start = min(step / 2, duration / 2)
    times = [start + i * step for i in range(WRITING_LOOKS) if start + i * step < duration - 1e-4]
    return step, times or [start]


def _writing_detect(frame: np.ndarray, aspect: float) -> list[tuple[float, float, float, float]]:
    """Detect text lines directly at ``frame``'s native width (rounded to 32) without upscaling to 736w."""
    import cv2

    from .caption_paint import detect_text, join_pieces

    height, width = frame.shape[:2]
    det_w = max(32, int(round(width / 32)) * 32)
    det_h = max(32, int(round(height * det_w / width / 32)) * 32)
    if width == det_w and height == det_h:
        resized = frame
    else:
        interp = cv2.INTER_LINEAR if det_w > width or det_h > height else cv2.INTER_AREA
        resized = cv2.resize(frame, (det_w, det_h), interpolation=interp)
    return join_pieces(detect_text(resized), aspect)


def _writing(
    base: Path,
    duration: float,
    *,
    frames: Optional[Sequence[np.ndarray]] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Lines of writing in the finished base and when they are there, and how busy its strips are. Empty when that cannot be told."""
    from .screen_text import DEDUP_MAX_DIFF, dedup_thumb, same_picture

    step, times = _writing_times(duration)
    try:
        if frames is None:
            width, height = ffprobe_video_size(base)
            tall = max(2, int(WRITING_WIDTH * height / width / 2) * 2)
            decoded = _decode_frames_at(base, times, WRITING_WIDTH, tall)
            if decoded is not None:
                frames = decoded
            else:
                raw = subprocess.run(
                    ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-flags2", "fast", "-skip_loop_filter", "all",
                     "-ss", f"{min(step / 2, duration / 2):.3f}", "-i", str(base), "-an", "-sn",
                     "-vf", f"fps={1 / step:.6f}:round=down:start_time=0,scale={WRITING_WIDTH}:{tall}:flags=fast_bilinear",
                     "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
                    capture_output=True, timeout=120, check=True).stdout
                size = WRITING_WIDTH * tall * 3
                frames = [np.frombuffer(raw, np.uint8, size, at).reshape(tall, WRITING_WIDTH, 3) for at in range(0, len(raw) - size + 1, size)]
        if not frames:
            return [], []
        tall, wide = frames[0].shape[:2]
        aspect = wide / tall
        # Deduplicate repeated or held frames (slides, covers, frozen screens) before running OCR.
        unique: list[tuple[int, Optional[np.ndarray], Optional[np.ndarray]]] = []
        first_of: list[int] = []
        for idx, frame in enumerate(frames):
            thumb = dedup_thumb(frame)
            tiny = thumb[::8, ::8] if thumb is not None else None
            match = None
            if thumb is not None and tiny is not None:
                for u_idx, u_thumb, u_tiny in reversed(unique):
                    if u_tiny is not None and int(np.abs(tiny - u_tiny).max()) < DEDUP_MAX_DIFF and same_picture(thumb, u_thumb):
                        match = u_idx
                        break
            if match is not None:
                first_of.append(match)
            else:
                unique.append((idx, thumb, tiny))
                first_of.append(idx)
        todo = [u_idx for u_idx, _, _ in unique]
        if len(todo) == 1:
            detected = {todo[0]: _writing_detect(frames[todo[0]], aspect)}
        else:
            with ContextPool(max_workers=2) as pool:
                detected = dict(zip(todo, pool.map(lambda idx: _writing_detect(frames[idx], aspect), todo)))
        busy_by = {idx: _busy(frames[idx]) for idx in todo}
    except Exception as exc:  # noqa: BLE001 - the captions then stand where they usually do
        logger.warning("fleece_writing_failed error=%s", type(exc).__name__)
        return [], []
    busy = [{"start": round(i * step, 3), "end": round((i + 1) * step, 3), "strips": busy_by[first]} for i, first in enumerate(first_of)]
    if busy:
        busy[-1]["end"] = round(max(busy[-1]["end"], duration), 3)      # nobody looked at the last moment
    found = []
    for i, first in enumerate(first_of):
        for left, top, right, bottom in detected[first][:WRITING_LINES]:
            left, top, right, bottom = max(0.0, float(left)), max(0.0, float(top)), min(1.0, float(right)), min(1.0, float(bottom))
            if right - left >= 0.01 and bottom - top >= 0.004:
                box = {"x": round(left, 4), "y": round(top, 4), "w": round(right - left, 4), "h": round(bottom - top, 4)}
                found.append({"start": round(i * step, 3), "end": round((i + 1) * step, 3), "box": box})
    return found, busy


SUBJECT_LOOKS, SUBJECT_EVERY, SUBJECT_FIRST = 12, 5.0, 3       # pictures in all; seconds between two of a shot; as many of the opening
SUBJECT_SYSTEM = """A headline and captions will be laid over a short vertical video. You get numbered pictures from it, in order. For each one, \
draw a box around the one thing people have to see for the video to make sense, so that no text lands on it: the road right ahead of a car, the \
pieces a chess player talks about, the ball and the player who has it, the hands and what they do, the dish, the animal's head, the part of the \
diagram that explains it. Below or above somebody's camera it is something in the other half, not the face. Tight around it, not the whole picture: grass, sky, walls, a table, a crowd and blurred bars are free for text. "whole": \
true where no part matters more than the rest, as in a landscape or a wide view. "read": true where people read it from corner to corner and \
text on any part of it hides something they need: a chess board, a table, code, sheet music, a page, a form. The world of a video game is not \
read, and neither is a room or a street. Coordinates are percent of the picture's width and height, from its \
top left corner."""
SUBJECT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["pictures"], "properties": {"pictures": {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["picture", "thing", "whole", "read", "left", "top", "right", "bottom"],
    "properties": {"picture": {"type": "integer"}, "thing": {"type": "string"}, "whole": {"type": "boolean"}, "read": {"type": "boolean"},
                   **{side: {"type": "number"} for side in ("left", "top", "right", "bottom")}}}}}}


def _looks_for_subjects(shots: Sequence[Mapping[str, Any]], faces: Sequence[Mapping[str, Any]], duration: float, panels: bool = False) -> list[float]:
    """When to look for what matters: where no face says it, and below a camera (``panels``) always. The opening first, because the headline stands on it."""
    seen = [(float(sample["t"]), bool(sample.get("faces"))) for sample in faces]
    times: list[float] = []
    for shot in shots or [{"start": 0.0, "end": duration}]:
        start, end = max(0.0, float(shot["start"])), min(duration, float(shot["end"]))
        during = [face for t, face in seen if start <= t < end]
        if end - start < 0.3 or (not panels and during and sum(during) > 0.3 * len(during)):
            continue
        count = max(1, round((end - start) / SUBJECT_EVERY))
        times += [start + (end - start) * (i + 0.5) / count for i in range(count)]
    if len(times) <= SUBJECT_LOOKS:
        return times
    rest = times[SUBJECT_FIRST:]
    return times[:SUBJECT_FIRST] + [rest[i * len(rest) // (SUBJECT_LOOKS - SUBJECT_FIRST)] for i in range(SUBJECT_LOOKS - SUBJECT_FIRST)]


def _look_at(base: Path, at: float) -> Optional[bytes]:
    """The finished base at this very moment: a frame early is another shot."""
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-ss", f"{at:.3f}", "-i", str(base), "-frames:v", "1", "-an",
                           "-vf", "scale=360:-2", "-q:v", "4", "-threads", "1", "-f", "mjpeg", "pipe:1"], capture_output=True, timeout=30, check=False)
    return done.stdout if done.returncode == 0 and len(done.stdout) > 500 else None


_DEFAULT_LOOK_AT = _look_at


def _encode_subject_jpeg(frame: np.ndarray, *, target_height: Optional[int] = None) -> Optional[bytes]:
    import cv2

    height, width = frame.shape[:2]
    tall = target_height or max(2, int(round(SUBJECT_WIDTH * height / width / 2)) * 2)
    if width != SUBJECT_WIDTH or height != tall:
        frame = cv2.resize(frame, (SUBJECT_WIDTH, tall), interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, SUBJECT_JPEG_QUALITY])
    if not ok:
        return None
    data = encoded.tobytes()
    return data if len(data) > 500 else None


def _decode_writing_and_subjects(
    base: Path,
    length: float,
    subject_times: Sequence[float],
) -> tuple[Optional[list[np.ndarray]], Optional[dict[float, bytes]]]:
    """Decode both ``_writing`` and ``_subjects`` frames in one GOP-pruned pass."""
    try:
        width, height = ffprobe_video_size(base)
        tall = max(2, int(WRITING_WIDTH * height / width / 2) * 2)
        subject_tall = max(2, int(round(SUBJECT_WIDTH * height / width / 2)) * 2)
        _, w_times = _writing_times(length)
        decoded = _decode_frames_at(base, [*w_times, *subject_times], WRITING_WIDTH, tall)
    except Exception:  # noqa: BLE001 - each stage keeps its own fallback
        return None, None
    if decoded is None:
        return None, None
    writing_frames = decoded[:len(w_times)]
    subject_jpegs = {
        ts: jpg
        for ts, frame in zip(subject_times, decoded[len(w_times):])
        if (jpg := _encode_subject_jpeg(frame, target_height=subject_tall)) is not None
    }
    return writing_frames, subject_jpegs


def _subjects(
    base: Path,
    found: Mapping[str, Any],
    duration: float,
    panels: bool = False,
    *,
    jpegs: Optional[Mapping[float, bytes]] = None,
) -> tuple[list[dict[str, float]], bool]:
    """What no text may cover, where that is no face: boxes in shares of the finished base. And whether what is seen there is read from corner to corner."""
    from .vision import ask

    key, times = model_key(), _looks_for_subjects(found.get("shots") or [], found.get("faces") or [], duration, panels)
    if not key or not times:
        return [], False
    try:
        pictures_at: list[tuple[float, bytes]] = []
        if jpegs is not None:
            pictures_at = [(t, jpegs[t]) for t in times if t in jpegs]
        elif _look_at is _DEFAULT_LOOK_AT:
            try:
                width, height = ffprobe_video_size(base)
                tall = max(2, int(round(SUBJECT_WIDTH * height / width / 2)) * 2)
                decoded = _decode_frames_at(base, times, SUBJECT_WIDTH, tall) or _decode_multi_seeks(base, times, SUBJECT_WIDTH, tall, accurate=True)
                if decoded is not None:
                    pictures_at = [(t, jpg) for t, frame in zip(times, decoded) if (jpg := _encode_subject_jpeg(frame, target_height=tall)) is not None]
            except Exception:  # noqa: BLE001 - fall back to per-timestamp _look_at
                pictures_at = []
        if not pictures_at and jpegs is None:
            with ContextPool(max_workers=3) as pool:
                pictures_at = [(t, jpeg) for t, jpeg in zip(times, pool.map(lambda t: _look_at(base, t), times)) if jpeg]
        if not pictures_at:
            return [], False
        parts: list[Any] = []
        for number, (_, jpeg) in enumerate(pictures_at, start=1):
            parts += [f"Picture {number}:", jpeg]
        answer = ask(SUBJECT_SYSTEM, parts, SUBJECT_SCHEMA, key, fx_env.story_model())
    except Exception as exc:  # noqa: BLE001 - the text then stands where it usually does
        logger.warning("fleece_subjects_failed error=%s", type(exc).__name__)
        return [], False
    boxes = []
    for item in answer.get("pictures") or []:
        number = int(item["picture"])
        left, top, right, bottom = (min(1.0, max(0.0, float(item[side]) / 100)) for side in ("left", "top", "right", "bottom"))
        if item["whole"] or not 1 <= number <= len(pictures_at) or right - left < 0.02 or bottom - top < 0.02 or (right - left) * (bottom - top) > 0.6:
            continue
        boxes.append({"t": round(pictures_at[number - 1][0], 3), "x": round(left, 4), "y": round(top, 4), "w": round(right - left, 4), "h": round(bottom - top, 4)})
    read = 2 * sum(bool(item.get("read")) for item in answer.get("pictures") or []) > len(pictures_at)
    logger.info("fleece_subjects looks=%d boxes=%d read=%s things=%s cost_usd=%.5f", len(pictures_at), len(boxes), read,
                [str(item["thing"])[:30] for item in answer.get("pictures") or []][:6], answer.get("cost") or 0.0)
    return boxes, read


WAVE_RATE, WAVE_Y = 10, 0.785      # bars a second; the middle of them, below the captions of a cover
WAVE_LEAST = 0.004                 # of the picture: less colour than that is not the colour of a cover


def _loudness(base: Path, duration: float) -> str:
    """How loud every tenth of a second is, as one digit each: 9 for the loud words of this very voice."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(base), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True, timeout=120, check=True).stdout
    sound = np.frombuffer(raw[:len(raw) // 2 * 2], np.int16).astype(np.float32)
    size, count = 8000 // WAVE_RATE, int(np.ceil(duration * WAVE_RATE))
    sound = np.pad(sound, (0, max(0, count * size - len(sound))))[:count * size].reshape(count, size)
    level = np.sqrt((sound ** 2).mean(axis=1))
    loud = float(np.percentile(level, 95)) if count else 0.0
    if loud < 30:
        return ""
    return "".join(str(digit) for digit in np.clip((level / loud) ** 0.8 * 9, 0, 9).round().astype(int))


def _cover_colour(base: Path) -> str:
    """The strong colour of the cover, or black or white, whichever stands out from what is around it."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(base), "-frames:v", "1", "-vf", "scale=180:320", "-pix_fmt", "rgb24",
                          "-f", "rawvideo", "-"], capture_output=True, timeout=60, check=True).stdout
    frame = np.frombuffer(raw, np.uint8)[:180 * 320 * 3].reshape(320, 180, 3).astype(np.float32) / 255
    luma = lambda colour: float(np.dot(colour, (0.2126, 0.7152, 0.0722)))
    around = luma(np.median(frame[-40:].reshape(-1, 3), axis=0))
    pixels = frame.reshape(-1, 3)
    high, low = pixels.max(axis=1), pixels.min(axis=1)
    strong = pixels[(high - low > 0.45) & (high > 0.55)]
    if len(strong) >= WAVE_LEAST * len(pixels):
        bins, counts = np.unique((strong * 5).round().astype(int), axis=0, return_counts=True)
        close = strong[np.abs(strong * 5 - bins[counts.argmax()]).max(axis=1) <= 0.75]
        colour = np.median(close, axis=0)
        if abs(luma(colour) - around) > 0.25:
            return "#" + "".join(f"{int(round(float(c) * 255)):02X}" for c in colour)
    return "#FFFFFF" if around < 0.5 else "#111111"


def _wave(job: FleeceJob, base: Path, length: float) -> Optional[dict[str, Any]]:
    """The voice as moving bars under a cover, which is otherwise all there is to see."""
    if not job.still or isinstance(job.look.position, float) and abs(job.look.position - WAVE_Y) < 0.12:
        return None
    try:
        levels = _loudness(base, length)
        return {"levels": levels, "color": _cover_colour(base), "y": WAVE_Y} if levels else None
    except Exception as exc:  # noqa: BLE001 - an extra never costs the graphics
        logger.warning("fleece_wave_failed error=%s", type(exc).__name__)
        return None


def _to_the_end(window: Mapping[str, Any], duration: float, length: float) -> dict[str, Any]:
    """A stretch that ran to the end of the clip goes on while its last picture is held."""
    return {**window, "end": length} if float(window.get("end") or 0) >= duration - 0.1 else dict(window)


def _hold(base: Path, words: Sequence[Mapping[str, Any]], duration: float) -> float:
    """Lets the last picture stand where the clip ends on its last word, because somebody goes on talking in the source.
    Returns the seconds added. ``base`` is replaced."""
    if not words:
        return 0.0
    seconds = round(LAST_ROOM - max(0.0, duration - float(words[-1]["end"])), 3)
    if seconds < HOLD_LEAST:
        return 0.0
    longer, still, parts = base.with_name("held.mp4"), base.with_name("still.mp4"), base.with_name("held.txt")
    try:
        # Only the picture that stands is encoded, the way the base was, and put behind it.
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-threads", "2", "-sseof", "-0.5", "-i", str(base), "-an",
             "-vf", f"reverse,trim=end_frame=1,loop=loop=-1:size=1,setpts=N/({OUTPUT_FPS}*TB),trim=end_frame={round(seconds * OUTPUT_FPS)}",
             *build_layer_base_encode_args(), str(still)],
            check=True, capture_output=True, timeout=60,
        )
        # Behind the last picture, not behind the sound, which is some milliseconds longer.
        shown = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of", "csv=p=0", str(base)],
                               check=True, capture_output=True, text=True, timeout=60).stdout.strip()
        parts.write_text(f"file '{base.name}'\nduration {float(shown):.6f}\nfile '{still.name}'\n", encoding="utf-8")
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-i", str(parts), "-i", str(base), "-map", "0:v", "-map", "1:a?", "-c:v", "copy",
             "-bsf:v", "setts=pts=PTS-STARTPTS:dts=DTS-STARTPTS",
             "-af", f"afade=t=out:st={max(0.0, duration - HOLD_FADE):.3f}:d={HOLD_FADE},apad=pad_dur={seconds:.3f}",
             "-c:a", "aac", "-b:a", "256k", str(longer)],
            check=True, capture_output=True, timeout=300,
        )
    except (subprocess.SubprocessError, OSError, ValueError) as exc:  # the clip is fine without it
        logger.warning("fleece_hold_failed error=%s", type(exc).__name__)
        longer.unlink(missing_ok=True)
        return 0.0
    os.replace(longer, base)
    return seconds


FADE_AWAY = 0.45             # seconds in which music, a crowd or a machine goes at the end of a clip
FADE_LEAST = 0.08
FADE_LOUD = 18.0             # dB below the loud parts of the clip: what is softer than that ends by itself


def _ends_loud(sound: np.ndarray, rate: int) -> bool:
    """Whether the clip stops in the middle of something that can be heard well."""
    size = rate // 20
    levels = 10 * np.log10((sound[:len(sound) // size * size].reshape(-1, size) ** 2).mean(axis=1) + 1e-9)
    return bool(len(levels) >= 10 and levels[-3:].max() > 40 and levels[-3:].max() >= np.percentile(levels, 85) - FADE_LOUD)


def _fade_away(base: Path, words: Sequence[Mapping[str, Any]], duration: float) -> None:
    """Music, a crowd or a machine that is cut off in full swing sounds like a mistake: it fades, after the last word. ``base`` is replaced."""
    seconds = min(FADE_AWAY, duration - max((float(word["end"]) for word in words), default=0.0))
    if seconds < FADE_LEAST:
        return
    softer = base.with_name("faded.mp4")
    try:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(base), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                             capture_output=True, timeout=120, check=True).stdout
        if not _ends_loud(np.frombuffer(raw[:len(raw) // 2 * 2], np.int16).astype(np.float32), 16000):
            return
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(base), "-c:v", "copy", "-af", f"afade=t=out:st={duration - seconds:.3f}:d={seconds:.3f}:curve=qsin",
                        "-c:a", "aac", "-b:a", "256k", str(softer)], check=True, capture_output=True, timeout=120)
    except (subprocess.SubprocessError, OSError) as exc:  # then it stops at once
        logger.warning("fleece_fade_failed error=%s", type(exc).__name__)
        softer.unlink(missing_ok=True)
        return
    os.replace(softer, base)
    logger.info("fleece_faded_away seconds=%.2f", seconds)


RUMBLE = (8.0, 35.0)         # Hz: wind on a microphone. The lowest notes of music lie above it
RUMBLE_NEAR = -3.0           # dB, against what can be heard well (200 to 4000 Hz)
RUMBLE_OVER = 2.0            # ... and against 40 to 80 Hz, where a bass would be louder


def _rumbles(sound: np.ndarray, rate: int) -> bool:
    """Whether wind is louder than everything else that was recorded."""
    if len(sound) < rate:
        return False
    power = np.abs(np.fft.rfft(sound * np.hanning(len(sound)))) ** 2
    pitch = np.fft.rfftfreq(len(sound), 1 / rate)
    low, bass, heard = (10 * np.log10(power[(pitch >= a) & (pitch < b)].sum() + 1e-9) for a, b in (RUMBLE, (40.0, 80.0), (200.0, 4000.0)))
    return bool(low >= heard + RUMBLE_NEAR and low >= bass + RUMBLE_OVER)


SHRILL = (2000.0, 7900.0)    # Hz: a lathe, a grinder, brakes
SHRILL_SHARE = 0.6           # of the sound of a moment
SHRILL_TONE = 0.15           # ... of that, in one note: rain and frying are as high, and pleasant
SHRILL_TIME = 0.3            # of the loud moments of a clip, and half as much of all of it


def _screeches(sound: np.ndarray, rate: int) -> bool:
    """Whether metal on metal is what is heard for much of the clip."""
    size = rate // 8
    count = len(sound) // size
    if count < 16:
        return False
    power = np.abs(np.fft.rfft(sound[:count * size].reshape(count, size) * np.hanning(size), axis=1)) ** 2
    pitch = np.fft.rfftfreq(size, 1 / rate)
    high = power[:, (pitch >= SHRILL[0]) & (pitch < SHRILL[1])]
    whole = power[:, pitch >= 40].sum(axis=1) + 1e-9
    level = 10 * np.log10(whole)
    loud = level > np.percentile(level, 95) - 12
    shrill = loud & (high.sum(axis=1) > SHRILL_SHARE * whole)
    if shrill.sum() < max(SHRILL_TIME * loud.sum(), SHRILL_TIME / 2 * count):
        return False
    return bool(np.percentile(high[shrill].max(axis=1) / high[shrill].sum(axis=1), 75) >= SHRILL_TONE)


FEW_WORDS = 20.0             # a minute: up to here a clip lives from what else is heard
EAR = ("highpass=f=60", "highshelf=f=1700:g=4")     # how loud it is to somebody who listens
ROAR_STEADY, ROAR_LESS = 5.0, 3.0      # dB: between the loud and the quiet moments of a piece; and how much softer it gets
LEVEL_SHARE = 0.9            # of how much louder or softer a piece is than the usual one is taken back: a crash stays a crash
LEVEL_MOST = (-20.0, 10.0)    # dB
LEVEL_LEAST = 1.5            # dB: less is not worth another encoding
LEVEL_TURN = 0.12            # seconds from one to the next
LEVEL_SILENT = -55.0         # dB: nothing to make louder


def _even(sound: np.ndarray, rate: int, joins: Sequence[float]) -> list[tuple[float, float]]:
    """(start, dB) for every piece between ``joins``: a scythe in the grass after a whisper at the table makes people reach for the
    volume. Empty when they are alike."""
    edges = [0.0, *sorted(t for t in joins if 0.3 < t < len(sound) / rate - 0.3), len(sound) / rate]
    size, pieces = rate // 10, []
    for a, b in zip(edges, edges[1:]):
        piece = sound[int(a * rate):int(b * rate)] / 32768
        if len(piece) < 3 * size:
            pieces.append((a, b - a, None))
            continue
        power = (piece[:len(piece) // size * size].reshape(-1, size) ** 2).mean(axis=1)
        level = 10 * np.log10(np.percentile(power, 80) + 1e-10)
        if level > LEVEL_SILENT and level - 10 * np.log10(np.percentile(power, 20) + 1e-10) < ROAR_STEADY:
            level += ROAR_LESS          # a torch that roars is worse to listen to than taps that are as loud
        pieces.append((a, b - a, float(level) if level > LEVEL_SILENT else None))
    heard = sorted((level, long) for _, long, level in pieces if level is not None)
    if len(heard) < 2:
        return []
    half, usual = sum(long for _, long in heard) / 2, heard[-1][0]
    for level, long in heard:
        half -= long
        if half <= 0:
            usual = level
            break
    gains = [(a, 0.0 if level is None else min(max(LEVEL_SHARE * (usual - level), LEVEL_MOST[0]), LEVEL_MOST[1])) for a, _, level in pieces]
    return gains if max(abs(gain) for _, gain in gains) >= LEVEL_LEAST else []


def _gain_filter(gains: Sequence[tuple[float, float]]) -> str:
    turns = "".join(f"+({after - before:.2f})*clip((t-{at - LEVEL_TURN / 2:.3f})/{LEVEL_TURN},0,1)" for (_, before), (at, after) in zip(gains, gains[1:]))
    return f"volume='pow(10,({gains[0][1]:.2f}{turns})/20)':eval=frame"


def _bearable(base: Path, joins: Sequence[float] = ()) -> None:
    """Takes out of a clip in which nobody speaks what hurts to hear, since that is all there is to hear: the rumble of the wind,
    most of the screech of a machine, and the jump from a quiet piece to a loud one. ``base`` is replaced."""
    calm = base.with_name("calm.mp4")

    def heard(*through: str) -> np.ndarray:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(base), "-vn", *(["-af", ",".join(through)] if through else []), "-ac", "1", "-ar", "16000",
                              "-f", "s16le", "-"], capture_output=True, timeout=120, check=True).stdout
        return np.frombuffer(raw[:len(raw) // 2 * 2], np.int16).astype(np.float32)

    try:
        sound = heard()
        wind, screech = _rumbles(sound, 16000), _screeches(sound, 16000)
        filters = [*(["highpass=f=110,highpass=f=110"] if wind else []), *(["highshelf=f=2200:g=-12,volume=-2dB"] if screech else [])]
        uneven = _even(heard(*filters, *EAR), 16000, joins) if joins else []
        if not filters and not uneven:
            return
        filters += [_gain_filter(uneven), "alimiter=limit=0.95:level=false"] if uneven else []
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(base), "-c:v", "copy", "-af", ",".join(filters),
                        "-c:a", "aac", "-b:a", "256k", str(calm)], check=True, capture_output=True, timeout=120)
    except (subprocess.SubprocessError, OSError) as exc:  # the clip is fine with it
        logger.warning("fleece_wind_failed error=%s", type(exc).__name__)
        calm.unlink(missing_ok=True)
        return
    os.replace(calm, base)
    logger.info("fleece_%s_removed", "_and_".join([*(["wind"] if wind else []), *(["screech"] if screech else []), *(["jumps"] if uneven else [])]))


def _bridge_joins(job: FleeceJob, base: Path) -> None:
    """The background of one moment runs on under the next (``media.sound_joins``)."""
    if not fx_env.story_enabled() or job.recording is None or len(job.recording.starts) < 2:
        return
    try:
        from .sound_joins import bridge
        from .transcription import load_cached_transcript_data

        heard = load_cached_transcript_data(job.recording.path)
        if heard is None:
            return              # nobody knows what is said beside the cuts
        words = [{"start": word["start"] / 1000, "end": word["end"] / 1000} for word in heard.get("words") or []]
        bridge(base, job.recording.path, list(job.recording.used), list(job.recording.starts), words, job.duration)
    except Exception as exc:  # noqa: BLE001 - an extra never costs the graphics
        logger.warning("fleece_joins_failed error=%s", type(exc).__name__)


def render_layer(
    job: FleeceJob,
    *,
    footage: Path,
    base: Callable[[Path], bool],
    output: Path,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> FleeceRender:
    """Render the clip: ``base(path)`` makes the framed picture while the graphics are planned on ``footage``.

    ``output`` is written only by a finished render. Raises ``FleeceError`` for everything that went wrong.
    """
    started = time.monotonic()
    timings: dict[str, float] = {}
    stop = threading.Event()

    def cancelled() -> bool:
        if stop.is_set():
            return True
        try:
            return bool(should_cancel and should_cancel())
        except Exception:  # noqa: BLE001 - a broken cancel probe never stops a render
            return False

    def timed(name: str, work: Callable[[], Any]) -> Any:
        begun = time.monotonic()
        try:
            return work()
        finally:
            timings[name] = round((time.monotonic() - begun) * 1000.0, 1)

    censored = censored_words(list(job.words), list(job.bleeps))
    shown = project_words(censored, job.duration)
    same_list = job.words is job.spoken or [
        (word.get("text"), word.get("start")) for word in job.words
    ] == [(word.get("text"), word.get("start")) for word in job.spoken]
    if not shown and not silent_opening(job.headline):
        raise FleeceError("setup", "no words")
    # A new title needs a new opening, and only the engine knows how to set one.
    stored = readable_plan(job.stored)
    if stored is not None and job.headline and stored.get("headline") != job.headline:
        stored = None
    root = Path(output).parent.resolve()
    if Path(footage).resolve().parent != root:
        raise FleeceError("setup", "the footage is outside the job's folder")

    with tempfile.TemporaryDirectory(prefix="fleece-", dir=root) as folder, ExitStack() as slot:
        work = Path(folder)
        base_path = work / "base.mp4"
        cost: Optional[float] = None
        plain = False
        with ContextPool(max_workers=1, thread_name_prefix="fleece-plan") as pool:
            planning = None if stored is not None or not shown else pool.submit(
                timed, "plan", lambda: _plan(job, Path(footage).resolve(), shown, root, work, cancelled))
            try:
                if not timed("base", lambda: base(base_path)) or not base_path.is_file():
                    raise FleeceError("base", "render failed")
                try:
                    planned, cost = planning.result() if planning is not None else (None, None)
                except FleeceError as exc:
                    if exc.stage != "plan":
                        raise
                    # The title, the captions and the framing need no model, and a clip in another style than its neighbours looks like a mistake.
                    logger.warning("fleece_plan_failed error=%s", str(exc)[:200])
                    planned, plain = {"scenes": silent_opening(job.headline)}, True
            finally:
                stop.set()   # a plan nobody waits for any more
        stop.clear()
        timed("joins", lambda: _bridge_joins(job, base_path))
        if len(job.spoken) * 60 <= FEW_WORDS * job.duration:
            timed("sound", lambda: _bearable(base_path, job.jumps))
        else:
            timed("sound", lambda: clearer.clear(base_path, job.spoken, job.duration))
        held = timed("hold", lambda: _hold(base_path, shown, job.duration))
        if not held:
            timed("fade", lambda: _fade_away(base_path, shown, job.duration))
        length = job.duration + held

        if not shown:
            planned = {"scenes": silent_opening(job.headline)}
        elif planned is not None:
            if not job.look.cards:
                planned = {**planned, "scenes": [scene for scene in planned.get("scenes") or [] if is_headline(scene)]}
        else:
            assert stored is not None
            planned = unpack_plan(stored, shown, job.spoken, headline=job.headline, same_list=same_list)
        chosen = list(planned.get("pictures") or []) if job.look.pictures else []
        if chosen and _colourless(base_path, job.duration):
            logger.info("fleece_colourless without=%d", len(chosen))
            chosen = []
        media = timed("pictures", lambda: _media(job, chosen, work))
        planned = _without_bleeped(planned, job.words, censored)
        scenes = [scene for scene in planned.get("scenes") or [] if isinstance(scene, dict)][:MAX_SCENES]
        if job.headline and not planned.get("opens_with_speech") and not any(is_headline(scene) for scene in scenes):
            # A single word, or one longer than the screen is wide. The rest of the graphics is worth having without it.
            logger.warning("fleece_title_left_out words=%d longest=%d", len(job.headline.split()), max(map(len, job.headline.split())))

        timed("wait", lambda: slot.enter_context(_render_slot(cancelled)))
        found = timed("analyze", lambda: _faces(work, base_path, root, job.text_band, cancelled))
        project = _base_project(job, base_path, shown, "fill", length)
        project["sources"]["main"].update(found)
        writing_frames: Optional[list[np.ndarray]] = None
        subject_jpegs: Optional[dict[float, bytes]] = None
        if fx_env.aim_enabled():
            subject_times = _looks_for_subjects(found.get("shots") or [], found.get("faces") or [], job.duration, bool(job.panels)) if model_key() else []
            if job.zooms and subject_times and _look_at is _DEFAULT_LOOK_AT:
                def _run_subjects_shared() -> tuple[list[dict[str, float]], bool]:
                    nonlocal writing_frames, subject_jpegs
                    writing_frames, subject_jpegs = _decode_writing_and_subjects(base_path, length, subject_times)
                    return _subjects(base_path, found, job.duration, bool(job.panels), jpegs=subject_jpegs)

                matters, read = timed("subjects", _run_subjects_shared)
            else:
                matters, read = timed("subjects", lambda: _subjects(base_path, found, job.duration, bool(job.panels)))
        else:
            matters, read = [], False
        if matters:
            project["sources"]["main"]["subjects"] = matters
        project["scenes"] = scenes
        project["punches"] = list(planned.get("punches") or [])
        project["media"] = media
        wave = _wave(job, base_path, length)
        if wave:
            project["wave"] = wave
        if job.look.sfx:
            project["audio"]["sounds"] = [
                {**sound, "volume": round(float(sound.get("volume", 1.0)) * float(job.look.sfx), 3)} for sound in _sounds_of(planned)
            ]
        picture = project["clips"][0]
        picture["grade"] = "auto"
        if job.zooms:
            writing, busy = timed("writing", lambda: _writing(base_path, length, frames=writing_frames))
            writing_frames = None
            picture["framing"] = {
                "energy": job.look.energy, "jumps": [round(t, 3) for t in job.jumps if 0 < t < job.duration],
                "panels": [{**_to_the_end(panel, job.duration, length), **({"read": True} if read and panel.get("face") else {})} for panel in job.panels],
                **({"fitted": [_to_the_end(item, job.duration, length) for item in job.fitted]} if job.fitted else {}),
                **({"writing": writing} if writing else {}),
                **({"busy": busy} if busy else {}),
            }
        captions = planned.get("captions") if isinstance(planned.get("captions"), dict) else {}
        if job.look.captions is None or not shown:
            project["captions"] = False
        else:
            highlight = captions.get("highlight") or []
            if job.highlight_chosen:
                highlight = [f"@w{i}" for i, word in enumerate(shown) if job.words[word["index"]].get("highlight")]
            project["captions"] = {
                "template": job.look.captions, "position": job.look.position, "highlight": highlight,
                **(WRITTEN if all(word.get("written") for word in job.words) else {}),
                **({"replace": captions["replace"]} if captions.get("replace") else {}),
                **({"emojis": captions["emojis"]} if captions.get("emojis") and job.look.emojis else {}),
            }
        finished = work / "layer.mp4"
        project_file, scratch = _write(work / "project.json", project), work

        def rendered(processes: int, threads: int) -> dict[str, Any]:
            return _run(
                "render",
                ["render", str(project_file), "-o", str(finished), "--media-root", str(root),
                 "--crf", str(_crf()), "--concurrency", str(processes),
                 "--threads", str(threads), "--timeout", str(int(fx_env.fleece_render_timeout() // 2))],
                scratch=scratch, timeout=fx_env.fleece_render_timeout(), cancelled=cancelled,
            )

        try:
            answer = timed("render", lambda: rendered(fx_env.fleece_concurrency(), fx_env.fleece_threads()))
        except FleeceError as exc:
            if exc.stage != "render" or "timeout" in str(exc) or cancelled():
                raise
            # A machine short of memory kills the encoder. Once more, with less of everything: another look than its neighbours have is worse than a minute.
            logger.warning("fleece_render_again error=%s", str(exc)[:200])
            finished.unlink(missing_ok=True)
            answer = timed("render", lambda: rendered(1, max(1, fx_env.fleece_threads() // 2)))
        if abs(float(answer.get("duration") or 0) - length) > 0.25 or not finished.is_file():
            raise FleeceError("check", "the layer has another length")
        dropped = [str(item) for item in answer.get("dropped") or []]
        if job.headline and any(is_headline(scene) and scene.get("id") in dropped for scene in scenes):
            # Everything else of the look is worth more than the title.
            logger.warning("fleece_title_dropped stage=render")
        os.replace(finished, output)

    if plain:
        packed: dict[str, Any] = {}         # nothing to keep: the next render asks again
    elif stored is not None:
        # In source time it still holds for this cut, and scenes this cut lost can come back with a longer one.
        packed = dict(stored)
    else:
        packed = pack_plan({**planned, "scenes": [s for s in scenes if s.get("id") not in dropped]}, shown, job.spoken,
                           job.headline, same_list=same_list)
    timings["total"] = round((time.monotonic() - started) * 1000.0, 1)
    return FleeceRender(plan=packed, scenes=len(scenes) - sum(1 for s in scenes if s.get("id") in dropped),
                        dropped=len(dropped), pictures=len(media), films=sum(1 for item in media if item["path"].endswith(".mp4")), reused=stored is not None, cost_usd=cost, timings=timings,
                        duration=length)


def _crf() -> int:
    from .common import FINAL_VIDEO_CRF

    return FINAL_VIDEO_CRF

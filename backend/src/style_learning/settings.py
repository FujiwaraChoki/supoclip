"""A style's preset: what most of its clips do, in the fields a preset has."""

from __future__ import annotations

from collections import Counter
from statistics import median
from typing import Any, Iterable, Mapping, Optional, Sequence

from ..caption_templates import CAPTION_TEMPLATES
from ..clip_presets import clean_settings
from ..edit_fx.own_look import MAX_NOTES_CHARS
from .pixels import difference

Observation = Mapping[str, Any]
SLOW_CUTS, FAST_CUTS = 5.0, 20.0        # a minute
SHORT_SECONDS, MEDIUM_SECONDS = 32, 65
SAME_PLACE = 0.12                       # captions that wander further than this are where the picture leaves room
FORMATS = {"fills": "vertical", "other": "vertical", "borders": "vertical_fit", "split": "vertical_split",
           "original": "original"}
# The files in backend/fonts, and a line's height in ems: libass sizes a font by its line, a look by its em.
FONT_FILES = {"Anton": ("Anton-Regular", 1.51), "Archivo Black": ("ArchivoBlack-Regular", 1.09),
              "Poppins": ("Poppins-ExtraBold", 1.4), "Inter": ("Inter", 1.21),
              "Montserrat": ("Montserrat-Variable-wght", 1.22), "Rubik": ("Rubik", 1.19)}


def most(values: Iterable[Any]) -> Any:
    """What most of them are; the earliest when it is a tie."""
    return Counter(values).most_common(1)[0][0]


def typical_colour(colours: Sequence[str]) -> str:
    """The one of them that is nearest to all: a mix of two colours would be nobody's."""
    return min(colours, key=lambda one: sum(difference(one, other) for other in colours))


def _within(value: float, least: float, highest: float) -> float:
    return max(least, min(highest, value))


def _captions(seen: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    def middle(key: str) -> float:
        return median(one[key] for one in seen)

    highlight = most(one["highlight"] for one in seen)
    marked = [one for one in seen if one["highlight"] != "none"] if highlight != "none" else []
    boxed = [one for one in seen if one["background"]]
    boxed = boxed if len(boxed) * 2 > len(seen) else []
    outlined = [one for one in seen if one["outline"]]
    outlined = outlined if len(outlined) * 2 > len(seen) else []
    places = sorted(one["position"] for one in seen)
    # Where they usually are, leaving out the one clip in four that has them elsewhere at either end.
    cut = len(places) // 4
    steady = places[len(places) - 1 - cut] - places[cut] <= SAME_PLACE
    look = {
        "font": most(one["font"] for one in seen), "case": most(one["case"] for one in seen),
        "size": round(_within(middle("size"), 30, 160)), "color": typical_colour([one["color"] for one in seen]),
        "highlight": highlight, "shadow": most(one["shadow"] for one in seen),
        "position": round(_within(median(places), 0.08, 0.92), 3) if steady else "auto",
        "max_words": round(_within(middle("max_words"), 1, 10)),
        "outline": round(_within(median(one["outline"] for one in outlined), 1, 16)) if outlined else 0,
        "background": typical_colour([one["background"] for one in boxed]) if boxed else None,
    }
    if marked:
        look["highlight_style"] = most(one["highlight_style"] for one in marked)
        look["highlight_color"] = typical_colour([one["highlight_color"] for one in marked])
    if outlined:
        look["outline_color"] = typical_colour([one["outline_color"] for one in outlined])
    if boxed:
        look["background_opacity"] = median(one["background_opacity"] for one in boxed)
    return look


def _title(seen: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    style = most(one["style"] for one in seen)
    same = [one for one in seen if one["style"] == style]
    accents = [one["accent"] for one in seen if one["accent"]]
    return {
        "show": True, "style": style, "font": most(one["font"] for one in seen), "case": most(one["case"] for one in seen),
        "size": round(_within(median(one["size"] for one in seen), 36, 160)),
        "color": typical_colour([one["color"] for one in same]),
        "background": typical_colour([one["background"] for one in same]),
        "accent": typical_colour(accents) if len(accents) * 2 > len(seen) else None,
        "position": round(_within(median(one["position"] for one in seen), 0.06, 0.9), 3),
        "stay": sum(one["stay"] for one in seen) * 2 > len(seen),
    }


def closest_template(captions: Mapping[str, Any]) -> str:
    """The standard caption template for renderers that can't draw the look itself."""
    def apart(template: Mapping[str, Any]) -> float:
        marks = difference(template["font_color"], template["highlight_color"]) > 12
        wants = captions["highlight"] != "none"
        score = 40.0 * (marks != wants) + 30.0 * (bool(template["background"]) != bool(captions["background"]))
        score += 20.0 * (template["uppercase"] != (captions["case"] == "upper"))
        if wants and marks:
            score += difference(template["highlight_color"], captions["highlight_color"]) / 2
            score += 20.0 * (template["word_box"] != (captions["highlight_style"] == "box"))
        return score + 30.0 * bool(template["glow"])

    return min(CAPTION_TEMPLATES, key=lambda name: apart(CAPTION_TEMPLATES[name]))


def standard_captions(captions: Mapping[str, Any]) -> dict[str, Any]:
    """``caption_template`` and ``font_options`` nearest to a look's complete captions."""
    font: dict[str, Any] = {"font_color": captions["color"].upper()}
    file, line = FONT_FILES.get(captions["font"], ("", 1.2))
    if file:
        font["font_family"] = file
    # The app counts sizes on a 560 wide frame.
    font["font_size"] = round(_within(captions["size"] * line * 560 / 1080, 12, 72))
    return {"caption_template": closest_template(captions), "font_options": font}


def _pace(cuts_per_minute: float) -> str:
    return "slow" if cuts_per_minute < SLOW_CUTS else "fast" if cuts_per_minute > FAST_CUTS else "normal"


def _length(seconds: Sequence[float]) -> str:
    kinds = ["short" if one <= SHORT_SECONDS else "medium" if one <= MEDIUM_SECONDS else "long" for one in seconds]
    usual = most(kinds)
    return usual if kinds.count(usual) * 3 >= len(kinds) * 2 else "auto"


def _pauses(longest: Sequence[Optional[float]]) -> dict[str, Any]:
    """Whether they cut their pauses, and from what length on. Nothing when their sound doesn't tell."""
    known = [one for one in longest if one is not None]
    if len(known) * 2 <= len(longest):
        return {}
    usual = median(known)
    if usual > 1.2:
        return {"cut_long_pauses": False}
    return {"cut_long_pauses": True, "pause_threshold_ms": round(_within(usual * 1000, 350, 1200) / 50) * 50}


def style_settings(clips: Sequence[Observation], note: str = "") -> dict[str, Any]:
    captioned = [clip["captions"] for clip in clips if clip["captions"]]
    titled = [clip["title"] for clip in clips if clip["title"]]
    subtitles = len(captioned) * 2 > len(clips)
    pace = _pace(median(clip["cuts_per_minute"] for clip in clips))
    look: dict[str, Any] = {"pace": pace, "notes": note[:MAX_NOTES_CHARS]}
    if subtitles:
        look["captions"] = _captions(captioned)
    look["title"] = _title(titled) if len(titled) * 2 > len(clips) else {"show": False}
    return with_standard_captions(clean_settings({
        # "max" adds emoji and slides nobody asked for; how fast the picture changes is the look's own setting.
        "edit_style": {"intensity": "subtle" if pace == "slow" else "bold", "look": look},
        "add_subtitles": subtitles,
        "output_format": FORMATS[most(clip["framing"] for clip in clips)],
        "clip_length": _length([clip["length_seconds"] for clip in clips]),
        **_pauses([clip["longest_pause"] for clip in clips]),
    }))


def with_standard_captions(settings: Mapping[str, Any]) -> dict[str, Any]:
    """The settings with the template and font that come closest to their look."""
    return clean_settings({**settings, **standard_captions(settings["edit_style"]["look"]["captions"])})

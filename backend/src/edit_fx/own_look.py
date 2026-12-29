"""A creator's own captions and title, learned from clips they made (docs/learn-from-clips.md).

It travels in ``edit_style.look``, so presets, projects, later parts, retries and re-renders all carry it. Only
Fleece draws it; every other renderer uses the caption template and font next to it. Sizes are pixels on a
1080 x 1920 frame and positions are fractions of its height. Mirrored by ``frontend/src/lib/own-look.ts``.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_serializer

# The fonts Fleece ships (fleece/fonts). A learned font is the closest of these.
OWN_FONTS: tuple[str, ...] = (
    "Anton", "Archivo Black", "Poppins", "Inter", "Montserrat", "Instrument Serif", "Rubik",
)
OwnFont = Literal["Anton", "Archivo Black", "Poppins", "Inter", "Montserrat", "Instrument Serif", "Rubik"]
Letters = Literal["as_spoken", "upper", "lower"]
Hex = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
MAX_NOTES_CHARS = 300


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class OwnCaptions(_Strict):
    font: OwnFont = "Inter"
    case: Letters = "as_spoken"
    size: int = Field(default=66, ge=30, le=160)
    color: Hex = "#FFFFFF"
    # Which words stand out: none, the one being said, or the important ones; and how.
    highlight: Literal["none", "spoken", "key"] = "none"
    highlight_style: Literal["color", "box"] = "color"
    highlight_color: Hex = "#FFD60A"
    # A box behind the whole line. None for no box.
    background: Optional[Hex] = None
    background_opacity: float = Field(default=1.0, ge=0.1, le=1)
    outline: int = Field(default=0, ge=0, le=16)
    outline_color: Hex = "#000000"
    shadow: bool = True
    # Centre of the captions, or "auto" to let the engine keep clear of faces.
    position: Union[Literal["auto"], Annotated[float, Field(ge=0.08, le=0.92)]] = "auto"
    max_words: int = Field(default=4, ge=1, le=10)


class OwnTitle(_Strict):
    show: bool = True
    style: Literal["plain", "outline", "card"] = "card"
    font: OwnFont = "Inter"
    case: Letters = "as_spoken"
    size: int = Field(default=72, ge=36, le=160)
    color: Hex = "#0B0B10"
    background: Hex = "#FFFFFF"                  # the card's; other styles have none
    accent: Optional[Hex] = None                 # the key word's colour, None for one colour
    position: float = Field(default=0.16, ge=0.06, le=0.9)
    stay: bool = False                           # on screen for the whole clip, not only its first seconds


class OwnLook(_Strict):
    captions: OwnCaptions = OwnCaptions()
    title: OwnTitle = OwnTitle()
    pace: Literal["slow", "normal", "fast"] = "normal"   # how often the picture changes
    notes: str = Field(default="", max_length=MAX_NOTES_CHARS)   # one or two sentences for the planner
    # Another caption style was picked by hand afterwards: the captions are that template's, the title and pace stay.
    template_captions: bool = False

    @model_serializer(mode="wrap")
    def _omit_unset(self, handler):
        data = handler(self)
        if not data.get("template_captions"):
            data.pop("template_captions", None)
        return data

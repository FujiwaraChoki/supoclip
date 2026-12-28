"""How much air a clip with animated graphics keeps between its words."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from ..clip_cleanup import DEFAULT_PAUSE_THRESHOLD_MS
from .beats import SINCERE_WORDS, normalize_word
from .contracts import EditStyle

# An editor of short videos takes out every pause that says nothing. The jump that leaves is hidden by a change of
# size (Fleece's ``framing.jumps``), which is why only clips with that layer are cut this tightly.
# Pauses longer than the first number (milliseconds) are cut down to twice the second (seconds).
TIGHT = {"bold": (450, 0.12), "max": (350, 0.09)}
# A clip about loss or fear keeps its silences, but not five seconds in which nothing happens.
SOLEMN = (1500, 0.45)
# One "sorry" or "I miss it" is ordinary talk; two such words are a clip whose silence says something.
SINCERE_FROM = 2


def paced_cleanup(settings: Optional[Mapping[str, Any]], style: EditStyle, text: str) -> Optional[dict[str, Any]]:
    """The clean-up settings for a clip's first render. A threshold the user chose stays."""
    if settings is None:
        return None
    settings = dict(settings)
    tight = TIGHT.get(style.intensity) if style.active and style.graphics and style.zooms else None
    chosen = int(settings.get("pause_threshold_ms") or DEFAULT_PAUSE_THRESHOLD_MS) != DEFAULT_PAUSE_THRESHOLD_MS
    sincere = len({normalize_word(word) for word in text.split()} & SINCERE_WORDS) >= SINCERE_FROM
    if tight is None or chosen or not settings.get("cut_long_pauses"):
        return settings
    if sincere:
        tight = SOLEMN
    return {**settings, "pause_threshold_ms": tight[0], "pause_edge_seconds": tight[1]}

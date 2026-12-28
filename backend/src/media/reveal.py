"""Opens the picture where the first take of a clip hid what mattered.

Whoever saw the finished clip (``media.final_look``) names the seconds and what should have been seen. Those seconds are aimed at
once more with that knowledge, in a wider window: smaller than a crop that fills the phone, but the thing is there."""

from __future__ import annotations

import logging
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

Stretch = Tuple[float, float, str]      # seconds of the clip, and what was missed there
HIDDEN: ContextVar[Tuple[Stretch, ...]] = ContextVar("hidden_in_first_take", default=())
LEAST = 1.0                  # seconds: less is a blink
WHY = ("In a first version of this clip, cut out upright, viewers missed what matters here: {what} Box exactly that, in every frame, "
       "with as little around it as possible.")


def revealed(described: Dict[str, Any], input_path: Path, width: int, height: int, duration: Optional[float], words: Sequence[Dict[str, Any]],
             slice_kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """``described`` with a wider picture in the ``HIDDEN`` seconds; as it is when there are none or nobody can look."""
    from .aim import _wider
    from .ffmpeg import ffprobe_duration
    from .reframing import _aimed_spans, _mended, round_to_even

    crop_w = round_to_even(height * 9 / 16)
    if crop_w >= width or not HIDDEN.get():
        return described
    duration = duration or ffprobe_duration(input_path)
    hidden = [(max(0.0, a), min(duration, b), what) for a, b, what in HIDDEN.get() if min(duration, b) - max(0.0, a) >= LEAST]
    if not hidden:
        return described
    try:
        plan: List[Dict[str, Any]] = []
        for start, end, what in hidden:
            for entry in _aimed_spans([(start, end)], input_path, width, height, duration, list(words), slice_kwargs, why=WHY.format(what=what.rstrip(". ") + ".")):
                if entry["kind"] == "cover" and "x" in entry:
                    _wider(entry, width, crop_w)
                plan.append(entry)
        logger.info("revealed %s", [(round(e["start"], 1), round(e["end"], 1), e["kind"], e.get("aimed")) for e in plan])
        return _mended(described, [(a, b) for a, b, _ in hidden], plan, duration, width, height, crop_w)
    except Exception as exc:  # noqa: BLE001 - then it is framed as in the first take
        logger.warning("reveal_failed error=%s", type(exc).__name__, exc_info=True)
        return described

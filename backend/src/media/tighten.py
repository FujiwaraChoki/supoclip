"""Cut what a clip can do without: detours, repeated sentences, false starts, and what comes after the point.

The analysis picks a stretch of the video; people do not talk in finished shorts. Before anything is rendered the
engine's model reads the words that would play and names the ones an editor would take out. Only clips with animated
graphics get this: the jumps it leaves are hidden there by pictures and by a change of size (``framing.jumps``).
Whatever goes wrong, the clip keeps every word.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from ..edit_fx.contracts import EditStyle
from . import fleece
from .render_ranges import RenderRanges
from .timeline import (
    get_absolute_words_in_range,
    keep_ranges_transcript_text,
    load_cached_transcript_data,
    output_offsets_for_ranges,
)

logger = logging.getLogger(__name__)

Range = tuple[float, float]
TIMEOUT_SECONDS = 100.0
# Sound that stays before and after a word next to a cut. Never more than half of the gap to the word that goes.
EDGE = 0.08
# A leftover shorter than this between two cuts is a click, not a word.
SHORTEST = 0.12


def wanted(segment: Mapping[str, Any], style: EditStyle, cleanup: Optional[Mapping[str, Any]]) -> bool:
    """A moment the analysis chose, whose owner wants it cut tightly. Ranges somebody else decided on stay as they are."""
    if not (style.active and style.graphics and style.intensity in ("bold", "max")):
        return False
    if any(segment.get(key) for key in ("planned", "keep_ranges", "source_ranges")):
        return False
    return bool(cleanup and cleanup.get("cut_long_pauses")) and fleece.available()


def _words(transcript: Mapping[str, Any], ranges: Sequence[Range]) -> list[dict[str, Any]]:
    """The words that play, with their times in the source. ``range`` is the kept range each belongs to."""
    out = []
    for index, (start, end) in enumerate(ranges):
        for word in get_absolute_words_in_range(transcript, start, end):
            if str(word.get("text") or "").strip():
                out.append({"text": str(word["text"]), "start": float(word["start"]), "end": float(word["end"]),
                            "speaker": word.get("speaker"), "range": index})
    return out


def without(ranges: Sequence[Range], words: Sequence[Mapping[str, Any]], cuts: Sequence[Mapping[str, int]]) -> list[Range]:
    """``ranges`` without the words of ``cuts`` (positions in ``words``, both ends included)."""
    gone = {index for cut in cuts for index in range(int(cut["from"]), int(cut["to"]) + 1)}
    out: list[Range] = []
    for number, (start, end) in enumerate(ranges):
        mine = [(index, word) for index, word in enumerate(words) if word["range"] == number]
        if not any(index in gone for index, _ in mine):
            out.append((start, end))
            continue
        at: Optional[float] = start
        for place, (index, word) in enumerate(mine):
            before = mine[place - 1] if place else None
            if index in gone:
                if at is not None:
                    if before is not None:
                        gap = max(0.0, word["start"] - before[1]["end"])
                        out.append((at, before[1]["end"] + min(EDGE, gap / 2)))
                    at = None
            elif at is None and before is not None:
                gap = max(0.0, word["start"] - before[1]["end"])
                at = word["start"] - min(EDGE, gap / 2)
        if at is not None:
            out.append((at, end))
    return [(start, end) for start, end in out if end - start >= SHORTEST]


def tighten(video_path: Path, resolved: RenderRanges, title: Optional[str]) -> RenderRanges:
    """``resolved`` without the words an editor would cut, or as it is."""
    ranges = [(float(start), float(end)) for start, end in resolved.keep_ranges]
    # A teaser from later in the clip plays out of order; its words would look like a repetition.
    if resolved.output_offsets is not None or any(b[0] < a[1] - 1e-6 for a, b in zip(ranges, ranges[1:])):
        return resolved
    transcript = load_cached_transcript_data(video_path)
    if not transcript:
        return resolved
    words = _words(transcript, ranges)
    if not words:
        return resolved
    # Pauses are judged as they will play, after clean-up.
    offsets = output_offsets_for_ranges(ranges)
    spoken = [{"text": word["text"], "speaker": word["speaker"],
               "start": round(offsets[word["range"]] + word["start"] - ranges[word["range"]][0], 3),
               "end": round(offsets[word["range"]] + word["end"] - ranges[word["range"]][0], 3)} for word in words]
    try:
        with tempfile.TemporaryDirectory(prefix="supoclip_tighten_") as folder:
            scratch = Path(folder)
            answer = fleece._run(
                "tighten",
                ["tighten", str(fleece._write(scratch / "words.json", spoken)), *fleece._model_options(),
                 *([f"--title={title}"] if title else [])],
                scratch=scratch, timeout=TIMEOUT_SECONDS, cancelled=lambda: False,
                env=fleece.model_env(),
            )
        cuts = [cut for cut in answer.get("cuts") or [] if 0 <= int(cut["from"]) <= int(cut["to"]) < len(words)]
        kept = without(ranges, words, cuts) if cuts else ranges
    except Exception as exc:  # noqa: BLE001 - a clip with every word is still the clip
        logger.warning("tighten_failed error=%s", str(exc)[:200])
        return resolved
    if not cuts or not kept:
        return resolved
    logger.info("tightened cuts=%d from=%.1fs to=%.1fs cost_usd=%s", len(cuts), sum(b - a for a, b in ranges),
                sum(b - a for a, b in kept), fleece._cost(answer))
    return RenderRanges(
        keep_ranges=kept, text=keep_ranges_transcript_text(video_path, kept) or resolved.text, output_offsets=None,
        group_output_starts=resolved.group_output_starts, bounds=(kept[0][0], kept[-1][1]),
    )

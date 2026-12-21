"""Which source ranges a clip plays, and where each lands on the clip timeline.

Both renderers (``VideoService.create_single_clip`` and
``video_utils.create_clips_from_segments``) resolve a segment here, so a
highlight and its regeneration always cut the same way.

Highlights segments carry rough AI bounds: the start is snapped to a sentence,
the end finishes the sentence, an optional cold-open teaser plays first and
the clip is capped at the preset's maximum.

Workflow segments are *planned*: their ``source_ranges`` already sit on
sentence edges chosen by the planner, and adjacent series parts share one
exact cut. Moving either edge would repeat or drop a word, so planned ranges
are only cleaned up (pauses, fillers) inside each range. Every junction gets
the planner's fade, so captions, speaker turns, B-roll and the stored source
map all read one explicit set of output offsets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..clip_source_map import normalize_source_ranges, source_range_bounds
from ..segment_edges import local_window, local_window_cuts, reviewed_edges
from ..workflows.durations import WORKFLOW_RENDER_HARD_MAX_SECONDS
from ..workflows.language import ends_question, is_no_space
from ..edit_preferences import normalize_profile
from .common import logger
from .fallback_window import fallback_window
from .sentence_bounds import sentence_bounds
from .ffmpeg import crossfade_fade_for_ranges, output_offsets_for_ranges
from .timeline import (
    apply_segment_hook_teaser,
    build_clip_keep_ranges,
    build_keep_ranges_from_source_ranges,
    clamp_keep_ranges_to_max_duration,
    extend_keep_ranges_to_sentence_boundary,
    get_words_for_keep_ranges,
    keep_ranges_transcript_text,
    parse_timestamp_to_seconds,
    snap_clip_start_to_sentence,
    seconds_to_mmss,
)
from .transcription import load_cached_transcript_data

Range = Tuple[float, float]


@dataclass
class RenderRanges:
    keep_ranges: List[Range]
    text: str
    # None = legacy: consumers derive offsets with output_offsets_for_ranges.
    output_offsets: Optional[List[float]]
    # Planned only, one per planned range (its index): where that range starts
    # on the clip timeline, or None when the safety cap cut it off.
    group_output_starts: List[Optional[float]] = field(default_factory=list)
    # Source bounds handed to the renderer; raw AI bounds get the snapped start.
    bounds: Range = (0.0, 0.0)

    def output_time(self, source_time: float) -> float | None:
        """Project an emphasis beat through all skips, cleanup and overlaps."""
        offsets = self.output_offsets or output_offsets_for_ranges(self.keep_ranges)
        for (start, end), offset in zip(self.keep_ranges, offsets):
            if start <= source_time < end:
                return offset + source_time - start
        return None


def personalize_segment(segment: dict, settings: dict | None, cap: float) -> tuple[dict, dict | None]:
    """Apply preferences on a render copy, after shared analysis and checkpoints."""
    if (not settings or not settings.get("edit_profile")
            or segment.get("planned") or segment.get("workflow_meta") or segment.get("keep_ranges")):
        return segment, settings
    if segment.get("hook_type") == "action":
        kind = "action"
    elif segment.get("experience_setup"):
        kind = "irl"
    else:
        kind = "dialogue"
    weights = normalize_profile(settings["edit_profile"]).get(kind)
    if not weights:
        return segment, settings
    cut = dict(segment)
    question = weights.get("question", 0)
    alternate = cut.get("alternate_hook_title")
    if (alternate and abs(question) >= .15
            and ends_question(alternate) == (question > 0)):
        cut["hook_title"] = alternate
    if kind == "action" and question <= -.2 and ends_question(cut.get("hook_title")):
        cut["hook_title"] = None
    ranges = cut.get("source_ranges")
    start = cut.get("opening_context_start")
    if ranges and start is not None and weights.get("context", 0) >= .15:
        extra = ranges[0][0] - start
        if 0 < extra <= 1.5 and extra + sum(b-a for a, b in ranges) <= cap:
            cut["source_ranges"] = [[start, ranges[0][1]], *ranges[1:]]
            cut["start_time"] = seconds_to_mmss(start)
            cut["text"] = cut.get("opening_context_text", cut.get("text"))
    return cut, {**settings, "pace_bias": weights.get("pace", 0)}


def segment_bounds(segment: Dict[str, Any]) -> Range:
    """Source span of a segment: its supplied ranges, else its MM:SS labels."""
    provided_bounds = source_range_bounds(
        normalize_source_ranges(segment.get("keep_ranges"))
        or normalize_source_ranges(segment.get("source_ranges"))
    )
    if provided_bounds:
        return provided_bounds
    return (
        parse_timestamp_to_seconds(segment["start_time"]),
        parse_timestamp_to_seconds(segment["end_time"]),
    )


MIN_CLEANED_CLIP_SECONDS = 3.0  # what pause and filler clean-up must leave of a selected moment


def _kept_seconds(ranges: Sequence[Tuple[float, float]]) -> float:
    return sum(end - start for start, end in ranges)


def resolve_render_ranges(
    video_path: Path,
    segment: Dict[str, Any],
    cleanup_settings: Optional[Dict[str, Any]],
    max_clip_seconds: float,
) -> RenderRanges:
    """Keep ranges, spoken text and output offsets for one segment."""
    if segment.get("editorial_cut") and cleanup_settings:
        cleanup_settings = {**cleanup_settings, "adaptive_pacing": True}
    if segment.get("planned"):
        return _resolve_planned(video_path, segment, cleanup_settings, max_clip_seconds)
    return _resolve_legacy(video_path, segment, cleanup_settings, max_clip_seconds)


def _resolve_legacy(
    video_path: Path,
    segment: Dict[str, Any],
    cleanup_settings: Optional[Dict[str, Any]],
    max_clip_seconds: float,
) -> RenderRanges:
    provided_keep_ranges = normalize_source_ranges(segment.get("keep_ranges"))
    source_ranges = normalize_source_ranges(segment.get("source_ranges"))
    start_seconds, end_seconds = segment_bounds(segment)
    if segment.get("hook_type") == "action" and not provided_keep_ranges and len(source_ranges) <= 1:
        # Keep the entire play, including silence before and after short calls.
        # A creator's explicit filter still applies to reliable commentary.
        stop = min(end_seconds, start_seconds + max_clip_seconds)
        keep = [(start_seconds, stop)]
        text = ""
        if not segment.get("unreliable_action_speech"):
            filtered = (cleanup_settings or {}).get("filtered_words")
            if filtered:
                keep = build_clip_keep_ranges(
                    video_path, start_seconds, stop, {"filtered_words": filtered},
                    preserve_action=True,
                )
            text = keep_ranges_transcript_text(video_path, keep)
            if not text and keep == [(start_seconds, end_seconds)]:
                text = segment.get("text") or ""
        return RenderRanges(
            keep_ranges=keep, text=text, output_offsets=None, bounds=(start_seconds, end_seconds),
        )
    # Nothing was selected (a video without speech). The segment spans the stretch that was fetched; the clip
    # is the first chapter in it, or its first seconds. A fallback stored before that carries no target
    # length and keeps its range.
    fallback = segment.get("hook_type") == "fallback" and not provided_keep_ranges and len(source_ranges) == 1
    on_sentences = False
    # A clip cut from its labels on a file stitched from sections stays in its own stretch of that file.
    window: Optional[Range] = None
    if fallback:
        range_start, range_end = source_ranges[0]
        start_seconds, end_seconds = fallback_window(
            video_path, range_start, range_end,
            float(segment.get("fallback_seconds") or range_end - range_start), max_clip_seconds,
        )
        source_ranges = [(start_seconds, end_seconds)]
    if provided_keep_ranges:
        keep_ranges = provided_keep_ranges
    elif source_ranges:
        keep_ranges = build_keep_ranges_from_source_ranges(
            video_path,
            source_ranges,
            cleanup_settings,
        )
        if fallback and _kept_seconds(keep_ranges) < min(MIN_CLEANED_CLIP_SECONDS, end_seconds - start_seconds):
            keep_ranges = list(source_ranges)
    else:
        # The labels become a first and a last sentence (media.sentence_bounds): a clip opens on a sentence
        # that stands alone and closes on a finished one, inside the cap. Without word timings the start
        # is snapped word by word, as before.
        # Stored edges are used only when they are two real times next to these labels (``segment_edges``).
        reviewed = reviewed_edges(segment, start_seconds, end_seconds)
        window = local_window(segment)
        sentences = sentence_bounds(
            video_path, start_seconds, end_seconds, max_clip_seconds,
            **({"edges": reviewed} if reviewed is not None else {}),
            **({"window": window, "window_cuts": local_window_cuts(segment)} if window is not None else {}),
        )
        on_sentences = sentences is not None
        if sentences is not None:
            start_seconds, end_seconds = sentences
        else:
            start_seconds = snap_clip_start_to_sentence(
                video_path, start_seconds, end_seconds
            )
        keep_ranges = build_clip_keep_ranges(
            video_path,
            start_seconds,
            end_seconds,
            cleanup_settings,
        )
        # Clean-up tightens a selected moment; it does not replace it. A few words in a selection whose
        # silence shows no action would leave a clip of a second or two: the selection is rendered as it is.
        # Planned ranges never come here, so workflow budgets (SpeechClock) are unaffected.
        if _kept_seconds(keep_ranges) < min(MIN_CLEANED_CLIP_SECONDS, end_seconds - start_seconds):
            keep_ranges = [(start_seconds, end_seconds)]
    reviewed = bool(source_ranges and segment.get("editorial_cut"))
    if not reviewed and not on_sentences:
        # Sentence bounds already end on a finished sentence; extending again would run into the next one.
        keep_ranges = extend_keep_ranges_to_sentence_boundary(video_path, keep_ranges)
    if window is not None:
        # Whatever placed the cuts (sentences, the word-level snap, the extension to a sentence end), none
        # of it plays the section stitched in next to this one.
        keep_ranges = normalize_source_ranges(
            (max(start, window[0]), min(end, window[1])) for start, end in keep_ranges
        )
    clip_text = segment.get("text", "")
    if not provided_keep_ranges and not source_ranges:
        with_teaser = apply_segment_hook_teaser(video_path, keep_ranges, segment)
        if _kept_seconds(with_teaser) <= max_clip_seconds:
            keep_ranges = with_teaser
    # Rewind and sentence extension happen before this, so the stored
    # ranges — and the render, which must not extend them again — stay
    # inside the selected duration cap.
    keep_ranges = clamp_keep_ranges_to_max_duration(video_path, keep_ranges, max_clip_seconds)
    if reviewed or fallback or (not provided_keep_ranges and not source_ranges):
        # Snapping, cleanup, the teaser and the cap change what is
        # spoken; keep the stored text word-for-word with the timeline.
        clip_text = keep_ranges_transcript_text(video_path, keep_ranges) or clip_text
    offsets = None
    if reviewed and not provided_keep_ranges and len(source_ranges) > 1 and len(keep_ranges) > 1:
        # Crossfade the room tone briefly without blending syllables from
        # distant passages. Leave pause cleanups within a passage alone.
        groups = [
            next(i for i, (_, stop) in enumerate(source_ranges) if start < stop)
            for start, _ in keep_ranges
        ]
        offsets = output_offsets_for_junctions(keep_ranges, groups, [.035] * (len(source_ranges) - 1))
    return RenderRanges(
        keep_ranges=keep_ranges,
        text=clip_text,
        output_offsets=offsets,
        bounds=(start_seconds, end_seconds),
    )


def _resolve_planned(
    video_path: Path,
    segment: Dict[str, Any],
    cleanup_settings: Optional[Dict[str, Any]],
    max_clip_seconds: float,
) -> RenderRanges:
    planned = normalize_source_ranges(segment.get("source_ranges"))
    provided_keep = normalize_source_ranges(segment.get("keep_ranges"))
    fades: Optional[List[float]] = None
    if provided_keep:
        # Regeneration with unchanged cleanup: the stored, already cleaned
        # ranges and the offsets they were rendered with.
        keep = provided_keep
        stored = segment.get("output_offsets") or []
        if len(stored) == len(keep):
            offsets = [float(value) for value in stored]
        else:
            logger.warning(
                "Stored offsets do not match %d kept ranges; re-rendering with hard cuts", len(keep)
            )
            offsets = cumulative_offsets(keep)
        groups = [int(value) for value in segment.get("range_groups") or []]
        if len(groups) != len(keep):
            groups = list(range(len(keep)))
    else:
        keep, groups = expand_ranges_with_groups(video_path, planned, cleanup_settings)
        fades = [float(value) for value in segment.get("junction_fades") or []]
        offsets = output_offsets_for_junctions(keep, groups, fades)

    cap = min(float(segment.get("max_seconds") or max_clip_seconds), WORKFLOW_RENDER_HARD_MAX_SECONDS)
    played = rendered_duration(keep, offsets)
    if keep and played > cap + 0.05:
        # Planners size every output inside its budget; reaching this is a planner bug.
        logger.warning(
            "Planned clip %s-%s plays %.1fs, over its %.1fs cap; trimming the end",
            segment.get("start_time"),
            segment.get("end_time"),
            played,
            cap,
        )
        overlap = sum(end - start for start, end in keep) - played
        keep = normalize_source_ranges(
            clamp_keep_ranges_to_max_duration(video_path, keep, cap + max(0.0, overlap))
        )
        groups = groups[: len(keep)]
        if fades is not None:
            offsets = output_offsets_for_junctions(keep, groups, fades)
        else:
            offsets = offsets[: len(keep)]

    text = _planned_text(video_path, keep) or segment.get("text", "")
    group_count = max(len(planned), max(groups) + 1 if groups else 0)
    group_output_starts: List[Optional[float]] = [
        offsets[groups.index(group)] if group in groups else None
        for group in range(group_count)
    ]
    return RenderRanges(
        keep_ranges=keep,
        text=text,
        output_offsets=offsets,
        group_output_starts=group_output_starts,
        bounds=source_range_bounds(keep) or source_range_bounds(planned) or (0.0, 0.0),
    )


def _planned_text(video_path: Path, keep: Sequence[Range]) -> str:
    """Spoken text of a planned clip, written the way its language writes it.

    Chinese, Japanese and Thai words are joined without spaces, as the
    planner joined its units; other languages read like highlights text.
    """
    transcript_data = load_cached_transcript_data(video_path) or {}
    tokens = [
        str(word["text"]).strip()
        for word in get_words_for_keep_ranges(transcript_data, list(keep))
        if str(word["text"]).strip()
    ]
    if tokens and is_no_space(transcript_data.get("language_code"), "".join(tokens[:60])):
        return "".join(tokens)
    return keep_ranges_transcript_text(video_path, list(keep))


def expand_ranges_with_groups(
    video_path: Path,
    planned: Sequence[Range],
    cleanup_settings: Optional[Dict[str, Any]],
) -> Tuple[List[Range], List[int]]:
    """Clean up each planned range on its own; record which range each piece came from.

    Cleanup only trims silences and fillers inside a range, never its edges'
    neighbours, so the planner's cuts stay exactly where they were.
    """
    keep: List[Range] = []
    groups: List[int] = []
    for index, (start, end) in enumerate(normalize_source_ranges(planned)):
        pieces = normalize_source_ranges(
            build_clip_keep_ranges(video_path, start, end, cleanup_settings)
        ) or [(start, end)]
        keep.extend(pieces)
        groups.extend([index] * len(pieces))
    return keep, groups


def output_offsets_for_junctions(
    keep: Sequence[Range],
    groups: Sequence[int],
    planned_fades: Sequence[float],
) -> List[float]:
    """Clip-timeline start of every kept range.

    Between two planned ranges the planner's fade applies (0 = hard cut).
    Cleanup cuts inside one planned range get today's crossfade rule for that
    range's pieces. A fade never exceeds half of either side.
    """
    keep = normalize_source_ranges(keep)
    durations = [end - start for start, end in keep]
    intra: Dict[int, float] = {}
    for group in set(groups):
        intra[group] = crossfade_fade_for_ranges(
            [piece for piece, owner in zip(keep, groups) if owner == group]
        )
    offsets: List[float] = []
    cursor = 0.0
    for index, duration in enumerate(durations):
        if index > 0:
            group = groups[index]
            if group != groups[index - 1]:
                junction = group - 1
                fade = float(planned_fades[junction]) if 0 <= junction < len(planned_fades) else 0.0
            else:
                fade = intra.get(group, 0.0)
            fade = max(0.0, min(fade, 0.5 * min(durations[index - 1], duration)))
            cursor -= fade
        offsets.append(cursor)
        cursor += duration
    return offsets


def cumulative_offsets(keep: Sequence[Range]) -> List[float]:
    """Hard cuts: each range starts where the previous one ended."""
    offsets: List[float] = []
    cursor = 0.0
    for start, end in normalize_source_ranges(keep):
        offsets.append(cursor)
        cursor += end - start
    return offsets


def rendered_duration(keep: Sequence[Range], offsets: Sequence[float]) -> float:
    """Clip length for these ranges at these offsets."""
    ranges = normalize_source_ranges(keep)
    if not ranges:
        return 0.0
    if len(offsets) != len(ranges):
        raise ValueError("Output offsets must match the kept ranges")
    start, end = ranges[-1]
    return max(0.0, float(offsets[-1]) + end - start)


def burned_hook_title(segment: Dict[str, Any]) -> Optional[str]:
    """The title to burn in. A clip whose creator turned titles off keeps its name in the app."""
    if (segment.get("workflow_meta") or {}).get("burn_hook_title") is False:
        return None
    return segment.get("hook_title")


def point_labels_for(
    meta: Optional[Dict[str, Any]], group_output_starts: Optional[Sequence[Optional[float]]] = None
) -> List[Dict[str, Any]]:
    """A recap's on-screen points on the clip timeline, one per point in play order.

    A point with several ranges (a setup, a long silence) shows once, where it
    starts. ``group_output_starts`` comes from the render; without it (a caption
    edit, which keeps the timeline) the stored ``output_start`` holds.
    """
    meta = meta or {}
    if meta.get("on_screen_points") is False:
        return []
    labels: List[Dict[str, Any]] = []
    previous = None
    for item in meta.get("points") or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        same_point = label == previous
        previous = label
        if item.get("kind") != "point" or not label or same_point:
            continue
        index = item.get("range_index")
        start = item.get("output_start")
        if group_output_starts is not None and isinstance(index, int) and 0 <= index < len(group_output_starts):
            start = group_output_starts[index]
        if start is not None:
            labels.append({"text": label, "start": float(start)})
    return labels

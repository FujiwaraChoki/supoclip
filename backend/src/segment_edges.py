"""Reviewed clip edges as a segment stores them (``edge_seconds``).

The edge review (``VideoService._review_segment_edges``) stores where a highlight opens and closes as two
word times: its first word's start and its last word's end. The pair is checkpointed with the segment,
moved onto the source's timeline with its labels (``source_range.shift_segment``), planned into the section
downloads and mapped onto a stitched file (``youtube_source``), and resolved by the render
(``media.render_ranges``).

Every reader treats the pair as stored data. It can be malformed, and a plan saved before the pair moved
with the labels holds it on another timeline than they are on. A pair that cannot be trusted counts as
absent: the render then resolves the labels by rule, which is always safe. A pair is never guessed onto a
timeline, because a wrong guess plays another part of the video.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Tuple

EDGE_KEY = "edge_seconds"
# Seconds the pair was moved by, with the labels, from the analysed part's timeline onto the source's.
EDGE_OFFSET_KEY = "edge_seconds_offset"
# Set on a segment localized onto a file stitched from sections: the file's own seconds between which the
# source plays on without a jump around the clip. Past either end the file shows another part of the video.
LOCAL_WINDOW_KEY = "local_window"
# Set next to it: whether that stretch's beginning and its end are cuts the download made (true), or the
# source's own first and last second (false). A sentence can only be cut in half at a cut.
LOCAL_WINDOW_CUTS_KEY = "local_window_cuts"
# Seconds of the source a clip may play from, wider than its labels (``media.story.plan_reach``): fetched, not played.
STORY_SPAN_KEY = "story_span"
# Where the source, far from the clip, settles what the clip raises (``media.far``): {"settled": how it ends, "at": [[start, end], ...]}.
# Fetched with ``FAR_ROOM`` seconds around it, not played unless the editor of the short jumps there. On a segment localized onto a
# stitched file each pair is followed by the seconds between which that file plays on around it without a jump.
STORY_FAR_KEY = "story_far"
FAR_ROOM = (6.0, 8.0)
# How far outside its labels a reviewed edge can sit. The rules open on the sentence a label falls into (at
# most 20 s long) and close on a finished sentence and its answer; a review that moves an edge further than
# that rewrites the label from it.
EDGE_LABEL_REACH_SECONDS = 30.0


def finite_number(value: Any) -> Optional[float]:
    """``value`` as a float when it is a real, finite number (not a bool, a string or NaN)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def ordered_pair(value: Any) -> Optional[Tuple[float, float]]:
    """Two finite seconds in order, zero or later, or None."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    first, last = finite_number(value[0]), finite_number(value[1])
    if first is None or last is None or first < 0 or last <= first:
        return None
    return first, last


def stored_edges(segment: Any) -> Optional[Tuple[float, float]]:
    """The pair a segment stores, when it is well formed. Says nothing about which timeline it is on."""
    return ordered_pair(segment.get(EDGE_KEY)) if isinstance(segment, Mapping) else None


def reviewed_edges(segment: Any, start: Any, end: Any) -> Optional[Tuple[float, float]]:
    """A segment's reviewed edges, for labels ``start``-``end`` (seconds on the same timeline), or None.

    None when the pair is missing or malformed, and when it does not belong to these labels: it plays none
    of what they pick, or it sits further outside them than a review can put it. Such a pair is on another
    timeline than the labels.
    """
    pair = stored_edges(segment)
    start, end = finite_number(start), finite_number(end)
    if pair is None or start is None or end is None or end <= start:
        return None
    if pair[0] >= end or pair[1] <= start:
        return None
    if pair[0] < start - EDGE_LABEL_REACH_SECONDS or pair[1] > end + EDGE_LABEL_REACH_SECONDS:
        return None
    return pair


def far_passages(segment: Any) -> list[tuple[float, ...]]:
    """The well-formed passages under ``STORY_FAR_KEY``: two seconds each, or four on a localized segment."""
    noted = segment.get(STORY_FAR_KEY) if isinstance(segment, Mapping) else None
    found = []
    for item in (noted.get("at") if isinstance(noted, Mapping) else None) or []:
        pair = ordered_pair(list(item[:2])) if isinstance(item, (list, tuple)) else None
        around = ordered_pair(list(item[2:])) if pair is not None and len(item) == 4 else None
        if pair is not None:
            found.append((*pair, *(around or ())))
    return found


def local_window(segment: Any) -> Optional[Tuple[float, float]]:
    """The stretch of a stitched file a localized segment belongs to (``LOCAL_WINDOW_KEY``), when it has one."""
    return ordered_pair(segment.get(LOCAL_WINDOW_KEY)) if isinstance(segment, Mapping) else None


def local_window_cuts(segment: Any) -> Tuple[bool, bool]:
    """Whether a localized segment's window begins and ends at a cut (``LOCAL_WINDOW_CUTS_KEY``).

    Anything but two real booleans counts as two cuts: that is what a window's ends are unless the file is
    known to start with the source or to end with it.
    """
    value = segment.get(LOCAL_WINDOW_CUTS_KEY) if isinstance(segment, Mapping) else None
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(isinstance(item, bool) for item in value):
        return value[0], value[1]
    return True, True

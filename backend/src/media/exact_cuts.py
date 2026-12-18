"""Camera cuts on the frame they happen.

The clip analysis looks at three frames a second and stamps each with a time that is right to a sixth
of a second. A cut it finds is known to that precision only: the crop of the next shot started up to
eight frames early or late, and for those frames the picture was framed for the other shot (half a
face at the edge, the speaker out of the crop).

Here each sampled cut is looked up at the full frame rate, in a short window around it
(``interview_layout.frame_changes`` and ``precise_cuts``), and moved onto the hard cut it stands for.
A sample taken across the cut is stamped with the cut, so it still counts for the shot it shows. A
sampled cut without a hard cut next to it (a dissolve, a slow change) keeps its time.

The sampling also misses cuts: into dark footage, where the picture changes little, and before fast
movement, where the change does not stand out. The tracked crop then pans across the cut and shows
neither shot's subject on the way. The subject gives such a cut away, since it is suddenly somewhere
else or another size, and it counts as a cut where a hard cut is found at the full frame rate.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .common import logger

# A sample stamped ``t`` shows a frame from t - 1/6 to t + 1/6. The first sample of a new shot is the
# sampled cut, the sample before it still shows the old shot: the cut lies between those two frames.
CUT_BEFORE = 0.5 + 0.04
CUT_AFTER = 1 / 6 + 0.04
# ``precise_cuts`` compares a cut with the motion of the fifteen frames either side of it.
WINDOW_BEFORE = CUT_BEFORE + 0.7
WINDOW_AFTER = CUT_AFTER + 0.65
# Windows covering more of the clip than this are read in one decode of the whole clip instead.
MAX_WINDOW_SHARE = 0.55
# Fast movement in footage with repeated frames (30 fps in a 60 fps file) also reads as a hard cut. The
# cut a sample saw is the largest change of the picture near it, by this factor over any other.
CUT_DOMINANCE = 1.5

# Between two samples the tracked face moves by this share of the frame width, or its area changes by
# this factor: a different picture, if a hard cut is found there. A jump this close (seconds) to a
# sampled cut is that cut. A track that jumps more often than this is not looked at.
JUMP_MIN_SHIFT = 0.15
JUMP_MIN_SIZE = 1.8
JUMP_KNOWN = 0.4
MAX_JUMPS = 8

Slice = Dict[str, Any]
HardCut = Tuple[float, float]  # (clip time, picture change across the cut)


def _range_spans(keep_ranges: Sequence[Tuple[float, float]], output_offsets: Optional[Sequence[float]]):
    """(clip start, clip end, source start) of every kept range."""
    from .ffmpeg import output_offsets_for_ranges

    offsets = (
        list(output_offsets)
        if output_offsets is not None and len(output_offsets) == len(keep_ranges)
        else output_offsets_for_ranges(list(keep_ranges))
    )
    return [(offset, offset + (end - start), start) for offset, (start, end) in zip(offsets, keep_ranges)]


def _windows(cuts: Sequence[float], duration: float, spans) -> List[Tuple[float, float, float]]:
    """(clip start, clip end, source start) of the stretch to read around each cut, merged where they meet.

    A window stays inside the kept range its cut is in: the frames either side of a junction are not
    neighbours in the source.
    """
    found: List[Tuple[float, float, float]] = []
    for cut in sorted(cuts):
        span = next((s for s in spans if s[0] <= cut <= s[1]), None)
        if span is None:
            continue
        low, high = max(span[0], cut - WINDOW_BEFORE), min(span[1], duration, cut + WINDOW_AFTER)
        if high - low < 0.5:
            continue
        source = span[2] + (low - span[0])
        if found and low <= found[-1][1] + 0.25 and abs((found[-1][2] + low - found[-1][0]) - source) < 1e-6:
            found[-1] = (found[-1][0], max(found[-1][1], high), found[-1][2])
        else:
            found.append((low, high, source))
    return found


def _with_strength(times: Sequence[float], thumbnails: np.ndarray, hard: Sequence[float]) -> List[HardCut]:
    """Each hard cut with how much the picture changes across it (mean 8-bit difference)."""
    count = min(len(times), len(thumbnails))
    stamps = np.asarray(times[:count], dtype=np.float64)
    pix = thumbnails[:count].astype(np.int16)
    found: List[HardCut] = []
    for cut in hard:
        after = int(np.searchsorted(stamps, cut))
        if not 0 < after < count:
            continue
        # A transition takes up to three frames: compare the frames either side of it.
        low, high = max(0, after - 2), min(count - 1, after + 1)
        found.append((float(cut), float(np.abs(pix[high] - pix[low]).mean())))
    return found


def hard_cuts_near(
    input_path: Path,
    cuts: Sequence[float],
    duration: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> List[HardCut]:
    """Frame-accurate hard cuts around the sampled ``cuts``: (clip time, picture change)."""
    from . import interview_layout

    if not cuts or duration <= 0:
        return []
    multi = bool(keep_ranges and len(keep_ranges) >= 2)
    spans = _range_spans(keep_ranges, output_offsets) if multi else [(0.0, duration, max(0.0, clip_start))]
    windows = _windows(cuts, duration, spans)
    if not windows:
        return []
    if sum(high - low for low, high, _ in windows) >= MAX_WINDOW_SHARE * duration:
        whole: Slice = {}
        if multi:
            whole["keep_ranges"] = keep_ranges
            if output_offsets is not None:
                whole["output_offsets"] = output_offsets
        elif clip_duration is not None:
            whole.update(clip_start=clip_start, clip_duration=clip_duration)
        times, thumbnails = interview_layout.frame_changes(input_path, **whole)
        return _with_strength(times, thumbnails, interview_layout.precise_cuts(times, thumbnails, []))
    hard: List[HardCut] = []
    for low, high, source in windows:
        times, thumbnails = interview_layout.frame_changes(input_path, clip_start=source, clip_duration=high - low)
        local = [t + low for t in times]
        hard.extend(_with_strength(local, thumbnails, interview_layout.precise_cuts(local, thumbnails, [])))
    return sorted(hard)


def subject_jumps(track: Sequence[Tuple[Any, ...]], cuts: Sequence[float], width: int) -> List[float]:
    """Sample times, away from the known cuts, at which the tracked face is elsewhere or another size."""
    found: List[float] = []
    for (before_t, before_x, before_area), (time, x, area) in zip(track, track[1:]):
        if before_x is None or x is None or time - before_t > 0.5:
            continue
        if any(abs(time - cut) < JUMP_KNOWN for cut in cuts):
            continue
        small, large = sorted((float(before_area), float(area)))
        if abs(x - before_x) >= JUMP_MIN_SHIFT * width or (small > 0 and large >= JUMP_MIN_SIZE * small):
            found.append(float(time))
    return found if len(found) <= MAX_JUMPS else []


def on_exact_cuts(
    cuts: Sequence[float],
    hard: Sequence[HardCut],
    track: Sequence[Tuple[Any, ...]],
    face_samples: Sequence[Tuple[Any, ...]],
    context: Sequence[Any],
    jumps: Sequence[float] = (),
) -> Tuple[List[float], List[Tuple[Any, ...]], List[Tuple[Any, ...]], List[Any]]:
    """The sampled ``cuts`` moved onto the ``hard`` cuts they stand for, and the samples with them.

    A sampled cut takes the hard cut within its reach that changes the picture most, when that one
    stands out; otherwise it keeps its time. ``jumps`` (``subject_jumps``) become cuts the same way,
    and only then. A hard cut later than its sampled time leaves the sample stamped with that time on
    the wrong side: it shows the new shot, so it is stamped with the cut. Samples keep their order.
    """
    moved: Dict[float, float] = {}
    taken: set = set()
    for cut in [*sorted(cuts), *sorted(jumps)]:
        near = sorted(
            ((strength, time) for time, strength in hard if -CUT_BEFORE <= time - cut <= CUT_AFTER and time not in taken),
            reverse=True,
        )
        if near and (len(near) == 1 or near[0][0] >= CUT_DOMINANCE * near[1][0]):
            moved[cut] = near[0][1]
            taken.add(near[0][1])
    if not moved:
        return list(cuts), list(track), list(face_samples), list(context)
    later = sorted((cut, exact) for cut, exact in moved.items() if exact > cut)

    def stamp(time: float) -> float:
        for cut, exact in later:
            if cut - 1e-6 <= time < exact:
                return exact
        return time

    exact_cuts = sorted({moved.get(cut, cut) for cut in cuts} | {moved[jump] for jump in jumps if jump in moved})
    if not later:
        return exact_cuts, list(track), list(face_samples), list(context)
    return (
        exact_cuts,
        [(stamp(sample[0]), *sample[1:]) for sample in track],
        [(stamp(sample[0]), *sample[1:]) for sample in face_samples],
        [replace(sample, time=stamp(sample.time)) for sample in context],
    )


def exact_scene_cuts(
    input_path: Path,
    duration: float,
    cuts: Sequence[float],
    track: Sequence[Tuple[Any, ...]],
    face_samples: Sequence[Tuple[Any, ...]],
    context: Sequence[Any],
    width: int = 0,
    **slice_kwargs: Any,
) -> Tuple[List[float], List[Tuple[Any, ...]], List[Tuple[Any, ...]], List[Any]]:
    """``on_exact_cuts`` for a clip. Whatever goes wrong, the sampled cuts stand."""
    unchanged = (list(cuts), list(track), list(face_samples), list(context))
    if not Path(input_path).is_file():
        return unchanged
    try:
        inside = [c for c in cuts if 0 < c < duration]
        jumps = [t for t in subject_jumps(track, inside, width) if 0 < t < duration] if width > 0 else []
        if not inside and not jumps:
            return unchanged
        hard = hard_cuts_near(input_path, [*inside, *jumps], duration, **slice_kwargs)
        result = on_exact_cuts(cuts, hard, track, face_samples, context, jumps)
    except Exception as exc:  # noqa: BLE001 - the layout is planned on the sampled cuts
        logger.warning("Frame-accurate cut search failed (%s); switching on sampled cuts", exc)
        return unchanged
    if result[0] != list(cuts):
        logger.info("Scene cuts on their frames: %s", [round(c, 3) for c in result[0]])
    return result

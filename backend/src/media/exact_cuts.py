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

from ..edit_fx import env as fx_env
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
# The tracked face is the largest one. Of two equally large faces it is now the one and now the other, by the noise of the
# encoder, and nobody moved: a face this close (of the frame width; its own height up and down) and this much alike in area is
# the same one, seen before as well as after.
SAME_FACE_SHIFT = 0.03
SAME_FACE_SIZE = 1.5

# A shot shorter than two samples (a listener's face for half a second) has one cut that is found and one that is not.
# Nothing but a cut changes the whole picture this much (levels) in a frame or two.
SURE_CUT = 40.0
SHORT_SHOT = (0.2, 1.0)        # seconds from the cut that is known

# A cut nothing in the samples gave away: quick editing leaves no calm sample to stand out from, and in dark footage no change
# is large. At the full frame rate the arrangement of the picture is compared across the cut and on both sides of it. Within a
# shot it stays alike even when people dance; judder, a flash and falling confetti do not change it for good.
CLEAR_ACROSS = 0.8             # correlation of the pictures before and after, at most
CLEAR_MARGIN = 0.22            # ... and so much below that of neighbours in the same shot
CLEAR_STEP = 3                 # frames between those neighbours
ALONE_STEP = 30.0             # grey levels: the one change of a picture that is a cut by itself, in whatever turmoil it stands ...
ALONE_OVER = 4.0              # ... when it is so many times the changes right before and right after it ...
ALONE_ACROSS = 0.5            # ... and the pictures on its two sides have no more than this in common
CLEAR_APART = 0.2              # seconds to the next cut
PROBE_ROWS = 36                # of the pictures ``frame_changes`` reads
LIVE_ROW = 24                  # levels: a row that never gets brighter is a black bar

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
    places = sorted(int(np.searchsorted(stamps, cut)) for cut in hard) if fx_env.aim_enabled() else []
    for cut in hard:
        after = int(np.searchsorted(stamps, cut))
        if not 0 < after < count:
            continue
        # A transition takes up to three frames: compare the frames either side of it.
        low, high = max(0, after - 2), min(count - 1, after + 1)
        # A graphic that flickers right before the cut is not the cut: its frames do not count the change of the other.
        low = max([low, *(place for place in places if place < after)])
        high = min([high, *(place - 1 for place in places if place > after)])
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


def _tracked(boxes: Sequence[Sequence[float]], x: float, width: int) -> Optional[Sequence[float]]:
    """The largest of ``boxes`` whose middle is the tracked ``x``."""
    here = [box for box in boxes if abs(box[0] + box[2] / 2 - x) <= 0.002 * width]
    return max(here, key=lambda box: box[2] * box[3], default=None)


def _still_there(face: Optional[Sequence[float]], boxes: Sequence[Sequence[float]], width: int) -> bool:
    if face is None:
        return False
    x, y, w, h = face
    for bx, by, bw, bh in boxes:
        small, large = sorted((w * h, bw * bh))
        if (abs(bx + bw / 2 - x - w / 2) <= SAME_FACE_SHIFT * width and abs(by + bh / 2 - y - h / 2) <= h
                and large <= SAME_FACE_SIZE * small):
            return True
    return False


def subject_jumps(track: Sequence[Tuple[Any, ...]], cuts: Sequence[float], width: int,
                  face_samples: Sequence[Tuple[Any, ...]] = ()) -> List[float]:
    """Sample times, away from the known cuts, at which the tracked face is elsewhere or another size. Where ``face_samples``
    show that the face it was is still there, or that the face it is now was there already, only the choice between the two changed."""
    found: List[float] = []
    seen = {float(time): boxes for time, boxes in face_samples}
    for (before_t, before_x, before_area), (time, x, area) in zip(track, track[1:]):
        if before_x is None or x is None or time - before_t > 0.5:
            continue
        if any(abs(time - cut) < JUMP_KNOWN for cut in cuts):
            continue
        small, large = sorted((float(before_area), float(area)))
        if abs(x - before_x) >= JUMP_MIN_SHIFT * width or (small > 0 and large >= JUMP_MIN_SIZE * small):
            before, now = seen.get(float(before_t), ()), seen.get(float(time), ())
            if _still_there(_tracked(before, before_x, width), now, width) or _still_there(_tracked(now, x, width), before, width):
                continue
            found.append(float(time))
    return found if len(found) <= MAX_JUMPS else []


def cuts_of_short_shots(cuts: Sequence[float], hard: Sequence[HardCut]) -> List[float]:
    """The unmistakable ``hard`` cuts close to one of ``cuts`` that no sample gave away."""
    return [
        time for time, strength in hard
        if strength >= SURE_CUT and all(abs(time - cut) >= SHORT_SHOT[0] for cut in cuts) and any(abs(time - cut) <= SHORT_SHOT[1] for cut in cuts)
    ]


def clear_cuts(times: Sequence[float], frames: np.ndarray, hard: Sequence[float]) -> List[float]:
    """The ``hard`` cuts after which the picture is another one, however dark or lively it is."""
    count = min(len(times), len(frames))
    if count < 4 * CLEAR_STEP:
        return []
    pictures = frames[:count].reshape(count, PROBE_ROWS, -1)
    live = pictures.max(axis=(0, 2)) > LIVE_ROW
    flat = (pictures[:, live] if live.sum() >= PROBE_ROWS // 3 else pictures).reshape(count, -1)
    stamps = np.asarray(times[:count], dtype=np.float64)

    def shape(i: int) -> np.ndarray:
        row = flat[i].astype(np.float32)
        row -= row.mean()
        return row / max(float(np.sqrt((row ** 2).sum())), 1e-3)

    found: List[float] = []
    for cut in hard:
        after = int(np.searchsorted(stamps, cut))
        low, high = after - 2, after + 1
        if low < CLEAR_STEP or high + CLEAR_STEP >= count:
            continue
        before2, before, behind, behind2 = (shape(i) for i in (low - CLEAR_STEP, low, high, high + CLEAR_STEP))
        across = max(float(a @ b) for a in (before2, before) for b in (behind, behind2))
        same = min(float(before2 @ before), float(behind @ behind2))
        if across < CLEAR_ACROSS and same - across >= CLEAR_MARGIN and (not found or cut - found[-1] >= CLEAR_APART):
            found.append(float(cut))
    return found


def cuts_alone(times: Sequence[float], frames: np.ndarray) -> List[float]:
    """Cuts into turmoil: a cook, and from one frame to the next a pan that is tossed. What moves half a second later says
    nothing against a cut whose neighbours are calm."""
    count = min(len(times), len(frames))
    if count < 8:
        return []
    flat = frames[:count].reshape(count, -1).astype(np.float32)
    steps = np.abs(np.diff(flat, axis=0)).mean(axis=1)

    def alike(a: int, b: int) -> float:
        one, two = flat[a] - flat[a].mean(), flat[b] - flat[b].mean()
        return float(one @ two) / max(float(np.sqrt((one ** 2).sum() * (two ** 2).sum())), 1e-3)

    return [(float(times[i]) + float(times[i + 1])) / 2 for i in range(2, count - 4)
            if steps[i] >= ALONE_STEP and steps[i] >= ALONE_OVER * max(steps[i - 1], steps[i + 1], 1.0)
            and max(alike(i, i + 1), alike(i, i + 3), alike(i - 2, i + 1)) <= ALONE_ACROSS]


def every_frame(input_path: Path, *, clip_start: float = 0.0, clip_duration: Optional[float] = None,
                keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
                output_offsets: Optional[Sequence[float]] = None) -> Tuple[List[HardCut], List[float]]:
    """All hard cuts of the clip with their strength, and those among them that are clear on their own."""
    from . import interview_layout

    whole: Slice = {}
    if keep_ranges and len(keep_ranges) >= 2:
        whole = {"keep_ranges": keep_ranges, **({"output_offsets": output_offsets} if output_offsets is not None else {})}
    elif clip_duration is not None:
        whole = {"clip_start": clip_start, "clip_duration": clip_duration}
    times, frames = interview_layout.frame_changes(input_path, **whole)
    hard = interview_layout.precise_cuts(times, frames, [])
    alone = cuts_alone(times, frames)
    hard = sorted([*hard, *(cut for cut in alone if all(abs(cut - known) > 0.02 for known in hard))])
    clear = clear_cuts(times, frames, hard)
    return _with_strength(times, frames, hard), sorted([*clear, *(cut for cut in alone if all(abs(cut - known) >= CLEAR_APART for known in clear))])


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
        jumps = [t for t in subject_jumps(track, inside, width, face_samples) if 0 < t < duration] if width > 0 else []
        clear: List[float] = []
        if fx_env.aim_enabled():
            hard, clear = every_frame(input_path, **slice_kwargs)
        elif not inside and not jumps:
            return unchanged
        else:
            hard = hard_cuts_near(input_path, [*inside, *jumps], duration, **slice_kwargs)
        result = on_exact_cuts(cuts, hard, track, face_samples, context, jumps)
        if missed := [cut for cut in clear if 0 < cut < duration and all(abs(cut - known) >= CLEAR_APART for known in result[0])]:
            logger.info("Cuts that only every frame shows: %s", [round(cut, 2) for cut in missed])
            result = (sorted([*result[0], *missed]), *result[1:])
        if fx_env.aim_enabled() and (short := cuts_of_short_shots(result[0], hard)):
            result = (sorted([*result[0], *short]), *result[1:])
    except Exception as exc:  # noqa: BLE001 - the layout is planned on the sampled cuts
        logger.warning("Frame-accurate cut search failed (%s); switching on sampled cuts", exc)
        return unchanged
    if result[0] != list(cuts):
        logger.info("Scene cuts on their frames: %s", [round(c, 3) for c in result[0]])
    return result

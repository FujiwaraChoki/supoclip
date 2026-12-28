"""Where the picture changes at a cut in the speech.

A short is cut on words, and the recording changes shot when it likes. So a stretch often begins with the last moment of
one shot, or ends with the first moment of another: a face for a third of a second, then something else. Nobody sees what
it was, everybody sees that something was wrong. An editor lets the picture change a little before or after the sound
there: the shot that is on goes on over the next words, or the next one is seen before it is heard. ``find`` looks for such
places, and ``laid_over`` does that in the cut itself, before anything is framed. Where the shot next to the cut is too short for it, and at the
two ends of the clip, the nearest frame of the clip's own shot stands still for that moment.

The sound, the length and every word keep their time."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

import numpy as np

from .common import logger
from .edge_shots import CUT_MIN_DIFF, single_cut

Range = tuple[float, float]

FLASH = 0.7                 # seconds: a shot this short at a cut is one nobody has the time to see
STANDS = 0.5                # ... and this long a picture may stand still
SHOWN = 0.6                 # seconds the shot next to it is seen at least
LEAST = 0.03
LOOK = 1.2                  # seconds looked at on each side of a cut
RATE = 50                   # frames a second in them
AWAY = 0.06                 # seconds from a cut in the recording: no frame that shows both shots
WIDTH, HEIGHT = 160, 90
MOST = 24                   # places in one clip


@dataclass(frozen=True)
class Fill:
    start: float            # on the clip
    end: float
    source: float           # seconds into the recording
    moves: bool = True      # False: that one frame, standing still


def _frames(path: Path, start: float, end: float) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-ss", f"{max(0.0, start):.3f}", "-t",
                          f"{end - start:.3f}", "-threads", "2", "-i", str(path), "-an", "-sn", "-vf",
                          f"fps={RATE}:start_time=0,scale={WIDTH}:{HEIGHT}:flags=fast_bilinear", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
                         capture_output=True, timeout=90, check=False).stdout
    count = len(raw) // (WIDTH * HEIGHT)
    return np.frombuffer(raw, np.uint8, count=count * WIDTH * HEIGHT).reshape(count, HEIGHT, WIDTH).astype(np.int16)


def _one_shot(frames: np.ndarray) -> bool:
    return len(frames) > 1 and float(np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2)).max()) < CUT_MIN_DIFF


def _alike(one: np.ndarray, other: np.ndarray) -> bool:
    return bool(len(one) and len(other)) and float(np.abs(one[-1] - other[0]).mean()) < CUT_MIN_DIFF


def plan(ranges: Sequence[Range], offsets: Sequence[float], frames: Callable[[float, float], np.ndarray]) -> tuple[list[Fill], list[float]]:
    """What is shown instead of the slivers, and when the picture now changes at each join."""
    first, last = [0.0] * len(ranges), [0.0] * len(ranges)       # seconds of another shot at the beginning and the end of each range
    for i, (start, end) in enumerate(ranges):
        reach = min(LOOK, end - start)
        if reach < SHOWN + LEAST:
            continue
        cut = single_cut(frames(start, start + reach))
        if cut is not None and LEAST < cut / RATE <= FLASH and end - start - cut / RATE >= SHOWN:
            first[i] = cut / RATE
        looked = frames(end - reach, end)
        cut = single_cut(looked)
        if cut is not None and LEAST < (length := (len(looked) - cut) / RATE) <= FLASH and end - start - length - first[i] >= SHOWN:
            last[i] = length

    fills: list[Fill] = []
    if LEAST < first[0] <= STANDS:
        fills.append(Fill(0.0, first[0], ranges[0][0] + first[0] + AWAY / 2, False))
    joins: list[float] = []
    for i in range(1, len(ranges)):
        (_, stops), (begins, _), at = ranges[i - 1], ranges[i], float(offsets[i])
        before, after, changes = last[i - 1], first[i], at
        if before and after:
            if before + after <= STANDS:
                fills.append(Fill(at - before, at + after, stops - before - AWAY, False))
                changes = at + after
            elif not _alike(frames(stops - 2 * AWAY, stops), frames(begins, begins + 2 * AWAY)):
                if before <= STANDS:
                    fills.append(Fill(at - before, at, stops - before - AWAY, False))
                if after <= STANDS:
                    fills.append(Fill(at, at + after, begins + after + AWAY / 2, False))
        elif before:
            if begins - before - AWAY >= 0 and _one_shot(frames(begins - before - AWAY, begins + 2 * AWAY)):
                fills.append(Fill(at - before, at, begins - before))
                changes = at - before
            elif before <= STANDS:
                fills.append(Fill(at - before, at, stops - before - AWAY, False))
        elif after:
            if _one_shot(frames(stops - 2 * AWAY, stops + after + AWAY)):
                fills.append(Fill(at, at + after, stops))
                changes = at + after
            elif after <= STANDS:
                fills.append(Fill(at, at + after, begins + after + AWAY / 2, False))
        joins.append(changes)
    if LEAST < last[-1] <= STANDS:
        over = float(offsets[-1]) + ranges[-1][1] - ranges[-1][0]
        fills.append(Fill(over - last[-1], over, ranges[-1][1] - last[-1] - AWAY, False))
    return fills, joins


def find(recording: Path, ranges: Sequence[Range], offsets: Sequence[float]) -> tuple[list[Fill], Optional[list[float]]]:
    """``plan`` for a clip of ``recording``: what its cut shows instead, and when the picture changes at each join. Nothing and None where
    the cut is fine as it is."""
    fills, joins = plan(ranges, offsets, lambda start, end: _frames(recording, start, end))
    if not fills or len(fills) > MOST:
        return [], None
    logger.info("cut_picture %s", " ".join(f"{fill.start:.2f}-{fill.end:.2f}{'' if fill.moves else ' stands'}" for fill in fills))
    return fills, joins


def laid_over(fills: Sequence[Fill], recording: Path, first_input: int, shown: str) -> tuple[list[str], list[str], str]:
    """Input arguments and filters that show ``fills`` in the cut picture ``shown``, and the label of what comes out: a part of the cut
    itself, so that the clip is encoded once."""
    inputs, graph = [], []
    for n, fill in enumerate(fills):
        length = fill.end - fill.start
        inputs += ["-threads", "4", "-ss", f"{max(0.0, fill.source):.3f}", "-t", f"{length + 0.1 if fill.moves else 0.2:.3f}", "-i", str(recording)]
        still = "" if fill.moves else f"trim=end_frame=1,tpad=stop_mode=clone:stop_duration={length + 0.1:.3f},"
        # tpad before setpts: ffmpeg 7.1 forgets the frame rate in setpts, and without one tpad adds nothing.
        graph.append(f"[{first_input + n}:v]{still}setpts=PTS-STARTPTS+{fill.start:.4f}/TB,setsar=1[fill{n}]")
        # Half a frame early, so that the first frame of the sliver is covered whichever way its time was rounded.
        graph.append(f"{shown}[fill{n}]overlay=eof_action=pass:enable='gte(t,{fill.start - 0.008:.4f})*lt(t,{fill.end - 0.008:.4f})'[filled{n}]")
        shown = f"[filled{n}]"
    return inputs, graph, shown

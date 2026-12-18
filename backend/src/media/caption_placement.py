"""Where the burned-in title goes when a person's head is in its place.

The hook title's home is the top of the frame. A full-height crop of a speaker framed against the top edge puts
the eyes there, and the title sat on them for its four seconds. The rule is the one Dynamic edits already draw
with (fx-core ``hook.ts`` ``placeHook``), so both renders agree:

- the title stays at the top unless it would cover a head there for more than a moment;
- then it goes right beneath that head, when there is room: clear of the captions and of every other head, and
  no lower than ``BENEATH_MAX``. Here it may also sit a little higher, as low as the captions allow, when the
  head is then clear (a large head in the upper tile of a stacked call);
- when that only holds until a camera cut, the title is judged on its opening shot and leaves at the cut (never
  before ``MIN_SHOWN_SECONDS``);
- without room it stays at the top.

``heads_in_composed_picture`` looks at the picture the layout actually composes (crop, pan, zoom, stack), so the
rule needs no knowledge of the layout that made it. ``place_title`` is pure.

Positions the layout or the user chose (a stacked seam, a studio offset) never come through here.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# (x, y, w, h) as fractions of the output frame.
Head = Tuple[float, float, float, float]
# (clip seconds, the heads in the picture then).
HeadSample = Tuple[float, Sequence[Head]]

# == fx-core HOOK_PLACE (frontend/src/lib/fx/core/hook.ts). Heights are fractions of the frame height.
MIN_HEAD = 0.05             # smaller faces are people in the background
COVER_SHARE = 0.18          # a head is covered when the title hides more than this share of its box ...
COVERED_SAMPLES = 0.25      # ... in at least this share of the samples
GAP = 0.02                  # between a chin and the title, and between the title and the captions
CUT_JUMP = 0.1              # the main head moving this far between two samples is a camera cut
MIN_SHOWN_SECONDS = 2.2     # a title that leaves at a camera cut still shows this long
BENEATH_MAX = 0.64          # a title beneath a head ends no lower than this
# Not in fx-core: stepping below text the source burned in may take the title this low (captions permitting).
BELOW_TEXT_MAX = 0.70

PROBE_FPS = 4.0
PROBE_SIZE = (360, 640)     # the composed 9:16 picture, scaled down for the detector


@dataclass(frozen=True)
class TitlePlacement:
    """``top`` is the title block's top edge (height fraction); ``end`` when it leaves (clip seconds)."""
    top: float
    slot: str               # "top" | "beneath"
    end: float


def _covered_share(card: Head, head: Head) -> float:
    """Share of ``head`` hidden by ``card`` (both in fractions of the same frame, so the same as in pixels)."""
    x0, y0 = max(card[0], head[0]), max(card[1], head[1])
    x1, y1 = min(card[0] + card[2], head[0] + head[2]), min(card[1] + card[3], head[1] + head[3])
    if x1 <= x0 or y1 <= y0 or head[2] <= 0 or head[3] <= 0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / (head[2] * head[3])


def _people(samples: Sequence[HeadSample], start: float, end: float) -> List[Tuple[float, List[Head]]]:
    out = []
    for t, heads in samples:
        if t < start - 0.2 or t > end + 0.2:
            continue
        out.append((min(max(float(t), start), max(start, end - 1e-3)),
                    [tuple(float(v) for v in head[:4]) for head in heads if len(head) >= 4 and head[3] >= MIN_HEAD]))
    return sorted(out, key=lambda sample: sample[0])


def head_cuts(samples: Sequence[HeadSample], aspect: float = 9 / 16) -> List[float]:
    """Camera cuts as the heads show them: the largest head jumps, changes size, appears or goes."""
    def main(heads: Sequence[Head]) -> Optional[Head]:
        return max(heads, key=lambda head: head[3], default=None)

    cuts: List[float] = []
    for (_t0, before), (t1, after) in zip(samples, samples[1:]):
        a, b = main(before), main(after)
        if a is None and b is None:
            continue
        if (a is None or b is None
                or abs(a[1] + a[3] / 2 - b[1] - b[3] / 2) > CUT_JUMP
                or abs(a[0] + a[2] / 2 - b[0] - b[2] / 2) * aspect > CUT_JUMP
                or max(a[3], b[3]) > 1.5 * min(a[3], b[3])):
            cuts.append(t1)
    return cuts


def place_title(
    samples: Sequence[HeadSample],
    *,
    home_top: float,
    block_width: float,
    block_height: float,
    start: float,
    end: float,
    caption_top: Optional[float] = None,
    cuts: Sequence[float] = (),
    avoid: Sequence[Tuple[float, float]] = (),
    aspect: float = 9 / 16,
) -> TitlePlacement:
    """Where a title block of ``block_width`` x ``block_height`` (frame fractions, centred) goes.

    ``samples`` are the heads in the composed picture while the title shows; ``caption_top`` is the top edge of
    the highest caption line shown in that time. ``cuts`` are cuts known from elsewhere (a change of caption row).
    ``avoid`` are rows (top, bottom) holding text the source burned in: beneath a head the title goes below such
    rows when there is room, and over them rather than back onto the face when there is not.
    """
    stay = TitlePlacement(home_top, "top", end)
    people = _people(samples, start, end)
    if not people or block_height <= 0 or block_width <= 0:
        return stay
    x = (1.0 - min(1.0, block_width)) / 2

    def card(top: float) -> Head:
        return (x, top, min(1.0, block_width), block_height)

    def covered(top: float, until: float) -> Tuple[List[Head], bool]:
        shown = [heads for t, heads in people if t < until]
        hits = [[head for head in heads if _covered_share(card(top), head) > COVER_SHARE] for heads in shown]
        hits = [heads for heads in hits if heads]
        return [head for heads in hits for head in heads], bool(shown) and len(hits) >= COVERED_SAMPLES * len(shown)

    def below_text(top: float) -> float:
        for text_top, text_bottom in sorted(avoid):
            if top + block_height + GAP > text_top and top < text_bottom + GAP:
                top = text_bottom + GAP
        return top

    if not covered(home_top, end)[1]:
        return stay
    every_cut = sorted({*cuts, *head_cuts(people, aspect)}, reverse=True)
    ends = [end] + [cut for cut in every_cut if cut - start >= MIN_SHOWN_SECONDS and cut < end - 0.1]
    def lowest(limit: float) -> float:
        return limit if caption_top is None else min(limit, caption_top - GAP)

    for until in ends:
        heads, covers = covered(home_top, until)
        if not covers:
            continue        # this shot alone would not have moved it
        top = max(head[1] + head[3] for head in heads) + GAP
        stepped = below_text(top)
        candidates = [(top, BENEATH_MAX)] if stepped == top else [(stepped, BELOW_TEXT_MAX), (top, BENEATH_MAX)]
        # Not in fx-core: a large head leaves no room between its chin and the captions (the upper tile of a
        # stacked call). The title then sits as low as the captions allow, where it only touches the chin.
        raised = lowest(BENEATH_MAX) - block_height
        if home_top < raised < top:
            candidates.append((raised, BENEATH_MAX))
        for candidate, limit in candidates:
            if candidate + block_height <= lowest(limit) + 1e-9 and not covered(candidate, until)[1]:
                return TitlePlacement(candidate, "beneath", until)
    return stay


def title_above_row(
    samples: Sequence[HeadSample],
    *,
    row_top: float,
    block_width: float,
    block_height: float,
    start: float,
    end: float,
) -> Optional[float]:
    """The top edge of a title set just above a caption row, or None when that is no place for it.

    A stacked two-shot has one clear row, the seam, and both the title and the captions want it. The title used
    to take it and the captions waited four seconds on the lower person's collar, then jumped. Here the captions
    keep the seam from the first word and the title sits on top of them, in the upper panel beneath its speaker,
    as long as it covers no head there. None without samples (nothing is known about the picture).
    """
    people = _people(samples, start, end)
    top = row_top - GAP - block_height
    if not people or block_height <= 0 or top < 0:
        return None
    card = ((1.0 - min(1.0, block_width)) / 2, top, min(1.0, block_width), block_height)
    hits = sum(any(_covered_share(card, head) > COVER_SHARE for head in heads) for _t, heads in people)
    return None if hits >= COVERED_SAMPLES * len(people) else top


def _probe_graph(video_filter: str, mode: str, tail: str, source: str = "[0:v]") -> str:
    """The layout's own graph with ``tail`` on its output, reading ``source``."""
    if mode != "complex":
        return f"{source}{video_filter},{tail}[title_probe]"
    graph = video_filter
    if source != "[0:v]":
        reads = graph.count("[0:v]")
        if reads > 1:
            labels = [f"[tprobe{i}]" for i in range(reads)]
            fresh = iter(labels)
            graph = f"{source}split={reads}{''.join(labels)};" + re.sub(r"\[0:v\]", lambda _m: next(fresh), graph)
        else:
            graph = graph.replace("[0:v]", source)
    return f"{graph};[vout]{tail}[title_probe]"


def heads_in_composed_picture(
    video_path: Path,
    video_filter: str,
    mode: str,
    end: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    detect: Optional[Callable[[np.ndarray], Sequence[Sequence[float]]]] = None,
) -> List[HeadSample]:
    """The heads in the first ``end`` seconds of the picture ``video_filter`` composes, ``PROBE_FPS`` times a second.

    Runs the layout's own graph on that stretch only (the slicing arguments are the render's), so crops, pans,
    zooms and stacked panels are all accounted for. ``detect`` returns (x, y, w, h, ...) boxes in a BGR frame's
    pixels; YuNet by default. [] when no detector is available. Raises when ffmpeg fails.
    """
    from .ffmpeg import build_analysis_range_args, resolve_ffmpeg_threads

    if detect is None:
        from .face_detection import open_yunet_detector

        detector = open_yunet_detector()
        if detector is None:
            return []
        detect = detector.detect
    width, height = PROBE_SIZE
    seconds = max(0.5, float(end))
    frames = max(1, int(round(seconds * PROBE_FPS)))
    tail = f"fps={PROBE_FPS:g},scale={width}:{height}:flags=bilinear,format=bgr24"
    threads = ["-threads", str(resolve_ffmpeg_threads())]
    if keep_ranges and len(keep_ranges) >= 2:
        in_args, range_filter = build_analysis_range_args(video_path, keep_ranges, "", output_offsets)
        graph = f"{range_filter[1]};{_probe_graph(video_filter, mode, tail, '[aout]')}"
        command = ["ffmpeg", "-v", "error", "-nostdin", *in_args, "-an", "-sn", *threads]
    else:
        seek: List[str] = []
        if clip_duration is not None:
            seek = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{min(float(clip_duration), seconds + 0.5):.3f}"]
        else:
            seek = ["-t", f"{seconds + 0.5:.3f}"]
        graph = _probe_graph(video_filter, mode, tail)
        command = ["ffmpeg", "-v", "error", "-nostdin", *seek, "-i", str(video_path), "-an", "-sn", *threads]
    command += ["-filter_complex", graph, "-map", "[title_probe]", "-frames:v", str(frames), "-f", "rawvideo", "-"]
    result = subprocess.run(command, capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-500:])
    size = width * height * 3
    data = np.frombuffer(result.stdout, dtype=np.uint8)
    pictures = data[:len(data) // size * size].reshape(-1, height, width, 3)
    samples: List[HeadSample] = []
    for index, picture in enumerate(pictures):
        heads = [
            (float(face[0]) / width, float(face[1]) / height, float(face[2]) / width, float(face[3]) / height)
            for face in detect(picture)
        ]
        samples.append((index / PROBE_FPS, heads))
    return samples

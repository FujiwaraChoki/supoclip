"""Per-shot 9:16 composition for sit-down interviews.

A two-person interview edit cuts between a wide two-shot and single
close-ups. No single 9:16 crop shows both people in the two-shot, so the
generic planner kept that shot (and, through its hysteresis, the whole clip)
as a letterboxed full frame. This module composes every camera shot on its
own and switches only at the edit:

- ``pair``: two people too far apart for one crop. Each gets a face-centred
  1080x960 panel, stacked with the left-hand person on top. The panels last
  only while both are in the picture and nobody is in both panels: where a
  handheld shot closes in on one person or someone leaves, the layout changes
  to that person's ``single`` crop on the spot, without waiting for a cut
  (``_settle_pair``). Three or four
  people in a row (a table, a booth, friends walking) are divided at the
  widest gap between them: the left-hand people share the top panel and the
  right-hand people the bottom one, so everyone is on screen once and the
  frame is full (reason ``group``).
- ``single``: one person (or two people close enough to share a crop) in a
  tight, head-and-shoulders 9:16 crop.
- ``cover``: footage without a close subject (a plate of food, a product, a
  street, a distant figure, a crowd or a group that cannot be divided into
  two panels) fills the frame with a full-height 9:16 crop on what is in
  focus, on the lone small face, or on the part of the group that shares one
  crop. Reported as ``single`` with reason ``cover``: to captions and the
  hook title it is a frame-filling crop like any other.
- ``fit``: content, confirmed by reading the frame: a document, a tweet, a
  quiz card, a labelled chart or screenshot keeps the whole picture on a
  blurred background (``scene_context.content_reason``). Nothing else does.

Crops follow their face with the same eased, dead-zoned trajectory as the
tracked crop, so a tripod shot stays still and a handheld one is followed.
Every return to the same camera setup gets the same zoom.

It only takes over clips that contain a real two-shot (see
``plan_interview_layout``); calls, reactions, slides and sports keep their
existing layouts. A lone person whose face would otherwise be staged on a
blurred frame gets the same ``single`` crop (``plan_solo_layout``, chosen by
``talking_head_layout``). Diarized speaker cuts are not used here:
both people stay on screen whenever the camera shows both.

The filter decodes the input once: each composition reads only its own time
range (``trim``) and the pieces are joined with ``concat``. It reads no other
file, so the plan can be stored and replayed by the editor.
"""

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import re
import subprocess
import tempfile

import numpy as np

from ..edit_fx import env as fx_env
from .motion_crop import precision_crop

from .common import HOOK_TITLE_SECONDS, UPSCALE_SHARPEN_FILTER, logger
from .ffmpeg import clamp_even, round_to_even
from .framing_report import foreground
from .people_path import people_path
from .scene_context import COVER_MIN_CAMERA_MOTION, content_reason

Box = Tuple[float, float, float, float]
FaceFrame = Tuple[float, Sequence[Box]]

OUT_W = 1080
OUT_H = 1920
PANEL_H = OUT_H // 2

# Largest source-to-output enlargement. A 1080p source keeps a sharp picture
# up to about 2.25x with the upscale sharpen.
MAX_UPSCALE = 2.25
# Two people sitting close may need a narrower panel than that allows, so the
# neighbour's face stays out of it; never beyond this.
MAX_PANEL_UPSCALE = 2.6
# Face box height as a share of a single crop's height (head and shoulders).
SINGLE_FACE_FRAC = 0.25
# Face box height as a share of a stacked panel's height.
PANEL_NEIGHBOUR = 1.25       # of the way between two heads: as wide as the panel of one of them gets ...
PANEL_FACE_MOST = 0.42       # ... unless their face would be taller than this in it
PANEL_FACE_FRAC = 0.32
# Where the face-box centre sits, as a share of the crop height from the top.
# The eyes sit a little above the box centre, near the upper third.
SINGLE_FACE_Y = 0.36
TOP_PANEL_FACE_Y = 0.42
BOTTOM_PANEL_FACE_Y = 0.38
CAPTIONED_PANEL_FACE_Y = 0.30   # the same under Fleece's captions, which run across the middle of this panel: the chin stays above them
# Space kept above the face box for hair, caps and headroom, in face heights.
HEADROOM_FACES = 0.6
BOTTOM_HEADROOM_FACES = 0.45

# A person is a face cluster present in at least this share of a shot's
# samples, at least MIN_FACE_H_FRAC of the frame height tall.
CLUSTER_SUPPORT = 0.5
MIN_FACE_H_FRAC = 0.07
# A lone face needs this share of the frame height for a single crop.
SINGLE_MIN_FACE_H_FRAC = 0.11
# Two people form a pair when the smaller face is at least this share of the
# larger one's height and their face centres are vertically close.
PAIR_MIN_SIZE_RATIO = 0.6
PAIR_MAX_DY_FRAC = 0.3
# Two faces closer than this share of a full-height 9:16 crop share one crop.
SHARED_CROP_SPAN = 0.85
# A graphic (or its absence) must last this many samples before a shot is
# divided at its onset, so one noisy frame never flips the layout.
GRAPHIC_MIN_SAMPLES = 3
# A stretch of a shot this short beside a graphic shows the graphic layout too.
GRAPHIC_ABSORB_SECONDS = 2.0
# Analysis samples this close to a cut are ambiguous and are not classified.
CUT_GUARD_SECONDS = 0.05
# A change in how many people are on screen, without a detected cut, must
# last this many samples before the shot is divided (a missed edit, not a
# guest turning away for a moment).
FACE_STATE_MIN_SAMPLES = 6
# Stacked panels are shown only while both sides are on screen and no face sits in both panels (``_settle_pair``).
# A person the detector loses for at most this long in the middle of a two-shot is still there (a turned head, a
# hand over the face): the panels hold. In a still shot they hold however long it lasts: nobody left, the
# detector lost a profile. In a moving shot a longer absence, or one at either end, means the camera left them.
PAIR_BRIDGE_SECONDS = 0.7
PAIR_BACK_SECONDS = 4.0          # ... and a longer absence, where both stand to each other as before it
PAIR_EDGE_BRIDGE_SECONDS = 0.34
# A stretch of stacked panels shorter than this is not worth two layout changes: it stays a single crop.
PAIR_MIN_RUN_SECONDS = 1.0
# One face inside both panels for this long is a real double, not one stray detection.
PAIR_DOUBLE_SECONDS = 0.15
# How long after the last sample that showed both people the panels may stay (about a frame): the time up to the
# next sample is unknown, and a single crop is right either way.
PAIR_HOLD_SECONDS = 0.04
# An undetected person is gone when the picture inside their panel is a different place: the mean 8-bit change
# of that region (on the cut probe's thumbnails) since they were last seen. Someone who only turned away leaves
# the region nearly as it was. Without thumbnails, a sample this different from the one before means a moving camera.
PANEL_GONE_DIFF = 18.0
MOVING_MIN_DIFFERENCE = 32.0
# Shots with two people are sampled again at this rate, so the change between stacked and single lands within a
# few frames of the moment and a crop can follow someone through a fast move. Longer clips keep the 3 fps samples.
DENSE_FPS = 10.0
DENSE_MAX_SECONDS = 180.0
# A crop whose eased path leaves its face further than this share of the crop from where it should be has lost
# them (a whip pan, someone crossing the frame): it follows the face directly instead.
FOLLOW_MAX_ERROR = 0.22
# A shot this short where nobody was found keeps its neighbour's composition.
FLASH_SECONDS = 0.5
# The clip needs this much two-shot before the interview layout takes over.
PAIR_MIN_SECONDS = 1.5
# The same camera setup across shots: centres within this share of the width
# and face heights within this ratio share one zoom.
SETUP_CENTRE_TOLERANCE = 0.05
SETUP_SIZE_TOLERANCE = 0.2
# Frame size of the full-rate decode that places cuts on the exact frame.
CUT_PROBE_W = 64
CUT_PROBE_H = 36
# A cut: a change of the picture (mean 8-bit difference) at least this large
# over at most CUT_MAX_FRAMES frames, CUT_SPIKE_RATIO times the local motion
# and CUT_PEAK_RATIO times the frame changes either side (pans and dissolves
# do not count).
CUT_MIN_DIFF = 10.0
CUT_MAX_FRAMES = 3
CUT_SPIKE_RATIO = 2.5
CUT_PEAK_RATIO = 1.8
# Faces that start below this share of the frame height look like webcam
# tiles: a clip that only ever shows such a pair keeps the call stack.
WEBCAM_FACE_TOP = 0.3


# Output y of the seam between the two stacked panels (each 1080x960).
PAIR_SEAM_Y = 0.5

# A row of three or four people is divided into two panels. Their faces sit
# within PAIR_MAX_DY_FRAC of each other (a 2x2 call grid does not), the
# smallest is at least this share of the largest, and each side's faces plus
# this margin (as a share of their span) fit a 9:8 panel.
GROUP_MAX_PEOPLE = 4
GROUP_MIN_SIZE_RATIO = 0.45
GROUP_PANEL_MARGIN = 1.2
# Two clusters that never appear together, this many face widths apart at
# most and of similar size, are one person who moved.
CLUSTER_JOIN_WIDTHS = 1.6
CLUSTER_JOIN_SIZE_RATIO = 0.6
# A third or fourth person seen less than this share of the shot (a passer-by,
# a stray detection) is left out when the row cannot be divided with them.
GROUP_MEMBER_SUPPORT = 0.75
# A face box this close to the left or right frame edge is cut by the frame.
EDGE_CUT_FRAC = 0.015
# A person seen in only one sample of a longer shot is a stray detection.
CLUSTER_MIN_SAMPLES = 2
# The two people of a pair are on screen together in this share of the shot.
PAIR_MIN_TOGETHER = 0.3
# Two faces this many times the height of every other one are a two-shot with small faces around it.
PROMINENT_SIZE_RATIO = 1.6
# Cover: mean 8-bit change between analysis samples that marks live footage
# even where the motion measurement gave up (a whip pan, a fast handheld move).
# A face cluster this steady in a shot without a close subject is its subject.
COVER_FACE_SUPPORT = 0.6
# A lone subject is background when this share of its samples also show a face this many times its height.
BACKGROUND_SIZE_RATIO = 1.25
BACKGROUND_RATE = 0.6

# Over the shoulder at equal size: the person facing the lens has both eyes apart (their spacing is
# FACING_MIN_EYE_RATIO of the face's width or more). On the back of a head the detector still fires,
# with the eyes and the corners of the mouth drawn together (both at or under the TURNED ratios). A
# person in profile, who may well be the one speaking, keeps a visible mouth width and is not "behind";
# two people in profile (a side-on two-shot) keep their panels.
FACING_MIN_EYE_RATIO = 0.27
TURNED_MAX_EYE_RATIO = 0.12
TURNED_MAX_MOUTH_RATIO = 0.1
# A layout that changes where the camera did not cut (someone leaves a two-shot, a face is lost and
# found again) holds at least this long on both sides. Shorter than that it is a flash of another
# framing in one continuous shot, and the stretch stays with the neighbour it was not cut from.
UNCUT_HOLD_SECONDS = 1.2
# A change this close to a camera cut is on that cut.
CUT_MATCH_SECONDS = 0.12
# Frames looked at per two-shot, and their width, for that test.
FACING_PROBE_FRAMES = 5
FACING_PROBE_WIDTH = 960


# A lone person on camera (``plan_solo_layout``) gets the single crop only when
# its face centre lands at or above this share of the output height; lower,
# the face cannot be lifted without zooming past the upscale cap.
SOLO_MAX_FACE_Y = 0.48
# A solo crop may enlarge at most this much. Any 9:16 crop of a 720p source
# is 1920/720 = 2.67x (the plain tracked crop is too); smaller sources would
# turn to mush, so they keep the staged layout.
SOLO_MAX_UPSCALE = 2.7

@dataclass
class Segment:
    start: float
    end: float
    kind: str = "fit"
    reason: str = ""
    # Median face boxes of the people framed, left to right; after pooling,
    # the camera setup's boxes (they fix each crop's zoom).
    people: List[Box] = field(default_factory=list)
    # Per person, the face box at each sample time (for tracking).
    tracks: List[Dict[float, Box]] = field(default_factory=list)
    times: List[float] = field(default_factory=list)
    graphic: bool = False
    # Centre (0-1 of the width) of a ``cover`` crop.
    cover_x: float = 0.5
    # Keyframes (time, left edge) of a ``cover`` crop that follows the shot's people (``people_path``).
    cover_path: List[Tuple[float, float]] = field(default_factory=list)
    # Per stacked panel, the face track of every person in it (``tracks`` holds one box around them all).
    members: List[List[Dict[float, Box]]] = field(default_factory=list)
    # A single crop ``_settle_pair`` cut out of a two-shot: its panels were checked and must not come back.
    settled: bool = False
    protected: List[float] = field(default_factory=list)


def _median_box(boxes: Sequence[Box]) -> Box:
    arr = np.asarray(boxes, dtype=float)
    return tuple(float(v) for v in np.median(arr, axis=0))  # type: ignore[return-value]


def _two_sizes(person: Dict[str, Any]) -> bool:
    """Whether a quarter of a "face"'s samples are under half its usual height: a camera inset and what is around it."""
    heights = [box[3] for box in person["track"].values()]
    return bool(np.percentile(heights, 25) < 0.5 * np.median(heights))


def _centre(box: Box) -> Tuple[float, float]:
    return box[0] + box[2] / 2, box[1] + box[3] / 2


def _clusters(
    samples: Sequence[FaceFrame], width: int, height: int
) -> List[Dict[str, Any]]:
    """Group a shot's face boxes by horizontal position, most supported first."""
    clusters: List[Dict[str, Any]] = []
    min_h = height * MIN_FACE_H_FRAC * 0.7
    for t, faces in samples:
        for box in sorted(faces, key=lambda b: b[2] * b[3], reverse=True):
            if box[3] < min_h:
                continue
            cx = box[0] + box[2] / 2
            best, nearest = None, 0.0
            for cluster in clusters:
                if t in cluster["track"]:
                    continue
                # A person is where they were last seen (a handheld camera
                # pans, people lean and walk) or at their usual place.
                distance = min(abs(cx - cluster["cx"]), abs(cx - cluster["last"]))
                reach = max(width * 0.06, 0.8 * max(box[2], cluster["w"]))
                if distance <= reach and (best is None or distance < nearest):
                    best, nearest = cluster, distance
            if best is None:
                best = {"cx": cx, "last": cx, "w": box[2], "track": {}}
                clusters.append(best)
            best["track"][t] = tuple(float(v) for v in box)
            best["last"] = cx
            boxes = list(best["track"].values())
            best["cx"] = float(np.median([b[0] + b[2] / 2 for b in boxes]))
            best["w"] = float(np.median([b[2] for b in boxes]))
    # One person lost for a moment and found a little further along (they
    # leaned over, the camera swung) is two clusters that never share a
    # sample: join them, nearest first.
    while True:
        joins = [
            (abs(a["cx"] - b["cx"]), i, j)
            for i, a in enumerate(clusters) for j, b in enumerate(clusters[i + 1:], i + 1)
            if not set(a["track"]) & set(b["track"])
            and abs(a["cx"] - b["cx"]) <= CLUSTER_JOIN_WIDTHS * max(a["w"], b["w"])
            and min(a["w"], b["w"]) >= CLUSTER_JOIN_SIZE_RATIO * max(a["w"], b["w"])
        ]
        if not joins:
            break
        _, i, j = min(joins)
        clusters[i]["track"].update(clusters.pop(j)["track"])
        boxes = list(clusters[i]["track"].values())
        clusters[i]["cx"] = float(np.median([b[0] + b[2] / 2 for b in boxes]))
        clusters[i]["w"] = float(np.median([b[2] for b in boxes]))
    total = max(1, len(samples))
    for cluster in clusters:
        cluster["support"] = len(cluster["track"]) / total
        cluster["box"] = _median_box(list(cluster["track"].values()))
    clusters.sort(key=lambda c: c["support"], reverse=True)
    return clusters


def _runs(
    times: Sequence[float], states: Sequence[Any], start: float, end: float, min_samples: int
) -> List[Tuple[float, float, Any]]:
    """Split [start, end) where ``states`` changes for at least ``min_samples``.

    Shorter runs take their neighbours' state, so one noisy sample never
    divides a shot.
    """
    if not times:
        return [(start, end, None)]
    states = list(states)
    while True:
        runs: List[List[int]] = []
        for index, state in enumerate(states):
            if runs and states[runs[-1][0]] == state:
                runs[-1][1] = index + 1
            else:
                runs.append([index, index + 1])
        short = [r for r in runs if r[1] - r[0] < min_samples]
        if len(runs) <= 1 or not short:
            break

        def neighbours(run: List[int]) -> List[List[int]]:
            position = runs.index(run)
            return [runs[j] for j in (position - 1, position + 1) if 0 <= j < len(runs)]

        # The short run beside the longest steady stretch goes first, into it.
        run = min(short, key=lambda r: (-max(b - a for a, b in neighbours(r)), r[1] - r[0]))
        donor = max(neighbours(run), key=lambda r: r[1] - r[0])
        for i in range(run[0], run[1]):
            states[i] = states[donor[0]]
    out: List[Tuple[float, float, Any]] = []
    for index, state in enumerate(states):
        if out and out[-1][2] == state:
            continue
        boundary = start if not out else times[index]
        if out:
            out[-1] = (out[-1][0], boundary, out[-1][2])
        out.append((boundary, end, state))
    return out


def _graphic_spans(
    times: Sequence[float], flags: Sequence[bool], start: float, end: float
) -> List[Tuple[float, float, Any]]:
    """Runs of a shot with and without an on-screen paragraph.

    Text fades in and out over a few frames before the detector sees whole
    lines, so each graphic run starts one sample earlier and ends one later.
    A stretch without it shorter than GRAPHIC_ABSORB_SECONDS beside a
    graphic joins it: one layout change per shot instead of two in a second.
    """
    runs = [list(r) for r in _runs(times, flags, start, end, GRAPHIC_MIN_SAMPLES)]
    if len(runs) < 2:
        return [tuple(r) for r in runs]

    def earlier(t: float) -> float:
        before = [s for s in times if s < t]
        return before[-1] if before else start

    def later(t: float) -> float:
        after = [s for s in times if s > t]
        return after[0] if after else end

    for index in range(len(runs) - 1):
        boundary = runs[index][1]
        moved = later(boundary) if runs[index][2] else earlier(boundary)
        if runs[index][0] < moved < runs[index + 1][1]:
            runs[index][1] = runs[index + 1][0] = moved
    for run in runs:
        if not run[2] and run[1] - run[0] < GRAPHIC_ABSORB_SECONDS:
            run[2] = True
    merged: List[List[Any]] = []
    for run in runs:
        if merged and merged[-1][2] == run[2]:
            merged[-1][1] = run[1]
        else:
            merged.append(run)
    return [tuple(r) for r in merged]


def _union(boxes: Sequence[Box]) -> Box:
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return (x0, y0, max(b[0] + b[2] for b in boxes) - x0, max(b[1] + b[3] for b in boxes) - y0)


def _union_track(members: Sequence[Dict[str, Any]]) -> Dict[float, Box]:
    """The box around ``members`` at every sample that shows all of them."""
    shared = set(members[0]["track"])
    for member in members[1:]:
        shared &= set(member["track"])
    return {t: _union([m["track"][t] for m in members]) for t in sorted(shared)}


def _edge_cut(box: Box, width: int) -> bool:
    """A face the source frame itself cuts off: someone half out of shot beside the subject.

    A panel on them would mostly show the subject a second time.
    """
    return box[0] < width * EDGE_CUT_FRAC or box[0] + box[2] > width * (1 - EDGE_CUT_FRAC)


def _group_panels(
    people: Sequence[Dict[str, Any]], width: int, height: int
) -> Optional[Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    """Divide a row of people into the left-hand and right-hand panel, or None.

    The row is cut at the widest gap between neighbours whose two sides each
    fit a 9:8 panel. A crowd, people at different heights (a call grid, a
    stage with an audience) and faces of very different size are not a row.
    """
    if not 3 <= len(people) <= GROUP_MAX_PEOPLE:
        return None
    row = sorted(people, key=lambda c: _centre(c["box"])[0])
    heights = [c["box"][3] for c in row]
    centres = [_centre(c["box"])[1] for c in row]
    if min(heights) < max(heights) * GROUP_MIN_SIZE_RATIO:
        return None
    if max(centres) - min(centres) > height * PAIR_MAX_DY_FRAC:
        return None
    panel_w = min(float(width), height * 9 / 8)
    best = None
    for index in range(1, len(row)):
        sides = (row[:index], row[index:])
        if any(_union([c["box"] for c in side])[2] * GROUP_PANEL_MARGIN > panel_w for side in sides):
            continue
        gap = _centre(row[index]["box"])[0] - _centre(row[index - 1]["box"])[0]
        if best is None or gap > best[0]:
            best = (gap, sides)
    return (list(best[1][0]), list(best[1][1])) if best else None


def _cover_centre(
    clusters: Sequence[Dict[str, Any]], evidence: Sequence[Any], width: int
) -> float:
    """Centre (0-1) of the full-height crop for a shot without a close subject.

    Footage fills the frame the way a short-form editor cuts it. The crop sits on a steady face, however
    small, and otherwise on the densest detail (``focus_center``); the middle when nothing was measured.
    Whether the shot is content that keeps the whole frame instead is decided by reading it
    (``scene_context.content_reason``), not here.
    """
    steady = [c for c in clusters if c["support"] >= COVER_FACE_SUPPORT]
    if steady:
        subject = max(steady, key=lambda c: c["box"][3])
        return _centre(subject["box"])[0] / max(width, 1)
    # Someone the camera is swinging past: no steady cluster, but a face in
    # most samples. People half out of the frame are not the subject.
    seen: Dict[float, Box] = {}
    for cluster in clusters:
        for t, box in cluster["track"].items():
            if not _edge_cut(box, width) and (t not in seen or box[3] > seen[t][3]):
                seen[t] = box
    if evidence and len(seen) >= COVER_FACE_SUPPORT * len(evidence):
        return float(np.median([_centre(b)[0] for b in seen.values()])) / max(width, 1)
    if not evidence:
        return 0.5
    return float(np.median([getattr(e, "focus_center", 0.5) for e in evidence]))


def _group_cover_centre(people: Sequence[Dict[str, Any]], width: int, crop_w: int) -> float:
    """Centre (0-1) of the full-height crop holding the most of a group that is not a row.

    The window with the most people whose faces fit side by side in one crop; of equals, the larger faces.
    One person always fits, so a crowd is framed on its most prominent member rather than shown small.
    """
    row = sorted(people, key=lambda c: _centre(c["box"])[0])
    best: Optional[Tuple[int, float, float]] = None
    for first in range(len(row)):
        for last in range(first, len(row)):
            x, _, w, _ = _union([c["box"] for c in row[first:last + 1]])
            if w > crop_w and last > first:
                break
            key = (last - first + 1, sum(c["box"][3] for c in row[first:last + 1]))
            if best is None or key > best[:2]:
                best = (key[0], key[1], (x + w / 2) / max(width, 1))
    return best[2] if best else 0.5


def turned_away(ratios: Optional[Sequence[Optional[Tuple[float, float]]]]) -> Optional[int]:
    """Index (0 or 1) of the person seen from behind in an over-the-shoulder two-shot, else None.

    ``ratios`` are the two people's (eye spacing, mouth width) as shares of their face widths. Only a
    clear difference counts: one facing the lens, the other with eyes and mouth collapsed, which is
    the back of a head. A profile is not that. Unknown values never change a layout.
    """
    if not ratios or len(ratios) != 2 or ratios[0] is None or ratios[1] is None:
        return None

    def facing(person: Tuple[float, float]) -> bool:
        return person[0] >= FACING_MIN_EYE_RATIO

    def behind(person: Tuple[float, float]) -> bool:
        return person[0] <= TURNED_MAX_EYE_RATIO and person[1] <= TURNED_MAX_MOUTH_RATIO

    first, second = ratios
    if facing(first) and behind(second):
        return 1
    if facing(second) and behind(first):
        return 0
    return None


def eye_ratios(
    detections: Sequence[Sequence[Sequence[float]]], boxes: Sequence[Box], scale: float = 1.0,
) -> List[Optional[Tuple[float, float]]]:
    """Per face box, the median (eye spacing, mouth width) over face width in the frames where that
    face was found.

    ``detections`` holds, per frame, YuNet rows with landmarks (x, y, w, h, score, right eye x, y, left
    eye x, y, nose x, y, right mouth corner x, y, left mouth corner x, y) in probe pixels; ``scale``
    turns them into the boxes' pixels. A face seen in fewer than two frames is unknown.
    """
    found: List[List[Tuple[float, float]]] = [[] for _ in boxes]
    for frame in detections:
        for row in frame:
            x, y, w, h = (float(v) * scale for v in row[:4])
            if w <= 0 or len(row) < 15:
                continue
            cx, cy = x + w / 2, y + h / 2
            for index, (bx, by, bw, bh) in enumerate(boxes):
                if bx - 0.3 * bw <= cx <= bx + 1.3 * bw and by - 0.3 * bh <= cy <= by + 1.3 * bh:
                    eyes = abs(float(row[7]) - float(row[5])) * scale / w
                    mouth = abs(float(row[13]) - float(row[11])) * scale / w
                    found[index].append((eyes, mouth))
                    break
    return [
        (float(np.median([v[0] for v in values])), float(np.median([v[1] for v in values])))
        if len(values) >= 2 else None
        for values in found
    ]


def probe_eye_ratios(
    input_path: Path, start: float, end: float, boxes: Sequence[Box], width: int, height: int,
) -> Optional[List[Optional[Tuple[float, float]]]]:
    """``eye_ratios`` of a stretch of the clip, from a few of its frames. None when they cannot be read."""
    from .face_detection import open_yunet_detector
    from .frame_pack import fast_decode_input_args, lookup_cached_frames_in_range

    span = end - start
    if span <= 0 or width < 2 or height < 2:
        return None
    detector = open_yunet_detector()
    if detector is None:
        return None
    # Reuse warm ClipFramePack frames in RAM when faces are large enough for 480w landmarks
    # (>=6% of frame width), avoiding a redundant full-span 960w ffmpeg decode.
    frames: Optional[np.ndarray] = None
    probe_w = int(round_to_even(min(FACING_PROBE_WIDTH, width)))
    if Path(input_path).is_file() and (not boxes or min(b[2] for b in boxes) >= width * 0.06):
        cached = lookup_cached_frames_in_range(input_path, start, end, FACING_PROBE_FRAMES)
        if cached is not None:
            frames, probe_w = cached
    if frames is None:
        probe_h = int(round_to_even(height * probe_w / width))
        command = [
            "ffmpeg", "-v", "error", "-an", "-sn", *fast_decode_input_args(duration_hint=span),
            "-ss", f"{start:.3f}", "-t", f"{span:.3f}", "-i", str(input_path),
            "-vf", f"fps={FACING_PROBE_FRAMES / span:.4f},scale={probe_w}:{probe_h}:flags=fast_bilinear",
            "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return None
        size = probe_w * probe_h * 3
        count = len(result.stdout) // size if result.returncode == 0 else 0
        if count < 1:
            return None
        frames = np.frombuffer(result.stdout[:count * size], dtype=np.uint8).reshape(count, probe_h, probe_w, 3)
    try:
        detections = [detector.detect(frame, landmarks=True) for frame in frames]
    except Exception as exc:  # noqa: BLE001 - an unknown answer keeps the two-shot as it was
        logger.debug("Facing probe failed: %s", exc)
        return None
    return eye_ratios(detections, boxes, width / probe_w)


def _classify(
    segment: Segment, samples: Sequence[FaceFrame], width: int, height: int, crop_w: int,
    evidence: Sequence[Any] = (), allow_pair: bool = True, facing: Any = None, content: Any = None,
) -> Segment:
    """The composition of one stretch of a shot. ``allow_pair=False`` never stacks: the stretch is part of a
    two-shot where only one side is on screen, so it frames whoever is there.

    ``facing(start, end, boxes)`` returns, per face box, how far apart its eyes and its mouth corners are as
    shares of its width (None when it cannot tell). Two people of equal size where one faces the lens and the
    other shows the back of the head are an over-the-shoulder shot: the one facing the lens is the subject.

    ``content(segment, evidence, x)`` says why a shot without a close subject is content that keeps the whole
    frame (a chart, a screenshot, a card), or None: it then fills the frame with a full-height crop at ``x``."""
    segment.times = [t for t, _ in samples]
    if segment.graphic:
        segment.kind, segment.reason = "fit", "graphic"
        return segment
    clusters = _clusters(samples, width, height)
    enough = min(CLUSTER_MIN_SAMPLES, len(samples))
    people = [
        c for c in clusters
        if c["support"] >= CLUSTER_SUPPORT and len(c["track"]) >= enough
        and c["box"][3] >= height * MIN_FACE_H_FRAC
    ]

    def cover(reason: str, x: Optional[float] = None) -> Segment:
        x = _cover_centre(clusters, evidence, width) if x is None else x
        found = content(segment, evidence, x) if content else None
        if found:
            segment.kind, segment.reason = "fit", found
            return segment
        segment.kind, segment.reason, segment.cover_x = "cover", reason, x
        path = people_path(samples, segment.start, segment.end, width, crop_w)
        if isinstance(path, list):
            segment.cover_path = path
        elif path is not None:
            segment.cover_x = (path + crop_w / 2) / max(width, 1)
        return segment

    if not people:
        return cover("no_subject")
    if not allow_pair and len(people) >= 2:
        # Whoever is on screen most; of two equally steady people, the one fully in the frame, then the larger.
        people = [max(people, key=lambda c: (c["support"], not _edge_cut(c["box"], width), c["box"][3]))]
    if len(people) >= 3:
        panels = _group_panels(people, width, height)
        while panels is None and len(people) >= 3:
            weakest = min(people, key=lambda c: (c["support"], c["box"][3]))
            if weakest["support"] >= GROUP_MEMBER_SUPPORT:
                break
            people = [c for c in people if c is not weakest]
            panels = _group_panels(people, width, height)
        if panels is None:
            # Two people and the small faces around them (portraits on the wall, onlookers, a camera inset)
            # are a two-shot, not a crowd.
            tallest = max(c["box"][3] for c in people)
            prominent = [c for c in people if c["box"][3] * PROMINENT_SIZE_RATIO >= tallest]
            if len(prominent) == 2 and all(
                c["box"][3] * PROMINENT_SIZE_RATIO <= min(p["box"][3] for p in prominent)
                for c in people if not any(c is p for p in prominent)
            ):
                people = prominent
    if len(people) >= 3:
        if panels is None:
            # A crowd, a call grid, people at different heights: no two panels hold them. The frame fills
            # with the part of the group that shares one crop.
            return cover("group", _group_cover_centre(people, width, crop_w))
        segment.kind, segment.reason = "pair", "group"
        segment.people = [_union([c["box"] for c in side]) for side in panels]
        segment.tracks = [_union_track(side) for side in panels]
        segment.members = [[c["track"] for c in side] for side in panels]
        return segment
    if len(people) == 2:
        steady = [c for c in people if not _two_sizes(c)]
        if len(steady) == 1:
            people = steady                 # neither a panel nor the whole frame for a camera inset
    if len(people) == 2:
        left, right = sorted(people, key=lambda c: _centre(c["box"])[0])
        lb, rb = left["box"], right["box"]
        span = max(lb[0] + lb[2], rb[0] + rb[2]) - min(lb[0], rb[0])
        small, large = sorted((lb[3], rb[3]))
        dy = abs(_centre(lb)[1] - _centre(rb)[1])
        together = len(set(left["track"]) & set(right["track"])) / max(1, len(samples))
        if together < PAIR_MIN_TOGETHER:
            # One person found in two places (a pan, a turn of the head): frame the steadier one.
            people = [max(people, key=lambda c: (c["support"], c["box"][3]))]
        elif span <= crop_w * SHARED_CROP_SPAN:
            segment.kind, segment.reason = "single", "shared_crop"
            segment.people, segment.tracks = [_union([lb, rb])], [_union_track([left, right])]
            return segment
        elif (small >= large * PAIR_MIN_SIZE_RATIO and dy <= height * PAIR_MAX_DY_FRAC
              and not any(_edge_cut(c["box"], width) for c in people)):
            turned = turned_away(facing(segment.start, segment.end, [lb, rb]) if facing else None)
            if turned is None:
                segment.kind, segment.reason = "pair", "two_people"
                segment.people, segment.tracks = [lb, rb], [left["track"], right["track"]]
                segment.members = [[left["track"]], [right["track"]]]
                return segment
            # A panel for the back of a head would take half the frame from the person who is looking at us.
            subject = right if turned == 0 else left
            segment.kind, segment.reason = "single", "over_shoulder"
            segment.people, segment.tracks = [subject["box"]], [subject["track"]]
            return segment
        else:
            # Over the shoulder: the near person is a huge, edge-cut blur facing
            # away; the subject is the face looking into the lens.
            facing = [c for c in people if not _near_shoulder(c["box"], width, height)] or people
            people = [max(facing, key=lambda c: c["box"][3])]
    subject = people[0]
    if _in_the_background(subject, samples, width, height):
        # A portrait on the wall behind a table, or somebody far behind the people the shot is about, whom the
        # moving camera carries across the frame too fast for one steady place each: go where they are.
        return cover("people_in_front")
    if subject["box"][3] < height * SINGLE_MIN_FACE_H_FRAC:
        # A distant figure, a game character or a false detection in b-roll:
        # a tight crop would invent a subject. Live footage gets a full-height
        # crop around it; a still picture stays whole.
        return cover("small_subject")
    segment.kind, segment.reason = "single", "one_person"
    segment.people, segment.tracks = [subject["box"]], [subject["track"]]
    return segment


def _near_shoulder(box: Box, width: int, height: int) -> bool:
    """A huge or edge-cut blur in front of the camera, facing away from it."""
    x, _, w, h = box
    return h > height * 0.5 or x < width * 0.04 or x + w > width * 0.96


def _in_the_background(subject: Dict[str, Any], samples: Sequence[FaceFrame], width: int, height: int) -> bool:
    """Whether a lone subject is mostly seen beside a clearly larger face that is whole in the frame."""
    outranked = sum(
        1 for t, faces in samples
        if t in subject["track"] and any(
            box[3] >= BACKGROUND_SIZE_RATIO * subject["track"][t][3] and not _near_shoulder(box, width, height)
            for box in faces)
    )
    return outranked >= BACKGROUND_RATE * len(subject["track"])


def _panel_window(
    segment: Segment, index: int, t: float, size: Tuple[int, int], face_y: float, width: int, height: int
) -> Box:
    """The source window of stacked panel ``index`` at sample ``t``: on its people where they are, or where they
    were last seen (the eased crop is near there while they are lost)."""
    w, h = size
    track = segment.tracks[index] if index < len(segment.tracks) else {}
    box = track.get(t)
    if box is None and track:
        box = track[min(track, key=lambda known: abs(known - t))]
    if box is None:
        box = segment.people[index]
    x = min(max(_centre(box)[0] - w / 2, 0.0), max(0.0, width - w))
    y = min(max(_vertical_offset(box, h, face_y), 0.0), max(0.0, height - h))
    return (x, y, float(w), float(h))


def _came_back(side: Any, gone_at: float, back_at: float, order: Sequence[int], width: int) -> bool:
    """Whether both people stand to each other as they did before one of them was lost, and the camera kept both in the
    picture meanwhile: then nobody had left. A handheld camera moves both, so it is the distance between them that counts."""
    places = []
    for near in (lambda known: known < gone_at, lambda known: known >= back_at):
        there = []
        for i in order:
            found = [(abs(known - (gone_at if not places else back_at)), box) for track in side(i) for known, box in track.items() if near(known)]
            if not found or min(found, key=lambda one: one[0])[0] > 1.0:
                return False
            there.append(min(found, key=lambda one: one[0])[1])
        places.append(there)
    (a, b), (c, d) = places
    apart = _centre(b)[0] - _centre(a)[0]
    for i, other in ((0, apart), (1, -apart)):
        # Where the one who is found stands, and beside them the place of the one who is not.
        for track in side(order[i]):
            if any(gone_at <= known < back_at and not 0 < _centre(box)[0] + other < width for known, box in track.items()):
                return False
    return (abs((_centre(b)[0] - _centre(a)[0]) - (_centre(d)[0] - _centre(c)[0])) <= max(b[2], d[2])
            and all(0.7 <= one[3] / max(1.0, other[3]) <= 1.4 for one, other in ((a, c), (b, d))))


def _pair_holds(
    segment: Segment, samples: Sequence[FaceFrame], width: int, height: int, gone: Any = None
) -> List[bool]:
    """Per sample, whether the stacked panels show the two sides once each.

    They do not when one face sits inside both panels (the camera closed in on one person, so each panel's
    window found the same head), or when a side has nobody on screen while the camera moves (it swung away from
    them, they walked out of a handheld shot). ``gone(window, seen, t)`` says whether the picture in a panel's
    ``window`` at ``t`` is no longer what it was at ``seen``, when its people were last found; without it every
    absence counts. In a still shot an undetected person is still sitting there, so the panels hold.
    """
    times = [t for t, _ in samples]
    period = float(np.median(np.diff(times))) if len(times) > 1 else 1 / 3
    period = max(period, 1e-3)
    bridge = max(1, int(round(PAIR_BRIDGE_SECONDS / period)))
    edge_bridge = max(1, int(round(PAIR_EDGE_BRIDGE_SECONDS / period)))
    min_run = max(2, int(round(PAIR_MIN_RUN_SECONDS / period)))
    double_run = max(1, int(round(PAIR_DOUBLE_SECONDS / period)))
    order = sorted(range(2), key=lambda i: _centre(segment.people[i])[0])
    sizes = {
        i: (_panel_size(segment.people[i], segment.people[order[1 - order.index(i)]], width, height),
            TOP_PANEL_FACE_Y if i == order[0] else bottom_face_y())
        for i in order
    }
    min_h = height * MIN_FACE_H_FRAC * 0.7
    holds: List[bool] = []
    doubled: List[bool] = []
    def side(i: int) -> List[Dict[float, Box]]:
        return segment.members[i] if i < len(segment.members) else [segment.tracks[i]]

    for t, faces in samples:
        windows = [_panel_window(segment, i, t, sizes[i][0], sizes[i][1], width, height) for i in order]
        absent = False
        for i, window in zip(order, windows):
            if any(t in track for track in side(i)):
                continue
            seen = [known for track in side(i) for known in track]
            before = [known for known in seen if known < t]
            last = max(before) if before else (min(seen) if seen else None)
            if gone is None or last is None or gone(window, last, t):
                absent = True
        twice = any(
            all(x <= cx <= x + w and y <= cy <= y + h for x, y, w, h in windows)
            for cx, cy in (_centre(box) for box in faces if box[3] >= min_h)
        )
        holds.append(not absent)
        doubled.append(twice)
    # One stray detection inside both windows is not a double.
    index = 0
    while index < len(doubled):
        if not doubled[index]:
            index += 1
            continue
        end = index
        while end < len(doubled) and doubled[end]:
            end += 1
        if end - index < double_run:
            doubled[index:end] = [False] * (end - index)
        index = end
    holds = [held and not twice for held, twice in zip(holds, doubled)]
    # A face lost for a moment between two samples that show everyone is a missed detection, not an exit; so is
    # one missed sample right at a cut. A face in both panels is never bridged.
    index = 0
    while index < len(holds):
        if holds[index]:
            index += 1
            continue
        end = index
        while end < len(holds) and not holds[end]:
            end += 1
        inside = index > 0 and end < len(holds)
        limit = bridge if inside else edge_bridge
        if inside and fx_env.aim_enabled() and _came_back(side, times[index], times[end], order, width):
            limit = max(limit, int(round(PAIR_BACK_SECONDS / period)))
        if end - index <= limit and not any(doubled[index:end]) and (inside or len(holds) > end - index):
            holds[index:end] = [True] * (end - index)
        index = end
    # A flash of panels between two single crops is two extra layout changes for nothing.
    index = 0
    while index < len(holds):
        if not holds[index]:
            index += 1
            continue
        end = index
        while end < len(holds) and holds[end]:
            end += 1
        if end - index < min_run and end - index < len(holds):
            holds[index:end] = [False] * (end - index)
        index = end
    return holds


def _settle_pair(
    segment: Segment, samples: Sequence[FaceFrame], width: int, height: int, crop_w: int, evidence: Any,
    gone: Any = None,
) -> List[Segment]:
    """A stacked two-shot, divided where it stops being one.

    A handheld camera does not cut: it closes in on one person, swings to the other, lets someone walk out. The
    panels are right only while both sides are in the picture. Outside that the stretch is framed like any shot
    of one person, and the change lands on the single crop's side of the unknown time between two samples, so the
    panels never run past the last sample that showed both.
    """
    if segment.kind != "pair" or len(segment.people) != 2 or len(samples) < 2:
        return [segment]
    holds = _pair_holds(segment, samples, width, height, gone)
    if all(holds):
        return [segment]
    times = [t for t, _ in samples]
    runs: List[List[Any]] = []
    for index, held in enumerate(holds):
        if runs and runs[-1][2] == held:
            runs[-1][1] = index + 1
        else:
            runs.append([index, index + 1, held])
    pieces: List[Segment] = []
    for position, (first, last, held) in enumerate(runs):
        if position == 0:
            start = segment.start
        elif held:
            start = times[first]
        else:
            start = min(times[first - 1] + PAIR_HOLD_SECONDS, times[first])
        if position == len(runs) - 1:
            end = segment.end
        elif held:
            end = min(times[last - 1] + PAIR_HOLD_SECONDS, times[last])
        else:
            end = times[last]
        part = list(samples[first:last])
        if held:
            keep = set(times[first:last])
            pieces.append(Segment(
                start, end, segment.kind, segment.reason, list(segment.people),
                [{t: box for t, box in track.items() if t in keep} for track in segment.tracks],
                times[first:last],
                members=[[{t: box for t, box in track.items() if t in keep} for track in side] for side in segment.members],
            ))
        else:
            piece = _classify(Segment(start, end), part, width, height, crop_w, evidence(part), allow_pair=False)
            piece.settled = True
            _lead_in(piece, segment, [times[i] for i in (first - 1, last) if 0 <= i < len(times)])
            pieces.append(piece)
    return pieces


def _lead_in(piece: Segment, shot: Segment, neighbours: Sequence[float]) -> None:
    """Let a single crop cut out of a two-shot know where its person was just before and just after.

    Its own samples start up to a sample period into the piece; in a moving shot the crop would sit where the
    person is about to be, on an empty street. The same person's face in the neighbouring samples of the shot
    gives the crop its position from the first frame and enough points to follow them.
    """
    if piece.kind != "single" or len(piece.tracks) != 1:
        return
    own = piece.tracks[0]
    known = [track for side in shot.members for track in side]
    match = max(known, key=lambda track: sum(1 for t, box in own.items() if track.get(t) == box), default=None)
    if match is None or not any(match.get(t) == box for t, box in own.items()):
        return
    for t in neighbours:
        if t in match and t not in own and own:
            near = own[min(own, key=lambda known: abs(known - t))]
            # Faces are grouped by where they are, so the neighbouring sample may be the other person standing
            # where this one was: only a face of the same size, within reach, is the same head.
            same_size = min(near[3], match[t][3]) >= 0.75 * max(near[3], match[t][3])
            if same_size and abs(_centre(near)[0] - _centre(match[t])[0]) <= 1.5 * max(near[2], match[t][2]):
                own[t] = match[t]
    piece.times = sorted(set(piece.times) | set(own))


def _face_state(faces: Sequence[Box], height: int) -> int:
    return min(3, sum(1 for box in faces if box[3] >= height * MIN_FACE_H_FRAC))


def _absorb(pair: Segment, other: Segment) -> None:
    """Extend ``pair`` over ``other``; each face joins the nearer person's track."""
    pair.start, pair.end = min(pair.start, other.start), max(pair.end, other.end)
    pair.times = sorted(set(pair.times) | set(other.times))
    for box, track in zip(other.people, other.tracks):
        index = min(range(len(pair.people)), key=lambda i: abs(_centre(pair.people[i])[0] - _centre(box)[0]))
        pair.tracks[index] = {**pair.tracks[index], **track}
    pair.people = [
        _median_box(list(track.values())) if track else box
        for box, track in zip(pair.people, pair.tracks)
    ]


def _left_the_picture(pair: Segment, stays: int, piece: Segment, width: int, height: int, gone: Any) -> bool:
    """Whether the person of ``pair`` who is not found during ``piece`` is gone, rather than undetected.

    ``stays`` is the person still on screen. The other one's panel is compared with when they were last found
    (``gone``, see ``_pair_holds``); in at least a third of the piece's samples it must show another place.
    """
    if gone is None or len(pair.people) != 2 or not piece.times:
        return False
    missing = 1 - stays
    track = pair.tracks[missing] if missing < len(pair.tracks) else {}
    if not track:
        return False
    before = [t for t in track if t <= piece.times[0]]
    seen = max(before) if before else min(track)
    order = sorted(range(2), key=lambda i: _centre(pair.people[i])[0])
    size = _panel_size(pair.people[missing], pair.people[stays], width, height)
    face_y = TOP_PANEL_FACE_Y if missing == order[0] else bottom_face_y()
    window = _panel_window(pair, missing, seen, size, face_y, width, height)
    changed = sum(1 for t in piece.times if gone(window, seen, t))
    return changed * 3 >= len(piece.times)


def _hold_pair(pieces: List[Segment], width: int, height: int = 0, gone: Any = None) -> List[Segment]:
    """Keep a two-shot stacked while one of its people drops out of detection.

    ``pieces`` are the consecutive stretches of one camera shot. Someone
    turning to the other person in profile, or looking down, is lost by the
    face detector for a few seconds; with no cut, the picture is the same
    two-shot. A tight crop on whoever is left would swing the frame to one
    edge of the room and back, so a lone face sitting where one of a
    neighbouring pair sits keeps the pair's panels. A lone face elsewhere (a
    missed cut to a close-up) still gets its own crop, and so does one whose
    partner really left: the picture where they sat is now another place
    (``gone``), as when a handheld camera turns away from them.
    """
    pieces = list(pieces)
    index = 0
    while index < len(pieces):
        piece = pieces[index]
        pair = None
        if piece.kind == "single" and piece.reason == "one_person" and not piece.settled:
            for j in (index - 1, index + 1):
                near = pieces[j] if 0 <= j < len(pieces) else None
                if near is None or near.kind != "pair":
                    continue
                stays = next(
                    (i for i, person in enumerate(near.people) if _same_setup([piece.people[0]], [person], width)),
                    None,
                )
                if stays is not None and not _left_the_picture(near, stays, piece, width, height, gone):
                    pair = near
                    break
        if pair is None:
            index += 1
            continue
        _absorb(pair, piece)
        del pieces[index]
        index = max(0, index - 1)
    merged: List[Segment] = []
    for piece in pieces:
        last = merged[-1] if merged else None
        if last is not None and last.kind == piece.kind == "pair" and _same_setup(last.people, piece.people, width):
            _absorb(last, piece)
            continue
        merged.append(piece)
    return merged


def _pair_needs_dense_sampling(
    segment: Segment,
    sub: Sequence[FaceFrame],
    width: int,
    height: int,
    ev: Sequence[Any],
) -> bool:
    """Skip expensive 10fps YuNet re-sampling on rock-steady tripod two-shots."""
    if len(sub) < 4 or len(segment.people) != 2:
        return True
    # Any camera motion or sharp picture change needs dense sampling to place exits accurately.
    if ev:
        cam_motion = float(np.median([getattr(e, "camera_motion", 0.0) for e in ev]))
        if cam_motion >= COVER_MIN_CAMERA_MOTION:
            return True
    total = len(sub)
    for idx, track in enumerate(segment.tracks[:2]):
        if len(track) < total * 0.85:
            return True
        xs = [_centre(b)[0] for b in track.values()]
        if xs and float(np.std(xs)) > width * 0.03:
            return True
    # Check that faces never appear close enough to risk double-panel overlap.
    left_cx, right_cx = sorted(_centre(b)[0] for b in segment.people[:2])
    if right_cx - left_cx < width * 0.28:
        return True
    return False


def _segments(
    duration: float,
    scene_cuts: Sequence[float],
    face_samples: Sequence[FaceFrame],
    context: Sequence[Any],
    width: int,
    height: int,
    crop_w: int,
    dense: Any = None,
    picture: Any = None,
    facing: Any = None,
    read_words: Any = None,
    known: Optional[set] = None,
) -> List[Segment]:
    """Camera shots, divided again where a graphic or the people on screen change.

    ``facing(start, end, boxes)`` tells an over-the-shoulder shot from a two-shot (``_classify``).

    ``dense(start, end)`` returns finer face samples of a stretch (or nothing): a stretch with two people is
    classified and settled on those, so its layout changes land on the moment (``_settle_pair``). ``picture(t)`` returns the cut probe's
    grey thumbnail nearest ``t`` (or None), which tells an undetected person from one who left.

    The cut detector misses some edits (b-roll cut into a close-up, a cut
    between similar colours). A lasting change in the number of people, or a
    paragraph appearing, divides the shot there too.

    ``read_words(time)`` reads the words on a frame (``screen_text.read_frame_words``). A stretch keeps the
    whole frame only when reading it confirms content (``scene_context.content_reason``); a paragraph the
    shape tests see in brickwork or on a shelf never does.
    """
    cuts = sorted({float(c) for c in scene_cuts if 0 < c < duration})
    bounds = [0.0, *cuts, duration]
    blocks = {round(float(e.time), 3): getattr(e, "text_block_lines", 0) >= 2 for e in context}
    measured = {round(float(e.time), 3): e for e in context}

    def evidence(part: Sequence[FaceFrame]) -> List[Any]:
        return [measured[k] for k in (round(float(t), 3) for t, _ in part) if k in measured]

    def between(a: float, b: float) -> List[Any]:
        # Measurements exist at the coarse sample times only; a finer stretch reads the ones it spans.
        found = [e for t, e in sorted(measured.items()) if a - 1e-6 <= t <= b + 1e-6]
        if not found and measured:
            found = [measured[min(measured, key=lambda t: abs(t - (a + b) / 2))]]
        return found

    def gone(window: Box, seen: float, t: float) -> bool:
        then, now = (picture(seen), picture(t)) if picture else (None, None)
        if then is not None and now is not None:
            rows, cols = then.shape
            x0 = int(window[0] / width * cols)
            x1 = max(x0 + 2, int(round((window[0] + window[2]) / width * cols)))
            y0 = int(window[1] / height * rows)
            y1 = max(y0 + 2, int(round((window[1] + window[3]) / height * rows)))
            region = np.abs(now[y0:y1, x0:x1].astype(np.int16) - then[y0:y1, x0:x1].astype(np.int16))
            return bool(region.size) and float(region.mean()) >= PANEL_GONE_DIFF
        # No thumbnails: an absence in a moving shot is an exit; with nothing measured, never hold on a guess.
        if not measured:
            return True
        near = measured[min(measured, key=lambda known: abs(known - t))]
        return (float(getattr(near, "camera_motion", 0.0)) >= COVER_MIN_CAMERA_MOTION
                or float(getattr(near, "difference", 0.0)) >= MOVING_MIN_DIFFERENCE)

    def content(segment: Segment, found: Sequence[Any], x: float) -> Optional[str]:
        found = list(found) or between(segment.start, segment.end)
        return content_reason(
            found, "", segment.start, segment.end, x, crop_w / max(width, 1), read_words, known, segment.protected)

    def confirmed_graphic(segment: Segment, part: Sequence[FaceFrame]) -> bool:
        a, b = segment.start, segment.end
        found = evidence(part) or between(a, b)
        x = _cover_centre(_clusters(part, width, height), found, width) if part else 0.5
        return content(segment, found, x) is not None

    def signage(part: Sequence[FaceFrame]) -> bool:
        # A paragraph in a handheld shot of people is a sign or a menu behind
        # them, not a graphic laid over the picture: the people are the shot.
        found = evidence(part)
        if not part or not found:
            return False
        if float(np.median([e.camera_motion for e in found])) < COVER_MIN_CAMERA_MOTION:
            return False
        shot = _classify(Segment(part[0][0], part[-1][0]), part, width, height, crop_w, found)
        return shot.kind in {"single", "pair"}

    segments: List[Segment] = []
    for start, end in zip(bounds, bounds[1:]):
        # A sample within a frame or so of a cut may show either shot.
        shot = [
            (t, faces) for t, faces in face_samples
            if start <= t < end and not any(abs(t - c) < CUT_GUARD_SECONDS for c in cuts)
        ]
        times = [t for t, _ in shot]
        graphic = [blocks.get(round(float(t), 3), False) for t, _ in shot]
        for a, b, is_graphic in _graphic_spans(times, graphic, start, end):
            part = [(t, faces) for t, faces in shot if a <= t < b]
            graphic_span = Segment(a, b)
            if is_graphic and (signage(part) or not confirmed_graphic(graphic_span, part)):
                is_graphic = False
            pieces = (
                [(a, b, None)] if is_graphic or not part else
                _runs([t for t, _ in part], [_face_state(f, height) for _, f in part], a, b, FACE_STATE_MIN_SAMPLES)
            )
            first = len(segments)
            for c, d, _ in pieces:
                sub = [(t, faces) for t, faces in part if c <= t < d]
                segment = Segment(c, d, graphic=bool(is_graphic) and bool(sub), protected=list(graphic_span.protected))
                if sub:
                    classified = _classify(
                        segment, sub, width, height, crop_w, evidence(sub), facing=facing, content=content)
                    if classified.kind == "pair" and _pair_needs_dense_sampling(
                        classified, sub, width, height, evidence(sub)
                    ):
                        fine = [
                            (t, faces) for t, faces in (dense(c, d) if dense else ())
                            if not any(abs(t - cut) < CUT_GUARD_SECONDS for cut in cuts)
                        ]
                        if len(fine) > len(sub):
                            again = _classify(
                                Segment(c, d), fine, width, height, crop_w, between(c, d), facing=facing,
                                content=content)
                            if again.kind == "pair":
                                classified, sub = again, fine
                    segments.extend(_settle_pair(
                        classified, sub, width, height, crop_w,
                        lambda part: between(part[0][0], part[-1][0]) if part else [], gone))
                elif segments:
                    segments[-1].end = d
                else:
                    # Nothing was sampled here: the centre of the frame, full height.
                    segment.kind, segment.reason, segment.cover_x = "cover", "unsampled", 0.5
                    segments.append(segment)
            segments[first:] = _hold_pair(segments[first:], width, height, gone)
    index = 0
    while index < len(segments) and len(segments) > 1:
        segment = segments[index]
        if segment.end - segment.start < FLASH_SECONDS and segment.reason == "no_subject":
            if index > 0:
                segments[index - 1].end = segment.end
            else:
                segments[index + 1].start = segment.start
            del segments[index]
            continue
        index += 1
    return segments


def _steady(segments: List[Segment], cuts: Sequence[float]) -> List[Segment]:
    """Take out layouts that flash by inside one continuous shot.

    A stretch shorter than ``UNCUT_HOLD_SECONDS`` whose start or end is not a camera cut joins the
    neighbour on that side. When neither side is a cut it joins the neighbour framed the same way,
    else the longer one. A short shot between two cuts is the source's own editing and keeps its
    framing.
    """
    def on_cut(time: float) -> bool:
        return any(abs(time - cut) <= CUT_MATCH_SECONDS for cut in cuts)

    def length(segment: Segment) -> float:
        return segment.end - segment.start

    segments = list(segments)
    index = 0
    while index < len(segments) and len(segments) > 1:
        segment = segments[index]
        # The clip's first and last stretch are how it opens and closes (a two-shot that opens on one
        # person starts on that person); only a stretch between two others is a flash.
        inner = 0 < index < len(segments) - 1
        left = inner and not on_cut(segment.start)
        right = inner and not on_cut(segment.end)
        if length(segment) >= UNCUT_HOLD_SECONDS or not (left or right):
            index += 1
            continue
        if left and right:
            before, after = segments[index - 1], segments[index + 1]
            if (before.kind == segment.kind) != (after.kind == segment.kind):
                # It joins the framing it already has: a moment of one person stays a single crop
                # instead of holding two panels over a place where nobody is.
                keep = index - 1 if before.kind == segment.kind else index + 1
            else:
                keep = index - 1 if length(before) >= length(after) else index + 1
        else:
            keep = index - 1 if left else index + 1
        neighbour = segments[keep]
        if left != right and segment.settled and neighbour.kind == "pair" and length(segment) >= FLASH_SECONDS and fx_env.aim_enabled():
            # The camera still swings up to the two of them (or away already): their panels would show laps and sleeves.
            index += 1
            continue
        neighbour.start, neighbour.end = min(neighbour.start, segment.start), max(neighbour.end, segment.end)
        neighbour.times = sorted(set(neighbour.times) | set(segment.times))
        del segments[index]
        index = max(0, index - 1)
    return segments


# A single crop follows one face. When that face is somewhere else from one sample to the next, twice or more in
# one stretch, the crop is not following a person: the camera whips between people, or the stretch holds several
# shots the cut tests missed and a different person each time. A following crop trails behind and shows walls.
# Such a stretch gets a still full-height crop where the face mostly is. (Measured on 292 single crops of
# reviewed clips: one stretch has such jumps, three of them; the other 291 have none or one.)
SINGLE_JUMP_CROP_FRAC = 0.5      # a jump: the face centre moves by this much of the crop's width between two samples
SINGLE_MAX_JUMPS = 2             # jumps in one stretch from which the following crop gives way to a still one


def _face_jumps(segment: Segment, crop_w: float) -> int:
    """How often the followed face is somewhere else from one sample to the next."""
    track = segment.tracks[0] if segment.tracks else {}
    centres = [_centre(track[t])[0] for t in sorted(track) if segment.start <= t < segment.end]
    return sum(1 for a, b in zip(centres, centres[1:]) if abs(a - b) > SINGLE_JUMP_CROP_FRAC * crop_w)


def _still_where_the_person_is_lost(segments: List[Segment], width: int, height: int) -> List[Segment]:
    """Single crops that cannot stay on their person hold still instead (see SINGLE_MAX_JUMPS)."""
    for segment in segments:
        if segment.kind != "single" or segment.reason != "one_person" or not segment.people:
            continue
        crop_w = _single_size(segment.people[0], width, height)[0]
        if _face_jumps(segment, crop_w) >= SINGLE_MAX_JUMPS:
            track = segment.tracks[0] if segment.tracks else {}
            centres = [_centre(track[t])[0] for t in sorted(track) if segment.start <= t < segment.end]
            segment.cover_x = float(np.median(centres)) / max(width, 1) if centres else 0.5
            segment.kind, segment.reason = "cover", "person_moves_across_frame"
    return segments


# While a card is up, a glance at a contestant between two full-width stretches would drop the card and bring
# it back within a couple of seconds. A frame-filling stretch this short between two content stretches stays
# full width with them.
CONTENT_HOLD_SECONDS = 2.5


def _hold_content(segments: List[Segment]) -> List[Segment]:
    """Frame-filling stretches shorter than CONTENT_HOLD_SECONDS between two content stretches join them, and a
    content stretch that short with frame-filling shots on both sides (or at the clip's edge) fills the frame:
    nobody reads a card in two seconds, and the drop to a third of the screen and back is what a viewer sees."""
    index = 0
    while index < len(segments):
        if segments[index].kind != "fit":
            index += 1
            continue
        stop = index
        while stop + 1 < len(segments) and segments[stop + 1].kind == "fit":
            stop += 1
        if segments[stop].end - segments[index].start < CONTENT_HOLD_SECONDS and len(segments) > stop - index + 1:
            for segment in segments[index:stop + 1]:
                segment.kind, segment.reason, segment.cover_x = "cover", "brief_content", 0.5
        index = stop + 1
    index = 0
    while index < len(segments):
        if segments[index].kind == "fit":
            index += 1
            continue
        stop = index
        while stop + 1 < len(segments) and segments[stop + 1].kind != "fit":
            stop += 1
        between = 0 < index and stop + 1 < len(segments)
        if between and all(s.kind != "cover" for s in segments[index:stop + 1]) and segments[stop].end - segments[index].start < CONTENT_HOLD_SECONDS:
            reason = segments[index - 1].reason
            for segment in segments[index:stop + 1]:
                segment.kind, segment.reason = "fit", reason
        index = stop + 1
    return segments


TITLED_SPLIT = 0.5      # seconds: a shot is only cut at a title's edge when both halves last that long


def _with_titles_whole(segments: List[Segment], titled: Sequence[Tuple[float, float]]) -> List[Segment]:
    """Shots that ``media/aim.py`` shows whole because of big words over the speaker: a crop around the face slices them.
    Where the words come or go in the middle of a shot, the shot is cut there."""
    split: List[Segment] = []
    for segment in segments:
        edges = [segment.start]
        for edge in sorted(edge for span in titled for edge in span):
            if segment.kind != "fit" and edge - edges[-1] >= TITLED_SPLIT and segment.end - edge >= TITLED_SPLIT:
                edges.append(edge)
        split += [segment] if len(edges) == 1 else [
            replace(segment, start=start, end=end, protected=list(segment.protected),
                    times=[t for t in segment.times if start <= t < end])
            for start, end in zip(edges, [*edges[1:], segment.end])]
    for segment in split:
        under = sum(max(0.0, min(segment.end, end) - max(segment.start, start)) for start, end in titled)
        if segment.kind != "fit" and under > 0.5 * (segment.end - segment.start):
            segment.kind, segment.reason, segment.protected = "fit", "titled_speaker", []
    return split


def _same_setup(a: Sequence[Box], b: Sequence[Box], width: int) -> bool:
    if len(a) != len(b):
        return False
    for p, q in zip(a, b):
        if abs(_centre(p)[0] - _centre(q)[0]) > width * SETUP_CENTRE_TOLERANCE:
            return False
        if abs(p[3] - q[3]) > max(p[3], q[3]) * SETUP_SIZE_TOLERANCE:
            return False
    return True


def _pool_setups(segments: List[Segment], width: int) -> None:
    """Give every shot from the same camera setup the same zoom."""
    groups: List[List[Segment]] = []
    for segment in segments:
        if segment.kind not in {"single", "pair"}:
            continue
        for group in groups:
            first = group[0]
            if first.kind == segment.kind and _same_setup(first.people, segment.people, width):
                group.append(segment)
                break
        else:
            groups.append([segment])
    for group in groups:
        if len(group) < 2:
            continue
        pooled = [
            _median_box([s.people[i] for s in group]) for i in range(len(group[0].people))
        ]
        for segment in group:
            segment.people = list(pooled)


def _merge_neighbours(segments: List[Segment]) -> List[Segment]:
    """Join neighbouring full-frame segments into one piece of the graph.

    Face crops stay separate: across a (jump) cut each restarts its own
    tracking, as the camera framing changed there.
    """
    merged: List[Segment] = []
    for segment in segments:
        last = merged[-1] if merged else None
        if last is not None and last.kind == segment.kind == "fit" and last.protected == segment.protected:
            last.end = segment.end
            last.times = last.times + segment.times
            continue
        merged.append(segment)
    return merged


def _axis(
    segment: Segment, desired: Dict[float, float], size: int, limit: int, still: float
) -> str:
    """Offset expression for one crop axis: eased tracking, or a still value.

    ``desired`` is the ideal crop offset at each sample. The same dead-zoned
    spring as the tracked crop smooths it; small drift stays at ``still``.
    """
    from .reframing import build_crop_trajectory, build_smooth_pan_expression, trajectory_has_movement

    if limit <= 0:
        return "0"
    track = [
        (t, desired[t] + size / 2 if t in desired else None, 0.0) for t in segment.times
    ]
    keys = build_crop_trajectory(track, limit + size, size) if len(track) >= 3 else []
    eased = bool(keys) and trajectory_has_movement(keys, size)
    wanted = sorted((t, min(max(v, 0.0), float(limit))) for t, v in desired.items())
    if len(wanted) >= 2:
        if eased:
            path = np.interp([t for t, _ in wanted], [t for t, _ in keys], [x for _, x in keys])
        else:
            path = np.full(len(wanted), float(clamp_even(int(still), 0, limit)))
        if float(np.max(np.abs(path - np.asarray([v for _, v in wanted])))) > FOLLOW_MAX_ERROR * size:
            return f"'{build_smooth_pan_expression(_follow_keys(segment, wanted))}'"
    if not eased:
        return str(clamp_even(int(still), 0, limit))
    keys = [(segment.start, keys[0][1]),
            *[(t, x) for t, x in keys if segment.start < t < segment.end],
            (segment.end, keys[-1][1])]
    return f"'{build_smooth_pan_expression(keys)}'"


def _follow_keys(segment: Segment, wanted: Sequence[Tuple[float, float]]) -> List[Tuple[float, int]]:
    """Keyframes that stay on the face: its sampled positions, with detection spikes and jitter taken out.

    For a face the eased path cannot keep in the crop. The picture is moving fast there, so the crop moving
    with it reads as the camera's own motion.
    """
    values = [v for _, v in wanted]
    if len(values) >= 3:
        values = [values[0], *[float(np.median(values[i - 1:i + 2])) for i in range(1, len(values) - 1)], values[-1]]
    if len(values) >= 5:
        values = [values[0], *[(values[i - 1] + 2 * values[i] + values[i + 1]) / 4 for i in range(1, len(values) - 1)],
                  values[-1]]
    inner = [(t, int(round(v))) for (t, _), v in zip(wanted, values) if segment.start < t < segment.end]
    step = max(1, -(-len(inner) // 80))
    inner = inner[::step]
    first = int(round(values[0]))
    last = int(round(values[-1]))
    return [(segment.start, first), *inner, (segment.end, last)]


def bottom_face_y() -> float:
    return CAPTIONED_PANEL_FACE_Y if fx_env.aim_enabled() else BOTTOM_PANEL_FACE_Y


def _vertical_offset(box: Box, size: int, face_y: float) -> float:
    fy, fh = box[1], box[3]
    return min(fy + fh / 2 - face_y * size, fy - (BOTTOM_HEADROOM_FACES if face_y == CAPTIONED_PANEL_FACE_Y else HEADROOM_FACES) * fh)


def _single_size(box: Box, width: int, height: int) -> Tuple[int, int]:
    """(crop_w, crop_h) of a tight 9:16 crop for a face box."""
    _, _, fw, fh = box
    crop_h = min(float(height), max(OUT_H / MAX_UPSCALE, fh / SINGLE_FACE_FRAC))
    # Two people sharing a crop both stay inside it.
    crop_h = min(float(height), max(crop_h, fw * 1.25 * 16 / 9))
    if crop_h * 9 / 16 > width:
        crop_h = width * 16 / 9
    crop_h = round_to_even(int(crop_h))
    return round_to_even(int(crop_h * 9 / 16)), crop_h


def _panel_size(box: Box, other: Box, width: int, height: int) -> Tuple[int, int]:
    """(w, h) of a 9:8 source window for one stacked panel."""
    panel_h = min(float(height), max(PANEL_H / MAX_UPSCALE, box[3] / PANEL_FACE_FRAC), width * 8 / 9)
    # Keep the neighbour's face out of the panel, within a looser upscale cap.
    gap = abs(_centre(box)[0] - _centre(other)[0]) - other[2] * 0.6
    # A panel on someone near the frame edge is pushed back into the frame,
    # towards the neighbour: it may only reach as far as the neighbour's face.
    if _centre(box)[0] >= _centre(other)[0]:
        room = width - (_centre(other)[0] + other[2] * 0.6)
    else:
        room = _centre(other)[0] - other[2] * 0.6
    reach = min(gap * 2, room)
    if fx_env.aim_enabled():
        # Of two who stand shoulder to shoulder, the panel of one shows half of the other: the same man twice.
        reach = min(reach, max(abs(_centre(box)[0] - _centre(other)[0]) * PANEL_NEIGHBOUR, box[3] / PANEL_FACE_MOST * 9 / 8))
    if reach < panel_h * 9 / 8:
        panel_h = max(PANEL_H / MAX_PANEL_UPSCALE, reach * 8 / 9)
    # Several people sharing the panel (a divided group) all stay inside it.
    panel_h = max(panel_h, box[2] * GROUP_PANEL_MARGIN * 8 / 9)
    panel_h = round_to_even(int(min(panel_h, height, width * 8 / 9)))
    return min(round_to_even(width), round_to_even(int(panel_h * 9 / 8))), panel_h


def _crop(segment: Segment, index: int, size: Tuple[int, int], face_y: float, width: int, height: int, windows=None) -> Tuple[str, float]:
    """``crop`` filter following person ``index``; returns it and the face bottom (0-1)."""
    w, h = size
    track = segment.tracks[index] if index < len(segment.tracks) else {}
    xs = {t: _centre(b)[0] - w / 2 for t, b in track.items()}
    ys = {t: _vertical_offset(b, h, face_y) for t, b in track.items()}
    box = segment.people[index]
    if not xs:
        xs = {segment.start: _centre(box)[0] - w / 2}
        ys = {segment.start: _vertical_offset(box, h, face_y)}
    # A still crop sits on the camera setup's pooled face, so every return
    # to that setup is framed identically.
    still_x = _centre(box)[0] - w / 2
    still_y = _vertical_offset(box, h, face_y)
    x = _axis(segment, xs, w, max(0, width - w), still_x)
    y = _axis(segment, ys, h, max(0, height - h), still_y)
    if windows is not None:
        windows.append([int(x) if x.isdigit() else x, int(y) if y.isdigit() else y, w, h])
    bottom = (box[1] + box[3] - clamp_even(int(still_y), 0, max(0, height - h))) / h
    return precision_crop(width, height, w, h, x, y, out_h=OUT_H if segment.kind == "single" else PANEL_H), bottom


def _single_placement(box: Box, width: int, height: int) -> Tuple[float, float]:
    """(face-centre output y, upscale) of a still single crop on ``box``."""
    w, h = _single_size(box, width, height)
    top = clamp_even(int(_vertical_offset(box, h, SINGLE_FACE_Y)), 0, max(0, height - h))
    return (_centre(box)[1] - top) / max(h, 1), OUT_H / max(h, 1)


def _single_chain(segment: Segment, width: int, height: int, windows=None) -> Tuple[str, float]:
    size = _single_size(segment.people[0], width, height)
    crop, bottom = _crop(segment, 0, size, SINGLE_FACE_Y, width, height, windows)
    return f"{crop},scale={OUT_W}:{OUT_H}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1", bottom


def _cover_chain(segment: Segment, width: int, height: int, windows=None) -> str:
    """Full-height 9:16 crop: still, centred on ``segment.cover_x``, or along ``segment.cover_path``."""
    from .reframing import build_smooth_pan_expression, compute_vertical_crop_dims

    crop_w, crop_h = compute_vertical_crop_dims(width, height)
    if segment.cover_path:
        x = build_smooth_pan_expression(segment.cover_path)
        if windows is not None:
            windows.append([x, 0, crop_w, crop_h])
        crop = precision_crop(width, height, crop_w, crop_h, x)
        return f"{crop},scale={OUT_W}:{OUT_H}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1"
    x = clamp_even(int(segment.cover_x * width - crop_w / 2), 0, max(0, width - crop_w))
    y = clamp_even(int((height - crop_h) / 2), 0, max(0, height - crop_h))
    if windows is not None:
        windows.append([x, y, crop_w, crop_h])
    return f"crop={crop_w}:{crop_h}:{x}:{y},scale={OUT_W}:{OUT_H}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1"


def _pair_chain(segment: Segment, width: int, height: int, label: str, windows=None) -> Tuple[str, float]:
    """Two stacked panels, left-hand person on top; returns the lower face bottom."""
    order = sorted(range(2), key=lambda i: _centre(segment.people[i])[0])
    top, bottom = order
    scale = f"scale={OUT_W}:{PANEL_H}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1"
    top_size = _panel_size(segment.people[top], segment.people[bottom], width, height)
    bottom_size = _panel_size(segment.people[bottom], segment.people[top], width, height)
    top_crop, _ = _crop(segment, top, top_size, TOP_PANEL_FACE_Y, width, height, windows)
    bottom_crop, face_bottom = _crop(segment, bottom, bottom_size, bottom_face_y(), width, height, windows)
    chain = (
        f"split=2[{label}t][{label}b];"
        f"[{label}t]{top_crop},{scale}[{label}tp];"
        f"[{label}b]{bottom_crop},{scale}[{label}bp];"
        f"[{label}tp][{label}bp]vstack=inputs=2"
    )
    return chain, 0.5 + face_bottom * 0.5


def _readable_crop(segment: Segment, width: int, height: int):
    if not segment.protected:
        return None
    from .common import FIT_DETAIL_MARGIN_FRAC
    left, right = segment.protected
    cw = clamp_even(int(np.ceil(width * (right - left + 2 * FIT_DETAIL_MARGIN_FRAC))),
                    min(round_to_even(int(height * 9 / 16)), width), width)
    x = clamp_even(int((left + right) * width / 2 - cw / 2), 0, width - cw)
    return [x, 0, cw, height]


def _fit_chain(label: str, blur_sigma: int = 14) -> str:
    from .common import dimmed_backdrop
    from .reframing import FIT_CHAIN

    bg_sigma = max(1, int(round(blur_sigma / 3.0)))
    return (
        f"split=2[{label}g][{label}f];"
        f"[{label}g]scale=180:320:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=180:320,"
        f"gblur=sigma={bg_sigma}:steps=2{dimmed_backdrop()},scale={OUT_W}:{OUT_H}:flags=bilinear,setsar=1[{label}bg];"
        f"[{label}f]{FIT_CHAIN}[{label}fg];"
        f"[{label}bg][{label}fg]overlay=(W-w)/2:(H-h)/2"
    )


def build_interview_filter(
    segments: Sequence[Segment], width: int, height: int, *, geometry=None
) -> Tuple[str, float]:
    """One-decode filter_complex producing [vout], and the lowest face bottom."""
    count = len(segments)
    parts = [f"[0:v]split={count}" + "".join(f"[s{i}]" for i in range(count))] if count > 1 else []
    lowest = 0.0
    for i, segment in enumerate(segments):
        source = f"[s{i}]" if count > 1 else "[0:v]"
        if count == 1:
            trim = ""
        elif i == count - 1:
            # No end: a stream running past the probed duration still renders.
            trim = f"trim=start={segment.start:.3f},"
        elif i == 0:
            trim = f"trim=end={segment.end:.3f},"
        else:
            trim = f"trim=start={segment.start:.3f}:end={segment.end:.3f},"
        windows = []
        if segment.kind == "single":
            chain, bottom = _single_chain(segment, width, height, windows)
            lowest = max(lowest, bottom)
        elif segment.kind == "pair":
            chain, bottom = _pair_chain(segment, width, height, f"c{i}", windows)
            lowest = max(lowest, bottom)
        elif segment.kind == "cover":
            chain = _cover_chain(segment, width, height, windows)
        else:
            window = _readable_crop(segment, width, height)
            prefix = f"crop={window[2]}:{height}:{window[0]}:0," if window else ""
            chain = prefix + _fit_chain(f"c{i}")
            windows.append(window or [0, 0, width, height])
        if geometry is not None:
            sharp = OUT_W * height / windows[0][2] if segment.kind == "fit" else OUT_H
            row = foreground(segment.start, segment.end, segment.kind, segment.reason, sharp)
            if len(windows) == 1:
                row["crop"] = windows[0]
            else:
                row["panels"] = windows
            geometry.append(row)
        parts.append(f"{source}{trim}{chain},format=yuv420p,setpts=PTS-STARTPTS[v{i}]")
    if count > 1:
        parts.append("".join(f"[v{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=0[vout]")
    else:
        parts[-1] = parts[-1][: -len("[v0]")] + "[vout]"
    return ";".join(parts), lowest


def _reported(segment: Segment) -> Dict[str, Any]:
    """A shot as the layout report lists it: ``pair``, ``single`` or ``fit``.

    A cover is a frame-filling crop, so captions and the hook title treat it
    as a ``single``; its reason says ``cover``.
    """
    cover = segment.kind == "cover"
    return {
        "start": round(segment.start, 3), "end": round(segment.end, 3),
        "kind": "single" if cover else segment.kind,
        "reason": "cover" if cover else segment.reason,
    }


from collections import OrderedDict
import threading

_DEFAULT_SUBPROCESS_RUN = subprocess.run
_FC_LOCK = threading.Lock()
_FC_CACHE: "OrderedDict[tuple, Tuple[List[float], np.ndarray]]" = OrderedDict()
_FC_INFLIGHT: Dict[tuple, threading.Event] = {}
_FC_CACHE_MAX = 6


def _frame_changes_cache_key(
    input_path: Path,
    clip_start: float,
    clip_duration: Optional[float],
    keep_ranges: Optional[Sequence[Tuple[float, float]]],
    output_offsets: Optional[Sequence[float]],
) -> Optional[tuple]:
    from .frame_pack import _file_sig, _slice_key

    sig = _file_sig(input_path)
    if sig is None:
        return None
    return _slice_key(
        sig,
        sample_fps=0.0,
        proc_width=CUT_PROBE_W,
        clip_start=clip_start,
        clip_duration=clip_duration,
        keep_ranges=keep_ranges,
        output_offsets=output_offsets,
    )


def frame_changes(
    input_path: Path,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Tuple[List[float], np.ndarray]:
    """Presentation time and a 64x36 grey thumbnail of every frame.

    One tiny full-rate decode (cached per clip slice across cut checks);
    ``precise_cuts`` reads the edits from it.
    """
    import unittest.mock
    from .ffmpeg import build_analysis_range_args, resolve_ffmpeg_threads
    from .frame_pack import fast_decode_input_args

    cache_key = (
        _frame_changes_cache_key(input_path, clip_start, clip_duration, keep_ranges, output_offsets)
        if not isinstance(subprocess.run, unittest.mock.NonCallableMock)
        else None
    )
    if cache_key is not None:
        while True:
            with _FC_LOCK:
                cached = _FC_CACHE.get(cache_key)
                if cached is not None:
                    _FC_CACHE.move_to_end(cache_key)
                    return list(cached[0]), cached[1]
                wait_ev = _FC_INFLIGHT.get(cache_key)
                if wait_ev is None:
                    _FC_INFLIGHT[cache_key] = threading.Event()
                    break
            wait_ev.wait(timeout=120.0)

    try:
        vf_base = f"scale={CUT_PROBE_W}:{CUT_PROBE_H}:flags=fast_bilinear,format=gray,showinfo"
        decode_args = fast_decode_input_args(duration_hint=clip_duration)
        if keep_ranges and len(keep_ranges) >= 2:
            in_args, flt_args = build_analysis_range_args(
                input_path,
                list(keep_ranges),
                f"scale={CUT_PROBE_W}:{CUT_PROBE_H}:flags=area,format=gray",
                list(output_offsets) if output_offsets is not None else None,
            )
            flt_args = [
                "-filter_complex",
                flt_args[1].replace("[aout]", ",showinfo[aout]"),
                "-map",
                "[aout]",
            ]
            command = [
                "ffmpeg", "-v", "info", "-nostdin", "-an", "-sn",
                *decode_args,
                *in_args,
                *flt_args,
                "-fps_mode", "passthrough",
                "-threads", str(resolve_ffmpeg_threads()),
                "-f", "rawvideo", "-",
            ]
        else:
            seek_args: List[str] = []
            if clip_duration is not None:
                seek_args = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{clip_duration:.3f}"]
            command = [
                "ffmpeg", "-v", "info", "-nostdin", "-an", "-sn",
                *decode_args,
                *seek_args,
                "-i", str(input_path),
                "-vf", vf_base,
                # One output frame per decoded frame, so frames and times pair up.
                "-fps_mode", "passthrough",
                "-threads", str(resolve_ffmpeg_threads()),
                "-f", "rawvideo", "-",
            ]
        proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError("cut probe decode failed")
        times = [float(m) for m in re.findall(rb"pts_time:\s*(-?[\d.]+)", proc.stderr)]
        size = CUT_PROBE_W * CUT_PROBE_H
        count = min(len(times), len(proc.stdout) // size)
        frames = np.frombuffer(proc.stdout[: count * size], np.uint8).reshape(count, size).copy()
        frames.flags.writeable = False
        result_times = times[:count]
        if cache_key is not None and count > 0:
            with _FC_LOCK:
                _FC_CACHE[cache_key] = (list(result_times), frames)
                _FC_CACHE.move_to_end(cache_key)
                while len(_FC_CACHE) > _FC_CACHE_MAX:
                    _FC_CACHE.popitem(last=False)
        return result_times, frames
    finally:
        if cache_key is not None:
            with _FC_LOCK:
                ev = _FC_INFLIGHT.pop(cache_key, None)
                if ev is not None:
                    ev.set()


_DEFAULT_FRAME_CHANGES = frame_changes


def precise_cuts(
    times: Sequence[float], frames: np.ndarray, coarse: Sequence[float], sample_period: float = 1 / 3
) -> List[float]:
    """Frame-accurate camera cuts: hard cuts found at full rate, plus soft ones.

    A cut is a picture change over one to CUT_MAX_FRAMES frames (a straight
    cut, or a short whip or flash transition) that is much larger than the
    frame changes just before and after it and than the clip's local motion.
    The frames either side must differ, so a camera flash that returns to the
    same picture is not a cut. Its time sits halfway through the transition,
    so ``trim`` splits on the edit. A coarse (sampled) cut with no cut found
    in the third of a second before it is a dissolve or a slow change; it
    keeps its time.
    """
    count = min(len(times), len(frames))
    hard: List[float] = []
    if count >= 2:
        pix = frames[:count].astype(np.int16)
        steps = np.abs(np.diff(pix, axis=0)).mean(axis=1)
        n = len(steps)
        i = 0
        while i < n:
            found = None
            for k in range(1, CUT_MAX_FRAMES + 1):
                if i + k > n or float(steps[i:i + k].min()) < CUT_MIN_DIFF * (0.5 if k > 1 else 1):
                    break
                span = float(np.abs(pix[i + k] - pix[i]).mean())
                outside = max(float(steps[i - 1]) if i > 0 else 0.0,
                              float(steps[i + k]) if i + k < n else 0.0)
                lo, hi = max(0, i - 15), min(n, i + k + 15)
                local = np.concatenate([steps[lo:i], steps[i + k:hi]])
                level = float(np.median(local)) if len(local) else 0.0
                if (span >= CUT_MIN_DIFF and float(steps[i:i + k].min()) >= CUT_PEAK_RATIO * outside
                        and span >= CUT_SPIKE_RATIO * max(level, 1.5)):
                    found = k
                    break
            if found:
                hard.append((times[i] + times[i + found]) / 2)
                i += found
            else:
                i += 1
    soft = [
        c for c in coarse
        if not any(c - sample_period - 0.07 <= h <= c + 0.04 for h in hard)
    ]
    return sorted(hard + soft)


def dense_face_samples(
    input_path: Path,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> List[FaceFrame]:
    """Face boxes of the whole clip at DENSE_FPS (one more small decode, faces only)."""
    from .reframing import analyze_vertical_clip

    kwargs: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        kwargs["keep_ranges"] = list(keep_ranges)
        if output_offsets is not None:
            kwargs["output_offsets"] = list(output_offsets)
    elif clip_duration is not None:
        kwargs["clip_start"] = clip_start
        kwargs["clip_duration"] = clip_duration
    return list(
        analyze_vertical_clip(
            input_path, sample_fps=DENSE_FPS, proc_width=320, analyze_context=False, **kwargs
        )[2]
    )


_DEFAULT_DENSE_FACE_SAMPLES = dense_face_samples


def _on_exact_cuts(
    build: Any, scene_cuts: Sequence[float], duration: float, input_path: Optional[Path], probe: Any = None
) -> Optional[List[Segment]]:
    """``build(cuts)`` on the sampled cuts, then again on frame-accurate ones.

    None when either plan is refused. If the frame search fails, the plan on
    the sampled cuts stands.
    """
    coarse = [c for c in scene_cuts if 0 < c < duration]
    segments = build(coarse)
    if segments is None or input_path is None:
        return segments
    try:
        times, thumbnails = probe() if probe else frame_changes(input_path)
        cuts = [c for c in precise_cuts(times, thumbnails, coarse) if 0 < c < duration]
        segments = build(cuts)
    except Exception as exc:
        logger.warning("Frame-accurate cut search failed (%s); switching on sampled cuts", exc)
    return segments


def plan_solo_layout(
    width: int,
    height: int,
    duration: float,
    scene_cuts: Sequence[float],
    face_samples: Sequence[FaceFrame],
    input_path: Optional[Path] = None,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Optional[Dict[str, Any]]:
    """The interview's tight ``single`` crop for one person on camera, or None.

    Every shot must show one person (one_person in ``_classify``: a face at
    least SINGLE_MIN_FACE_H_FRAC of the frame tall, nobody else). The crop
    follows that face, eyes near the upper third, and each return to the same
    camera setup gets the same zoom. Refused (None) when a shot shows nobody,
    a second person or only a small face, when the face sits too low in the
    frame to reach SOLO_MAX_FACE_Y within the upscale cap, or when the source
    is too small to crop sharply (SOLO_MAX_UPSCALE).
    """
    from .reframing import compute_vertical_crop_dims

    if width < 2 or height < 2 or duration <= 0 or not face_samples:
        return None
    if width / height <= 1.05:
        return None
    crop_w, _ = compute_vertical_crop_dims(width, height)

    def solo(cuts: Sequence[float]) -> Optional[List[Segment]]:
        segments = _segments(duration, cuts, face_samples, (), width, height, crop_w)
        if not segments or any(s.kind != "single" or s.reason != "one_person" for s in segments):
            return None
        return segments

    probe = (
        (
            lambda: frame_changes(
                input_path,
                clip_start=clip_start,
                clip_duration=clip_duration,
                keep_ranges=keep_ranges,
                output_offsets=output_offsets,
            )
        )
        if (input_path is not None and (clip_duration is not None or (keep_ranges and len(keep_ranges) >= 2)))
        else None
    )
    segments = _on_exact_cuts(solo, scene_cuts, duration, input_path, probe)
    if segments is None:
        return None
    _pool_setups(segments, width)
    placements = [_single_placement(s.people[0], width, height) for s in segments]
    face_y = max(y for y, _ in placements)
    upscale = max(scale for _, scale in placements)
    if face_y > SOLO_MAX_FACE_Y or upscale > SOLO_MAX_UPSCALE:
        logger.info("Solo crop refused: face at %.2f, upscale %.2fx", face_y, upscale)
        return None
    geometry = []
    video_filter, lowest = build_interview_filter(segments, width, height, geometry=geometry)
    summary = [
        {"start": round(s.start, 3), "end": round(s.end, 3), "kind": s.kind, "reason": s.reason}
        for s in segments
    ]
    logger.info("Solo layout: %s", summary)
    return {
        "kind": "solo",
        "foregrounds": geometry,
        "video_filter": video_filter,
        "segments": summary,
        "face_bottom": lowest,
        "face_y": face_y,
        "upscale": upscale,
    }


def plan_interview_layout(
    width: int,
    height: int,
    duration: float,
    scene_cuts: Sequence[float],
    face_samples: Sequence[FaceFrame],
    context: Sequence[Any],
    input_path: Optional[Path] = None,
    read_words: Any = None,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
    titled: Sequence[Tuple[float, float]] = (),
) -> Optional[Dict[str, Any]]:
    """Per-shot single/pair/fit plan, or None when the clip is not an interview.

    The clip needs at least PAIR_MIN_SECONDS of a two-shot. Two low faces
    side by side and nothing else are webcam tiles, which keep the call
    stack (``choose_talking_head_layout``) even across a jump cut. With
    ``input_path`` the switches land on the exact frame of each camera cut
    (``precise_cuts``), including cuts the sampled analysis missed.
    """
    from .reframing import compute_vertical_crop_dims

    if width < 2 or height < 2 or duration <= 0 or not face_samples or not context:
        return None
    if width / height <= 1.05:
        return None
    crop_w, _ = compute_vertical_crop_dims(width, height)

    fine: Dict[str, Any] = {}
    slice_kwargs: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        slice_kwargs["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            slice_kwargs["output_offsets"] = output_offsets
    elif clip_duration is not None:
        slice_kwargs["clip_start"] = clip_start
        slice_kwargs["clip_duration"] = clip_duration

    def dense(start: float, end: float) -> List[FaceFrame]:
        if input_path is None or duration > DENSE_MAX_SECONDS or end <= start:
            return []
        # For single-range clips where the two-shot spans less than 65% of the clip, decode
        # only that segment at DENSE_FPS instead of the whole clip (~3x fewer frames & YuNet calls).
        if (
            not (keep_ranges and len(keep_ranges) >= 2)
            and (end - start) < duration * 0.65
            and dense_face_samples is _DEFAULT_DENSE_FACE_SAMPLES
            and Path(input_path).is_file()
        ):
            seg_cache: Dict[Tuple[float, float], List[FaceFrame]] = fine.setdefault("seg_samples", {})
            skey = (round(start, 2), round(end, 2))
            if skey not in seg_cache:
                try:
                    raw = dense_face_samples(
                        input_path,
                        clip_start=clip_start + start,
                        clip_duration=max(0.1, end - start),
                    )
                    seg_cache[skey] = [(start + t, faces) for t, faces in raw]
                except Exception as exc:
                    logger.warning("Fine face sampling failed (%s); switching on the coarse samples", exc)
                    seg_cache[skey] = []
            return list(seg_cache[skey])
        if "samples" not in fine:
            try:
                fine["samples"] = dense_face_samples(input_path, **slice_kwargs)
            except Exception as exc:
                logger.warning("Fine face sampling failed (%s); switching on the coarse samples", exc)
                fine["samples"] = []
        return [(t, faces) for t, faces in fine["samples"] if start <= t < end]

    def probe() -> Tuple[List[float], np.ndarray]:
        if "probe" not in fine:
            fine["probe"] = frame_changes(input_path, **slice_kwargs)
        return fine["probe"]

    def picture(t: float) -> Optional[np.ndarray]:
        if input_path is None:
            return None
        try:
            times, frames = probe()
        except Exception:
            return None
        if not len(times):
            return None
        index = min(int(np.searchsorted(times, t)), len(times) - 1)
        if index > 0 and abs(times[index - 1] - t) <= abs(times[index] - t):
            index -= 1
        return frames[index].reshape(CUT_PROBE_H, CUT_PROBE_W)

    seen: Dict[Tuple[float, float], Optional[List[Optional[Tuple[float, float]]]]] = {}

    def facing(start: float, end: float, boxes: Sequence[Box]) -> Optional[List[Optional[Tuple[float, float]]]]:
        # The plan is built twice (sampled cuts, then exact ones); most stretches are the same both times.
        if input_path is None:
            return None
        key = (round(start, 2), round(end, 2))
        if key not in seen:
            src_start, src_end = start, end
            if keep_ranges and len(keep_ranges) >= 2:
                from .source_captions import _clip_moment_to_source_time

                src_start = _clip_moment_to_source_time(
                    start, keep_ranges=keep_ranges, output_offsets=output_offsets
                )
                # Keep the facing probe inside the kept range containing src_start.
                containing = next(
                    ((r0, r1) for r0, r1 in keep_ranges if r0 - 1e-3 <= src_start <= r1 + 1e-3),
                    keep_ranges[-1],
                )
                src_end = min(containing[1], src_start + max(0.0, end - start))
            elif clip_duration is not None:
                src_start = clip_start + start
                src_end = clip_start + end
            seen[key] = probe_eye_ratios(input_path, src_start, src_end, boxes, width, height)
        return seen[key]

    # Words of the content found so far. The plan is built twice (sampled cuts, then exact ones), so by the
    # second build every shot is judged against all of the clip's content.
    known: set = set()

    def interview(cuts: Sequence[float]) -> Optional[List[Segment]]:
        segments = _segments(
            duration, cuts, face_samples, context, width, height, crop_w, dense, picture, facing, read_words,
            known)
        segments = _steady(segments, cuts)
        # A divided group does not make a clip an interview by itself: a
        # three-host podcast or a call gallery keeps speaker framing and the
        # gallery layouts. Beside a real two-shot it is composed like one.
        pairs = [s for s in segments if s.kind == "pair" and s.reason == "two_people"]
        # An over-the-shoulder shot is a two-shot too, framed on the person facing the lens.
        two_shots = pairs + [s for s in segments if s.kind == "single" and s.reason == "over_shoulder"]
        if sum(s.end - s.start for s in two_shots) < PAIR_MIN_SECONDS:
            return None
        singles = [s for s in segments if s.kind == "single"]
        if not singles and all(min(b[1] for b in s.people) > height * WEBCAM_FACE_TOP for s in pairs):
            return None
        return segments

    segments = _on_exact_cuts(interview, scene_cuts, duration, input_path, probe if input_path else None)
    if segments is None:
        return None
    _pool_setups(segments, width)
    segments = _merge_neighbours(_still_where_the_person_is_lost(_merge_neighbours(segments), width, height))
    segments = _merge_neighbours(_with_titles_whole(_hold_content(segments), titled))
    geometry = []
    video_filter, lowest = build_interview_filter(segments, width, height, geometry=geometry)
    summary = [_reported(s) for s in segments]
    logger.info("Interview layout: %s", summary)
    result = {
        "foregrounds": geometry,
        "kind": "interview",
        "video_filter": video_filter,
        "segments": summary,
        "face_bottom": lowest,
    }
    # The hook title sits in the top safe area, which in a stacked two-shot is
    # the top person's face. Opening on a pair, put it on the panel seam. The
    # title keeps one row for as long as it shows, and in a frame-filling crop
    # the seam is the face or chest of the person in it: the seam is used when
    # the two-shot fills most of the title's time, the top otherwise.
    shown = min(duration, HOOK_TITLE_SECONDS)
    paired = sum(min(s.end, shown) - s.start for s in segments if s.kind == "pair" and s.start < shown)
    if paired > shown / 2:
        result["hook_center_y"] = PAIR_SEAM_Y
    return result

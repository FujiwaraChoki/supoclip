"""Resolve caption ownership only within a composited two-person shot."""

from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np

from .face_detection import open_yunet_detector
from .ffmpeg import output_offsets_for_ranges

FPS = 15
SIZE = 192
PANEL_Y = (.405, .835)
_GRID = np.mgrid[-.13:.14:.04, -.085:.096:.03].reshape(2, -1).T
_POINTS = np.vstack((_GRID, _GRID - (0, .23)))


def _motion(before, after, face) -> float | None:
    """Lip deformation relative to the cheek, in percent of face height."""
    height = face[3]
    mouth = (face[10:12] + face[12:14]) / 2
    points = (_POINTS * height + mouth).astype(np.float32)
    if points.min() < 6 or points.max() >= SIZE - 6:
        return None
    # Round-trip the tracks so a turn or occlusion cannot create a huge vote.
    moved, ok, _ = cv2.calcOpticalFlowPyrLK(before, after, points, None, winSize=(11, 11), maxLevel=2)
    back, valid, _ = cv2.calcOpticalFlowPyrLK(after, before, moved, None, winSize=(11, 11), maxLevel=2)
    good = (ok & valid).ravel().astype(bool) & (np.linalg.norm(back - points, axis=1) < 1)
    lips, cheek = [
        flow[mask] for flow, mask in zip(np.split((moved - points) * (100 / height), 2), np.split(good, 2))
    ]
    if min(len(lips), len(cheek)) < len(_GRID) * .7 or np.linalg.norm(cheek.mean(axis=0)) > 12:
        return None
    # Dispersion ignores translation. Subtract motion also seen above the lips.
    value = np.linalg.norm(lips.std(axis=0)) - .8 * np.linalg.norm(cheek.std(axis=0))
    return float(np.clip(value, 0, .85))


def _samples(path: Path, faces: list, source: float, start: float, duration: float):
    detector = open_yunet_detector()
    if detector is None or min(face[3] for face in faces) < 40:
        return
    crops = []
    for x, y, w, h in faces:
        side = round(h * 1.1) * 2
        crops.append(f"crop={side}:{side}:{int(x + w/2 - side/2)}:{int(y + h/2 - side/2)},scale={SIZE}:{SIZE}")
    graph = (f"[0:v]fps={FPS},split[a][b];[a]{crops[0]}[top];[b]{crops[1]}[bottom];"
             "[top][bottom]hstack[out]")
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", str(source),
        "-t", str(duration), "-i", str(path), "-filter_complex", graph, "-map", "[out]",
        "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
    ], timeout=15, stderr=subprocess.DEVNULL)
    previous = []
    for i, frame in enumerate(np.frombuffer(raw, np.uint8).reshape(-1, SIZE, SIZE * 2, 3)):
        current = []
        for tile in np.split(frame, 2, axis=1):
            rows = detector.landmarks(tile)
            if rows is None or len(rows) != 1 or rows[0][3] < SIZE * .22:
                break
            current.append((cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY), rows[0]))
        if len(previous) == len(current) == 2:
            scores = [_motion(gray, new[0], face) for (gray, face), new in zip(previous, current)]
            if None not in scores:
                yield start + (i - .5) / FPS, scores
        previous = current


def _winner(samples: list, start: float, end: float) -> int | None:
    evidence = [scores for t, scores in samples if start <= t < end]
    if len(evidence) < max(5, (end - start) * FPS * .55):
        return None
    means = np.mean(evidence, axis=0)
    winner = int(np.argmax(means))
    other = means[1 - winner]
    if means[winner] >= max(.23, 1.6 * other, other + .12):
        return winner
    return None


def _assign(words: list[dict], samples: list) -> list[int | None]:
    """Use uninterrupted phrases as votes. Never learn from simultaneous speech."""
    labels = {w["speaker"] for w in words if w.get("speaker") is not None}
    result = [None] * len(words)
    if len(labels) > 2:
        return result
    votes = {}
    first = 0
    for i, word in enumerate(words):
        label = word.get("speaker")
        if i + 1 < len(words):
            following = words[i + 1]
            if (following.get("speaker") == label and following["start"] - word["end"] < .4
                    and not word["text"].rstrip().endswith((".", "?", "!", "。", "？", "！"))):
                continue
        start, end = words[first]["start"], word["end"]
        # Exclude the tail of a previous speaker and the next speaker's entry.
        if first:
            start = max(start, max(w["end"] for w in words[:first]))
        if i + 1 < len(words):
            end = min(end, words[i + 1]["start"])
        panel = _winner(samples, start, end)
        if panel is not None:
            if label is not None:
                votes.setdefault(label, set()).add(panel)
            elif not labels:
                result[first:i + 1] = [panel] * (i + 1 - first)
        first = i + 1
    if labels:
        mapping = {label: next(iter(v)) for label, v in votes.items() if len(v) == 1}
        if len(mapping) == len(votes) == len(set(mapping.values())):
            result = [mapping.get(w.get("speaker")) for w in words]
    return result


def _sources(begin, end, clip_start, keep_ranges, output_offsets):
    if not keep_ranges:
        yield clip_start + begin, begin, end
        return
    offsets = output_offsets or output_offsets_for_ranges(keep_ranges)
    for i, ((a, b), offset) in enumerate(zip(keep_ranges, offsets)):
        # Skip the blended frames on either side of a junction.
        left = max(begin, offset)
        if i:
            left = max(left, offsets[i - 1] + keep_ranges[i - 1][1] - keep_ranges[i - 1][0])
        right = min(end, offset + b - a, offsets[i + 1] if i + 1 < len(offsets) else end)
        if right > left:
            yield a + left - offset, left, right


def panel_positions(
    path: Path, shots: list[dict], words: list[dict], *, clip_start: float = 0,
    keep_ranges: list | None = None, output_offsets: list | None = None,
) -> list[float | None]:
    """Return output-relative word centres. None keeps the normal shared line."""
    positions = [None] * len(words)
    budget = 16  # At most eight seconds of small paired crops per seek.
    for shot in shots:
        for source, start, end in _sources(shot["start"], shot["end"], clip_start, keep_ranges, output_offsets):
            indices = [i for i, w in enumerate(words) if start <= (w["start"] + w["end"]) / 2 < end]
            if not indices:
                continue
            local = [words[i] for i in indices]
            if shot.get("speakers"):
                mapping = {str(label): panel for panel, label in enumerate(shot["speakers"])}
                panels = [mapping.get(str(w.get("speaker"))) for w in local]
            else:
                # Avoid jumping to the seam for just the tail of the last word
                # when the camera cuts to a reaction.
                if min(end, local[-1]["end"]) - max(start, local[0]["start"]) < .35:
                    continue
                samples = []
                cursor = max(start, local[0]["start"] - .2)
                stop = min(end, max(w["end"] for w in local) + .2)
                while cursor + .35 < stop and budget:
                    budget -= 1
                    samples.extend(_samples(path, shot["faces"], source + cursor - start, cursor, min(8, stop - cursor)))
                    cursor += 8
                panels = _assign(local, samples)
            for i, panel in zip(indices, panels):
                positions[i] = PANEL_Y[panel] if panel is not None else shot.get("seam", .5)
    return positions

"""Find changes of pace on the original source clock, including gaps in speech."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging
import math
from pathlib import Path
import subprocess

import numpy as np

from ..clip_duration import ClipDuration
from ..workflows.language import ends_question, ends_sentence, is_no_space
from .ffmpeg import select_audio_stream_index

logger = logging.getLogger(__name__)
# The two tracks share a half-second grid. Bound both decoding and Python memory
# even for files that report a bogus duration.
_HZ = 2
_WIDTH, _HEIGHT = 48, 27
_MAX_SECONDS = 6 * 3600


@dataclass(frozen=True)
class Moment:
    time: float
    motion: bool
    sound: bool
    onset: float
    offset: float
    reveal: float | None = None
    settled: float | None = None

    @property
    def evidence(self) -> str:
        if self.reveal is not None:
            return "movement followed by a prominent central graphic"
        if self.settled is not None:
            return "an action followed by a visible change that stays on screen"
        if self.motion and self.sound:
            return "sustained movement and a rise in sound"
        return "sustained movement" if self.motion else "a rise in sound"


def _decode(
    path: Path, duration: float, *, picture: bool, reveals: list[Moment] | None = None,
) -> np.ndarray:
    command = ["ffmpeg", "-nostdin", "-v", "error", "-threads", "2"]
    if picture:
        # Skipping H.264/HEVC in-loop deblocking speeds up 48x27 motion scans
        # by ~20-25% with zero visible impact on area-averaged luma diffs.
        command += ["-skip_loop_filter", "all"]
        if duration > 300:
            # Long recordings: decode keyframes only. fps holds each picture up to
            # the next keyframe, preserving wall time even for variable frame rate.
            command += ["-skip_frame", "nokey"]
    sidecar = next(
        (
            candidate
            for candidate in (
                path.with_name(f"{path.stem}.transcription.m4a"),
                path.with_name(f"{path.stem}.transcription.mp3"),
            )
            if candidate.is_file() and candidate.stat().st_size > 0
        ),
        None,
    )
    use_sidecar = not picture and sidecar is not None
    command += [
        "-i", str(sidecar if use_sidecar else path), "-t", str(min(duration, _MAX_SECONDS)),
        "-filter_threads", "1",
    ]
    if picture:
        command += [
            "-map", "0:V:0", "-an", "-vf",
            f"fps={_HZ}:start_time=0,scale={_WIDTH}:{_HEIGHT}:flags=area,format=gray",
            "-f", "rawvideo", "-",
        ]
    else:
        stream = 0 if use_sidecar else select_audio_stream_index(path)
        if stream is None:
            return np.empty(0)
        command += [
            "-map", f"0:a:{stream}", "-vn", "-af",
            f"aformat=channel_layouts=mono,aresample=8000:first_pts=0,asetnsamples=n={8000 // _HZ},"
            "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
            "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
            "-f", "null", "-",
        ]
    raw = subprocess.run(command, capture_output=True, check=True, timeout=120).stdout
    if not picture:
        levels = [
            float(line.split(b"=")[1]) for line in raw.splitlines()
            if line.startswith(b"lavfi.astats.Overall.RMS_level=")
        ]
        return np.array(levels).clip(-80, 0)

    frames = np.frombuffer(raw, np.uint8).reshape(-1, _HEIGHT, _WIDTH)
    changes = np.zeros(len(frames))
    # Count local changes too (hands, a ball, a small game character). A cut,
    # flash or slide advance alone must never be enough to nominate a clip.
    for start in range(1, len(frames), 256):
        batch = frames[start - 1:start + 256].astype(np.float32)
        diff = np.abs(np.diff(batch, axis=0)).clip(max=64)
        tiles = diff.reshape(len(diff), 3, 9, 4, 12).mean(axis=(2, 4))
        changes[start:start + len(diff)] = (
            .6 * diff.mean(axis=(1, 2)) + .4 * tiles.max(axis=(1, 2))
        )
    if reveals is not None:
        reveals.extend(_visual_outcomes(frames, changes, keyframes=duration > 300))
        if duration <= 300:
            reveals.extend(_settled_changes(frames, changes))
    return changes


def _settled_changes(frames: np.ndarray, motion: np.ndarray) -> list[Moment]:
    """Find a changed object or scene after an attempt, without needing text.

    Require a quiet before and after, a multi-frame action and a persistent
    local difference against a stable background. Ignore cuts and light changes.
    Keyframe-only decoding cannot establish a hold.
    """
    active = np.flatnonzero(motion >= 4)
    events = []
    for run in np.split(active, np.flatnonzero(np.diff(active) > 2) + 1):
        if len(run) < 4:
            continue
        a, b = int(run[0]), int(run[-1])
        # The first and last partial samples can fall just below the
        # movement threshold. Include them before checking the still holds.
        if a and motion[a-1] > 3:
            a -= 1
        if b + 1 < len(motion) and motion[b+1] > 3:
            b += 1
        if a < 3 or b + 4 >= len(frames) or b - a > 40 or motion[run].max() > 38:
            continue
        if max(motion[a-2:a].max(), motion[b+1:b+5].max()) > 3:
            continue
        before = np.median(frames[a-3:a], axis=0)
        delta = frames[b:b+5] - before
        delta -= np.median(delta, axis=(1, 2), keepdims=True)
        changed = (np.abs(delta) > 25).all(axis=0)
        # A credit strip can animate in over an otherwise steady final shot.
        # Reject wide changes confined to a title band, while allowing small
        # moving subjects near the top or bottom of the picture.
        if any(band.sum() >= .9 * changed.sum() and band.sum(axis=1).max() >= .45 * _WIDTH
               for band in (changed[:8], changed[-8:])):
            continue
        border = np.concatenate((changed[:3].ravel(), changed[-3:].ravel(),
                                 changed[:, :4].ravel(), changed[:, -4:].ravel()))
        if not .025 <= changed.mean() <= .48 or border.mean() > .1:
            continue
        if changed.reshape(3, 9, 4, 12).mean(axis=(1, 3)).max() < .16:
            continue
        events.append(Moment(
            float(run[motion[run].argmax()] / _HZ), True, False,
            max(0., a / _HZ - 2), (b + 5) / _HZ, settled=b / _HZ,
        ))
    return events


def _visual_outcomes(
    frames: np.ndarray, motion: np.ndarray, *, keyframes: bool,
) -> list[Moment]:
    """Look for an attempt followed by a held, high-contrast result graphic.

    The tiny scan can locate this visual beat without reading the words or
    assuming a win or loss. Only use the existing half-second frames.
    """
    if len(frames) < 8:
        return []
    # A title across the middle should stand out against both the picture
    # and the rows around it. Test both ink polarities. Alternating strokes
    # distinguish lettering from a uniformly bright moving object.
    band = frames[:, 11:16, 16:32]
    columns = band.mean(axis=1, dtype=np.float32)
    above = frames[:, 6:10, 16:32].mean(axis=1, dtype=np.float32)
    below = frames[:, 17:21, 16:32].mean(axis=1, dtype=np.float32)
    prominence = columns.mean(axis=1) - frames.mean(axis=(1, 2), dtype=np.float32)
    local = np.where(
        prominence[:, None] > 0,
        band.max(axis=1) - np.maximum(above, below),
        np.minimum(above, below) - band.min(axis=1),
    )
    strokes = (np.abs(np.diff(columns, axis=1)) >= 10).sum(axis=1)
    visible = np.flatnonzero(
        (np.abs(prominence) >= 48) & ((local >= 70).sum(axis=1) >= 11) & (strokes >= 5)
    )
    outcomes = []
    for group in np.split(visible, np.flatnonzero(np.diff(visible) > 1) + 1):
        # Reject flashes, persistent HUDs and long static menus. A single
        # keyframe repeated by fps is insufficient evidence of a held graphic.
        if not 3 <= len(group) <= 8 * _HZ:
            continue
        first, last = int(group[0]), int(group[-1])
        if keyframes and not motion[first + 1:last + 1].any():
            continue
        # Start after the last sustained lull in the run-up. This keeps the
        # attempt together even when the loudest point happened early.
        left = max(0, first - 25 * _HZ)
        active = np.flatnonzero(motion[left:first] >= 8) + left
        if len(active) < 4 or active[-1] < first - 4 * _HZ:
            continue
        gaps = np.flatnonzero(np.diff(active) > (8 if keyframes else 3) * _HZ)
        if gaps.size:
            active = active[gaps[-1] + 1:]
        if len(active) < 4:
            continue
        # Include the fade of the card, without straying into a restart.
        after = last + 1
        if after < len(frames) and frames[after].mean() > 8:
            after += 1
        outcomes.append(Moment(
            time=float(active[motion[active].argmax()] / _HZ),
            motion=True, sound=False,
            onset=max(0., float(active[0] / _HZ) - .5), offset=after / _HZ,
            reveal=first / _HZ,
        ))
    return outcomes


def _strength(values: np.ndarray, floor: float, rise: float, width: int) -> np.ndarray:
    """Reward sustained excursions above this recording's own background."""
    if len(values) < width:
        return np.zeros(len(values))
    baseline = max(floor, float(np.median(values)))
    # A levelled voice track has a much smaller dynamic range than a game.
    rise = min(rise, max(rise / 3, float(np.percentile(values, 95)) - baseline))
    excess = ((values - baseline) / rise).clip(0, 1)
    # A single loud sample, or a cut to a card and back, scores zero.
    total = np.convolve(excess, np.ones(width), mode="same")
    return np.maximum(0, total - 2) / (width - 2)


def rank_moments(audio: np.ndarray, motion: np.ndarray, *, keyframes: bool) -> list[Moment]:
    length = max(len(audio), len(motion))
    if not length:
        return []
    sound = np.zeros(length)
    picture = np.zeros(length)
    sound[:len(audio)] = _strength(audio, -48, 12, 8)
    # Keyframes may be several seconds apart. Require repeated changes,
    # but allow more time for them to arrive.
    picture[:len(motion)] = _strength(motion, 2, 12, 32 if keyframes else 8)
    if keyframes:
        picture = np.minimum(1, picture * 5)
    score = picture + sound + np.minimum(picture, sound)
    # Prefer the middle of a sustained burst to either shoulder of a plateau.
    score += .1 * np.convolve(score, np.ones(min(20, length)) / 20, mode="same")
    moments = []
    # Group nearby peaks into one attempt. Stop at a sustained lull so that
    # the bounds include the finish even if the loudest point came early.
    active = np.flatnonzero(score >= .08)
    groups = np.split(active, np.flatnonzero(np.diff(active) > 3) + 1)
    peaks = [(group[score[group].argmax()], group[0], group[-1]) for group in groups if group.size]
    for index, first, last in sorted(peaks, key=lambda item: -score[item[0]]):
        if score[index] < .23 or len(moments) >= 96:
            break
        time = float(index / _HZ)
        if any(abs(time - other.time) < 12 for other in moments):
            continue
        moments.append(Moment(
            time, bool(picture[index] >= .08), bool(sound[index] >= .08),
            float(first / _HZ), float((last + 1) / _HZ),
        ))
    return moments


_DEFAULT_DECODE = _decode


def scan_moments(path: Path, duration: float, *, picture: bool = True) -> list[Moment]:
    """Each track is optional, including when only stream audio is available."""
    reveals: list[Moment] = []

    def track(video: bool) -> np.ndarray:
        try:
            return _decode(path, duration, picture=video, reveals=reveals if video else None)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            logger.debug("Highlight signal unavailable (%s)", type(error).__name__)
            return np.empty(0)

    if not math.isfinite(duration) or duration <= 0:
        return []
    if picture and _decode is _DEFAULT_DECODE:
        with ThreadPoolExecutor(max_workers=2) as pool:
            audio_fut = pool.submit(track, False)
            motion_fut = pool.submit(track, True)
            audio = audio_fut.result()
            motion = motion_fut.result()
    else:
        audio = track(False)
        motion = track(True) if picture else np.empty(0)
    peaks = rank_moments(audio, motion, keyframes=duration > 300)
    # Prefer graphics following a strong event, while retaining the ordinary
    # peak list for sound hints and passages where speech leads the edit.
    reveals.sort(key=lambda m: (m.reveal is None, -motion[round(m.time * _HZ)]))
    return (reveals[:24] + peaks)[:96]


def outcome_windows(
    moments: list[Moment],
    duration: float,
    bounds: ClipDuration,
    speech: list[tuple[float, float]],
    limit: int,
) -> list[tuple[int, int, Moment]]:
    """Cut back from a visual reveal. Include short calls, never split one."""
    if limit <= 0 or not math.isfinite(duration) or duration < 1:
        return []
    chosen = []
    duration = math.floor(duration)
    if not any(m.reveal is not None for m in moments):
        return []
    lines = sorted(speech)
    for moment in moments:
        if moment.reveal is None:
            continue
        end = min(duration, math.ceil(moment.offset))
        start = max(0, end - bounds.maximum, min(math.floor(moment.onset), end - bounds.minimum))
        # Transcript labels are rounded down. Leave the rest of the final
        # second to the speaker, with at most a short reaction after the card.
        for a, b in reversed(lines):
            if a < start <= b:
                start = math.floor(a)
        for a, b in lines:
            if a < end <= b:
                end = min(duration, math.floor(b) + 1)
        if (
            end - start > bounds.maximum or end - start < min(duration, bounds.minimum)
            or start > moment.reveal - 3 or end > moment.offset + 3
            or any(start < b and end > a for a, b, _ in chosen)
        ):
            continue
        # A sustained conversation belongs to the dialogue selector. Count
        # even subsecond calls so a dense run of short lines cannot bypass it.
        spoken = sum(
            min(end, max(b, a + .5)) - max(start, a) for a, b in lines
            if start <= a < end
        )
        if spoken > .5 * (end - start):
            continue
        chosen.append((start, end, moment))
        if len(chosen) >= limit:
            break
    return chosen


def action_windows(
    moments: list[Moment],
    duration: float,
    bounds: ClipDuration,
    occupied: list[tuple[float, float]],
    speech: list[tuple[float, float]],
    limit: int,
) -> list[tuple[float, float, Moment]]:
    """Find distinct events with room for the lead-up and the reaction.

    Keep ordinary motion peaks inside speech gaps, with a margin for whole-
    second transcript labels. A visual outcome can include whole short calls.
    """
    if limit <= 0 or not math.isfinite(duration) or duration < 1:
        return []
    blocked = sorted([*occupied, *((a - 1, b + 1) for a, b in speech)])
    # Whole-second labels must never round past the end of the file.
    duration = math.floor(duration)
    free = []
    cursor = 0.0
    for start, end in [*blocked, (duration, duration)]:
        if start - cursor >= min(duration, bounds.minimum):
            free.append((cursor, min(start, duration)))
        cursor = max(cursor, end)
    chosen = [
        (start, end, moment)
        for start, end, moment in outcome_windows(moments, duration, bounds, speech, limit + len(occupied))
        if not any(start < b and end > a for a, b in occupied)
    ][:limit]
    for moment in moments:
        if len(chosen) >= limit:
            break
        if moment.reveal is not None:
            continue
        for left, right in free:
            if not left <= moment.time < right:
                continue
            onset, offset = max(left, moment.onset), min(right, moment.offset)
            if moment.settled is not None and (
                moment.settled + 1 > offset or moment.settled - onset < 2
            ):
                continue
            # Let a compact event fill the clip. For very long runs, centre
            # the edit on the peak with a little more room for the setup.
            # The smoothing window already reaches either side of a burst.
            length = min(
                bounds.maximum, math.floor(right - left),
                max(bounds.minimum, math.ceil(offset) - math.floor(onset)),
            )
            if length < 1:
                continue
            spare = length - (offset - onset)
            target = onset - spare * .6 if spare >= 0 else moment.time - length * .6
            if moment.settled is not None:
                target = max(target, math.ceil(offset) - length)
                if target > moment.time:
                    continue
            start = max(left, min(math.floor(right) - length, round(target)))
            end = start + length
            if moment.settled is not None and not (start <= moment.time and end >= moment.settled + 1):
                continue
            if any(start < b and end > a for a, b, _ in chosen):
                continue
            # Don't return multiple slices of the same uninterrupted sequence.
            if any(abs(moment.time - other.time) < length * 1.5 for _, _, other in chosen):
                continue
            chosen.append((start, end, moment))
            break
    return chosen


def spoken_fallback(
    lines: list[dict], moments: list[Moment], bounds: ClipDuration, duration: float,
) -> tuple[int, int, str] | None:
    """Recover one complete exchange or thought when no model pick survives."""
    best = None
    best_score = -math.inf
    for index, first in enumerate(lines):
        if index:
            prev = lines[index - 1]
            if (not ends_sentence(prev["text"]) and prev["speaker"] == first["speaker"]
                    and first["start"] - prev["end"] < 1):
                continue
        start = first["start"]
        spoken = 0
        previous_end = start
        has_turn = False
        for pos in range(index, min(index + 80, len(lines))):
            line = lines[pos]
            end = line["end"]
            length = end - start
            if length > bounds.maximum or end > duration or line["start"] - previous_end > 4:
                break
            spoken += max(0, end - max(previous_end, line["start"]))
            previous_end = end
            has_turn |= bool(line["speaker"] and first["speaker"] and line["speaker"] != first["speaker"])
            if length < bounds.minimum or not ends_sentence(line["text"]) or ends_question(line["text"]):
                continue
            # Reward a resolved question, clean pacing and a change of energy.
            # Near ties favour the shorter complete ending in the target range.
            score = spoken / length + int(ends_question(first["text"])) + .4 * has_turn
            score += .5 * any(start <= moment.time <= end for moment in moments)
            score -= abs(length - bounds.ideal_minimum) / bounds.maximum
            if score > best_score:
                best_score = score
                best = index, pos
    if best is None:
        return None
    start_index, end_index = best
    parts = [line["text"] for line in lines[start_index:end_index + 1]]
    text = ("" if is_no_space(None, "".join(parts)) else " ").join(parts)
    return lines[start_index]["start"], lines[end_index]["end"], text

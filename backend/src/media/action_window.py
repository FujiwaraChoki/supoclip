"""Where the action is in a video that has no speech to select from.

A recording of a game, a race or a match says little or nothing. The
transcript gives the AI nothing to pick, and the task used to get the first
seconds of the video: in a recording that starts before the play does, that
is publisher logos and menus.

The picture tells the two apart. Play moves on nearly every frame, for
minutes. A logo, a menu or a loading screen stands still and changes now and
then. So the clip is taken from a stretch of sustained motion, and inside it
from the busiest seconds, which is where a crash, a goal or a finish is.

Two passes, because a worker may hold only the sound when it selects
(``docs/youtube-download.md``):

* ``locate_action_span`` looks at the whole source before anything is
  fetched and returns the stretch to fetch. With a picture it probes short
  bursts of frames across the file. With sound alone it looks for the stretch
  with the most sudden sounds, and moves only when that stretch stands out.
* ``action_window`` looks at every frame of the fetched stretch and returns
  the clip (``fallback_window`` calls it).

Neither pass knows what a video is about. A video that talks keeps its
start: a window chosen by motion would open in the middle of a sentence.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Timer
from typing import Any, Dict, List, Optional, Sequence, Tuple
import logging
import subprocess
import time

import numpy as np

logger = logging.getLogger(__name__)

Span = Tuple[float, float]

FRAME_SIZE = (160, 90)
FRAME_FPS = 4.0

# Mean change between two frames a quarter of a second apart, in grey levels. Measured on a gameplay
# recording at this size: play 12-40 (0.97-0.99 of its frames at 10 or more), menus and loading screens
# 0.3-0.5 (0.04-0.15), a reel of studio logos 2 (0.28), a talking head under 5.
ACTION_MOTION_LEVEL = 10.0
ACTION_SHARE = 0.5              # of the frames around a moment that move, for the moment to count as action
ACTION_SHARE_SECONDS = 6.0      # ... "around" is this wide
ACTION_GAP_SECONDS = 4.0        # a pause in the action shorter than this does not end it
ACTION_MIN_SECONDS = 12.0       # shorter, a moving stretch is a transition or an animated logo
ACTION_SCORE_CAP = 60.0         # a cut changes the whole frame at once; it is not three times the action
ACTION_TIE = 0.03               # an opening this close to the busiest window is as good, and is used
# A window this close to where the action ends is moved to end with it: the finish, the crash or the goal
# is what the seconds before it lead up to. Likewise at the start, so the clip opens as the action does.
ACTION_EDGE_SECONDS = 5.0

# Speech that fills this much of a stretch makes it a talk: its fallback keeps its start.
SPEECH_SHARE_MAX = 0.2

# The whole-source pass.
PROBE_SECONDS = 0.8             # one burst: four frames, three differences
PROBE_SPACING_SECONDS = 4.0
PROBE_MAX = 150                 # a long video is probed further apart, not longer
PROBE_WORKERS = 3
PROBE_BUDGET_SECONDS = 90.0
SPAN_EDGE_SECONDS = 3.0         # fetched past the action's ends, which the probes place only roughly

# Sound alone. A sudden sound is a 50 ms window this much louder than the second before it.
SOUND_RATE = 8000
SOUND_WINDOW_SECONDS = 0.05
SOUND_FLOOR_DB = -60.0
SOUND_BUDGET_SECONDS = 300.0
SOUND_ONSET_DB = 8.0
# Sudden sounds per second, measured: play about 2, menu music 0.3-0.8, a logo reel 1.
SOUND_EVENTS_MIN = 1.2          # the stretch has this many, and ...
SOUND_STANDOUT = 1.5            # ... this many times the opening's, or the opening is as good a guess


def motion_levels(frames: np.ndarray) -> np.ndarray:
    """Mean absolute change between consecutive grey frames (``len(frames) - 1`` values)."""
    if len(frames) < 2:
        return np.zeros(0, dtype=np.float32)
    return np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1, 2)).astype(np.float32)


def _rolling_mean(values: np.ndarray, width: int) -> np.ndarray:
    """Centred mean over ``width`` samples; the ends average what exists."""
    width = max(1, min(int(width), len(values)))
    sums = np.convolve(values, np.ones(width), mode="same")
    counts = np.convolve(np.ones(len(values)), np.ones(width), mode="same")
    return sums / counts


def action_stretches(levels: Sequence[float], step: float) -> List[Span]:
    """Stretches of sustained motion, in seconds from the first sample; ``step`` is the seconds per sample.

    A moment is action when most of the frames around it move. Single moving frames (a cut, a menu page
    turning) are not, and a still beat inside the action (a held frame, a flash to white) does not split it.
    Each stretch starts and ends on a frame of the action: the frame a cut leads to or from is left out.
    """
    values = np.asarray(levels, dtype=np.float32)
    if not len(values) or step <= 0:
        return []
    moving = values >= ACTION_MOTION_LEVEL
    share = _rolling_mean(moving.astype(np.float32), int(round(ACTION_SHARE_SECONDS / step)))
    inside = share >= ACTION_SHARE
    runs: List[List[int]] = []
    start = None
    for index, flag in enumerate(list(inside) + [False]):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            if runs and (start - runs[-1][1]) * step <= ACTION_GAP_SECONDS:
                runs[-1][1] = index
            else:
                runs.append([start, index])
            start = None
    stretches: List[Span] = []
    for first, last in runs:
        active = np.flatnonzero(moving[first:last])
        if not len(active):
            continue
        first, last = first + int(active[0]), first + int(active[-1]) + 1
        # ``values[i]`` is the change from frame i to i + 1. Next to stillness, that change may be the cut
        # itself: the still frame on its far side is not part of the action.
        if first > 0:
            first += 1
        if last < len(values):
            last -= 1
        if (last - first) * step >= ACTION_MIN_SECONDS:
            stretches.append((first * step, last * step))
    return stretches


def action_share(levels: Sequence[float], step: float, start: float, end: float) -> float:
    """Share of ``start``-``end`` (seconds from the first sample) that is inside sustained action."""
    if end <= start:
        return 0.0
    covered = sum(
        max(0.0, min(end, stretch_end) - max(start, stretch_start))
        for stretch_start, stretch_end in action_stretches(levels, step)
    )
    return covered / (end - start)


def _busiest(levels: Sequence[float], step: float, target_seconds: float) -> Optional[Tuple[Span, Span]]:
    """(window, the stretch it is in) for the busiest ``target_seconds`` of sustained action, or None."""
    values = np.asarray(levels, dtype=np.float32)
    stretches = action_stretches(values, step)
    if not stretches:
        return None
    longest = max(stretches, key=lambda item: item[1] - item[0])
    if longest[1] - longest[0] < target_seconds:
        # No stretch holds a whole clip. Half a clip of action beats a whole one that is half menu.
        if longest[1] - longest[0] >= max(ACTION_MIN_SECONDS, target_seconds / 2.0):
            return longest, longest
        return None
    width = max(1, int(round(target_seconds / step)))
    second = max(1, int(round(1.0 / step)))
    # Over a second, the middle value: one cut or flash is not a second of action.
    padded = np.pad(values, (second // 2, second - 1 - second // 2), mode="edge")
    steady = np.median(np.lib.stride_tricks.sliding_window_view(padded, second), axis=1)
    sums = np.concatenate([[0.0], np.cumsum(np.minimum(steady, ACTION_SCORE_CAP), dtype=np.float64)])
    best: Optional[Tuple[float, int, Span]] = None
    candidates: List[Tuple[float, int, Span]] = []
    for stretch in stretches:
        first, last = int(round(stretch[0] / step)), int(round(stretch[1] / step))
        if last - first < width:
            continue
        scores = (sums[first + width:last + 1] - sums[first:last + 1 - width]) / width
        top = float(scores.max())
        # In footage that moves evenly every window ties, and the clip opens where the action does.
        index = 0 if scores[0] >= top * (1.0 - ACTION_TIE) else int(np.argmax(scores))
        candidates.append((top, first + index, stretch))
    for candidate in candidates:
        if best is None or candidate[0] > best[0] * (1.0 + ACTION_TIE):
            best = candidate
    if best is None:
        return None
    start, (stretch_start, stretch_end) = best[1] * step, best[2]
    length = width * step
    # Only an end that was seen counts: at the edge of what was looked at, the action may go on.
    if stretch_end < len(values) * step - step and stretch_end - (start + length) <= ACTION_EDGE_SECONDS:
        start = stretch_end - length
    elif stretch_start > 0 and start - stretch_start <= ACTION_EDGE_SECONDS:
        start = stretch_start
    return (start, start + length), best[2]


def action_window(levels: Sequence[float], step: float, target_seconds: float) -> Optional[Span]:
    """The busiest ``target_seconds`` of sustained action in ``levels`` (seconds from the first sample).

    None when nothing moves for long enough: a talking head, slides, a menu. The whole of the longest
    stretch when none is as long as the clip.
    """
    found = _busiest(levels, step, target_seconds)
    return found[0] if found else None


def speech_share(transcript_data: Optional[Dict[str, Any]], start: float, end: float) -> float:
    """Share of ``start``-``end`` (seconds) that the transcript's words fill."""
    if end <= start or not isinstance(transcript_data, dict):
        return 0.0
    spoken = 0.0
    for word in transcript_data.get("words") or []:
        try:
            word_start, word_end = float(word["start"]) / 1000.0, float(word["end"]) / 1000.0
        except (KeyError, TypeError, ValueError):
            continue
        spoken += max(0.0, min(end, word_end) - max(start, word_start))
    return spoken / (end - start)


def _run(command: List[str], timeout: float) -> bytes:
    result = subprocess.run(command, capture_output=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-300:])
    return result.stdout


def grey_frames(video_path: Path, start: float, seconds: float, timeout: float = 120) -> np.ndarray:
    """Grey frames of ``seconds`` from ``start``, at FRAME_FPS and FRAME_SIZE."""
    width, height = FRAME_SIZE
    data = np.frombuffer(
        _run(
            ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", str(video_path),
             "-t", f"{seconds:.3f}", "-an", "-vf", f"fps={FRAME_FPS},scale={width}:{height},format=gray",
             "-f", "rawvideo", "-"],
            timeout,
        ),
        dtype=np.uint8,
    )
    return data[:len(data) // (width * height) * (width * height)].reshape(-1, height, width)


def _keyframe_times(video_path: Path) -> Optional[List[float]]:
    """Seconds of the picture's keyframes; None when the file has no picture, [] when they cannot be listed."""
    try:
        streams = _run(
            ["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
             "stream=codec_type:stream_disposition=attached_pic", "-of", "csv=p=0", str(video_path)], 60,
        ).decode("utf-8", "replace").splitlines()
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return None
    # A cover image on an audio file is a video stream too.
    if not any(line.startswith("video") and not line.rstrip().endswith(",1") for line in streams):
        return None
    try:
        packets = _run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
             "-of", "csv=p=0", str(video_path)], 120,
        ).decode("utf-8", "replace")
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return []
    times: List[float] = []
    for line in packets.splitlines():
        parts = line.split(",")
        if len(parts) >= 2 and parts[1].startswith("K"):
            try:
                times.append(float(parts[0]))
            except ValueError:
                continue
    return sorted(times)


def _probe_times(duration: float, keyframes: List[float]) -> List[float]:
    """Where to look: evenly through the source, on a keyframe when one is near (decoding starts there)."""
    spacing = max(PROBE_SPACING_SECONDS, duration / PROBE_MAX)
    keys = np.asarray(keyframes, dtype=np.float64)
    times: List[float] = []
    moment = spacing / 2.0
    while moment < duration - PROBE_SECONDS:
        chosen = moment
        if len(keys):
            nearest = float(keys[int(np.argmin(np.abs(keys - moment)))])
            if abs(nearest - moment) <= spacing / 2.0 and nearest < duration - PROBE_SECONDS:
                chosen = nearest
        if not times or chosen > times[-1]:
            times.append(chosen)
        moment += spacing
    return times


def picture_levels(video_path: Path, duration: float) -> Optional[np.ndarray]:
    """Motion for every second of the source, from short bursts of frames; None without a readable picture.

    A burst is decoded from the keyframe it starts on, so the cost is the number of bursts, whatever the
    length and resolution of the video.
    """
    keyframes = _keyframe_times(video_path)
    if keyframes is None:
        return None
    times = _probe_times(duration, keyframes)
    if not times:
        return None
    deadline = time.monotonic() + PROBE_BUDGET_SECONDS

    def probe(moment: float) -> Optional[float]:
        if time.monotonic() > deadline:
            return None
        try:
            levels = motion_levels(grey_frames(video_path, moment, PROBE_SECONDS, timeout=30))
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return None
        return float(np.median(levels)) if len(levels) else None

    with ThreadPoolExecutor(max_workers=PROBE_WORKERS, thread_name_prefix="action-probe") as pool:
        measured = list(pool.map(probe, times))
    known = [(moment, level) for moment, level in zip(times, measured) if level is not None]
    if len(known) < max(2, len(times) // 2):
        logger.warning("Action search: %d of %d probes of %s were readable", len(known), len(times), video_path)
        return None
    moments = np.asarray([item[0] for item in known])
    values = np.asarray([item[1] for item in known], dtype=np.float32)
    seconds = np.arange(int(duration)) + 0.5
    # Midpoints preserve the earlier sample on ties without a seconds-by-probes matrix.
    nearest = np.searchsorted((moments[1:] + moments[:-1]) / 2, seconds)
    return values[nearest]


def sound_events(media_path: Path, audio_stream: int = 0) -> Optional[np.ndarray]:
    """Sudden sounds in every second of the source (a count per second); None without readable sound.

    Engines, shots, hits and whistles start abruptly. Menu music and a held note do not.
    """
    window = int(SOUND_RATE * SOUND_WINDOW_SECONDS)
    per_second = int(round(1.0 / SOUND_WINDOW_SECONDS))
    command = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(media_path), "-map", f"0:a:{audio_stream}",
               "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(SOUND_RATE), "-f", "s16le", "-"]
    levels: List[np.ndarray] = []
    carry = b""
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    # A stalled decoder can block in read() or wait(), including before its first sample.
    timer = Timer(SOUND_BUDGET_SECONDS, process.kill)
    timer.daemon = True
    try:
        timer.start()
        assert process.stdout is not None
        # Read in pieces, so a long source never sits in memory whole.
        while True:
            data = process.stdout.read(window * 2 * 4000)
            if not data:
                break
            data = carry + data
            usable = len(data) // (window * 2) * window * 2
            carry = data[usable:]
            samples = np.frombuffer(data[:usable], dtype=np.int16).astype(np.float32) / 32768.0
            blocks = samples.reshape(-1, window)
            levels.append(np.sqrt(np.einsum("ij,ij->i", blocks, blocks) / window))
        returncode = process.wait()
    finally:
        timer.cancel()
        if process.stdout is not None:
            process.stdout.close()
        if process.poll() is None:
            process.kill()
            process.wait()
    if returncode != 0 or not levels:
        return None
    rms = np.concatenate(levels)
    decibels = np.maximum(20.0 * np.log10(np.maximum(rms, 1e-9)), SOUND_FLOOR_DB)
    if len(decibels) <= per_second:
        return None
    before = np.median(np.lib.stride_tricks.sliding_window_view(decibels[:-1], per_second), axis=1)
    onsets = np.zeros(len(decibels), dtype=np.float32)
    onsets[per_second:] = decibels[per_second:] - before >= SOUND_ONSET_DB
    count = len(onsets) // per_second
    return onsets[:count * per_second].reshape(count, per_second).sum(axis=1)


def _span_from_picture(
    levels: np.ndarray, duration: float, span_seconds: float, target_seconds: float
) -> Optional[Span]:
    found = _busiest(levels, 1.0, target_seconds)
    if found is None:
        return None
    (window_start, window_end), (stretch_start, stretch_end) = found
    # The stretch to fetch holds the window with room on both sides, for the frame-by-frame pass to move the
    # clip in. It reaches just past the action's ends, so that pass sees where the action starts and stops,
    # and no further: the rest of the room is better spent on the action than on the menu after it.
    low = max(0.0, stretch_start - SPAN_EDGE_SECONDS)
    high = min(duration, stretch_end + SPAN_EDGE_SECONDS)
    room = max(0.0, span_seconds - (window_end - window_start)) / 2.0
    end = min(high, window_end + room)
    start = max(low, end - span_seconds)
    end = min(high, start + span_seconds)
    return float(start), float(end)


def _span_from_sound(events: np.ndarray, duration: float, span_seconds: float) -> Optional[Span]:
    width = int(min(span_seconds, duration, len(events)))
    if width < 1 or len(events) <= width:
        return None
    sums = np.concatenate([[0.0], np.cumsum(events, dtype=np.float64)])
    rates = (sums[width:] - sums[:-width]) / width
    start = int(np.argmax(rates))
    best, opening = float(rates[start]), float(rates[0])
    if best < SOUND_EVENTS_MIN or best < opening * SOUND_STANDOUT:
        return None
    return float(start), float(min(duration, start + width))


def locate_action_span(
    media_path: Path,
    duration: Optional[float],
    span_seconds: float,
    target_seconds: float,
    transcript_data: Optional[Dict[str, Any]] = None,
    audio_stream: int = 0,
) -> Optional[Span]:
    """The stretch of a video without speech to make its clip from: (start, end) seconds, or None.

    None keeps the opening of the video: for a video that talks, one with no sustained action, one shorter
    than the stretch, and one that cannot be read. ``media_path`` may be the sound alone.
    """
    media_path = Path(media_path)
    if not duration or duration <= span_seconds + 1.0:
        return None
    if speech_share(transcript_data, 0.0, float(duration)) >= SPEECH_SHARE_MAX:
        return None
    levels = picture_levels(media_path, float(duration))
    if levels is not None:
        span = _span_from_picture(levels, float(duration), span_seconds, target_seconds)
        how = "picture"
    else:
        events = sound_events(media_path, audio_stream)
        span = _span_from_sound(events, float(duration), span_seconds) if events is not None else None
        how = "sound"
    if span is None:
        logger.info("Action search (%s): no stretch of sustained action stands out", how)
        return None
    logger.info("Action search (%s): %.1f-%.1fs", how, span[0], span[1])
    return span

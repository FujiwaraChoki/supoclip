"""What can be measured on a clip without a model: its cuts, its pauses, its borders and where text stands on it.

Everything here blocks and runs in a thread.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

import cv2
import numpy as np

from ..media.caption_paint import Rect, detect_text_in_frame, join_pieces
from ..media.ffmpeg import ffprobe_duration, ffprobe_has_audio, ffprobe_video_size
from .contracts import MAX_CLIP_SECONDS

TIMEOUT_SECONDS = 120
CUT_FPS = 8
CUT_SIZE = (54, 96)              # width, height: enough to see a cut, small enough to hold five minutes in memory
CUT_LEAST = 10.0                # grey levels the picture changes by at a cut ...
CUT_ALIKE = 0.65                # ... and how much (correlation) the frames before and after it may have in common
CUT_ABOVE_USUAL = 1.8           # times the change between the frames around it: action is no cut
SOUND_RATE = 8000
SOUND_WINDOW = 0.05             # seconds
PAUSE_LEAST = 0.3
PAUSE_BELOW_SPEECH = 22.0       # decibels
SHARP_PICTURE = 0.35            # of the usual detail of the picture: rows with less are a blurred or plain border
PICTURE_GAP = 0.03              # of the height: a softer stripe up to this tall is still the picture
CANDIDATES = 9                  # moments that are searched for captions
CHOSEN = 3
BURST = (0.35, 0.7, 1.05)       # after the middle one of them: a highlight that moves with the voice shows here
SAME_ROW = 0.05                 # of the frame height
# A file can say it is short and go on for hours. No more than this of it is decoded into memory.
LIMIT = ("-t", str(MAX_CLIP_SECONDS + 5))


class UnreadableClip(Exception):
    pass


@dataclass
class Frame:
    seconds: float
    image: np.ndarray                                   # BGR
    text: list[Rect] = field(default_factory=list)      # lines of text, as fractions of the frame


@dataclass
class Measures:
    duration: float
    width: int
    height: int
    cuts_per_minute: float
    pauses_per_minute: Optional[float]      # None when the sound doesn't tell: no sound, or music throughout
    longest_pause: Optional[float]
    border_top: float                       # share of the height that is a still or blurred border
    border_bottom: float
    frames: list[Frame]


def _decode(command: Sequence[str]) -> bytes:
    try:
        done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", *command],
                              capture_output=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise UnreadableClip("ffmpeg took too long") from None
    return done.stdout if done.returncode == 0 else b""


def count_cuts(frames: np.ndarray) -> int:
    """Hard cuts in small grey frames. Motion changes many pixels too, but the picture stays recognisable."""
    flat = frames.reshape(len(frames), -1).astype(np.float32)
    changes = [float(np.abs(a - b).mean()) for a, b in zip(flat, flat[1:])]
    cuts, last = 0, -2
    for index, change in enumerate(changes):
        around = changes[max(0, index - 5):index] + changes[index + 1:index + 6]
        if change < CUT_LEAST or (around and change < CUT_ABOVE_USUAL * float(np.median(around))):
            continue
        a, b = flat[index] - flat[index].mean(), flat[index + 1] - flat[index + 1].mean()
        if float(a @ b) < CUT_ALIKE * float(np.sqrt((a @ a) * (b @ b))) + 1e-6:
            cuts, last = cuts + (index - last > 1), index       # one that takes two frames is still one
    return cuts


def _cuts(path: Path) -> int:
    width, height = CUT_SIZE
    raw = _decode(["-i", str(path), "-an", "-vf", f"fps={CUT_FPS},scale={width}:{height}", "-pix_fmt", "gray",
                   *LIMIT, "-f", "rawvideo", "-"])
    frames = np.frombuffer(raw[:len(raw) // (width * height) * width * height], np.uint8).reshape(-1, height, width)
    if not len(frames):
        raise UnreadableClip("no picture could be decoded")
    return count_cuts(frames)


def find_pauses(loudness: Sequence[float]) -> Optional[list[float]]:
    """Lengths in seconds of the quiet stretches between sounds, from decibels per window. None when it never gets quiet
    enough to tell speech from music."""
    levels = np.asarray(loudness, dtype=np.float64)
    if levels.size < 20 or np.percentile(levels, 95) < -50:
        return None
    speech = float(np.percentile(levels, 90))
    if speech - np.percentile(levels, 5) < 14:
        return None
    pauses, run, started = [], 0, False
    for level in levels:
        if level < speech - PAUSE_BELOW_SPEECH:
            run += 1
            continue
        if started and run * SOUND_WINDOW >= PAUSE_LEAST:
            pauses.append(run * SOUND_WINDOW)
        run, started = 0, True
    return pauses


def _pauses(path: Path) -> Optional[list[float]]:
    if not ffprobe_has_audio(path):
        return None
    raw = _decode(["-i", str(path), "-vn", "-ac", "1", "-ar", str(SOUND_RATE), *LIMIT, "-f", "s16le", "-"])
    window = int(SOUND_RATE * SOUND_WINDOW)
    samples = np.frombuffer(raw[:len(raw) // 2 * 2], np.int16).astype(np.float64)
    samples = samples[:len(samples) // window * window].reshape(-1, window)
    return find_pauses(20 * np.log10(np.sqrt((samples ** 2).mean(axis=1)) / 32768 + 1e-6)) if len(samples) else None


def borders(images: Sequence[np.ndarray]) -> tuple[float, float]:
    """How much of the height is a blurred or plain border, at the top and at the bottom."""
    detail = []
    for image in images:
        height, width = image.shape[:2]
        grey = cv2.cvtColor(cv2.resize(image, (270, round(270 * height / width)), interpolation=cv2.INTER_AREA),
                            cv2.COLOR_BGR2GRAY).astype(np.float32)
        detail.append(np.abs(np.diff(grey, axis=1)).mean(axis=1))
    # A row counts as sharp when it usually is: captions and titles on a border come and go.
    rows = np.convolve(np.percentile(np.stack(detail), 35, axis=0), np.ones(5) / 5, mode="same")
    sharp = np.flatnonzero(rows > SHARP_PICTURE * np.percentile(rows, 75))
    if not sharp.size:
        return 0.0, 0.0
    # The picture is the tallest block of sharp rows: captions that stand on a border are sharp as well.
    blocks = np.split(sharp, np.flatnonzero(np.diff(sharp) > PICTURE_GAP * len(rows)) + 1)
    picture = max(blocks, key=len)
    return round(float(picture[0]) / len(rows), 3), round(1 - float(picture[-1] + 1) / len(rows), 3)


def grab(path: Path, seconds: float, width: int, height: int) -> Optional[Frame]:
    """One frame with the text on it, at most 1080 on its short side."""
    scale = min(1.0, 1080 / min(width, height))
    size = f"{round(width * scale / 2) * 2}:{round(height * scale / 2) * 2}"
    raw = _decode(["-ss", f"{max(0.0, seconds):.3f}", "-i", str(path), "-an", "-frames:v", "1", "-vf", f"scale={size}",
                   "-c:v", "bmp", "-f", "image2pipe", "-"])
    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None
    if image is None:
        return None
    lines = join_pieces(detect_text_in_frame(image), image.shape[1] / image.shape[0])
    return Frame(round(seconds, 2), image, lines)


def most_captioned(frames: Sequence[Frame], count: int = CHOSEN) -> list[Frame]:
    """Frames from all over the clip with text where most frames have text. A sign in the picture is on few of them."""
    def middle(rect: Rect) -> float:
        return (rect[1] + rect[3]) / 2

    def score(frame: Frame) -> int:
        return max((sum(any(abs(middle(rect) - middle(other)) < SAME_ROW for other in one.text) for one in frames)
                    for rect in frame.text), default=0)

    scores = [score(frame) for frame in frames]
    good = [frame for frame, points in zip(frames, scores) if points * 2 > max(scores) or not max(scores)]
    return [good[index * len(good) // count + len(good) // (2 * count)] for index in range(min(count, len(good)))]


def measure(path: Path) -> Measures:
    width, height = ffprobe_video_size(path)
    duration = ffprobe_duration(path)
    if duration <= 0 or min(width, height) <= 0:
        raise UnreadableClip("it has no picture")
    cuts, pauses = _cuts(path), _pauses(path)
    moments = [duration * (0.14 + 0.76 * index / (CANDIDATES - 1)) for index in range(CANDIDATES)]
    candidates = [frame for frame in (grab(path, second, width, height) for second in moments) if frame]
    if not candidates:
        raise UnreadableClip("no frame could be decoded")
    chosen = most_captioned(candidates)
    more = [min(1.0, duration * 0.1), *(chosen[len(chosen) // 2].seconds + step for step in BURST), duration - 0.5]
    chosen += [frame for frame in (grab(path, min(second, duration - 0.2), width, height) for second in more) if frame]
    minutes = duration / 60
    top, bottom = borders([frame.image for frame in candidates])
    return Measures(
        duration=round(duration, 2), width=width, height=height, cuts_per_minute=round(cuts / minutes, 1),
        pauses_per_minute=None if pauses is None else round(len(pauses) / minutes, 1),
        longest_pause=None if pauses is None else round(max(pauses, default=0.0), 2),
        border_top=top, border_bottom=bottom, frames=sorted(chosen, key=lambda frame: frame.seconds),
    )

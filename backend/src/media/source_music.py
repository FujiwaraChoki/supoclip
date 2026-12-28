"""Whether a video's own sound leaves no room for a song where a clip plays: it has music, or an audience.

A second song over somebody's own music is noise, so dynamic edits add none then. YAMNet (see ``models/README.md``)
gives every half second of sound a score for "music"; talk, crowds and engines stay near zero. Loud speech hides a quiet
song, so the sound around the clip counts too and little evidence is enough: a clip without added music is a smaller
mistake than two songs at once. Laughter and applause belong to a live room, where a song sounds like a laugh track.
"""

import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .common import logger

MODEL_PATH = Path(__file__).parent / "models" / "sound_classes_yamnet_fp16.onnx"

SAMPLE_RATE = 16000
FRAME, HOP, FFT = 400, 160, 512
BANDS, LOWEST_HZ, HIGHEST_HZ = 64, 125.0, 7500.0
PATCH, PATCH_HOP = 96, 48                   # frames: 0.96 s every 0.48 s
SPEECH = 0
MUSIC = 132                                 # "Music" in the model's list of classes
AUDIENCE = (13, 14, 15, 16, 17, 18, 61, 62)     # kinds of laughter, cheering, applause

AROUND_SECONDS = 15.0                       # sound before and after each range that is listened to as well
LONGEST_SECONDS = 240.0                     # ... and the most of it for one clip
HEARD = 0.1                                 # a half second with this score has music in it
SHARE = 0.06                                # share of such half seconds that means the clip has music
LEAST = 2                                   # ... and the fewest of them: one chime is no song
AUDIENCE_SHARE, AUDIENCE_LEAST = 0.025, 3   # the same for an audience, which is heard between the sentences only
DECODE_TIMEOUT = 120

_lock = threading.Lock()


@lru_cache(maxsize=1)
def _bands() -> np.ndarray:
    def mel(hz):
        return 1127.0 * np.log1p(np.asarray(hz) / 700.0)

    edges = np.linspace(mel(LOWEST_HZ), mel(HIGHEST_HZ), BANDS + 2)
    bins = mel(np.linspace(0, SAMPLE_RATE / 2, FFT // 2 + 1))[:, None]
    rising = (bins - edges[:-2]) / (edges[1:-1] - edges[:-2])
    falling = (edges[2:] - bins) / (edges[2:] - edges[1:-1])
    weights = np.maximum(0.0, np.minimum(rising, falling))
    weights[0] = 0.0
    return weights.astype(np.float32)


@lru_cache(maxsize=1)
def _net() -> "cv2.dnn.Net":
    return cv2.dnn.readNetFromONNX(str(MODEL_PATH))


def _patches(sound: np.ndarray) -> np.ndarray:
    """The model's input for 16 kHz mono ``sound``: (patches, 96, 64)."""
    least = FRAME + (PATCH - 1) * HOP
    if len(sound) < least:
        sound = np.pad(sound, (0, least - len(sound)))
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FRAME) / FRAME)).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(sound, FRAME)[::HOP] * window
    spectrum = np.abs(np.fft.rfft(frames, FFT)).astype(np.float32)
    mels = np.log(spectrum @ _bands() + 0.001)
    return np.stack([mels[at:at + PATCH] for at in range(0, len(mels) - PATCH + 1, PATCH_HOP)])


def sound_scores(sound: np.ndarray, *more: int) -> np.ndarray:
    """How much each half second of 16 kHz mono ``sound`` is music and how much an audience, 0 to 1: (patches, 2), and a
    column for each of the classes in ``more``."""
    patches = _patches(np.asarray(sound, dtype=np.float32))
    scores = np.zeros((len(patches), 2 + len(more)), np.float32)
    with _lock:         # the network keeps its input between the two calls
        net = _net()
        for index, patch in enumerate(patches):
            net.setInput(patch[None])
            heard = net.forward()[0]
            scores[index] = heard[MUSIC], heard[list(AUDIENCE)].max(), *heard[list(more)]
    return scores


def _spans(ranges: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """``ranges`` with the sound around them, merged, no longer than ``LONGEST_SECONDS`` together."""
    merged: List[Tuple[float, float]] = []
    for start, end in sorted((max(0.0, a - AROUND_SECONDS), b + AROUND_SECONDS) for a, b in ranges if b > a):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    total = sum(b - a for a, b in merged)
    if total > LONGEST_SECONDS:
        keep = LONGEST_SECONDS / total
        merged = [((a + b - (b - a) * keep) / 2, (a + b + (b - a) * keep) / 2) for a, b in merged]
    return merged


def _decode(path: Path, start: float, end: float) -> Optional[np.ndarray]:
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(path),
         "-map", "0:a:0?", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"],
        capture_output=True, timeout=DECODE_TIMEOUT, check=False,
    )
    # A video without sound maps nothing, which ffmpeg reports as an error without any output.
    if not done.stdout:
        return None
    return np.frombuffer(done.stdout[: len(done.stdout) // 4 * 4], np.float32)


def needs_no_song(path: Path, ranges: Sequence[Tuple[float, float]]) -> bool:
    """Whether music plays, or an audience laughs or claps, in or right around ``ranges`` (seconds) of ``path``.
    Raises when the sound cannot be read."""
    started = time.monotonic()
    scores = [sound_scores(sound) for a, b in _spans(ranges) if (sound := _decode(Path(path), a, b)) is not None]
    heard = np.concatenate(scores) if scores else np.zeros((0, 2), np.float32)
    music, audience = (int(count) for count in (heard >= HEARD).sum(axis=0))
    found = (LEAST <= music and SHARE * len(heard) <= music
             or AUDIENCE_LEAST <= audience and AUDIENCE_SHARE * len(heard) <= audience)
    logger.info("source_music found=%s music=%d audience=%d of=%d seconds=%.2f",
                found, music, audience, len(heard), time.monotonic() - started)
    return found

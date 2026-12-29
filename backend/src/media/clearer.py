"""Speech that is easier to follow over an engine, a street or a hall.

DeepFilterNet (MIT/Apache-2.0, a program of its own that runs on the CPU, about thirty times faster than the sound lasts)
takes the surroundings down by a fixed number of decibels and leaves the voice alone. They are never taken away: a tractor
that falls silent between two words sounds broken, and a voice on a radio in the cabin would go with it. A stretch in which
nobody speaks for a while keeps its sound, since there it is what the clip is about.

Off where music plays or people laugh and clap (``media.source_music``), and where the voice is clear as it is."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, List, Mapping, Optional, Sequence, Tuple

import cv2
import numpy as np

from . import source_music

logger = logging.getLogger(__name__)

PROGRAM = "SPEECH_CLEANER"       # the path of ``deep-filter``, where it is not on PATH; without it nothing is done
RATE = 48000
SOFTER = 9.0                     # dB: of 12 the roar of a crowd loses its excitement
CLEAR = 12.0                     # dB: a voice this far above its surroundings needs no help
LOST = -12.0                     # ... and below this there is hardly a voice in it
MUSIC, LAUGHTER = 0.06, 0.04     # of the half seconds of a clip
TALK = 0.2                       # usual score for speech: somebody who whispers is mostly hiss, and would be crackle afterwards
QUIET_GAP = 3.0                  # seconds without a word that keep their sound
REACH = 0.4                      # seconds around the words
TURN = 0.4                       # seconds from one to the other
TIMEOUT = 120


def program() -> Optional[str]:
    path = os.environ.get(PROGRAM, "").strip() or shutil.which("deep-filter")
    return path if path and os.access(path, os.X_OK) else None


def over(voice: np.ndarray, rest: np.ndarray, rate: int = RATE) -> float:
    """How many dB a voice is louder than what surrounds it, while somebody speaks."""
    size = rate // 10
    count = len(voice) // size
    if count < 5:
        return 99.0
    loud, less = ((part[:count * size].reshape(count, size) ** 2).mean(axis=1) + 1e-10 for part in (voice, rest))
    spoken = loud > np.percentile(loud, 90) * 0.03
    return float(10 * np.log10(np.median(loud[spoken]) / np.median(less[spoken])))


def spoken_spans(words: Sequence[Mapping[str, Any]], duration: float) -> List[Tuple[float, float]]:
    """Where the cleaned sound plays: around the words, and through every pause that is shorter than ``QUIET_GAP``."""
    spans: List[List[float]] = []
    for word in sorted(words, key=lambda word: float(word["start"])):
        start, end = max(0.0, float(word["start"]) - REACH), min(duration, float(word["end"]) + REACH)
        if spans and start - spans[-1][1] < QUIET_GAP - 2 * REACH:
            spans[-1][1] = max(spans[-1][1], end)
        elif end > start:
            spans.append([start, end])
    if spans and spans[0][0] < QUIET_GAP - REACH:
        spans[0][0] = 0.0
    if spans and duration - spans[-1][1] < QUIET_GAP - REACH:
        spans[-1][1] = duration
    return [(start, end) for start, end in spans]


def _share(spans: Sequence[Tuple[float, float]], count: int, rate: int = RATE) -> np.ndarray:
    """How much of the cleaned sound is heard at every sample, 0 to 1."""
    at = np.arange(count, dtype=np.float32) / rate
    share = np.zeros(count, np.float32)
    for start, end in spans:
        opens = np.ones(count, np.float32) if start <= 0 else np.clip((at - start) / TURN + 0.5, 0, 1)
        closes = np.ones(count, np.float32) if end >= count / rate - 0.05 else np.clip((end - at) / TURN + 0.5, 0, 1)
        share = np.maximum(share, np.minimum(opens, closes))
    return share


def _read(path: Path) -> np.ndarray:
    with wave.open(str(path)) as sound:
        return np.frombuffer(sound.readframes(sound.getnframes()), np.int16).reshape(-1, sound.getnchannels()).astype(np.float32) / 32768


def clear(base: Path, words: Sequence[Mapping[str, Any]], duration: float) -> bool:
    """Replaces the sound of ``base`` where a voice is hard to follow. ``words``: ``start`` and ``end`` on the clip."""
    cleaner, spans = program(), spoken_spans(words, duration)
    if not cleaner or not spans:
        return False
    with tempfile.TemporaryDirectory(prefix="clearer-", dir=base.parent) as folder:
        work = Path(folder)
        heard, out, mixed, done = work / "heard.wav", work / "out", work / "mixed.wav", work / "done.mp4"
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(base), "-vn", "-ac", "2", "-ar", str(RATE), "-c:a", "pcm_s16le", str(heard)],
                           check=True, capture_output=True, timeout=TIMEOUT)
            before = _read(heard)
            if len(before) < RATE or not np.abs(before).max():
                return False
            # These decisions depend only on the original sound. Avoid cleaning a whole track
            # when the rule for protecting music, laughter or quiet voices would discard it.
            mono = before.mean(axis=1)
            small = mono[:len(mono) // 3 * 3].reshape(-1, 3).mean(axis=1)              # 16 kHz
            scores = source_music.sound_scores(small, source_music.SPEECH)
            (music, laughter), talk = (scores[:, :2] >= source_music.HEARD).mean(axis=0), float(scores[:, 2].mean())
            if music >= MUSIC or laughter >= LAUGHTER or talk < TALK:
                logger.info("clearer left alone music=%.2f laughter=%.2f talk=%.2f", music, laughter, talk)
                return False
            subprocess.run([cleaner, "-D", "-a", f"{SOFTER:.0f}", "-o", str(out), str(heard)], check=True, capture_output=True, timeout=TIMEOUT,
                           env={"PATH": os.environ.get("PATH", ""), "HOME": str(work)})
            after = _read(out / heard.name)
            count = min(len(before), len(after))
            if count < RATE:
                return False
            rest = (before[:count] - after[:count]) / (1 - 10 ** (-SOFTER / 20))      # what it would take away altogether
            voice = before[:count] - rest
            clearly = over(voice.mean(axis=1), rest.mean(axis=1))
            if not LOST <= clearly <= CLEAR:
                logger.info("clearer not needed over=%.1f", clearly)
                return False
            share = _share(spans, count)[:, None]
            result = before.copy()
            result[:count] += (after[:count] - before[:count]) * share
            with wave.open(str(mixed), "wb") as sound:
                sound.setnchannels(result.shape[1])
                sound.setsampwidth(2)
                sound.setframerate(RATE)
                sound.writeframes((np.clip(result, -1, 1) * 32767).astype(np.int16).tobytes())
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(base), "-i", str(mixed), "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                            "-c:a", "aac", "-b:a", "256k", str(done)], check=True, capture_output=True, timeout=TIMEOUT)
        except (subprocess.SubprocessError, OSError, ValueError, EOFError, wave.Error, cv2.error) as exc:
            logger.warning("clearer_failed error=%s", type(exc).__name__)
            return False
        os.replace(done, base)
        logger.info("clearer over=%.1f spans=%d", clearly, len(spans))
        return True

"""Lets the sound around a cut go on where the picture changes.

A clip made of several moments of a video jumps from one background to another: a cheering crowd stops within a frame and a
quiet room is there. Editors let the louder of the two run on under the other one. This module adds that sound to the finished
base of a clip: what follows the piece that ends (it dies away), or what comes before the piece that begins (it swells up).
A song breaks off or jumps to another bar however loud it is: there the old one dies away while the new one swells up.
Only sound in which the transcript knows no word is used, so nobody is heard who was cut out.

A montage in which nobody speaks and a song plays under all of it is worse off: seven pieces of four songs. It gets one
stretch of the video's own sound under all of its pictures instead (``one_song``)."""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np

logger = logging.getLogger(__name__)

RATE = 16000
APART = 0.6                  # seconds left out of the source: less is a pause that was taken out, in the same room
LISTEN = 0.8                 # seconds on either side of a cut that tell how loud it is there
STEP = 5.0                   # dB between the two backgrounds: less is not noticed as a jump
NOISY = -34.0                # dB: an engine, rain, a crowd under everything. Its pitch jumps at a cut however equally loud it is
HEARD = -48.0                # dB: a background softer than that is silence
NOISE_AFTER, NOISE_GAIN = 0.4, 0.7      # beside another noise as loud, both together may not swell
AFTER, BEFORE = 0.8, 0.45    # seconds: as long as it dies away, and as it swells up under what is still being said
ROAR, ROAR_AFTER, ROAR_UNDER = 9.0, 1.8, 6.0     # dB between the two, a crowd that cheers: it takes longer to die away, and may be heard under the words
ROAR_LISTEN = 3.0
LEAST = 0.18
WORD_ROOM = 0.06             # seconds between it and a word that was cut out
WORD_OVER = 0.05
WORD_LONGEST = 2.0
GAIN = (0.1, 12.0)           # how much louder or softer than the source the clip may be, for the two to be the same sound
UNDER = 10.0                 # dB it stays below the words it plays under
MOST = 12
SONG = 0.6                   # the score of every piece, and of every part of the stretch: hardly anything else is heard
SONG_PIECES, SONG_LISTEN = 3, 5.0
SONG_TRIES = 6
SONG_FADE = 0.7
TUNE, TUNE_SECONDS = 0.35, 2.0   # the score from which a song is heard (media/source_music.py), and how much sound is asked


@dataclass(frozen=True)
class Bridge:
    at: float                # on the clip, where it starts
    start: float             # in the source
    seconds: float
    gain: float
    swells: bool
    curve: str = "qsin"


def _sound(path: Path, start: float, seconds: float) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-threads", "1", "-ss", f"{max(0.0, start):.3f}", "-t", f"{seconds:.3f}", "-i", str(path), "-vn", "-ac", "1",
                          "-ar", str(RATE), "-f", "s16le", "-"], capture_output=True, timeout=60, check=True).stdout
    return np.frombuffer(raw[:len(raw) // 2 * 2], np.int16).astype(np.float32) / 32768


def background(sound: np.ndarray) -> Optional[float]:
    """dB of what is heard between the words."""
    size = RATE // 20
    if len(sound) < 4 * size:
        return None
    return float(10 * np.log10(np.percentile((sound[:len(sound) // size * size].reshape(-1, size) ** 2).mean(axis=1), 25) + 1e-9))


def _tune(sound: np.ndarray) -> bool:
    from .source_music import sound_scores

    return bool(len(sound) and np.median(sound_scores(sound)[:, 0]) >= TUNE)


def _strength(sound: np.ndarray) -> float:
    return float(np.sqrt((sound ** 2).mean())) if len(sound) else 0.0


def plan(base: Path, source: Path, ranges: Sequence[tuple[float, float]], offsets: Sequence[float], words: Sequence[Mapping[str, Any]],
         duration: float) -> list[Bridge]:
    """What to add. ``ranges`` and ``words`` (start and end) are in seconds of ``source``, ``offsets`` say where on the clip each range starts."""
    # A word that lasts for minutes is one the transcript dreamed up in the noise.
    spans = [(start, min(end, start + WORD_LONGEST)) for start, end in ((float(word["start"]), float(word["end"])) for word in words)]
    found: list[Bridge] = []
    for (a, b), (c, d), at in zip(ranges, ranges[1:], offsets[1:]):
        if 0 <= c - b < APART or at <= 0.1 or at >= duration - 0.1 or len(found) >= MOST:
            continue
        ending, beginning = _sound(source, max(a, b - LISTEN), min(LISTEN, b - a)), _sound(source, c, min(LISTEN, d - c))
        before, after = background(ending), background(beginning)
        if before is None or after is None or max(before, after) < HEARD:
            continue
        if abs(after - before) >= STEP:
            sides = [after > before]
        else:       # a song that begins or breaks off there
            sides = [*([True] if _tune(_sound(source, c, min(TUNE_SECONDS, d - c))) else []),
                     *([False] if _tune(_sound(source, max(a, b - TUNE_SECONDS), min(TUNE_SECONDS, b - a))) else [])]
        noisy = not sides and min(before, after) > NOISY
        if noisy:
            sides = [False]
        roars = False in sides and before - after > 0
        if roars:       # between the words of whoever speaks at once
            quiet = background(_sound(source, c, min(ROAR_LISTEN, d - c)))
            roars = quiet is not None and before - quiet >= ROAR
        for swells in sides:
            if swells:
                # A word that runs into the piece is heard, and may start in what is added.
                room = c - max((end for _, end in spans if end <= c + WORD_OVER), default=0.0) - WORD_ROOM
                seconds = min(BEFORE, room, c, at)
                here, there = beginning, _sound(base, at, min(LISTEN, d - c))
            else:
                room = min((start for start, _ in spans if start >= b - WORD_OVER), default=float("inf")) - b - WORD_ROOM
                seconds = min(NOISE_AFTER if noisy else ROAR_AFTER if roars else AFTER, room, duration - at)
                here, there = ending, _sound(base, max(0.0, at - min(LISTEN, b - a)), min(LISTEN, b - a))
                if seconds > AFTER and any(end > c and start < c + seconds for start, end in spans):
                    seconds = AFTER         # somebody speaks: shorter
            if seconds < LEAST or _strength(here) <= 0:
                continue
            gain = _strength(there) / _strength(here)
            if not GAIN[0] <= gain <= GAIN[1]:
                continue            # another sound: it was replaced, or the clip is censored there
            under = (max(0.0, at - seconds), b - seconds, b) if swells else (at, c, c + seconds)
            if any(end > under[1] + WORD_OVER and start < under[2] - WORD_OVER for start, end in spans):
                # A cheer that dies away over "And they're" leaves nothing of it to be heard.
                added = _strength(_sound(source, max(0.0, c - seconds) if swells else b, seconds))
                most = _strength(_sound(base, under[0], seconds)) * 10 ** (-(ROAR_UNDER if roars and not swells else UNDER) / 20)
                gain = min(gain, most / added) if added > 0 else gain
                if gain < GAIN[0]:
                    continue
            gain *= NOISE_GAIN if noisy else 1.0
            found.append(Bridge(round(at - seconds if swells else at, 3), round(c - seconds if swells else b, 3), round(seconds, 3), round(gain, 3), swells, "tri" if roars and not swells else "qsin"))
    return found


def _all_song(source: Path, start: float, end: float) -> bool:
    from .source_music import sound_scores

    parts = max(1, round((end - start) / SONG_LISTEN))
    for i in range(parts):
        sound = _sound(source, start + (end - start) * i / parts, min(SONG_LISTEN, (end - start) / parts))
        if len(sound) < RATE // 2 or np.median(sound_scores(sound)[:, 0]) < SONG:
            return False
    return True


def song_stretch(source: Path, ranges: Sequence[tuple[float, float]], words: Sequence[Mapping[str, Any]], duration: float) -> Optional[float]:
    """The second of ``source`` from which its sound plays under the whole clip: a song, and nobody who speaks. None when the clip
    is no montage to a song, or there is no such stretch."""
    spans = sorted((float(word["start"]), min(float(word["end"]), float(word["start"]) + WORD_LONGEST)) for word in words)
    if len(ranges) < SONG_PIECES or any(start < b and end > a for start, end in spans for a, b in ranges):
        return None
    if all(0 <= c - b < APART for (_, b), (c, _) in zip(ranges, ranges[1:])) or not all(_all_song(source, a, b) for a, b in ranges):
        return None
    last = max(b for _, b in ranges) + 2 * WORD_ROOM
    gaps, until = [], -WORD_ROOM
    for start, end in [*spans, (last, last)]:
        if start - until >= duration + 2 * WORD_ROOM:
            gaps.append((until + WORD_ROOM, start - WORD_ROOM))
        until = max(until, end)
    # The end of the song under the end of the clip is best, then the sound its first picture had.
    wanted = [ranges[-1][1] - duration, *(a for a, _ in ranges)]
    starts = [at for at in wanted if any(a <= at and at + duration <= b for a, b in gaps)]
    starts += [near for a, b in gaps for near in (max(a, min(b - duration, ranges[0][0])),)]
    for at in list(dict.fromkeys(round(start, 3) for start in starts))[:SONG_TRIES]:
        if _all_song(source, at, at + duration):
            return at
    return None


def one_song(base: Path, source: Path, ranges: Sequence[tuple[float, float]], words: Sequence[Mapping[str, Any]], duration: float) -> bool:
    """Puts one stretch of the source's own song under the whole clip, where it is a montage to one. Whether it did."""
    start = song_stretch(source, ranges, words, duration)
    if start is None:
        return False
    had, has = _strength(_sound(base, 0.0, duration)), _strength(_sound(source, start, duration))
    if had <= 0 or has <= 0:
        return False
    gain = min(max(had / has, 0.5), 2.0)
    mixed = base.with_name("song.mp4")
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(base), "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source), "-filter_complex",
                        f"[1:a:0]aresample=48000,volume={gain:.3f},afade=t=in:st=0:d=0.08,"
                        f"afade=t=out:st={max(0.0, duration - SONG_FADE):.3f}:d={SONG_FADE},apad=whole_dur={duration:.3f},alimiter=limit=0.87:level=false[out]",
                        "-map", "0:v:0", "-map", "[out]", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", str(mixed)], check=True, capture_output=True, timeout=180)
    except (subprocess.SubprocessError, OSError) as exc:
        logger.warning("fleece_song_failed error=%s", type(exc).__name__)
        mixed.unlink(missing_ok=True)
        return False
    os.replace(mixed, base)
    logger.info("fleece_song from=%.2f seconds=%.1f pieces=%d", start, duration, len(ranges))
    return True


def bridge(base: Path, source: Path, ranges: Sequence[tuple[float, float]], offsets: Sequence[float], words: Sequence[Mapping[str, Any]], duration: float) -> int:
    """Adds the sound of ``plan`` to ``base``, which is replaced. Returns how many cuts got some."""
    if len(ranges) < 2 or len(offsets) != len(ranges):
        return 0
    mixed = base.with_name("bridged.mp4")
    try:
        if one_song(base, source, ranges, words, duration):
            return len(ranges) - 1
        found = plan(base, source, ranges, offsets, words, duration)
        if not found:
            return 0
        inputs: list[str] = []
        graph = ["[0:a]aresample=48000[a0]"]
        for i, one in enumerate(found, 1):
            inputs += ["-ss", f"{one.start:.3f}", "-t", f"{one.seconds:.3f}", "-i", str(source)]
            fade = f"afade=t=in:st=0:d={one.seconds:.3f}:curve={one.curve}" if one.swells else f"afade=t=out:st=0:d={one.seconds:.3f}:curve={one.curve}"
            graph.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,volume={one.gain:.3f},{fade},adelay={int(round(one.at * 1000))}:all=1[a{i}]")
        graph.append("".join(f"[a{i}]" for i in range(len(found) + 1)) + f"amix=inputs={len(found) + 1}:normalize=0:duration=first,alimiter=limit=0.87:level=false[out]")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(base), *inputs, "-filter_complex", ";".join(graph), "-map", "0:v:0", "-map", "[out]",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", str(mixed)], check=True, capture_output=True, timeout=180)
    except (subprocess.SubprocessError, OSError) as exc:  # the clip is fine with its jumps
        logger.warning("fleece_joins_failed error=%s", type(exc).__name__)
        mixed.unlink(missing_ok=True)
        return 0
    os.replace(mixed, base)
    logger.info("fleece_joins bridged=%s", [(one.at, one.seconds, "in" if one.swells else "out") for one in found])
    return len(found)

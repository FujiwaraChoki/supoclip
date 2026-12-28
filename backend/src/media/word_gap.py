"""Where one word really ends and the next one begins, by the sound.

Transcripts time a word's end early: "dinner" is still being said 0.2 s after it, the "ks" of "max" comes after a short
silence of its own, and the next word is timed right behind. A cut that trusts those times takes the end off the last
word of a clip, which is what people hear first. ``between`` looks for the gap in the sound around the two times."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np

EARLY = 0.06                 # a word is over this much before its time at the most
LATE = 0.35                  # ... and this much after the time of the next one
RANGE_LEAST = 9.0            # dB between speech and the quiet around it: under music there is no gap to hear
QUIET_SHARE = 0.33           # of that range: quiet
DIP = 6.0                    # dB: two words said in one breath, with a dip between them
DIP_REACH = 0.08
RUN_ON = 8.0                 # dB: a dip further out, in speech that runs on without a pause
RUN_ON_SIDE = 0.16           # seconds on each side of it that have to be louder
EARLIER = 0.15               # seconds before the transcript's end of a word that a pause can be over ...
EARLIER_PAUSE = 0.12         # ... when it is this long: no word is silent for so long in its middle
TAIL, TAIL_PAUSE = 0.3, 0.25 # seconds from a dip to a silence, and how long that is
BURST = 0.2                  # the end of a word after a stop: "max", "that", "ends"
PAUSE = 0.4                  # between the two times: a pause the transcript has heard, too
BURST_AFTER = 0.08           # with silence behind it
BURST_VOICE = 7.0            # dB: a burst is noise, this much weaker than the word where voices are. "So" is not
VOICE_BAND = (100.0, 800.0)  # Hz
_STOPPED = re.compile(r"[bcdgkpqtxzs\d]\W*$", re.IGNORECASE)      # 36 ends like "six"
NUMBER_DIGIT = 0.22          # seconds it takes to say one digit of a number, about: "238" is six syllables
NUMBER_EARLIER = 1.2         # seconds that a number can begin before its time


def gap(levels: Sequence[float], hop: float, end: float, start: float, *, stopped: bool = False, until: Optional[float] = None) -> Optional[tuple[float, float]]:
    """``(the word is over, the next one begins)`` in seconds into ``levels`` (dB every ``hop`` seconds), where the
    transcript says ``end`` and ``start``. ``until``: where it says that the next word is over. None when nothing tells them apart."""
    level = np.convolve(np.asarray(levels, dtype=float), np.ones(3) / 3, mode="same")
    if len(level) < 20:
        return None
    level[0], level[-1] = level[1], level[-2]
    floor, loud = np.percentile(level, 8), np.percentile(level, 92)
    if loud - floor < RANGE_LEAST:
        return None
    quiet = min(floor + QUIET_SHARE * (loud - floor), loud - RANGE_LEAST * 0.8)

    def at(seconds: float) -> int:
        return int(np.clip(round(seconds / hop), 0, len(level) - 1))

    low, high = at(end - EARLY), max(at(start + 0.03), at(end + 0.03))
    middle = low + int(np.argmin(level[low:high + 1]))
    if level[middle] > quiet:
        near = at(DIP_REACH)
        before, after = level[max(0, middle - near):middle + 1].max(), level[middle:middle + near + 1].max()
        if min(before, after) - level[middle] >= DIP:
            # "complica-ted", and the silence after it is a part of the "I" that follows, says the transcript: no "I" is that long.
            # Beside the silence of a recording that is cleaned to nothing, a room that is still for a quarter of a second counts as one too.
            hush = max(quiet, min(level[middle] + 2, loud - 2 * RANGE_LEAST))
            silences = np.flatnonzero(level[middle + near:at(middle * hop + TAIL) + 1] <= hush)
            if until is not None and len(silences):
                begun = over = middle + near + int(silences[0])
                while over < len(level) and level[over] <= hush + 2:
                    over += 1
                if (over - begun) * hop >= TAIL_PAUSE and over * hop <= until + 0.05:
                    return begun * hop, over * hop
            return middle * hop, middle * hop
        # The next word can have begun already, behind a pause: "assembly. And" with the "And" timed at its middle.
        silent = low
        while silent > at(end - EARLIER) and level[silent] > quiet:
            silent -= 1
        begun = silent
        while begun > 0 and level[begun - 1] <= quiet:
            begun -= 1
        if level[silent] <= quiet and (silent - begun) * hop >= EARLIER_PAUSE and begun:
            return begun * hop, silent * hop
        # Loud right through both times: the word goes on, to the first quiet moment.
        later = np.nonzero(level[high:at(start + LATE) + 1] <= quiet)[0]
        if not len(later):
            return None
        middle = high + int(later[0])
    begins = middle
    while begins > low and level[begins - 1] <= quiet:
        begins -= 1

    def silent_until(position: int) -> int:
        while position < len(level) and level[position] <= quiet + 2:
            position += 1
        return position

    ends = silent_until(middle)
    if stopped and ends * hop <= start + 0.15:
        over = ends
        while over < len(level) and level[over] > quiet:
            over += 1
        after = silent_until(over)
        if over - ends <= at(BURST) and after - over >= at(BURST_AFTER) and (over * hop) <= start + LATE:
            begins, ends = over, after
    return begins * hop, min(ends, len(level) - 1) * hop


def run_on(levels: Sequence[float], hop: float, start: float) -> Optional[float]:
    """Where a word gives way to the next one when nobody pauses: the first clear dip after ``start``, the time of the
    next word. Such times come up to 0.3 s early, and a cut there leaves a syllable of the wrong word."""
    level = np.convolve(np.pad(np.asarray(levels, dtype=float), 1, mode="edge"), np.ones(3) / 3, mode="valid")
    side = max(1, round(RUN_ON_SIDE / hop))
    for i in range(max(side, round((start + 0.03) / hop)), min(len(level) - side, round((start + LATE) / hop) + 1)):
        around = level[i - side:i + side + 1]
        if level[i] <= around.min() and min(level[i - side:i].max(), level[i + 1:i + side + 1].max()) - level[i] >= RUN_ON:
            return i * hop
    return None


def next_dip(path: Path, word: Mapping[str, Any], following: Mapping[str, Any]) -> Optional[tuple[float, float]]:
    """``run_on`` for two neighbouring words of a recording, in its seconds."""
    from .edge_listen import _levels_around
    from .sentence_bounds import QUIET_HOP_SECONDS, QUIET_WINDOW_SECONDS

    end, start = float(word["end"]), float(following["start"])
    if start - end > 0.15:
        return None
    levels, read_from = _levels_around(Path(path), end, start)
    if levels is None or not len(levels):
        return None
    offset = read_from + QUIET_WINDOW_SECONDS / 2
    found = run_on(levels, QUIET_HOP_SECONDS, start - offset)
    return None if found is None else (found + offset, found + offset)


def between(path: Path, word: Mapping[str, Any], following: Mapping[str, Any]) -> Optional[tuple[float, float]]:
    """``gap`` for two neighbouring words of a recording, in its seconds."""
    from .edge_listen import _levels_around
    from .sentence_bounds import QUIET_HOP_SECONDS, QUIET_WINDOW_SECONDS

    end, start = float(word["end"]), float(following["start"])
    levels, read_from = _levels_around(Path(path), end, start)
    if levels is None:
        return None
    offset = read_from + QUIET_WINDOW_SECONDS / 2
    until = float(following["end"]) - offset if following.get("end") else None
    found = gap(levels, QUIET_HOP_SECONDS, end - offset, start - offset, until=until)
    if found is None:
        return None
    if _STOPPED.search(str(word.get("text") or "")):
        burst = gap(levels, QUIET_HOP_SECONDS, end - offset, start - offset, stopped=True)
        if burst is not None and burst[0] > found[1] and _is_burst(path, word, found[0] + offset, found[1] + offset, burst[0] + offset):
            found = burst
    over, begins = found[0] + offset, found[1] + offset
    if start - end >= PAUSE:
        early = _number_begins(path, following, end, start)
        if early is not None:
            return min(end, early), early
        # What is heard in a real pause is no word: a laugh, a door, music.
        return (over if over <= end + PAUSE else end, start)
    return over, begins


def _voice(path: Path, start: float, end: float) -> Optional[float]:
    """The loudest moment between two times, in dB, of the frequencies a voice has and the noise of a "t" or an "s" has not."""
    import subprocess

    from .ffmpeg import select_audio_stream_index

    rate, size = 16000, 320
    span = max(end - start, 0.03)
    stream = select_audio_stream_index(path)
    if stream is None or start < 0:
        return None
    result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{span:.3f}", "-i", str(path), "-map", f"0:a:{stream}",
                             "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"], capture_output=True, timeout=30)
    sound = np.frombuffer(result.stdout, np.float32)
    if result.returncode or len(sound) < size:
        return None
    low, high = (int(round(hertz * size / rate)) for hertz in VOICE_BAND)
    taper = np.hanning(size)
    return max(float(10 * np.log10((np.abs(np.fft.rfft(sound[i:i + size] * taper)) ** 2)[low:high + 1].sum() + 1e-9))
               for i in range(0, len(sound) - size + 1, 80))


def _is_burst(path: Path, word: Mapping[str, Any], silent: float, begins: float, over: float) -> bool:
    """Whether what is heard from ``begins`` to ``over``, after the silence behind a word, is the end of that word and
    not a short next one: "week. So"."""
    try:
        said, after = _voice(path, float(word["start"]), silent), _voice(path, begins, over)
    except Exception:  # noqa: BLE001 - nothing to tell them apart: the word is over at the silence
        return False
    return said is not None and after is not None and said - after >= BURST_VOICE


def _number_begins(path: Path, word: Mapping[str, Any], after: float, start: float) -> Optional[float]:
    """Where a number written in digits really begins. Transcripts give "238" the time of its last syllables, and a clip
    that starts there says "thirty-eight"."""
    from .edge_listen import _levels_around
    from .sentence_bounds import QUIET_HOP_SECONDS, QUIET_WINDOW_SECONDS

    digits = sum(c.isdigit() for c in str(word.get("text") or ""))
    if digits < 2 or float(word["end"]) - start >= 0.7 * NUMBER_DIGIT * digits:
        return None
    levels, read_from = _levels_around(Path(path), max(after, start - NUMBER_EARLIER), float(word["end"]))
    if levels is None or not len(levels):
        return None
    level = np.convolve(np.pad(np.asarray(levels, dtype=float), 1, mode="edge"), np.ones(3) / 3, mode="valid")
    floor, loud = np.percentile(level, 8), np.percentile(level, 92)
    if loud - floor < RANGE_LEAST:
        return None
    quiet, position = floor + QUIET_SHARE * (loud - floor), int((start - read_from) / QUIET_HOP_SECONDS)
    lowest = max(0, int((max(after, start - NUMBER_EARLIER) - read_from) / QUIET_HOP_SECONDS))
    position = min(position, len(level) - 1)
    run = 0
    for i in range(position, lowest - 1, -1):
        run = run + 1 if level[i] <= quiet else 0
        if run >= 4:
            begins = read_from + QUIET_WINDOW_SECONDS / 2 + (i + run) * QUIET_HOP_SECONDS
            return begins if start - begins > 0.05 else None
    return None

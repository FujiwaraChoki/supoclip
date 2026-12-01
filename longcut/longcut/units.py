"""Sentence units: the transcript as numbered sentences the model can point at.

The model never writes timestamps. It names unit ids and the code turns them
into word-exact seconds, the same idea as SupoClip's workflows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

# Same sentence-end rule SupoClip uses, copied so this module imports nothing heavy.
_CLOSERS = r"""["'”’»)\]]*"""
SENTENCE_END_RE = re.compile(r"""(?:[.!?。！？…‼⁇⁈⁉؟۔।॥։።፧;]|\.{3})""" + _CLOSERS + "$")
CLAUSE_MARK_RE = re.compile(r"""[,;:—–、，；：،؛፣፤]""" + _CLOSERS + "$")

# A pause this long closes a unit even without punctuation (seconds).
PAUSE_BREAK_SECONDS = 1.2
# A unit never runs longer than this; long run-ons break at a clause mark, else anywhere.
MAX_UNIT_SECONDS = 30.0
MIN_WORDS_FOR_PAUSE_BREAK = 3


@dataclass(frozen=True)
class Word:
    text: str
    start: float  # seconds
    end: float  # seconds


@dataclass(frozen=True)
class Unit:
    id: int  # 1-based
    start: float
    end: float
    text: str
    first_word: int  # index into the word list
    last_word: int


def words_from_transcript(data: dict[str, Any]) -> list[Word]:
    """Words from SupoClip's transcript cache (times in milliseconds)."""
    words: list[Word] = []
    for raw in data.get("words") or []:
        text = str(raw.get("text") or "").strip()
        if not text:
            continue
        start = float(raw.get("start") or 0) / 1000.0
        end = float(raw.get("end") or 0) / 1000.0
        if end < start:
            end = start
        words.append(Word(text=text, start=start, end=end))
    words.sort(key=lambda word: word.start)
    return words


def join_words(words: Iterable[Word], no_space: bool = False) -> str:
    return ("" if no_space else " ").join(word.text for word in words)


def build_units(
    words: Sequence[Word],
    *,
    no_space: bool = False,
    pause_break: float = PAUSE_BREAK_SECONDS,
    max_seconds: float = MAX_UNIT_SECONDS,
) -> list[Unit]:
    units: list[Unit] = []
    begin = 0
    last_clause: int | None = None

    def close(end_index: int) -> None:
        nonlocal begin, last_clause
        chunk = words[begin : end_index + 1]
        units.append(
            Unit(
                id=len(units) + 1,
                start=chunk[0].start,
                end=chunk[-1].end,
                text=join_words(chunk, no_space),
                first_word=begin,
                last_word=end_index,
            )
        )
        begin = end_index + 1
        last_clause = None

    index = 0
    while index < len(words):
        word = words[index]
        if CLAUSE_MARK_RE.search(word.text):
            last_clause = index
        is_last = index == len(words) - 1
        gap = 0.0 if is_last else words[index + 1].start - word.end
        count = index - begin + 1
        if is_last or SENTENCE_END_RE.search(word.text):
            close(index)
        elif gap >= pause_break and count >= MIN_WORDS_FOR_PAUSE_BREAK:
            close(index)
        elif word.end - words[begin].start >= max_seconds:
            split = last_clause if last_clause is not None and last_clause > begin else index
            close(split)
            index = split
        index += 1
    return units


def clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def format_units(units: Sequence[Unit]) -> str:
    """One line per unit: ``[id] mm:ss text``."""
    return "\n".join(f"[{unit.id}] {clock(unit.start)} {unit.text}" for unit in units)


def span_seconds(units: Sequence[Unit], first: int, last: int) -> float:
    """Length of units first..last (1-based ids, inclusive)."""
    return units[last - 1].end - units[first - 1].start

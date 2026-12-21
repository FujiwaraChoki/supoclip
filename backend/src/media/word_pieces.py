"""Which pieces of a speech provider's transcript belong to one written word.

Soniox returns pieces of words ("Wh", "ere", "'s") and puts a space in front of every piece that opens a new
word. Languages written without spaces (Chinese, Japanese, Thai, ...) have no such mark, so every piece is a
word there. The letters of a piece decide which of the two it is. Its language tag does not: a tag is a guess
about the speech around it, and "Wh" tagged as Chinese is still half of an English word.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Dict, List, Optional, Sequence

from ..workflows.language import is_no_space_char

# Pieces of one word further apart than this are not one long sound but a wrong timestamp.
MAX_GAP_IN_WORD_MS = 2000

_FULL_WIDTH_CLOSING = frozenset("。，！？、；：）」』】》〉")
_FULL_WIDTH_OPENING = frozenset("（「『【《〈")
_CLOSING = frozenset(".,?!;:…—–)]}\"»”")
_NUMBER_SEPARATORS = frozenset(".,:")


def _last_letter(text: str) -> Optional[str]:
    return next((char for char in reversed(text) if char.isalnum() or unicodedata.category(char)[0] == "M"), None)


def starts_new_word(current: str, piece: str, *, interrupted: bool) -> bool:
    """Whether ``piece``, which has no space in front of it, still opens a new word after ``current``.

    ``interrupted``: the speaker changed or a long silence passed between the two. Neither ends a word on its
    own (a speaker change is often reported a piece too early or late), but after closing punctuation it does.
    """
    first, last = piece[0], _last_letter(current)
    if unicodedata.category(first)[0] == "M":
        return False
    if is_no_space_char(first) or first in _FULL_WIDTH_OPENING or current[-1] in _FULL_WIDTH_CLOSING:
        return True
    if last is None:
        return False
    if is_no_space_char(last):
        return True
    if not interrupted or current[-1] not in _CLOSING:
        return False
    return not (current[-1] in _NUMBER_SEPARATORS and last.isdigit() and first.isdigit())


def word_span(pieces: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """``start``, ``end`` and ``speaker`` of the word made of ``pieces``: the speaker of most of its letters, and
    the time of all pieces, or of the longest run of them when one was timed far away from the others."""
    runs: List[Dict[str, int]] = []
    speakers: Dict[Any, int] = {}
    for piece in pieces:
        size = len(piece["text"])
        if piece["speaker"] is not None:
            speakers[piece["speaker"]] = speakers.get(piece["speaker"], 0) + size
        if runs and piece["start"] - runs[-1]["end"] <= MAX_GAP_IN_WORD_MS:
            runs[-1]["end"] = max(runs[-1]["end"], piece["end"])
            runs[-1]["size"] += size
        else:
            runs.append({"start": piece["start"], "end": piece["end"], "size": size})
    best = max(runs, key=lambda run: run["size"])
    return {
        "start": best["start"],
        "end": best["end"],
        "speaker": max(speakers, key=speakers.__getitem__) if speakers else None,
    }


def spaces_before(words: Sequence[str], text: str) -> Optional[List[bool]]:
    """For every word, whether ``text`` has a space in front of it. None when the words are not exactly the text."""
    spaced: List[bool] = []
    position = 0
    for word in words:
        for offset, char in enumerate("".join(word.split())):
            at = position
            while position < len(text) and text[position].isspace():
                position += 1
            if position >= len(text) or text[position] != char:
                return None
            if offset == 0:
                spaced.append(position > at)
            position += 1
        if not word.strip():
            return None
    return None if text[position:].strip() else spaced

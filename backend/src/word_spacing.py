"""Where written text has a space between two spoken words.

Captions keep one word per entry so each can light up on its own. Chinese, Japanese, Thai, Lao, Khmer and
Burmese put no space between them; a word in another script (or a number) next to one of these keeps its
spaces. ``frontend/src/lib/fx/core/spacing.ts`` is the same rule for the studio and the effects renderer.
"""

from __future__ import annotations

import re
import unicodedata
from typing import List, Optional, Sequence

from .workflows.language import is_no_space_char

# Full-width marks bring their own blank, so no space goes next to them.
_OPENING = frozenset("（「『【《〈")
_CLOSING = frozenset("。，、！？；：）」』】》〉")
_FULL_WIDTH = _OPENING | _CLOSING
_LEADING_MARKS = _OPENING | frozenset("“‘")
_TRAILING_MARKS = _CLOSING | frozenset("”’,.!?;:…")


def _edge_letter(chars: Sequence[str]) -> Optional[str]:
    return next((char for char in chars if char.isalnum()), None)


def needs_space(left: str, right: str) -> bool:
    """Whether a space is written between two neighbouring words."""
    if not left or not right:
        return False
    if left.isascii() and right.isascii():
        return True
    if left[-1] in _FULL_WIDTH or right[0] in _FULL_WIDTH:
        return False
    before, after = _edge_letter(left[::-1]), _edge_letter(right)
    if before is None and after is None:
        return True
    # A mark on its own (a dash, a quote) goes with its neighbour.
    return not all(char is None or is_no_space_char(char) for char in (before, after))


def join_words(words: Sequence[str]) -> str:
    """Words as one written line."""
    line, previous = "", ""
    for word in words:
        line += f" {word}" if previous and needs_space(previous, word) else word
        previous = word or previous
    return line


def written_text(text: Optional[str]) -> Optional[str]:
    """``text`` without the spaces its script does not write ("今 天 用 iPhone" -> "今天用 iPhone")."""
    if not text or not any(is_no_space_char(char) for char in text):
        return text
    parts = re.split(r"(\s+)", text.strip())
    out = parts[0]
    for position in range(1, len(parts), 2):
        space, following = parts[position], parts[position + 1]
        out += (space if needs_space(parts[position - 1], following) else "") + following
    return out


def split_words(text: str) -> List[str]:
    """The words of ``text``: one per character in a script without spaces, with the marks that belong to it."""
    words: List[str] = []
    for part in text.split():
        current = ""
        for char in part:
            if current and _continues(current, char):
                current += char
            else:
                if current:
                    words.append(current)
                current = char
        words.append(current)
    return words


def _continues(current: str, char: str) -> bool:
    if unicodedata.category(char)[0] == "M" or char in _TRAILING_MARKS:
        return True
    if all(mark in _LEADING_MARKS for mark in current):
        return True
    if is_no_space_char(char) or char in _OPENING or current[-1] in _CLOSING:
        return False
    last = _edge_letter(current[::-1])
    return last is None or not is_no_space_char(last)

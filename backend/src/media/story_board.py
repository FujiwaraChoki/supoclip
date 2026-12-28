"""The shorts of one video know of each other.

Every moment is cut on its own (``media/story.py``). Two moments next to each other then tell the same story twice, and a
moment that read well in the transcript is delivered although nobody would watch it, next to six good ones. The board
starts the cuts early, side by side, and remembers what each short shows and what the critic thought of it: a stretch
that is already told is not told again, and a short that stayed weak is left out where enough good ones remain."""

from __future__ import annotations

import logging
from concurrent.futures import Future, wait
from threading import Lock
from typing import Any, Callable, Optional, Sequence

from ..context_pool import ContextPool

logger = logging.getLogger(__name__)

Range = tuple[float, float]
AHEAD = 3                    # cuts at the same time
SAME = 0.35                  # of a short's seconds that another one shows too: the same short twice
POOR = 5.5                   # the critic's mark, up to which a short is left out where it can be
GOOD = 5.8
ENOUGH = 3                   # good ones that have to remain
HOPELESS = 4.7               # up to here nobody would post it: one good one is enough to go without, or as many better ones
NOTHING = 0.0                # the mark of a moment in which the editor found nothing to tell
LONGEST_WAIT = 600.0         # seconds for the other cuts, before a weak one is judged by what is known


class LeftOut(Exception):
    """This moment gives no short of its own. ``reason``: ``told`` (another one shows it) or ``weak``."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def shared(mine: Sequence[Range], theirs: Sequence[Range]) -> float:
    """How much of the shorter of the two is in both, 0 to 1."""
    both = sum(max(0.0, min(b, d) - max(a, c)) for a, b in mine for c, d in theirs)
    shorter = min(sum(b - a for a, b in mine), sum(d - c for c, d in theirs))
    return both / shorter if shorter > 0 else 0.0


class Board:
    def __init__(self) -> None:
        self._lock = Lock()
        self._shown: dict[int, list[Range]] = {}
        self._marks: dict[int, float] = {}
        self._cuts: dict[int, Future] = {}
        self._pool: Optional[ContextPool] = None

    def start(self, index: int, cut: Callable[[], Any]) -> None:
        """Begins with the cut of the short at ``index``; ``result`` gives it."""
        if self._pool is None:
            self._pool = ContextPool(AHEAD, thread_name_prefix="story")
        self._cuts[index] = self._pool.submit(cut)

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    def claim(self, index: int, ranges: Sequence[Range]) -> list[Range]:
        """The short at ``index`` wants to show ``ranges``. What another one already shows of them; nothing: they are its own."""
        with self._lock:
            for other, shown in self._shown.items():
                if other != index and shared(ranges, shown) > SAME:
                    return shown
            self._shown[index] = list(ranges)
            return []

    def rate(self, index: int, mark: float) -> None:
        with self._lock:
            self._marks[index] = mark

    def result(self, index: int, cut: Callable[[], Any]) -> Any:
        """The cut of the short at ``index``. Raises ``LeftOut``."""
        early = self._cuts.get(index)
        told = early.result() if early is not None else cut()
        mark = self._marks.get(index)
        if mark is not None and mark <= POOR:
            wait(list(self._cuts.values()), timeout=LONGEST_WAIT)
            with self._lock:
                others = [given for other, given in self._marks.items() if other != index]
            good = sum(given >= GOOD for given in others)
            if good >= (1 if mark <= HOPELESS else ENOUGH) or mark <= HOPELESS and sum(given > mark for given in others) >= ENOUGH:
                logger.info("story_left_out index=%s reason=weak seen=%s good=%s", index, mark, good)
                raise LeftOut("weak")
        return told

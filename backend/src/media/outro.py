"""Where a video is over and its end screen begins: "watch more", "subscribe", boxes for other videos, a logo, the credits.

People go on talking over it, so by its words such a passage can be the best end of a short. A viewer of the short would look at an
advertisement for it. One question about small pictures of the last seconds, asked once for a video and only for a short that comes near."""

from __future__ import annotations

import subprocess
from pathlib import Path
from threading import Lock
from typing import Dict, List, Optional, Tuple

from .common import logger
from .vision import ask

REACH = 45.0                 # seconds before the end of the video
EVERY = 1.5
NEAR = 3                     # one of the first pictures
GOES = 2                     # as often: an end card can be longer than that
WIDTH = 320
SHORTEST_VIDEO = 90.0        # a shorter one has no end screen worth the question

SYSTEM = """You get small pictures of the last seconds of a video, numbered in order. Many videos end with a screen that is not part of what \
they show: a drawn card or a plain background with "watch more", "subscribe" or "thanks for watching", frames or boxes for other videos, the logo of \
the channel, credits on a plain background. Closing credits that are laid over the last pictures are such a screen as well, from the first picture that has them: "Special thanks \
to ...", "Thanks for watching", "Directed by", a list of names or sources. Answer with the number of the first picture from which on, up to the last one, there is nothing else to \
see. 0 when the video has no such screen. Not such a screen: the people or the place of the video with nothing but a logo, a subtitle, or the name of somebody who is seen \
laid over them; a slide, a chart or a drawing that belongs to what is told."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["what", "first"],
          "properties": {"what": {"type": "string", "description": "What the last picture shows, in a few words."}, "first": {"type": "integer"}}}

_known: Dict[Tuple[str, int], Optional[float]] = {}
_asking = Lock()


def begins(path: Path, duration: float, key: str, model: str) -> Optional[float]:
    """The second the end screen of the video begins, or None."""
    if duration < SHORTEST_VIDEO:
        return None
    with _asking:                       # the shorts of a video are cut side by side
        mark = (str(path), path.stat().st_size)
        if mark not in _known:
            if len(_known) > 200:
                _known.clear()
            _known[mark] = _look(path, duration, key, model)
        return _known[mark]


def _pictures(path: Path, start: float) -> List[bytes]:
    """One picture every ``EVERY`` seconds from ``start`` to the end."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-ss", f"{start:.3f}", "-threads", "2", "-i", str(path),
                          "-an", "-sn", "-vf", f"fps=1/{EVERY}:start_time=0:round=down,scale={WIDTH}:-2", "-q:v", "5", "-threads", "1", "-f", "mjpeg", "pipe:1"],
                         capture_output=True, timeout=120, check=False).stdout
    return [b"\xff\xd8\xff" + piece for piece in raw.split(b"\xff\xd8\xff")[1:]]


def _look(path: Path, duration: float, key: str, model: str) -> Optional[float]:
    found = None
    end = duration
    for _ in range(GOES):
        start = max(0.0, end - REACH)
        shown = [(start + EVERY * i, jpeg) for i, jpeg in enumerate(_pictures(path, start)) if start + EVERY * i < end]
        if len(shown) < 4:
            break
        parts: List[object] = []
        for number, (_, jpeg) in enumerate(shown, 1):
            parts += [f"Picture {number}", jpeg]
        answer = ask(SYSTEM, parts, SCHEMA, key, model, effort="medium")
        first = answer.get("first")
        if isinstance(first, int) and 1 < first <= len(shown):
            found = _cut(path, shown[first - 2][0] - EVERY, shown[first - 1][0])
        elif first == 1:
            found = start               # it began even earlier
        logger.info("outro begins=%s of=%.1f what=%s cost_usd=%s", found and round(found, 2), duration, str(answer.get("what"))[:60], answer.get("cost"))
        if not isinstance(first, int) or not 1 <= first <= NEAR or start <= 0:
            break
        end = start + (NEAR + 1) * EVERY        # what comes before it: the credits in front of the card
    return found


def _cut(path: Path, before: float, after: float) -> float:
    """When the picture changes between the last look at the video and the first one at its end screen."""
    from .story import _picture_cuts

    try:
        return max(_picture_cuts(path, max(0.0, before), after + 0.1), default=before)
    except Exception as exc:  # noqa: BLE001 - then the last look at the video is its end
        logger.debug("outro cut not found (%s)", exc)
        return before

"""Where a clip of a video without speech starts and ends.

When the transcript gives the AI nothing to select, the task used to get the
first 30 seconds of the video, wherever that fell. Edited videos without
commentary (comparisons, montages, tests) are cut into chapters by title
cards: a dark, still frame with a line of text. The first 30 seconds of one is
an intro and half a chapter. ``fallback_window`` looks at the picture and
returns the first whole chapter instead: from a title card to the next one.

A video that is not cut into chapters (a recording of a game, a race, a
match) gets its busiest stretch of sustained action (``action_window``), so
the clip is the play and not the logos and menus before it. The stretch
looked at is itself chosen across the whole source when the task is planned
(``fallback_span``). A video where nothing moves for long, and one that
talks, keeps the plain window.

A card opens a chapter only when footage follows it. The studio logos a game
starts with are dark, still and lettered too; what follows them is the next
logo and a menu.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import logging

import numpy as np

from .action_window import (
    FRAME_FPS,
    FRAME_SIZE,
    SPEECH_SHARE_MAX,
    action_share,
    action_window,
    grey_frames,
    locate_action_span,
    motion_levels,
    speech_share,
)
from .transcription import load_cached_transcript_data

logger = logging.getLogger(__name__)

SCAN_SECONDS = 90.0          # how much of the video the fallback asks for, so there is a chapter to find
_FPS = FRAME_FPS
_SIZE = FRAME_SIZE
CARD_DARK_LEVEL = 70         # grey level under which a pixel is dark
CARD_DARK_SHARE = 0.85       # share of dark pixels on a title card (measured 0.88-1.0; gameplay at night 0.6)
CARD_TEXT_LEVEL = 140        # ... and its text is bright:
CARD_TEXT_SHARE = 0.005      # this share of the pixels at least (measured 0.017-0.035; a fade to black 0.0)
CARD_STILL_DIFF = 5.0        # median change between frames, grey levels (cards 0.0-4.4; dark gameplay 6 and up)
CARD_MIN_SECONDS = 0.75
CARD_MAX_SECONDS = 6.0       # held longer, a dark frame is a scene, not a card
CARD_LEAD_SECONDS = 20.0     # the first card comes this early, or the video is not built from chapters
CHAPTER_MIN_SECONDS = 12.0
CHAPTER_ACTION_SHARE = 0.5   # of what follows a card that is footage (measured 0.95 and up; after studio logos 0.0)


def title_cards(video_path: Path, start: float, end: float) -> List[Tuple[float, float]]:
    """Spans (seconds) of title cards between ``start`` and ``end``: dark, still, with bright text, held briefly.

    Darkness alone is not a card: night gameplay, a dim studio and a pillarboxed vertical video are dark too.
    They move, or they stay dark for longer than anyone holds a title. A fade to black has no text.
    """
    return _title_cards(grey_frames(Path(video_path), start, end - start), start)


def _title_cards(frames: np.ndarray, start: float) -> List[Tuple[float, float]]:
    if not len(frames):
        return []
    dark = (frames < CARD_DARK_LEVEL).mean(axis=(1, 2)) >= CARD_DARK_SHARE
    text = (frames >= CARD_TEXT_LEVEL).mean(axis=(1, 2)) >= CARD_TEXT_SHARE
    change = motion_levels(frames)
    cards: List[Tuple[float, float]] = []
    run_start = None
    for index, flag in enumerate(list(dark & text) + [False]):
        if flag and run_start is None:
            run_start = index
        elif not flag and run_start is not None:
            seconds = (index - run_start) / _FPS
            inside = change[run_start:index - 1]
            still = not len(inside) or float(np.median(inside)) <= CARD_STILL_DIFF
            if CARD_MIN_SECONDS <= seconds <= CARD_MAX_SECONDS and still:
                cards.append((start + run_start / _FPS, start + index / _FPS))
            run_start = None
    return cards


def _chapter_cards(
    cards: List[Tuple[float, float]], levels: np.ndarray, start: float, end: float
) -> List[Tuple[float, float]]:
    """``cards`` when the video is built from chapters: footage follows the first card that opens one. Else none.

    Cards in quick succession (a title, then the first chapter's name) open one chapter between them.
    """
    bounds = [card_start for card_start, _ in cards][1:] + [end]
    for (_, card_end), following in zip(cards, bounds):
        if following - card_end >= CHAPTER_MIN_SECONDS:
            return cards if _is_footage(levels, card_end - start, following - start) else []
    return []


def _is_footage(levels: np.ndarray, start: float, end: float) -> bool:
    """Whether ``start``-``end`` (seconds into ``levels``) is mostly a moving picture."""
    return action_share(levels, 1.0 / _FPS, start, end) >= CHAPTER_ACTION_SHARE


def fallback_window(
    video_path: Path, start: float, end: float, target_seconds: float, max_seconds: float
) -> Tuple[float, float]:
    """The clip to make of ``start``-``end`` when nothing was selected: (start, end) in seconds.

    The first chapter between two title cards, opening on its card, when the video has them and the chapter fits
    ``max_seconds``. In a video without chapters, the busiest ``target_seconds`` of sustained action, when the
    stretch has some and is not a talk. Otherwise the first ``target_seconds``, as before.
    """
    plain = (start, min(end, start + max(1.0, target_seconds)))
    if end - start <= plain[1] - plain[0] + 1.0:
        return plain
    try:
        frames = grey_frames(Path(video_path), start, end - start)
    except Exception as exc:
        logger.warning("Fallback window: could not read %s (%s); using the first %.0fs", video_path, exc, target_seconds)
        return plain
    levels = motion_levels(frames)
    cards = _chapter_cards(_title_cards(frames, start), levels, start, end)
    if cards:
        if cards[0][0] - start > CARD_LEAD_SECONDS:
            return plain
        opening, opening_end = cards[0]
        for card_start, _ in cards[1:]:
            length = card_start - opening
            if length < CHAPTER_MIN_SECONDS:
                continue
            if length <= max_seconds and _is_footage(levels, opening_end - start, card_start - start):
                logger.info("Fallback window: chapter %.1f-%.1fs between title cards", opening, card_start)
                return opening, card_start
            break
        return plain
    if speech_share(load_cached_transcript_data(Path(video_path)), start, end) >= SPEECH_SHARE_MAX:
        return plain
    action = action_window(levels, 1.0 / _FPS, plain[1] - plain[0])
    if action is None:
        return plain
    window = (start + action[0], min(end, start + action[1]))
    if window != plain:
        logger.info("Fallback window: action %.1f-%.1fs", window[0], window[1])
    return window


def fallback_span(
    media_path: Path,
    duration: Optional[float],
    target_seconds: float,
    transcript_data: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[float, float]]:
    """The stretch of the source to make the fallback clip from, chosen before it is fetched; None for its opening.

    A video without speech is searched for sustained action (``action_window.locate_action_span``), with the
    picture when ``media_path`` has one and by its sound otherwise. A video that opens on chapters keeps its
    opening, where ``fallback_window`` finds the first of them.
    """
    media_path = Path(media_path)
    if not duration or duration <= SCAN_SECONDS + 1.0:
        return None
    if speech_share(transcript_data, 0.0, float(duration)) >= SPEECH_SHARE_MAX:
        return None
    try:
        frames = grey_frames(media_path, 0.0, SCAN_SECONDS)
    except Exception:
        frames = np.zeros((0, _SIZE[1], _SIZE[0]), dtype=np.uint8)  # the sound alone, or unreadable
    if len(frames) and _chapter_cards(_title_cards(frames, 0.0), motion_levels(frames), 0.0, SCAN_SECONDS):
        logger.info("Fallback span: the video opens on chapters; keeping its opening")
        return None
    return locate_action_span(media_path, duration, SCAN_SECONDS, target_seconds, transcript_data)

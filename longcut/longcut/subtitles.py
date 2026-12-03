"""Classic 16:9 subtitles: one or two lines at the bottom, as SRT and as ASS for burning in."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .timeline import Segment
from .units import SENTENCE_END_RE, Word, join_words

MAX_LINE_CHARS = 42
MAX_LINE_CHARS_NO_SPACE = 20
MAX_CUE_SECONDS = 6.0
PAUSE_SPLIT_SECONDS = 0.7
MIN_CUE_SECONDS = 0.8


@dataclass(frozen=True)
class Cue:
    start: float  # output seconds
    end: float
    lines: tuple[str, ...]
    card: bool = False  # a title card's text: in the .srt, never burned in (the card already shows it)


def _balance(words: Sequence[Word], no_space: bool, limit: int) -> tuple[str, ...]:
    text = join_words(words, no_space)
    if len(text) <= limit or len(words) < 2:
        return (text,)
    best, best_score = 1, None
    for split in range(1, len(words)):
        top, bottom = join_words(words[:split], no_space), join_words(words[split:], no_space)
        score = max(len(top), len(bottom)) + (0 if len(bottom) >= len(top) else 2)
        if best_score is None or score < best_score:
            best, best_score = split, score
    return (join_words(words[:best], no_space), join_words(words[best:], no_space))


def build_cues(words: Sequence[Word], segments: Sequence[Segment], no_space: bool = False) -> list[Cue]:
    limit = MAX_LINE_CHARS_NO_SPACE if no_space else MAX_LINE_CHARS
    cues: list[Cue] = []
    for segment in segments:
        if segment.card is not None:
            cues.append(Cue(start=segment.offset + 0.2, end=segment.offset + segment.duration - 0.2,
                            lines=(segment.card,), card=True))
            continue
        inside = [w for w in words if w.start >= segment.start - 0.05 and w.end <= segment.end + 0.05]
        group: list[Word] = []

        def flush() -> None:
            if not group:
                return
            start = segment.offset + max(0.0, group[0].start - segment.start)
            end = segment.offset + min(segment.duration, group[-1].end - segment.start)
            cues.append(Cue(start=start, end=max(end, start + 0.3), lines=_balance(group, no_space, limit)))
            group.clear()

        for index, word in enumerate(inside):
            if group:
                candidate = join_words([*group, word], no_space)
                too_long = len(candidate) > 2 * limit
                too_slow = word.end - group[0].start > MAX_CUE_SECONDS
                paused = word.start - group[-1].end >= PAUSE_SPLIT_SECONDS
                if too_long or too_slow or paused:
                    flush()
            group.append(word)
            if SENTENCE_END_RE.search(word.text) and len(join_words(group, no_space)) >= limit // 2:
                flush()
        flush()
    # Short cues stay up a little longer, never over the next one.
    stretched: list[Cue] = []
    for index, cue in enumerate(cues):
        next_start = cues[index + 1].start if index + 1 < len(cues) else cue.end + MIN_CUE_SECONDS
        end = min(max(cue.end, cue.start + MIN_CUE_SECONDS), next_start - 0.04)
        stretched.append(Cue(start=cue.start, end=max(end, cue.start + 0.2), lines=cue.lines, card=cue.card))
    return stretched


def _srt_time(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def to_srt(cues: Sequence[Cue]) -> str:
    blocks = [
        f"{number}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n" + "\n".join(cue.lines)
        for number, cue in enumerate(cues, 1)
    ]
    return "\n\n".join(blocks) + "\n"


def _ass_time(seconds: float) -> str:
    centis = max(0, int(round(seconds * 100)))
    hours, rest = divmod(centis, 360_000)
    minutes, rest = divmod(rest, 6000)
    secs, centis = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def to_ass(cues: Sequence[Cue], width: int, height: int, font: str = "Noto Sans") -> str:
    font_size = round(height * 0.05)
    outline = max(2, round(height / 360))
    margin_v = round(height * 0.06)
    margin_h = round(width * 0.08)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},1,2,{margin_h},{margin_h},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [
        f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},Default,,0,0,0,,"
        + "\\N".join(_ass_escape(line) for line in cue.lines)
        for cue in cues
        if not cue.card
    ]
    return header + "\n".join(events) + "\n"

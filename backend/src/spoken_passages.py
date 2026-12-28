"""Where the speech in a transcript is.

The highlight analysis reads words, not pictures. A stretch where people talk
continuously is fully described by its transcript lines. A stretch with a few
words spread over long silences is not: most of a clip cut there is picture or
sound the analysis never saw, so its words cannot tell whether the clip works.

This module measures that, in any language, and reports:

- sustained passages: runs of continuous speech long enough to hold a clip;
- the share of a span that speech carries, for a candidate clip.

Word timings give the exact reading. Without them the analysis transcript's own
line labels and word counts give an estimate. Nothing here judges what is said;
that stays with the model.
"""

from dataclasses import dataclass
from statistics import quantiles
from typing import Any, List, Mapping, Optional, Sequence

from .workflows.language import is_no_space

# Between two words, a pause this long is silence a viewer sits through rather than a breath.
WORD_SILENCE_SECONDS = 1.5
# Line labels are whole seconds: a gap between two lines is only known to within a second.
LINE_SILENCE_SECONDS = 2.0
# A silence this long ends a passage: the talking has stopped.
PASSAGE_BREAK_SECONDS = 3.0
# A candidate is carried by speech when at least this much of it is not silence. On talk,
# interview, gameplay and vlog transcripts, spans that people talk through sit well above this
# value and spans cut around scattered lines well below it.
CARRIED_SPEECH_SHARE = 0.6

# Line-label estimate only. A speaking pace is read off lines long enough for the whole-second
# labels not to matter.
RATE_SAMPLE_MIN_SECONDS = 3
RATE_SAMPLE_MIN_UNITS = 5
RATE_MIN_SAMPLES = 6
# People slow down and pause for effect. A line counts as spoken throughout until it runs slower
# than this share of the transcript's own fluent pace; past that the rest of it is silence.
SLOW_SPEECH_ALLOWANCE = 0.6
MIN_COUNTED_LINE_SILENCE_SECONDS = 1.0
# Fewer timed words than this say nothing about where the speech is.
MIN_TIMED_WORDS = 20


@dataclass(frozen=True)
class SpokenSpan:
    """One stretch of speech: a word, or a transcript line with the silence estimated inside it."""

    start: float
    end: float
    silence: float = 0.0


@dataclass(frozen=True)
class Passage:
    start: float
    end: float

    @property
    def seconds(self) -> float:
        return self.end - self.start


class SpeechMap:
    """Speech and silence along one transcript."""

    def __init__(self, spans: Sequence[SpokenSpan], min_silence: float):
        self.spans = tuple(sorted(spans, key=lambda span: (span.start, span.end)))
        # The shortest gap between two spans that counts as silence.
        self.min_silence = min_silence

    def silence_seconds(self, start: float, end: float) -> float:
        """Seconds between ``start`` and ``end`` in which nobody speaks."""
        if end <= start:
            return 0.0
        silence = 0.0
        cursor = start
        for span in self.spans:
            if span.end <= start:
                continue
            if span.start >= end:
                break
            span_start, span_end = max(span.start, start), min(span.end, end)
            if span_start - cursor >= self.min_silence:
                silence += span_start - cursor
            length = span.end - span.start
            if span.silence and length > 0:
                silence += span.silence * (span_end - span_start) / length
            cursor = max(cursor, span_end)
        if end - cursor >= self.min_silence:
            silence += end - cursor
        return min(end - start, silence)

    def speech_share(self, start: float, end: float) -> float:
        """Share of the span that speech carries (1.0 = people talk all the way through)."""
        if end <= start:
            return 0.0
        return 1.0 - self.silence_seconds(start, end) / (end - start)

    def carried_by_speech(self, start: float, end: float) -> bool:
        return self.speech_share(start, end) >= CARRIED_SPEECH_SHARE

    def sustained_passages(self, minimum_seconds: float) -> List[Passage]:
        """Runs of continuous speech at least ``minimum_seconds`` long, in time order."""
        passages: List[Passage] = []
        run_start: Optional[float] = None
        run_end = 0.0

        def close() -> None:
            nonlocal run_start
            if run_start is not None and run_end - run_start >= minimum_seconds:
                passages.append(Passage(run_start, run_end))
            run_start = None

        for span in self.spans:
            if span.silence >= PASSAGE_BREAK_SECONDS:
                close()
                continue
            if run_start is not None and span.start - run_end >= PASSAGE_BREAK_SECONDS:
                close()
            if run_start is None:
                run_start = span.start
            run_end = max(run_end, span.end)
        close()
        return passages

    def sustained_share(self, minimum_seconds: float) -> float:
        """Share of the transcript's length that lies inside sustained passages."""
        if not self.spans:
            return 0.0
        total = max(span.end for span in self.spans) - self.spans[0].start
        if total <= 0:
            return 0.0
        return sum(passage.seconds for passage in self.sustained_passages(minimum_seconds)) / total


def _speech_units(text: str, no_space: bool) -> int:
    """Words, or characters for scripts written without spaces."""
    if no_space:
        return sum(1 for char in text if char.isalnum())
    return sum(1 for token in text.split() if any(char.isalnum() for char in token))


def _map_from_words(words: Sequence[Mapping[str, Any]]) -> Optional[SpeechMap]:
    spans: List[SpokenSpan] = []
    for word in words:
        try:
            start, end = float(word["start"]) / 1000.0, float(word["end"]) / 1000.0
        except (KeyError, TypeError, ValueError):
            continue
        if end >= start >= 0:
            spans.append(SpokenSpan(start, end))
    if len(spans) < MIN_TIMED_WORDS:
        return None
    return SpeechMap(spans, WORD_SILENCE_SECONDS)


def _map_from_lines(transcript_lines: Sequence[Mapping[str, Any]]) -> Optional[SpeechMap]:
    sample = " ".join(str(line.get("text") or "") for line in transcript_lines[:200])
    no_space = is_no_space(None, sample)
    counted = []
    for line in transcript_lines:
        start, end = int(line["start_seconds"]), int(line["end_seconds"])
        units = _speech_units(str(line.get("text") or ""), no_space)
        if units > 0 and end >= start:
            counted.append((start, end, units))
    rates = [
        units / (end - start)
        for start, end, units in counted
        if end - start >= RATE_SAMPLE_MIN_SECONDS and units >= RATE_SAMPLE_MIN_UNITS
    ]
    if len(rates) < RATE_MIN_SAMPLES:
        return None
    # The upper quartile is how these speakers sound when they are simply talking: lines stretched
    # by silences sit far below it and never pull it down.
    slowest_spoken_rate = quantiles(rates, n=4)[2] * SLOW_SPEECH_ALLOWANCE
    if slowest_spoken_rate <= 0:
        return None
    spans = []
    for start, end, units in counted:
        silence = (end - start) - units / slowest_spoken_rate
        spans.append(SpokenSpan(start, end, silence if silence >= MIN_COUNTED_LINE_SILENCE_SECONDS else 0.0))
    return SpeechMap(spans, LINE_SILENCE_SECONDS)


def build_speech_map(
    transcript_lines: Sequence[Mapping[str, Any]],
    words: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Optional[SpeechMap]:
    """Measure speech along a transcript.

    ``words`` are timed words in milliseconds (``start``, ``end``) on the same timeline as the
    lines. Without them the parsed analysis lines (``start_seconds``, ``end_seconds``, ``text``)
    are read instead. Returns None when there is too little to measure.
    """
    if words:
        word_map = _map_from_words(words)
        if word_map is not None:
            return word_map
    return _map_from_lines(transcript_lines)

"""The transcript lines the analysis reads end where sentences end.

The model picks a clip by line, so every line that stops inside a sentence offers it a cut inside that
sentence. A long speaker turn used to be cut every 24 words wherever the count ran out.

Synthetic transcripts only.
"""

import re
from types import SimpleNamespace

import pytest

from src.media.common import (
    ANALYSIS_LONG_UTTERANCE_MAX_DURATION_MS,
    ANALYSIS_LONG_UTTERANCE_MAX_WORDS,
)
from src.media.transcription import (
    ANALYSIS_LINE_SENTENCE_OVERRUN_WORDS,
    _format_words_for_analysis,
    format_transcript_for_analysis,
)

LONG_TURN = {
    "max_words_per_segment": ANALYSIS_LONG_UTTERANCE_MAX_WORDS,
    "max_duration_ms": ANALYSIS_LONG_UTTERANCE_MAX_DURATION_MS,
}
LINE = re.compile(r"^\[(\d+:\d{2}) - (\d+:\d{2})\] (?:Speaker (\w+): )?(.*)$")


def _words(spec, word_ms=300, gap_ms=50):
    """Word objects for [(word count, {position: suffix} or None, silence after in ms), ...]."""
    words, cursor = [], 0
    for number, (count, marks, pause_ms) in enumerate(spec, start=1):
        for position in range(1, count + 1):
            suffix = (marks or {}).get(position, "." if position == count else "")
            if isinstance(suffix, int):          # a silence after this word, in ms
                extra, suffix = suffix, ""
            else:
                extra = 0
            words.append(SimpleNamespace(text=f"s{number}w{position}{suffix}", start=cursor, end=cursor + word_ms))
            cursor += word_ms + gap_ms + extra
        cursor += pause_ms
    return words


def _texts(lines):
    return [LINE.match(line).group(4) for line in lines]


def test_a_line_runs_on_to_the_end_of_its_sentence():
    # Five words, then a 25-word sentence: the old limit cut the line 19 words into it.
    words = _words([(5, None, 0), (25, None, 0), (10, None, 0)])

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    assert [text.split()[-1] for text in texts] == ["s2w25.", "s3w10."]
    assert [text.split()[0] for text in texts] == ["s1w1", "s3w1"]


def test_every_line_of_ordinary_speech_ends_a_sentence_and_no_word_is_lost():
    lengths = [9, 31, 4, 17, 22, 6, 12, 28, 15, 3, 19, 26, 11, 8, 35, 14]
    words = _words([(count, None, 0) for count in lengths])

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    assert all(text.endswith(".") for text in texts)
    assert " ".join(texts).split() == [word.text for word in words]
    assert max(len(text.split()) for text in texts) <= ANALYSIS_LONG_UTTERANCE_MAX_WORDS + ANALYSIS_LINE_SENTENCE_OVERRUN_WORDS


def test_a_run_on_sentence_is_cut_at_its_latest_comma():
    # Seventy words without a full stop: the line may not grow for ever, so it ends on a clause.
    words = _words([(70, {12: ",", 31: ","}, 0), (10, None, 0)])

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    assert texts[0].split()[-1] == "s1w31,"
    assert texts[1].split()[0] == "s1w32"
    assert " ".join(texts).split() == [word.text for word in words]


def test_a_run_on_sentence_without_commas_is_cut_at_its_longest_pause():
    words = _words([(70, {14: 400, 27: 900}, 0), (10, None, 0)])

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    assert texts[0].split()[-1] == "s1w27"
    assert texts[1].split()[0] == "s1w28"


def test_a_run_on_sentence_with_no_clause_to_cut_at_is_cut_at_the_limit():
    words = _words([(70, None, 0)])

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    limit = ANALYSIS_LONG_UTTERANCE_MAX_WORDS + ANALYSIS_LINE_SENTENCE_OVERRUN_WORDS
    assert len(texts[0].split()) == limit
    assert " ".join(texts).split() == [word.text for word in words]


def test_slow_speech_runs_on_to_the_sentence_end_within_half_the_duration_again():
    # Two seconds a word: 20s is reached after ten words, the sentence ends after thirteen.
    words = _words([(13, None, 0), (9, None, 0)], word_ms=1800, gap_ms=200)

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    assert texts[0].split()[-1] == "s1w13."


def test_a_transcript_without_speaker_turns_gets_sentence_lines_too():
    # Without utterances the lines used to be eight words each, whatever the sentences were.
    words = _words([(11, None, 0), (14, None, 0), (9, None, 0)])

    texts = _texts(_format_words_for_analysis(words))

    assert [text.split()[-1] for text in texts] == ["s1w11.", "s2w14.", "s3w9."]


def test_a_transcript_given_as_words_alone_is_formatted_like_one_long_turn():
    words = _words([(5, None, 0), (30, None, 0), (12, None, 0)])

    lines = format_transcript_for_analysis(SimpleNamespace(utterances=[], words=words))

    assert [text.split()[-1] for text in _texts(lines)] == ["s2w30.", "s3w12."]


def test_a_full_stop_inside_a_closing_quote_ends_the_line():
    words = _words([(9, {9: '."'}, 0), (9, {9: "?”"}, 0), (9, None, 0)])

    texts = _texts(_format_words_for_analysis(words))

    assert [text.split()[-1] for text in texts] == ['s1w9."', "s2w9?”", "s3w9."]


@pytest.mark.parametrize("mark", ["।", "۔", "؟", "։", "。", "。」", "？」", "!）"])
def test_a_sentence_end_of_any_script_ends_the_line(mark):
    # Hindi and Bengali close a sentence with a danda, Urdu and Arabic with their own marks, Japanese
    # inside a closing bracket. Read as no sentence end, every line ran to the limit and stopped mid-sentence.
    words = _words([(14, {14: mark}, 0)] * 6)

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    assert [text.split()[-1] for text in texts] == [f"s{number}w14{mark}" for number in range(1, 7)]


@pytest.mark.parametrize("comma", ["，", "、", "،"])
def test_a_run_on_sentence_is_cut_at_a_comma_of_any_script(comma):
    words = _words([(90, {position: comma for position in range(9, 90, 9)}, 0)])

    texts = _texts(_format_words_for_analysis(words, None, **LONG_TURN))

    assert all(text.endswith(comma) for text in texts[:-1])
    assert " ".join(texts).split() == [word.text for word in words]


def test_a_long_speaker_turn_is_formatted_into_sentence_lines_with_its_speaker():
    words = _words([(5, None, 0), (25, None, 0), (30, None, 0), (28, None, 0)])
    turn = SimpleNamespace(
        text=" ".join(word.text for word in words), start=words[0].start, end=words[-1].end, speaker="A", words=words)

    lines = format_transcript_for_analysis(SimpleNamespace(utterances=[turn], words=words))

    matches = [LINE.match(line) for line in lines]
    assert all(match and match.group(3) == "A" for match in matches)
    assert all(match.group(4).endswith(".") for match in matches)
    # Labels stay whole seconds, in order, as the analysis expects.
    assert lines[0].startswith("[00:00 - ")

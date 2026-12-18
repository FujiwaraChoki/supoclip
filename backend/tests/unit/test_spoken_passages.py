"""Where the speech in a transcript is: sustained passages and how much of a span speech carries."""

from src import ai
from src.spoken_passages import build_speech_map

TALK = "This sentence about the garden project runs at an ordinary speaking pace today."


def _label(seconds: int) -> str:
    minutes, secs = divmod(seconds, 60)
    return f"{minutes:02d}:{secs:02d}"


def _talk(start: int, end: int, text: str = TALK, step: int = 5) -> list[str]:
    """People talking without a break: one full sentence every ``step`` seconds."""
    return [f"[{_label(at)} - {_label(at + step)}] Speaker A: {text}" for at in range(start, end, step)]


def _scattered(start: int, end: int, every: int = 10) -> list[str]:
    """A few words now and then, with long silences between them."""
    return [f"[{_label(at)} - {_label(at + 2)}] Speaker B: Whoa, look there!" for at in range(start, end, every)]


def _lines(*parts: list[str]) -> list[dict]:
    return ai._parse_transcript_lines("\n".join(line for part in parts for line in part))


def _words(start: float, end: float, every: float = 0.4) -> list[dict]:
    """Timed words in milliseconds, one every ``every`` seconds."""
    words = []
    at = start
    while at < end:
        words.append({"start": round(at * 1000), "end": round((at + 0.3) * 1000), "text": "word"})
        at += every
    return words


def test_line_labels_find_the_sustained_passages_of_a_partly_spoken_source():
    speech = build_speech_map(_lines(_talk(0, 120), _scattered(128, 290), _talk(300, 420)))

    passages = [(passage.start, passage.end) for passage in speech.sustained_passages(15)]

    assert passages == [(0, 120), (300, 420)]
    assert round(speech.sustained_share(15), 2) == 0.57


def test_a_span_of_scattered_lines_is_not_carried_by_speech():
    speech = build_speech_map(_lines(_talk(0, 120), _scattered(128, 290), _talk(300, 420)))

    # Four two-second lines in 32 seconds: three quarters of it is silence.
    assert speech.speech_share(128, 160) == 0.25
    assert not speech.carried_by_speech(128, 160)
    assert speech.speech_share(30, 60) == 1.0
    assert speech.carried_by_speech(30, 60)


def test_a_long_line_with_few_words_counts_as_mostly_silence():
    # Automatic transcripts join words around a silence into one long line.
    stretched = ["[02:00 - 02:40] Speaker B: Okay. Wait. Oh no."]
    speech = build_speech_map(_lines(_talk(0, 120), stretched, _talk(160, 240)))

    assert speech.speech_share(120, 160) < 0.2
    assert [(p.start, p.end) for p in speech.sustained_passages(15)] == [(0, 120), (160, 240)]


def test_a_pause_for_effect_does_not_break_a_passage_or_a_clip():
    # A two-second beat before the answer is part of how people talk.
    lines = _lines(_talk(0, 30), _talk(32, 62))
    speech = build_speech_map(lines)

    assert [(p.start, p.end) for p in speech.sustained_passages(15)] == [(0, 62)]
    assert speech.carried_by_speech(20, 45)


def test_a_slow_speaker_is_not_mistaken_for_silence():
    # Everyone in this transcript talks slowly, so slow is its ordinary pace.
    slow = "Each word comes out with care."
    speech = build_speech_map(_lines(_talk(0, 300, text=slow)))

    assert speech.sustained_share(15) == 1.0
    assert speech.speech_share(40, 70) == 1.0


def test_scripts_without_spaces_are_measured_by_character():
    sentence = "これはにわのけいかくについてのふつうのはやさのぶんです。"
    speech = build_speech_map(_lines(
        _talk(0, 120, text=sentence),
        [f"[{_label(at)} - {_label(at + 2)}] Speaker B: わあ。" for at in range(128, 290, 10)],
        _talk(300, 420, text=sentence),
    ))

    assert [(p.start, p.end) for p in speech.sustained_passages(15)] == [(0, 120), (300, 420)]
    assert not speech.carried_by_speech(128, 160)


def test_word_timings_give_the_exact_reading():
    # Words every 0.4 s, except a 20 s stretch with one word every 5 s.
    words = _words(0, 60) + _words(60, 80, every=5.0) + _words(80, 140)
    speech = build_speech_map([], words)

    passages = [(round(p.start), round(p.end)) for p in speech.sustained_passages(15)]
    assert passages == [(0, 60), (80, 140)]
    assert speech.speech_share(10, 40) == 1.0
    assert speech.speech_share(60, 80) < 0.2
    assert not speech.carried_by_speech(55, 85)


def test_word_timings_ignore_the_breath_between_sentences():
    words = _words(0, 20) + _words(21.2, 40)  # a 1.2 s pause
    speech = build_speech_map([], words)

    assert speech.silence_seconds(0, 40) == 0.0


def test_unusable_word_timings_fall_back_to_the_line_labels():
    lines = _lines(_talk(0, 120), _scattered(128, 290), _talk(300, 420))

    speech = build_speech_map(lines, [{"text": "no times"}] * 50)

    assert [(p.start, p.end) for p in speech.sustained_passages(15)] == [(0, 120), (300, 420)]


def test_too_little_speech_to_measure_gives_no_map():
    assert build_speech_map(_lines(_talk(0, 20))) is None
    assert build_speech_map([]) is None

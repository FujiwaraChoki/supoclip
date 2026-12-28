"""Where a word really ends, by the sound (``media/word_gap.py``)."""

from __future__ import annotations

import numpy as np
import pytest

from src.media import word_gap

HOP = 0.005


def sound(*parts):
    """dB levels from ``(seconds, level)`` stretches."""
    return np.concatenate([np.full(round(seconds / HOP), float(level)) for seconds, level in parts])


def test_a_word_that_goes_on_past_its_time_is_followed_to_its_end():
    # The transcript ends "dinner" and starts "and" at 1.0; it is said until 1.2, and "and" comes at 1.35.
    over, begins = word_gap.gap(sound((0.3, -50), (0.9, -12), (0.15, -50), (0.8, -14)), HOP, 1.0, 1.0)
    assert over == pytest.approx(1.2, abs=0.02) and begins == pytest.approx(1.35, abs=0.02)


def test_the_end_of_a_word_after_a_stop_belongs_to_it():
    # "max": silence before the "ks", then a real pause.
    levels = sound((1.0, -12), (0.08, -50), (0.12, -22), (0.3, -52), (0.6, -14))
    over, begins = word_gap.gap(levels, HOP, 1.0, 1.02, stopped=True)
    assert over == pytest.approx(1.2, abs=0.02) and begins == pytest.approx(1.5, abs=0.02)
    assert word_gap.gap(levels, HOP, 1.0, 1.02)[0] == pytest.approx(1.0, abs=0.02)      # after a vowel it is another word


def test_two_words_in_one_breath_part_at_the_dip():
    over, begins = word_gap.gap(sound((0.5, -50), (0.5, -10), (0.03, -24), (0.6, -11), (0.4, -50)), HOP, 1.0, 1.02)
    assert over == begins == pytest.approx(1.015, abs=0.02)


def test_the_last_syllable_before_a_silence_belongs_to_the_word():
    levels = sound((0.4, -50), (0.6, -10), (0.03, -24), (0.15, -11), (0.5, -50), (0.4, -10))
    over, begins = word_gap.gap(levels, HOP, 1.0, 1.01, until=1.8)
    assert over == pytest.approx(1.18, abs=0.02) and begins == pytest.approx(1.68, abs=0.02)
    assert word_gap.gap(levels, HOP, 1.0, 1.01, until=1.2)[0] == pytest.approx(1.015, abs=0.02)      # a short word of its own


def test_the_last_syllable_is_kept_where_the_recording_is_cleaned_to_nothing():
    # "promo-ting": the quiet of the room after it is far above the digital silence that follows.
    levels = sound((0.4, -75), (0.6, -20), (0.05, -44), (0.21, -22), (0.2, -47), (0.2, -75), (0.6, -20))
    over, begins = word_gap.gap(levels, HOP, 1.05, 1.05, until=1.9)
    assert over == pytest.approx(1.26, abs=0.02) and begins == pytest.approx(1.66, abs=0.02)


def test_nothing_is_heard_under_music_or_in_speech_without_a_gap():
    assert word_gap.gap(sound((2.0, -20)), HOP, 1.0, 1.0) is None
    assert word_gap.gap(sound((0.4, -50), (2.0, -12)), HOP, 1.0, 1.0) is None


def test_a_real_pause_keeps_the_time_of_the_next_word(monkeypatch, tmp_path):
    from src.media import edge_listen

    # A door slams in the pause.
    monkeypatch.setattr(edge_listen, "_levels_around", lambda path, a, b: (sound((1.1, -12), (0.4, -50), (0.2, -8), (0.8, -50), (0.5, -12)), 0.0))
    over, begins = word_gap.between(tmp_path / "v.mp4", {"text": "home", "end": 1.0}, {"start": 2.5})
    assert over == pytest.approx(1.1, abs=0.03) and begins == 2.5


def test_a_number_begins_where_it_is_said_and_not_where_its_last_syllables_are(monkeypatch, tmp_path):
    from src.media import edge_listen

    # "two hundred thirty-eight" is said from 1.8 to 2.9; the transcript gives "238" the time from 2.5 on.
    monkeypatch.setattr(edge_listen, "_levels_around",
                        lambda path, a, b: (sound((1.0, -12), (0.8, -50), (1.1, -12), (0.6, -50))[round(max(0, a - 0.6) / HOP):], max(0, a - 0.6)))
    _, begins = word_gap.between(tmp_path / "v.mp4", {"text": "count", "end": 1.0}, {"text": "238", "start": 2.5, "end": 2.9})
    assert begins == pytest.approx(1.8, abs=0.04)
    _, begins = word_gap.between(tmp_path / "v.mp4", {"text": "count", "end": 1.0}, {"text": "eight", "start": 2.5, "end": 2.9})
    assert begins == 2.5


def test_a_word_that_runs_into_the_next_one_is_left_at_the_dip_behind_its_time():
    # "usually when": the transcript parts them at 1.0, and "-lly" is said until 1.26. No pause anywhere.
    levels = sound((0.4, -50), (0.86, -14), (0.03, -29), (0.6, -15), (0.3, -50))
    assert word_gap.gap(levels, HOP, 1.0, 1.0) is None
    assert word_gap.run_on(levels, HOP, 1.0) == pytest.approx(1.275, abs=0.02)
    assert word_gap.run_on(sound((0.4, -50), (0.86, -14), (0.03, -19), (0.6, -15)), HOP, 1.0) is None     # not a dip


def test_no_dip_is_looked_for_far_behind_the_time():
    assert word_gap.run_on(sound((0.4, -50), (1.1, -14), (0.03, -29), (0.6, -15)), HOP, 1.0) is None


def _said(tmp_path, after):
    """A voice of half a second, a silence, ``after`` (seconds of noise or a voice), a silence, a voice."""
    import wave

    rate, rng = 16000, np.random.default_rng(1)

    def voice(seconds):
        t = np.arange(int(seconds * rate)) / rate
        return 0.3 * np.sin(2 * np.pi * 220 * t) + 0.1 * np.sin(2 * np.pi * 440 * t)

    def hiss(seconds):
        return np.diff(rng.normal(0, 0.06, int(seconds * rate) + 1))

    kind, seconds = after
    parts = [voice(1.0), np.zeros(1600), (voice if kind == "voice" else hiss)(seconds), np.zeros(1920), voice(0.9)]
    path = tmp_path / f"{kind}.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(rate)
        out.writeframes((np.concatenate(parts) * 32767).astype("<i2").tobytes())
    return path


def test_a_short_next_word_is_not_the_end_of_the_word_before(tmp_path):
    """"The end of the week. So": the k has its silence, and "so" is as short as a burst."""
    word, following = {"text": "week.", "start": 0.6, "end": 1.0}, {"text": "So", "start": 1.04, "end": 1.2}
    over, _ = word_gap.between(_said(tmp_path, ("hiss", 0.1)), word, following)
    assert over > 1.15
    over, begins = word_gap.between(_said(tmp_path, ("voice", 0.1)), word, following)
    assert over < 1.05 and begins < 1.12


def test_the_next_word_can_have_begun_before_its_time():
    """"...the assembly. And": the "And" is timed at its middle, and the pause is before both times."""
    over, begins = word_gap.gap(sound((0.3, -50), (0.42, -12), (0.2, -50), (1.2, -14)), HOP, 1.0, 1.02)
    assert over == pytest.approx(0.72, abs=0.02) and begins == pytest.approx(0.92, abs=0.02)
    found = word_gap.gap(sound((0.3, -50), (0.57, -12), (0.05, -50), (1.2, -14)), HOP, 1.0, 1.02)       # a stop inside a word is short
    assert found is None or found[0] > 0.95

"""A short from a video without speech (``media/silent.py``)."""

from __future__ import annotations

import numpy as np
from pathlib import Path

import pytest

from src.media import sentence_bounds, silent

TIMES = [float(t) for t in range(5, 600, 10)]


def test_pieces_stay_in_the_video_and_play_nothing_twice():
    chosen = {"pieces": [{"frame": 60, "seconds": 3}, {"frame": 1, "seconds": 99}, {"frame": 1, "seconds": 2}, {"frame": 900, "seconds": 2}, {"frame": 20, "seconds": 0.1}]}
    pieces = silent.pieces_of(chosen, TIMES, 596.0, 45.0)
    assert pieces[0] == (594.8, 596.0) and pieces[1] == (4.8, pytest.approx(11.8))
    assert len(pieces) == 3 and pieces[2][1] - pieces[2][0] == pytest.approx(silent.PIECE[0])


def test_too_much_plays_shorter_and_keeps_its_end():
    pieces = silent.pieces_of({"pieces": [{"frame": n, "seconds": 7} for n in range(1, 13)]}, TIMES, 600.0, 45.0)
    assert sum(b - a for a, b in pieces) <= 45.001 and pieces[-1][0] == pytest.approx(TIMES[11] - 0.2)


def test_a_clip_with_speech_or_without_the_model_stays_as_it_was(monkeypatch):
    fallback = {"hook_type": "fallback", "text": ""}
    monkeypatch.setattr(silent, "model_key", lambda: "k")
    monkeypatch.setattr(silent.fx_env, "story_enabled", lambda: True)
    assert silent.wanted(fallback) and silent.wanted({**fallback, "text": "This next one is by a friend."}) and not silent.wanted({**fallback, "text": "word " * 60}) and not silent.wanted({"hook_type": "story"})
    monkeypatch.setattr(silent, "model_key", lambda: "")
    assert not silent.wanted(fallback)


def test_a_failed_look_costs_nothing_but_itself(monkeypatch, tmp_path):
    monkeypatch.setattr(silent, "cut", lambda *a: 1 / 0)
    assert silent.tell(tmp_path / "v.mp4", {}, "", 60.0) is None


def test_a_song_plays_in_one_go_and_ends_between_two_lines(monkeypatch, tmp_path):
    from src.media import sentence_bounds

    # Loud, but for a breath every five seconds.
    hop = sentence_bounds.QUIET_HOP_SECONDS
    monkeypatch.setattr(sentence_bounds, "_audio_levels", lambda path, start, end: np.array(
        [-40.0 if (start + i * hop) % 5 < 0.2 else -15.0 for i in range(int((end - start) / hop))]))
    asked = {"performed": True, "pieces": [{"frame": 3, "seconds": 90}, {"frame": 9, "seconds": 5}]}
    passage = silent.passage_of(asked, TIMES, 600.0, 45.0)
    assert passage == (25.0, 25.0 + silent.PASSAGE[1])
    start, end = silent.in_a_breath(tmp_path / "v.mp4", passage, 600.0, 45.0)
    assert start % 5 < 0.25 and end % 5 < 0.25 and end - start == pytest.approx(40, abs=0.3)
    assert silent.passage_of({"pieces": [{"frame": 60, "seconds": 20}]}, TIMES, 600.0, 45.0) == (580.0, 600.0)


def test_loudness_is_told_in_steps(monkeypatch, tmp_path):
    from src.media import sentence_bounds

    monkeypatch.setattr(sentence_bounds, "_audio_levels", lambda path, start, end: np.where(np.arange(int(end / 0.005)) < 4000, -35.0, -12.0))
    assert silent.loudness(tmp_path / "v.mp4", [5.0, 30.0], 40.0) == [2, 10]
    monkeypatch.setattr(sentence_bounds, "_audio_levels", lambda path, start, end: None)
    assert silent.loudness(tmp_path / "v.mp4", [5.0], 40.0) == [None]


def test_a_short_a_stranger_finds_dull_is_made_once_more(monkeypatch, tmp_path):
    from src.media import critic, recording

    monkeypatch.setattr("src.media.ffmpeg.ffprobe_duration", lambda path: 100.0)
    monkeypatch.setattr("src.youtube_source.load_time_map", lambda path: None)
    monkeypatch.setattr(recording, "_grab", lambda path, t: b"jpeg")
    monkeypatch.setattr(silent, "loudness", lambda path, times, duration: [None] * len(times))
    monkeypatch.setattr(silent, "model_key", lambda: "key")
    monkeypatch.setattr(silent, "between_cuts", lambda path, piece: piece)
    monkeypatch.setattr(silent, "closer", lambda path, pieces, seen, headline, title, duration, longest: (list(pieces), headline, 0.0))
    questions, marks = [], [3, 8]

    def ask(system, parts, schema, key, model, **options):
        questions.append(parts)
        first = 1 if len(questions) == 1 else 20
        return {"performed": False, "headline": f"Take {len(questions)}", "stands": 8, "idea": "",
                "pieces": [{"frame": first + 3 * i, "seconds": 5, "seen": "a jump"} for i in range(4)]}

    def watch(path, words, ranges, headline, key, model):
        mark = marks.pop(0)
        return {"about": "", "promise": "", "worst": "Nothing happens.", "unanswered": "", **{m: mark for m in ("hook", "sense", "payoff", "pace", "end", "picture", "overall")}}

    monkeypatch.setattr(silent, "ask", ask)
    monkeypatch.setattr(critic, "watch", watch)
    ranges, headline = silent.cut(tmp_path / "v.mp4", "Jumps", 60.0)
    assert headline == "Take 2" and len(questions) == 2 and "Nothing happens." in questions[1][-1]
    assert ranges.keep_ranges[0][0] > 50


@pytest.fixture
def looked(monkeypatch, tmp_path):
    """A silent video of ten minutes, looked at without a picture."""
    from src.media import ffmpeg, recording

    monkeypatch.setenv("STORY_CUT", "on")
    monkeypatch.setattr(silent, "model_key", lambda: "k")
    monkeypatch.setattr(ffmpeg, "ffprobe_duration", lambda path: 600.0)
    monkeypatch.setattr(recording, "_grab", lambda path, t: b"jpeg")
    monkeypatch.setattr(silent, "loudness", lambda path, times, duration: [None] * len(times))
    return tmp_path / "v.mp4"


def test_a_video_in_which_hardly_anybody_speaks_is_one_to_look_through(looked):
    said = [{"text": "wow"}] * 40
    assert silent.sparse(said, 600.0) and not silent.sparse(said * 10, 600.0)
    assert not silent.sparse([], 60.0) and not silent.sparse([], None)
    # A narrator now and then: 30 words a minute, in ten minutes and in forty.
    assert silent.worth_all_of_it(said, 600.0) and silent.worth_all_of_it([{"text": "max"}] * 300, 600.0)
    assert not silent.worth_all_of_it([{"text": "max"}] * 1200, 2400.0) and not silent.worth_all_of_it([{"text": "max"}] * 900, 600.0)


def test_the_moments_of_a_video_each_get_their_stretch(looked, monkeypatch):
    found = [{"from": 300, "to": 340, "seen": "the wall falls", "stands": 9}, {"from": 100, "to": 102, "seen": "one tips", "stands": 7},
             {"from": 200, "to": 220, "seen": "somebody waits", "stands": 4}, {"from": 50, "to": 40, "seen": "nothing", "stands": 9}]
    monkeypatch.setattr(silent, "ask", lambda *a, **k: {"moments": found, "cost": 0.0})
    first, second = silent.moments(looked, "", 5)
    assert first["seen"] == "the wall falls" and first["range"][0] < 300 and first["range"][1] > 340
    assert second["range"][1] - second["range"][0] >= silent.STRETCH - 0.1 and second["range"][0] < 100 < 102 < second["range"][1]
    assert silent.moments(looked, "", 1) == []
    monkeypatch.setattr(silent, "ask", lambda *a, **k: 1 / 0)
    assert silent.moments(looked, "", 5) == []


def test_a_moment_is_cut_from_its_own_stretch_and_shown_once(looked, monkeypatch):
    from src.media.story_board import Board, LeftOut

    asked = []

    def ask(system, parts, *a, **k):
        asked.append(" ".join(part for part in parts if isinstance(part, str)))
        return {"performed": False, "pieces": [{"frame": n, "seconds": 5, "seen": ""} for n in (1, 10, 20, 30)], "headline": "It falls", "stands": 8, "cost": 0.0}

    monkeypatch.setattr(silent, "ask", ask)
    monkeypatch.setattr(silent, "closer", lambda *a: 1 / 0)
    monkeypatch.setattr(silent, "between_cuts", lambda path, piece: piece)
    marks = dict.fromkeys(("hook", "sense", "payoff", "pace", "end", "picture", "overall"), 8)
    monkeypatch.setattr(silent.critic, "watch", lambda *a, **k: {**marks, "worst": ""})
    segment = {"hook_type": "fallback", "text": "", "source_ranges": [[300.0, 340.0]], silent.MOMENT_KEY: {"seen": "the wall falls", "others": ["one tips"]}}
    board = Board()
    resolved, told = silent.tell(looked, segment, "", 60.0, board, 0)
    assert silent.wanted(segment) and all(299 <= a < b <= 346 for a, b in resolved.keep_ranges) and told["hook_title"] == "It falls"
    assert "the wall falls" in asked[0] and "one tips" in asked[0] and board._marks == {0: 8}
    with pytest.raises(LeftOut):
        silent.tell(looked, segment, "", 60.0, board, 1)


def test_captions_only_for_what_is_said_whole(monkeypatch, tmp_path):
    from src.media import transcription

    said = [("Three,", 10.0), ("two,", 11.0), ("one.", 12.0), ("This", 20.0), ("should", 20.3), ("be", 20.6), ("cool.", 20.9)]
    words = [{"text": text, "start": at * 1000, "end": at * 1000 + 250} for text, at in said]
    monkeypatch.setattr(transcription, "load_cached_transcript_data", lambda path: {"words": words})
    video = tmp_path / "v.mp4"
    assert silent.captioned(video, [(19.0, 22.0)])                        # a whole sentence
    assert not silent.captioned(video, [(11.9, 14.0), (20.55, 25.0)])     # "one" and "be cool"
    assert not silent.captioned(video, [(30.0, 40.0)])                    # nothing at all
    monkeypatch.setattr(transcription, "load_cached_transcript_data", lambda path: None)
    assert not silent.captioned(video, [(19.0, 22.0)])


def test_between_the_sentences_of_a_narrator_there_is_enough_to_see(looked, monkeypatch):
    # A sentence of three seconds every twenty seconds.
    words = [{"text": "max", "start": 1000 * (at + i), "end": 1000 * (at + i) + 900} for at in range(300, 460, 20) for i in range(3)]
    quiet = silent.between_words(words, 300.0, 460.0)
    assert len(quiet) == 8 and quiet[0] == (303.15, 319.75) and quiet[-1][1] == 460.0
    assert silent.narrated(words, 300.0, 460.0) and not silent.narrated(words, 300.0, 360.0)

    def ask(system, parts, *a, **k):
        return {"performed": True, "pieces": [{"frame": n, "seconds": 7, "seen": ""} for n in (1, 14, 28, 42, 70)], "headline": "It is washed", "stands": 8, "cost": 0.0}

    monkeypatch.setattr(silent, "ask", ask)
    monkeypatch.setattr(silent, "closer", lambda *a: 1 / 0)
    monkeypatch.setattr(silent, "between_cuts", lambda path, piece: piece)
    monkeypatch.setattr(silent.critic, "watch", lambda *a, **k: {**dict.fromkeys(("hook", "sense", "payoff", "pace", "end", "picture", "overall"), 8), "worst": ""})
    segment = {"hook_type": "fallback", "text": "", "source_ranges": [[300.0, 460.0]], silent.MOMENT_KEY: {"seen": "a dog", "others": [], "between": [list(part) for part in quiet]}}
    resolved, _ = silent.tell(looked, segment, "", 60.0, None, 0)
    assert len(resolved.keep_ranges) == 5
    for word in words:
        assert not any(a < word["end"] / 1000 and word["start"] / 1000 < b for a, b in resolved.keep_ranges)


def test_a_piece_plays_a_call_whole_or_not_at_all():
    calls = [{"start": 10.0, "end": 10.4}, {"start": 10.5, "end": 11.2}, {"start": 14.0, "end": 14.3}, {"start": 14.4, "end": 17.5}]
    start, end = silent.around_calls((10.3, 14.2), calls, (0.0, 60.0))
    assert start == pytest.approx(10.0 - silent.CALL_AIR) and end == pytest.approx(14.0 - silent.CALL_AIR)
    # The piece before it ends there: then it begins after the call.
    assert silent.around_calls((10.3, 13.0), calls, (10.2, 60.0))[0] == pytest.approx(11.2 + silent.CALL_AIR)
    # Too long a call to reach either end of, and a piece that would be too short, stay as they are.
    assert silent.around_calls((12.0, 15.9), calls, (0.0, 60.0)) == (12.0, 15.9)
    assert silent.around_calls((13.0, 14.5), calls, (0.0, 60.0))[1] in (14.5, pytest.approx(14.0 - silent.CALL_AIR))


def test_a_flash_between_two_pieces_that_go_on_is_no_cut(monkeypatch):
    monkeypatch.setattr(silent, "between_cuts", lambda path, piece: (piece[0] + 0.3, piece[1] - 0.6))
    found = silent._trimmed(Path("v.mp4"), [(10.0, 14.0), (14.02, 17.0), (30.0, 33.0)])
    assert [(round(a, 2), round(b, 2)) for a, b in found] == [(10.3, 14.0), (14.0, 16.4), (30.3, 32.4)]


def test_the_last_piece_plays_on_until_the_work_is_finished(monkeypatch):
    asked = []

    def finishes(path, shown, headline, after, until, key, model):
        asked.append((shown, after, until))
        return found, 0.0

    monkeypatch.setattr(silent.seen_end, "finishes", finishes)
    answer = {"performed": False, "pieces": [{"seen": "a needle"}, {"seen": "the thread is cut"}]}
    pieces, found = [(50.0, 52.0), (10.0, 14.0), (20.0, 25.0)], [(24.95, 27.0)]
    assert silent._finished(Path("v.mp4"), pieces, "", answer, 100.0, 60.0) == [(50.0, 52.0), (10.0, 14.0), (20.0, 27.0)]
    assert asked == [(["a needle", "the thread is cut"], 25.0, 50.0)]          # never into what has played already
    found = [(29.0, 31.0)]
    assert silent._finished(Path("v.mp4"), pieces, "", answer, 100.0, 60.0)[-2:] == [(20.0, 25.0), (29.0, 31.0)]
    assert silent._finished(Path("v.mp4"), pieces, "", {**answer, "performed": True}, 100.0, 60.0) == pieces
    assert silent._finished(Path("v.mp4"), pieces, "", answer, 100.0, 0.5) == pieces and len(asked) == 2


def _sounds(monkeypatch, level):
    """``level(t)`` in dB at every second of the recording."""
    hop = sentence_bounds.QUIET_HOP_SECONDS
    monkeypatch.setattr(sentence_bounds, "_audio_levels", lambda path, start, end: np.array([level(start + i * hop) for i in range(max(1, int((end - start) / hop)))]))


def test_nobody_is_cut_off_in_a_whisper(monkeypatch, tmp_path):
    monkeypatch.setattr(silent, "between_cuts", lambda path, piece: piece)
    _sounds(monkeypatch, lambda t: -70.0 if t > 20.6 else -45.0)
    (first, last) = silent._out_in_a_breath(tmp_path, [(2.0, 6.0), (15.0, 20.0)], 100.0, 40.0)
    assert first == (2.0, 6.0) and last[0] == 15.0 and 20.55 < last[1] < 21.5
    # No room left, and nothing quieter near: it stays.
    assert silent._out_in_a_breath(tmp_path, [(2.0, 6.0), (15.0, 20.0)], 100.0, 9.0)[-1] == (15.0, 20.0)
    _sounds(monkeypatch, lambda t: -20.0 - (t > 20.6) * 2)
    assert silent._out_in_a_breath(tmp_path, [(15.0, 20.0)], 100.0, 40.0) == [(15.0, 20.0)]


def test_whispers_are_hushed_and_an_ordinary_voice_is_not(monkeypatch, tmp_path):
    for loud, usual, expected in ((-38.0, -60.0, True), (-18.0, -30.0, False), (-90.0, -90.0, False)):
        _sounds(monkeypatch, lambda t, loud=loud, usual=usual: loud if t % 5 < 1 else usual)
        assert silent.hushed(tmp_path, [(0.0, 20.0)]) is expected
    monkeypatch.setattr(sentence_bounds, "_audio_levels", lambda path, start, end: None)
    assert silent.hushed(tmp_path, [(0.0, 20.0)]) is False

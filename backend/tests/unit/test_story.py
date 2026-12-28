"""Cutting one moment into a short that stands on its own (``media/story.py``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.media import story
from src.media.transcription import _whole_words

SENTENCES = ["Welcome back to the show.", "Kites crash because their tail is far too short for them.", "I had coffee before.",
             "Make the tail six times as long as the kite itself.", "Then even a storm does not bring it down again.", "Now to something else."]


def spoken(sentences, gap=0.5):
    words, at = [], 10.0
    for sentence in sentences:
        for text in sentence.split():
            words.append({"text": text, "start": round(at, 2), "end": round(at + 0.4, 2)})
            at += 0.4
        at += gap
    return words


@pytest.fixture
def stage(monkeypatch, tmp_path):
    """``stage(words, answers...)`` cuts the moment with those model answers and returns (ranges, headline, questions)."""
    def run(words, *answers, segment=None, cleanup=None, marks=(8,), board=None, index=0):
        questions, left, marked = [], list(answers), list(marks)

        def watch(path, words, ranges, headline, key, model, performed=()):
            mark = marked.pop(0) if len(marked) > 1 else marked[0]
            return {"about": "Kites.", "promise": "Why they crash.", "worst": "It never says why.", "cost": 0.0, "title": run.truer,
                    **{name: mark for name in ("hook", "sense", "payoff", "pace", "end", "picture", "overall")}}

        def ask(system, parts, schema, key, model, **options):
            if schema is story.LAND_SCHEMA:
                return {"point": "", "missing": "nothing", "until": 0, "cost": 0.0}
            if schema is not story.SLIP_SCHEMA:
                questions.append(parts)
            if schema is story.SLIP_SCHEMA:
                return {"cuts": run.slips, "cost": 0.0}
            if schema is story.END_SCHEMA:
                return {"last_words": "", "complete": False, "cost": 0.0} if not left or "play" in left[0] else left.pop(0)
            return {"idea": "", "first_words": "", "last_words": "", "silences": [], "headline": "Kites", "stands": 9, "cost": 0.0, **left.pop(0)}

        def between(data, start, end):
            assert data["words"] is words or data["words"] == words      # a transcript, never a list of words in seconds
            return [w for w in data["words"] if w["end"] > start and w["start"] < end]

        monkeypatch.setattr(story, "ask", ask)
        monkeypatch.setattr(story.misheard, "correct", lambda *a, **k: (False, 0.0))
        monkeypatch.setattr(story.critic, "watch", watch)
        monkeypatch.setattr(story.opening, "read", lambda said, before, headline, title, key, model: run.opens(said, headline))
        monkeypatch.setattr(story.seen_end, "lands", lambda path, said, headline, after, until, *a: (run.lands(after, until), 0.0))
        monkeypatch.setattr(story, "model_key", lambda: "k")
        monkeypatch.setattr(story, "load_cached_transcript_data", lambda path: {"words": words})
        monkeypatch.setattr(story, "get_absolute_words_in_range", between)
        monkeypatch.setattr(story, "keep_ranges_transcript_text",
                            lambda path, ranges: " ".join(w["text"] for a, b in ranges for w in between({"words": words}, a, b)))
        monkeypatch.setattr(story, "expand_ranges_with_groups", lambda path, ranges, cleanup: ([*ranges[:-1], (ranges[-1][0], ranges[-1][1] - run.trimmed)], []))
        monkeypatch.setattr(story, "quietest_instant", lambda path, a, b: None)
        monkeypatch.setattr(story, "_looks", lambda path, a, b: [])
        monkeypatch.setattr("src.media.ffmpeg.ffprobe_duration", lambda path: run.lasts)
        monkeypatch.setattr(story, "SHORTEST", 3.0)
        found = story.cut(tmp_path / "v.mp4", segment or {"start_time": "00:12", "end_time": "00:24", "hook_title": "Kites"}, cleanup, 60.0, board, index)
        return (*found, questions) if found else None
    run.slips, run.trimmed, run.truer, run.lasts = [], 0.0, "", 200.0
    run.opens = lambda said, headline: (0, headline, 0.0)
    run.lands = lambda after, until: []
    return run


def test_a_short_plays_on_until_its_result_is_seen(stage):
    words = [*spoken(SENTENCES[:5]), *({**w, "start": w["start"] + 12.0, "end": w["end"] + 12.0} for w in spoken(SENTENCES)[-4:])]
    said, asked = words[-5]["end"], []
    stage.lands = lambda after, until: asked.append((after, until)) or [(after + 6.0, after + 7.5)]
    answer = {"play": [{"from": 2, "to": 5}], "silences": [{"after": 5, "seconds": 5, "why": "it stands"}]}
    cut, _, _ = stage(words, answer)
    assert asked == [(said, pytest.approx(words[-4]["start"] - story.ROOM_LEAST))]
    assert cut.keep_ranges[-1] == (pytest.approx(said + 6.0), pytest.approx(said + 7.5))
    assert cut.keep_ranges[-2][1] <= said + story.LAST_ROOM + 0.01          # not the five seconds the editor guessed


def test_only_the_chosen_lines_play(stage):
    cut, headline, _ = stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 2}, {"from": 4, "to": 5}], "headline": "“Long tails fly”"})
    assert headline == "Long tails fly"
    assert cut.text.startswith("Kites crash") and cut.text.endswith("down again.") and "coffee" not in cut.text and "Now" not in cut.text
    assert len(cut.keep_ranges) == 2


def test_a_headline_that_is_not_true_of_the_short_is_replaced(stage):
    stage.truer = "Kites with  long tails"
    assert stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 2}, {"from": 4, "to": 5}], "headline": "Nobody flies kites"})[1] == "Kites with long tails"


def test_a_headline_never_brings_a_number_nobody_said(stage):
    words = spoken(["I bought this kite for 100 dollars.", "Its tail was torn off in a storm.", "Then somebody paid me 1,530 dollars for it."])
    play = {"play": [{"from": 1, "to": 3}], "headline": "A torn kite for sale"}
    stage.truer = "$1,430 profit with a torn kite"
    assert stage(words, play)[1] == "A torn kite for sale"
    stage.truer = "2 owners, $1530 for a torn kite"
    assert stage(words, play)[1] == stage.truer


def test_the_headline_says_what_a_stranger_cannot_know(stage):
    stage.opens = lambda said, headline: (0, headline + " with short tails", 0.0)
    play = {"play": [{"from": 2, "to": 2}, {"from": 4, "to": 5}], "headline": "They crash"}
    assert stage(spoken(SENTENCES), play)[1] == "They crash with short tails"


def test_a_wind_up_goes_only_when_the_short_is_better_without_it(stage):
    first = len(SENTENCES[1].split())
    stage.opens = lambda said, headline: (first, headline, 0.0)
    play = {"play": [{"from": 2, "to": 2}, {"from": 4, "to": 5}], "headline": "Long tails"}
    assert stage(spoken(SENTENCES), play, marks=(7, 9))[0].text.startswith(" ".join(SENTENCES[3].split()[:2]))
    assert stage(spoken(SENTENCES), play, marks=(8, 7))[0].text.startswith("Kites crash")


def test_an_answer_in_seconds_instead_of_lines_still_plays_what_was_meant(stage, caplog):
    # Six lines from second 10 on: 11 to 21 are the seconds in which "Kites crash" begins and the storm line is spoken.
    words = spoken(SENTENCES)
    begins = [next(w["start"] for w in words if w["text"] == text) for text in ("Kites", "Make", "Then")]
    meant = {"play": [{"from": 2, "to": 2}, {"from": 4, "to": 5}], "first_words": "Kites crash because", "last_words": "it down again."}
    named = {**meant, "play": [{"from": round(begins[0]), "to": round(begins[0])}, {"from": round(begins[1]), "to": round(begins[2])}]}
    assert stage(words, named)[0].keep_ranges == stage(spoken(SENTENCES), meant)[0].keep_ranges
    # The same where the seconds happen to be numbers of lines: the quoted words tell.
    early = [{**w, "start": w["start"] - 10.0, "end": w["end"] - 10.0} for w in spoken(SENTENCES)]
    lines = story.lines_of(early)
    answer = {"play": [{"from": 3, "to": 3}], "first_words": "Kites crash because", "last_words": "short for them."}
    assert story._numbered(answer, early, lines)["play"] == [{"from": 2, "to": 2}]
    assert story._numbered(meant, early, lines) == meant, "lines stay lines"


def test_numbers_that_are_nothing_are_asked_for_again_with_the_reason(stage):
    cut, _, questions = stage(spoken(SENTENCES), {"play": [{"from": 700, "to": 720}]}, {"play": [{"from": 2, "to": 5}]})
    assert cut.text.startswith("Kites crash") and "numbered from 1 to 6" in questions[1][-1]


def test_the_quotes_are_enough_where_the_lines_point_nowhere(stage):
    lost = {"play": [], "first_words": "Kites crash because", "last_words": "it down again."}
    cut, _, _ = stage(spoken(SENTENCES), lost, lost)
    assert cut.text.startswith("Kites crash") and cut.text.endswith("down again.")
    nowhere = {**lost, "last_words": "never said at all"}
    assert stage(spoken(SENTENCES), nowhere, nowhere) is None


def test_a_cut_a_little_too_long_is_shortened_and_not_thrown_away(stage, monkeypatch):
    long = [*SENTENCES[:2], "A knot in the line helps a bit.", *SENTENCES[3:5], "That is all there is to it."]
    play = {"play": [{"from": 2, "to": 6}]}
    whole = stage(spoken(long), play)[0]
    seconds = sum(b - a for a, b in whole.keep_ranges)
    segment = {"start_time": "00:12", "end_time": "00:24", "hook_title": "Kites"}

    monkeypatch.setattr(story, "ask", lambda system, parts, schema, *a, **k: {
        "point": "", "missing": "nothing", "until": 0, "cuts": [], "complete": False, "idea": "", "first_words": "", "last_words": "",
        "silences": [], "headline": "Kites", "stands": 9, "cost": 0.0, **play})
    shorter, _ = story.cut(Path("v.mp4"), segment, None, seconds - 0.5, None, 0)
    assert "knot" not in shorter.text and shorter.text.startswith("Kites crash") and shorter.text.endswith("all there is to it.")
    assert sum(b - a for a, b in shorter.keep_ranges) <= seconds - 0.5


def test_the_quoted_words_open_and_close_it(stage):
    words = spoken(["And so um kites crash because their tail is short.", "A long tail helps every kite and now we will see"])
    cut, _, _ = stage(words + [], {"play": [{"from": 1, "to": 2}], "first_words": "kites crash because", "last_words": "helps every kite"},
                      {"last_words": "helps every kite", "complete": True}) or (None,) * 3
    assert cut is None or cut.text.startswith("kites crash") and cut.text.endswith("every kite")


def test_an_end_without_a_full_stop_is_checked_and_moved(stage):
    words = spoken(["Kites crash because their tail is short.", "The tail helps every kite,", "so it stays up", "we have", "more kites here today."], gap=0.7)
    cut, _, questions = stage(words, {"play": [{"from": 1, "to": 2}]}, {"last_words": "so it stays up", "complete": True})
    assert cut.text.endswith("so it stays up")
    assert "[CUT] so it stays up" in questions[-1][0]


def test_a_length_that_does_not_fit_is_asked_for_again(stage):
    cut, _, questions = stage(spoken(SENTENCES), {"play": [{"from": 1, "to": 1}]}, {"play": [{"from": 2, "to": 4}]})
    assert len(questions) == 2 and "It has to be" in questions[1][-1] and "coffee" in cut.text


def test_a_silence_plays_only_where_it_was_asked_for(stage):
    words = spoken(SENTENCES[:3]) + [{**w, "start": w["start"] + 20, "end": w["end"] + 20} for w in spoken(SENTENCES)[len(spoken(SENTENCES[:3])):]]
    play = {"play": [{"from": 2, "to": 4}]}
    quiet, _, _ = stage(words, play)
    kept, _, _ = stage(words, {**play, "silences": [{"after": 3, "seconds": 3, "seen": "it falls"}]})
    seconds = [sum(b - a for a, b in cut.keep_ranges) for cut in (quiet, kept)]
    assert 2.5 < seconds[1] - seconds[0] < 4 and seconds[0] < 14


def test_the_model_knows_what_other_shorts_tell(stage):
    segments = [{"start_time": "00:10", "end_time": "00:13"}, {"start_time": "00:12", "end_time": "00:24", "hook_title": "Kites"}, {"broken": True}]
    assert story.others(segments, 1) == [(10.0, 13.0)]
    _, _, questions = stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 4}]}, segment={**segments[1], story.OTHERS_KEY: [(10.0, 12.5)]})
    assert "1~ [10.0]" in questions[0][1] and "2*" in questions[0][1]


def test_a_failure_leaves_the_clip_to_the_old_way(monkeypatch, tmp_path):
    monkeypatch.setenv("STORY_CUT", "on")
    monkeypatch.setattr(story, "cut", lambda *a: 1 / 0)
    assert story.tell(tmp_path / "v.mp4", {"start_time": "00:01", "end_time": "00:20"}, None, 60.0) is None
    monkeypatch.setenv("STORY_CUT", "off")
    monkeypatch.setattr(story, "cut", lambda *a: pytest.fail("switched off"))
    assert story.tell(tmp_path / "v.mp4", {}, None, 60.0) is None


def test_whisper_words_are_whole_and_start_where_they_are_said():
    def words(*items):
        return [{"word": text, "start": a, "end": b} for text, a, b in items]

    joined = _whole_words(words((" seven", 1.0, 1.4), ("-year", 1.4, 1.6), ("-olds", 1.6, 1.9), (" -", 1.9, 2.0), (" play", 2.0, 2.3)))
    assert [w["word"].strip() for w in joined] == ["seven-year-olds", "-", "play"] and joined[0]["end"] == 1.9
    slow = _whole_words(words((" pop", 1.0, 1.3), ("-up", 1.9, 2.1), (" -20", 2.8, 3.0), (" x", 4.0, 4.1), ("-ray", 6.0, 6.2)))
    assert [w["word"].strip() for w in slow] == ["pop-up", "-20", "x", "-ray"]
    priced = _whole_words(words((" $2", 3.0, 3.2), (".8", 3.2, 3.5), (" million", 3.5, 3.9), (" 50", 4.0, 4.1), (",000", 4.1, 4.4), (" 5", 5.0, 5.1), ("%", 5.1, 5.4), (" .5", 5.4, 5.6)))
    assert [w["word"].strip() for w in priced] == ["$2.8", "million", "50,000", "5%", ".5"] and priced[0]["end"] == 3.5
    glued = _whole_words(words((" Matthew.20", 10.0, 11.3), (" million", 11.3, 11.6), (" v2.5", 12.0, 12.5), (" No.1", 13.0, 13.4)))
    assert [w["word"] for w in glued] == [" Matthew.", " 20", " million", " v2.5", " No.1"]
    assert 10.5 < glued[0]["end"] == glued[1]["start"] < 11.0 and glued[1]["end"] == 11.3
    french = _whole_words(words((" qu", 1.0, 1.1), ("'il", 1.1, 1.3), (" Aujourd", 2.0, 2.3), ("\u2019hui,", 2.3, 2.6), (" 'so", 3.0, 3.2)))
    assert [w["word"].strip() for w in french] == ["qu'il", "Aujourd\u2019hui,", "'so"]
    first, second = _whole_words(words((" This", 1.3, 1.7), (" is", 19.1, 19.2)))
    assert first["end"] == 19.1 and first["start"] > 18.6


def test_the_download_covers_what_the_words_alone_ask_for(stage, monkeypatch, tmp_path):
    from src.youtube_source import ranges_from_segments

    words = spoken(SENTENCES)
    stage(words, {"play": [{"from": 2, "to": 5}]})
    monkeypatch.setenv("STORY_CUT", "on")
    monkeypatch.setattr(story, "ask", lambda *a, **k: {"play": [{"from": 2, "to": 5}], "first_words": "", "last_words": ""})
    segment, planned = {"start_time": "00:20", "end_time": "00:24"}, {"start_time": "00:20", "end_time": "00:24", "planned": True}
    story.plan_reach(tmp_path / "a.m4a", [segment, planned], 60.0, lambda s: not s.get("planned"))
    first, last = next(w for w in words if w["text"] == "Kites"), next(w for w in words if w["text"] == "again.")
    assert segment[story.STORY_SPAN_KEY] == [first["start"], last["end"]]
    (start, end), untouched = ranges_from_segments([segment, planned])
    assert start <= first["start"] and end >= last["end"] and untouched == (20.0, 24.0)


def test_a_failed_look_ahead_leaves_the_moment_alone(stage, monkeypatch, tmp_path):
    stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 5}]})
    monkeypatch.setenv("STORY_CUT", "on")

    def broken(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(story, "ask", broken)
    segment = {"start_time": "00:20", "end_time": "00:24"}
    story.plan_reach(tmp_path / "a.m4a", [segment], 60.0, lambda s: True)
    assert segment == {"start_time": "00:20", "end_time": "00:24"}


def test_the_cut_and_the_captions_follow_the_sound(stage, monkeypatch):
    fixes = {}
    monkeypatch.setattr(story, "register_word_fixes", lambda path, found: fixes.update(found))
    # The last word of every line is heard 0.2 s longer, and the next line begins 0.1 s after that.
    monkeypatch.setattr(story, "between", lambda path, word, following: (word["end"] + 0.2, word["end"] + 0.3))
    words = spoken(SENTENCES, gap=0.0)
    cut, _, _ = stage(words, {"play": [{"from": 2, "to": 2}, {"from": 4, "to": 5}]})
    ranges = cut.keep_ranges
    over = next(w for w in words if w["text"] == "again.")
    assert over["end"] <= ranges[-1][1] <= over["end"] + 0.1
    assert next(w for w in words if w["text"] == "Now")["start"] >= ranges[-1][1] - 0.001       # nobody says it, no caption shows it
    assert any(text == "Now" and change["end"] > change["start"] for (_, _, text), change in fixes.items())


def test_a_short_that_leaves_a_stranger_cold_goes_back_to_the_editor_once(stage):
    first, second = {"play": [{"from": 2, "to": 3}]}, {"play": [{"from": 2, "to": 5}], "headline": "Why kites crash"}
    cut, headline, questions = stage(spoken(SENTENCES), first, second, marks=(4, 7))
    assert headline == "Why kites crash" and cut.text.endswith("down again.")
    assert "It never says why." in questions[1][-1] and "4 of 10" in questions[1][-1]
    # A second try that is no better changes nothing, and a good first one is not touched.
    kept, headline, _ = stage(spoken(SENTENCES), first, second, marks=(4, 4))
    assert headline == "Kites" and "again" not in kept.text
    assert len(stage(spoken(SENTENCES), first, marks=(7,))[2]) == 1


def test_where_no_gap_is_heard_next_to_nothing_is_not_cut_out(stage, monkeypatch):
    monkeypatch.setattr(story, "between", lambda path, word, following: None)
    words = spoken(["Kites crash because their tail is short.", "Oh.", "A long tail brings it down again.", "Now for something else."], gap=0.2)
    cut, _, _ = stage(words, {"play": [{"from": 1, "to": 1}, {"from": 3, "to": 3}]})
    assert len(cut.keep_ranges) == 1 and "Oh." in cut.text


def test_what_another_short_shows_is_not_told_again(stage):
    from src.media.story_board import Board, LeftOut

    board = Board()
    board.claim(7, [(0.0, 200.0)])
    with pytest.raises(LeftOut):
        stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 4}]}, {"play": [{"from": 2, "to": 4}]}, board=board)
    board = Board()
    first = stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 4}]}, board=board)
    board.claim(7, first[0].keep_ranges)
    second = stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 4}]}, {"play": [{"from": 5, "to": 6}]}, board=board, index=1)
    assert "already shows seconds" in second[2][1][-1]


def test_a_question_in_arabic_and_a_sentence_in_hindi_end_a_line():
    words = [{"text": t, "start": i * 0.3, "end": i * 0.3 + 0.3} for i, t in enumerate(["هل", "تسمع؟", "وہ", "गया।", "अब", "चलो"])]
    assert story.lines_of(words) == [(0, 1), (2, 3), (4, 5)]


def test_a_pause_is_cut_after_the_word_is_heard_out(monkeypatch):
    from src.media import edge_listen, story

    # The word is timed to end at 10.0 and is heard until 10.32; laughter follows after a dip.
    levels = [70.0 if at < 0.92 or at > 1.1 else 50.0 for at in (i * 0.005 for i in range(280))]
    monkeypatch.setattr(edge_listen, "_levels_around", lambda path, start, end: (levels, 9.4))
    assert 10.3 < story._said_out("v.mp4", 10.0, 11.0, 0.2) < 10.45
    assert story._said_out(None, 10.0, 11.0, 0.2) == 10.2
    assert story._said_out("v.mp4", 10.0, 10.15, 0.2) == 10.15


def test_false_starts_go_when_the_numbers_are_those_of_the_words(monkeypatch):
    from src.media import story

    text = "We said if you want to if you want to pick me up you ask me out to dinner first."
    words = [{"text": word, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, word in enumerate(text.split())]
    answers = []
    monkeypatch.setattr(story, "ask", lambda *a, **k: {"cuts": [{"reads": "", **answers[-1]}]})
    answers.append({"words": "if you want to", "from": 2, "to": 6})
    assert story._slips([(0, 18)], words, "k", "m") == [(0, 18)]
    answers.append({"words": "if you want to", "from": 2, "to": 5})
    assert story._slips([(0, 18)], words, "k", "m") == [(0, 1), (6, 18)]
    answers.append({"words": "dinner first.", "from": 17, "to": 18})
    assert story._slips([(0, 18)], words, "k", "m") == [(0, 18)]


def test_who_shortens_sees_what_is_shown_meanwhile():
    from src.media import story

    words = [{"text": f"w{i}", "start": i * 1.0, "end": i + 0.8} for i in range(8)]
    parts = story._between([0, 1, 2, 6, 7], words, [(1.9, b"runway"), (4.0, b"left out"), (7.5, b"end")])
    assert parts == ["0:w0 1:w1", b"runway", "2:w2 3:w6 4:w7", b"end"]


def test_a_short_that_drags_is_told_in_less_time(monkeypatch):
    from src.media import story

    text = ("The bridge fell after forty years. It was painted green, and before that it was painted red, and people liked both of them. "
            "Salt had eaten the bolts that nobody was ever paid to look at. So check the bolts of your bridge.")
    words = [{"text": word, "start": i * 0.7, "end": i * 0.7 + 0.65} for i, word in enumerate(text.split())]
    last = len(words) - 1
    aside = "It was painted green, and before that it was painted red, and people liked both of them."
    answer = {"cuts": [{"words": aside, "why": "", "from": 9, "to": 20}], "reads": "", "loses": "", "good": True}
    monkeypatch.setattr(story, "ask", lambda *a, **k: answer)
    # The numbers are off by some, the words are not.
    assert story._tight([(0, last)], words, "Why it fell", 0.0, "k", "m") == [(0, 5), (23, last)]
    answer["good"] = False
    assert story._tight([(0, last)], words, "Why it fell", 0.0, "k", "m") == [(0, last)]
    answer.update(good=True, cuts=[{"words": "It was painted blue", "why": "", "from": 6, "to": 9}])
    assert story._tight([(0, last)], words, "Why it fell", 0.0, "k", "m") == [(0, last)]
    # Short enough as it is: nobody is asked.
    monkeypatch.setattr(story, "ask", lambda *a, **k: pytest.fail("asked"))
    assert story._tight([(0, 20)], words, "Why it fell", 0.0, "k", "m") == [(0, 20)]


def test_a_new_voice_ends_the_time_to_take_the_last_word_in(monkeypatch):
    heard(monkeypatch, lambda at: speech(at) if at < 20 else -36.0 if at < 20.2 else -16.0)
    assert story._room("v.mp4", 20.0, 20.6) == pytest.approx(20.17, abs=0.06)
    # An "ehm" that begins the next thought, far below the voice.
    heard(monkeypatch, lambda at: speech(at) if at < 20 else -40.0 if at < 20.3 else -28.0)
    assert story._room("v.mp4", 20.0, 20.6) == pytest.approx(20.27, abs=0.06)
    # The room is quiet, or as loud as it was all the time.
    heard(monkeypatch, lambda at: speech(at) if at < 20 else -36.0)
    assert story._room("v.mp4", 20.0, 20.6) == 20.6
    heard(monkeypatch, lambda at: -17.0)
    assert story._room("v.mp4", 20.0, 20.6) == 20.6


def test_the_end_keeps_its_room_when_long_pauses_are_cut(stage):
    # Nobody speaks for a second after "again.", and the clean-up takes that for a long pause.
    stage.trimmed = 0.35
    cut, _, _ = stage(spoken(SENTENCES, gap=1.2), {"play": [{"from": 2, "to": 5}]})
    last = next(w for w in spoken(SENTENCES, gap=1.2) if w["text"] == "again.")
    assert cut.keep_ranges[-1][1] - last["end"] == pytest.approx(story.LAST_ROOM, abs=0.05)


def test_a_number_after_a_pause_and_a_word_nobody_can_say_that_fast(monkeypatch):
    words = [{"text": t, "start": a, "end": b} for t, a, b in (("was", 0.0, 0.3), ("you.", 0.3, 0.6), ("238", 2.0, 2.4), ("times", 2.4, 2.7),
                                                               ("because", 2.7, 2.86), ("um", 2.86, 3.2), ("these", 3.2, 3.5), ("folks", 3.5, 3.9))]
    fixes = {}
    monkeypatch.setattr(story, "register_word_fixes", lambda path, found: fixes.update(found))
    monkeypatch.setattr(story, "between", lambda path, word, following: (word["end"], 1.3 if following["text"] == "238" else following["start"]))
    assert story._by_ear("v.mp4", words, [(0, 4), (6, 7)]) == [(0, 7)], "a gap next to a word with a wrong time is not one"
    assert words[2]["start"] == 1.3 and any(text == "238" and change["start"] == 1.3 for (_, _, text), change in fixes.items())


def heard(monkeypatch, level):
    """What the sound measures, in dB, at each second of the video."""
    from src.media import sentence_bounds as bounds

    monkeypatch.setattr(bounds, "_audio_levels", lambda path, start, end: [
        level(start + bounds.QUIET_WINDOW_SECONDS / 2 + i * bounds.QUIET_HOP_SECONDS)
        for i in range(int((end - start - bounds.QUIET_WINDOW_SECONDS) / bounds.QUIET_HOP_SECONDS))])


def speech(at):
    return -17.0 if at % 0.5 < 0.4 else -36.0


def test_a_laugh_after_the_last_word_stays_in(monkeypatch):
    # The crowd needs half a second, then laughs for longer than a clip can wait.
    heard(monkeypatch, lambda at: speech(at) if at < 20 else -19.0 if at > 20.55 else -36.0)
    assert story._reaction("v.mp4", 20.0, 23.0) == pytest.approx(20 + story.REACTION[2])
    assert story._reaction("v.mp4", 20.0, 20.5) is None
    # The next sentence is loud too, and nobody laughed.
    words = [{"text": "years.", "start": 19.6, "end": 20.0}, {"text": "We've", "start": 20.1, "end": 20.3}]
    assert not story._laughed("v.mp4", words, 0, 30.0) and story._laughed("v.mp4", words[:1], 0, 30.0)
    # It dies down: the clip ends with it.
    heard(monkeypatch, lambda at: speech(at) if at < 20 else -19.0 if 20.55 < at < 21.4 else -36.0)
    assert 21.4 < story._reaction("v.mp4", 20.0, 23.0) < 21.6
    # A cough is no reaction, and neither is a quiet room.
    heard(monkeypatch, lambda at: speech(at) if at < 20 else -19.0 if 20.55 < at < 20.7 else -36.0)
    assert story._reaction("v.mp4", 20.0, 23.0) is None


def test_a_sentence_the_transcript_missed_is_no_laughter(monkeypatch):
    from src.media import sound_joins, source_music

    heard(monkeypatch, lambda at: speech(at) if at < 20 else -19.0 if 20.55 < at < 21.4 else -36.0)
    monkeypatch.setattr(sound_joins, "_sound", lambda *a: story.np.zeros(16000, "f4"))
    monkeypatch.setattr(source_music, "sound_scores", lambda sound: story.np.array([[0.0, 0.0], [0.1, 0.01]]))
    assert story._reaction("v.mp4", 20.0, 23.0) is None
    monkeypatch.setattr(source_music, "sound_scores", lambda sound: story.np.array([[0.0, 0.0], [0.1, 0.07]]))
    assert 21.4 < story._reaction("v.mp4", 20.0, 23.0) < 21.6


def test_a_short_that_ends_with_an_amount_waits_for_its_dollars(monkeypatch):
    # "$153." ends at 20 by the transcript; a dip, then "dollars", more quietly, then a pause.
    heard(monkeypatch, lambda at: speech(at) if at < 20 else -45.0 if at < 20.08 else -27.0 if at < 20.4 else -50.0)
    words = [{"text": "for", "start": 18.6, "end": 18.8}, {"text": "$153.", "start": 18.9, "end": 20.0}, {"text": "So", "start": 20.8, "end": 21.0}]
    assert 20.4 < story._edges("v.mp4", words, 0, 1, 0.0, 30.0, final=True)[1] < 20.7


def test_a_word_stretched_over_a_silence_begins_where_it_is_said(monkeypatch):
    heard(monkeypatch, lambda at: -18.0 if at > 11.6 else -45.0)
    assert story._begins_later("v.mp4", {"text": "when", "start": 10.0, "end": 12.0}) == pytest.approx(11.6, abs=0.06)
    assert story._begins_later("v.mp4", {"text": "when", "start": 11.6, "end": 12.0}) is None
    assert story._begins_later("v.mp4", {"text": "$153.", "start": 10.0, "end": 12.0}) is None, "a number takes longer than it looks"
    heard(monkeypatch, lambda at: -18.0 if at < 10.4 or at > 11.85 else -45.0)
    assert story._begins_later("v.mp4", {"text": "when", "start": 10.0, "end": 12.0}) is None, "said before the silence, not after it"


def test_the_last_word_of_a_sentence_stretched_over_what_follows_is_over_where_it_is_said(monkeypatch):
    heard(monkeypatch, lambda at: -18.0 if at < 10.5 or at > 14.5 else -45.0)
    best, friends = {"text": "best", "start": 9.5, "end": 9.8}, {"text": "friends.", "start": 10.0, "end": 16.0}
    assert story._over_by("v.mp4", friends, best) == pytest.approx(10.5, abs=0.08)
    assert story._over_by("v.mp4", friends, {**best, "text": "best."}) is None, "a new sentence may begin after the pause"
    assert story._over_by("v.mp4", {**friends, "end": 10.5}, best) is None
    heard(monkeypatch, lambda at: -18.0)
    assert story._over_by("v.mp4", friends, best) == pytest.approx(10.0 + 2 * 0.64, abs=0.01), "in a wind it lasts as long as a word can"
    words, monkey = [best, dict(friends), {"text": "He's", "start": 16.1, "end": 16.3}], []
    monkeypatch.setattr(story, "register_word_fixes", lambda path, found: monkey.append(found))
    monkeypatch.setattr(story, "between", lambda *a: None)
    story._by_ear("v.mp4", words, [(0, 1)])
    assert words[1]["start"] == 10.0 and words[1]["end"] < 11.4


def test_a_stretch_never_loses_its_first_word(monkeypatch):
    # "so they", said in one breath: the first quiet moment comes after "they".
    words = [{"text": t, "start": a, "end": b} for t, a, b in (("so", 5.0, 5.3), ("they", 5.3, 5.5), ("took", 5.5, 5.8), ("it.", 5.8, 6.1))]
    monkeypatch.setattr(story, "register_word_fixes", lambda path, found: None)
    monkeypatch.setattr(story, "between", lambda path, word, following: (5.5, 5.52))
    assert story._by_ear("v.mp4", words, [(1, 3)]) == [(1, 3)]
    assert words[1]["start"] == 5.3


def test_a_joke_keeps_its_punchline_unless_people_laughed_already(monkeypatch):
    words = spoken(["They ask how long.", "We have been married 50 years.", "We have been happily married for five.", "Now the next case."])
    end = [next(i for i, w in enumerate(words) if w["text"] == t) for t in ("years.", "five.")]
    answer = {"point": "", "missing": "punchline", "until": 1}
    asked = []
    monkeypatch.setattr(story, "ask", lambda system, parts, *a, **k: asked.append(parts[0]) or answer)
    assert story._landed([(0, end[0])], words, 59.0, "k", "m") == [(0, end[1])]
    assert "50 years. [CUT]\n1: We have been happily married for five.\n2:" in asked[0]
    assert story._landed([(0, end[0])], words, 59.0, "k", "m", laughed=lambda: True) == [(0, end[0])]
    assert story._landed([(0, end[0])], words, 59.0, "k", "m", free=lambda a, b: False) == [(0, end[0])]
    answer["missing"] = "nothing"
    assert story._landed([(0, end[0])], words, 59.0, "k", "m") == [(0, end[0])]
    # No room for another line: nobody is asked.
    assert story._landed([(0, end[0])], words, 1.0, "k", "m") == [(0, end[0])] and len(asked) == 4


def test_a_short_does_not_land_on_an_open_question(monkeypatch):
    words = spoken(["All the cards fixed themselves.", "And what was your card?", "Nobody knows now."])
    end = len("All the cards fixed themselves.".split()) - 1
    monkeypatch.setattr(story, "ask", lambda *a, **k: {"point": "", "missing": "result", "until": 1, "cost": 0.0})
    assert story._landed([(0, end)], words, 59.0, "k", "m") == [(0, end)]


def test_a_stray_word_behind_the_end_is_no_outcome(monkeypatch):
    words = spoken(["Passenger safety comes first.", "Fired.", "Yes, that was hard work."])
    monkeypatch.setattr(story, "ask", lambda *a, **k: {"point": "", "missing": "result", "until": 1, "cost": 0.0})
    assert story._landed([(0, 3)], words, 59.0, "k", "m") == [(0, 3)]
    words[4]["text"] = "$153."
    assert story._landed([(0, 3)], words, 59.0, "k", "m") == [(0, 4)]


def test_passages_are_cut_hard():
    from src.media.ffmpeg import junction_fades_for_offsets
    from src.media.render_ranges import RenderRanges
    from src.media.story import JOIN_FADE, cut_hard

    cut = cut_hard(RenderRanges([(1.0, 3.0), (5.0, 6.5), (9.0, 12.0)], "", None))
    assert all(abs(fade - JOIN_FADE) < 1e-4 for fade in junction_fades_for_offsets(cut.keep_ranges, cut.output_offsets))
    assert cut_hard(RenderRanges([(1.0, 3.0)], "", None)).output_offsets is None
    assert cut_hard(cut) is cut


def test_a_long_first_word_begins_after_the_tail_of_the_one_before(monkeypatch):
    def words(until):
        return [{"text": "chaos.", "start": 0.0, "end": 1.0}, {"text": "In", "start": 1.0, "end": until}, {"text": "Seattle", "start": until, "end": 2.2}]

    monkeypatch.setattr(story, "register_word_fixes", lambda *a: None)
    monkeypatch.setattr(story, "_begins_later", lambda *a: None)
    monkeypatch.setattr(story, "between", lambda path, a, b: (1.25, 1.45))
    heard = words(1.6)
    story._by_ear("v.mp4", heard, [(1, 2)])
    assert heard[1]["start"] == 1.45, "0.6 s is far more than an In takes: the rest is the word before it"
    said_fast = words(1.2)
    story._by_ear("v.mp4", said_fast, [(1, 2)])
    assert said_fast[1]["start"] == 1.0, "what is heard until then is the In itself"


def test_a_pause_behind_the_next_words_is_not_the_end_of_this_one(monkeypatch):
    # "do it well and I'll just (pause) expand": the only quiet moment comes after "just".
    words = [{"text": t, "start": a, "end": b} for t, a, b in (("it", 1.0, 1.1), ("well.", 1.14, 1.34), ("And", 1.38, 1.44), ("I'll", 1.44, 1.6), ("just", 1.6, 1.74), ("expand", 1.76, 2.1))]
    monkeypatch.setattr(story, "register_word_fixes", lambda path, found: None)
    monkeypatch.setattr(story, "between", lambda path, word, following: (1.68, 1.7))
    monkeypatch.setattr(story, "next_dip", lambda *a: None)
    story._by_ear("v.mp4", words, [(0, 1)])
    assert words[1]["end"] == 1.34
    monkeypatch.setattr(story, "between", lambda path, word, following: (1.42, 1.44))
    story._by_ear("v.mp4", words, [(0, 1)])
    assert words[1]["end"] == 1.42


def test_a_word_too_quick_for_its_syllables():
    assert story._too_quick({"text": "so", "start": 0.0, "end": 0.08}) and not story._too_quick({"text": "so", "start": 0.0, "end": 0.15})
    assert story._too_quick({"text": "okay.", "start": 0.0, "end": 0.2})
    assert not story._too_quick({"text": "okay.", "start": 0.0, "end": 0.4})
    assert not story._too_quick({"text": "that", "start": 0.0, "end": 0.12})
    assert not story._too_quick({"text": "はい", "start": 0.0, "end": 0.1})


def test_a_performance_plays_with_the_talk_about_it(stage, monkeypatch):
    words = [{**w, "start": w["start"] + 30, "end": w["end"] + 30} for w in spoken(["Was that a famous band?", "It was close.", "I never heard it before."])]
    monkeypatch.setattr(story, "_loud_stretches", lambda *a: [(5.0, 40.0)])
    monkeypatch.setattr(story, "_quiet", lambda *a: [])
    cut, _, questions = stage(words, {"play": [{"from": 1, "to": 3}], "performed": [{"stretch": 1, "part": "last", "seconds": 12}]},
                              segment={"start_time": "00:40", "end_time": "00:48", "hook_title": "Band"})
    assert any("P1: seconds 5 to 40, no words, LOUD" in part for part in questions[0] if isinstance(part, str))
    assert cut.keep_ranges[0][0] == pytest.approx(28.0, abs=0.1) and cut.keep_ranges[-1][1] > words[-1]["end"] - 0.1


def test_talk_about_music_nobody_hears_goes_back_once(stage, monkeypatch):
    words = [{**w, "start": w["start"] + 30, "end": w["end"] + 30} for w in spoken(["Was that a famous band?", "It was close.", "I never heard it before."])]
    monkeypatch.setattr(story, "_loud_stretches", lambda *a: [(5.0, 40.0)])
    monkeypatch.setattr(story, "_quiet", lambda *a: [])
    talk = {"play": [{"from": 1, "to": 3}], "performed": []}
    played = {**talk, "performed": [{"stretch": 1, "part": "last", "seconds": 12}]}
    segment = {"start_time": "00:40", "end_time": "00:48", "hook_title": "Band"}
    cut, _, questions = stage(words, talk, played, segment=segment, marks=(7, 7))
    assert "It only talks" in questions[1][-1] and cut.keep_ranges[0][0] == pytest.approx(28.0, abs=0.1)
    cut, _, questions = stage(words, talk, played, segment=segment, marks=(7, 6))
    assert cut.keep_ranges[0][0] > 39.0, "worse with it: the talk stands"
    _, _, questions = stage(words, talk, segment=segment, marks=(9,))
    assert len(questions) == 1


def test_only_a_loud_stretch_is_a_performance(monkeypatch, tmp_path):
    from src.media import sentence_bounds

    words = [{"text": "Listen.", "start": 10.0, "end": 11.0}, {"text": "Wow.", "start": 31.0, "end": 32.0}]
    hop = sentence_bounds.QUIET_HOP_SECONDS
    levels = [-18.0 if 10 <= i * hop <= 11 or 31 <= i * hop <= 32 else -24.0 if 11 < i * hop < 31 else -50.0 for i in range(int(45 / hop))]
    monkeypatch.setattr(sentence_bounds, "_audio_levels", lambda path, start, end: levels)
    assert story._loud_stretches(tmp_path / "v.mp4", words, 0.0, 45.0) == [(11.0, 31.0)]
    assert story._performed({"performed": [{"stretch": 1, "part": "first", "seconds": 40}]}, [(11.0, 31.0)]) == [(11.5, 26.5)]
    assert story._performed({"performed": [{"stretch": 1, "part": "last", "seconds": 10, "what": "work"}]}, [(11.0, 31.0)]) == [(27.5, 31.0)], "a machine runs"


def test_a_song_plays_in_one_go_and_rings_out(stage, monkeypatch):
    words = spoken(SENTENCES)
    monkeypatch.setattr(story, "quietest_instant", lambda path, a, b: b if b - a > 1 else None)
    cut, _, _ = stage(words, {"play": [{"from": 2, "to": 2}, {"from": 4, "to": 5}], "sung": True})
    assert len(cut.keep_ranges) == 1
    first, last = words.index(next(w for w in words if w["text"] == "Kites")), [w["text"] for w in words].index("again.")
    start, stop = cut.keep_ranges[0]
    assert start <= words[first]["start"] and words[last]["end"] <= stop <= words[last]["end"] + story.SUNG_AFTER


def test_a_long_song_ends_with_a_whole_line():
    words = spoken(["one two three four", "five six seven eight", "nine ten eleven twelve"])
    lines = [(0, 3), (4, 7), (8, 11)]
    assert story._in_one_go([(0, 3), (8, 11)], words, lines, 60.0) == [(0, 11)]
    assert story._in_one_go([(0, 3), (8, 11)], words, lines, 4.0) == [(0, 7)]


def test_an_amount_of_money_is_said_with_a_word_nobody_wrote():
    words = [{"text": text} for text in ("sold", "for", "$26", "million.", "He", "waited", "ten", "minutes.")]
    assert story._amount(words, 3) and not story._amount(words, 7) and not story._amount(words, 1)


@pytest.mark.parametrize("said,begins", [((), 10.305), (((10.0, 10.07),), 10.305), (((10.0, 10.22),), 10.0), (((10.1, 10.25),), 10.0)])
def test_the_last_frames_of_the_shot_before_do_not_flash_by(monkeypatch, said, begins):
    """The picture changes at 10.3 and somebody speaks from there on. ``said``: what else is heard before."""
    from src.media import edge_listen

    def level(at):
        return 70.0 if 10.3 <= at < 14.0 else 62.0 if any(a <= at < b for a, b in said) else 45.0

    monkeypatch.setattr(edge_listen, "_levels_around", lambda path, start, end: ([level(start - 0.6 + i * 0.005) for i in range(280)], start - 0.6))
    monkeypatch.setattr(story, "_picture_cuts", lambda path, start, end: [at for at in (10.3, 14.2) if start < at < end])
    fixes = {}
    monkeypatch.setattr(story, "register_word_fixes", lambda path, found: fixes.update(found))
    words = [{"text": "In", "start": 9.95, "end": 10.5}, {"text": "it.", "start": 13.0, "end": 14.0}]
    start, end = story._without_flashes("v.mp4", words, 0, 1, (10.0, 14.6))
    assert start == pytest.approx(begins) and end == pytest.approx(14.19)
    assert bool(fixes) == (begins > 10.0) and words[0]["start"] == pytest.approx(begins if begins > 10.0 else 9.95)


def test_a_scene_that_belongs_to_something_else_is_not_the_end(monkeypatch):
    monkeypatch.setattr(story, "_picture_cuts", lambda path, start, end: [t for t in (20.3, 24.2) if start <= t <= end])
    ranges = [(0.0, 5.0), (10.0, 25.8)]
    assert story._at(ranges, 6) == 11.0 and story._at(ranges, -1) is None and story._at(ranges, 60) is None and story._at(ranges, None) is None
    # Seen every two seconds: said to begin at 23, the picture changes at 24.2.
    assert story._without_stray("v.mp4", ranges, 20.0, 23.0) == [(0.0, 5.0), (10.0, 24.2 - story.ONE_FRAME)]
    assert story._without_stray("v.mp4", ranges, 20.0, None) == ranges, "a reaction shot stays"
    assert story._without_stray("v.mp4", ranges, 25.0, 23.0) == ranges, "somebody still speaks"
    assert story._without_stray("v.mp4", ranges, 21.0, 27.5) == ranges, "no cut near it"
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [21.0, 21.8, 26.0])
    assert story._without_stray("v.mp4", ranges, 20.0, 22.1)[-1][1] == 21.0 - story.ONE_FRAME, "from its first shot on"
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [19.86])
    assert story._without_stray("v.mp4", ranges, 20.0, 20.5) == ranges, "in the middle of the last word"
    assert story._without_stray("v.mp4", ranges, 20.0, 20.5, 0.38)[-1][1] == 19.86 - story.ONE_FRAME, "the word is over before the transcript says so"


def test_a_short_that_ends_with_the_stretch_keeps_out_of_the_next_sentence():
    texts = ["One", "more.", "They", "went", "home.", "The", "same", "threat.", "The", "only", "difference."]
    words = [{"text": t, "start": 1.0 * i, "end": 1.0 * i + 0.95} for i, t in enumerate(texts)]
    assert story._whole(words, 3.2, 7.5, 0.0, 60.0) == (2.0, 7.95, 1.95, 8.0), "whole sentences, and nothing of the words around them"
    assert story._whole(words, 0.0, 30.0, 0.0, 60.0) == (0.0, 30.0, 0.0, 60.0), "the whole recording"
    assert story._whole([], 3.0, 7.0, 0.0, 60.0) == (3.0, 7.0, 0.0, 60.0)


def test_last_words_over_the_next_scene_go_with_it(monkeypatch):
    texts = "He looks at the bar, shakes his head a little, and that will do.".split()
    words = [{"text": t, "start": 0.5 * i, "end": 0.5 * i + 0.4} for i, t in enumerate(texts)]       # "little," ends at 4.9
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [1.0, 5.0])
    assert story._before_stray("v.mp4", words, [(0, 13)], 6.0) == [(0, 9)]
    assert story._before_stray("v.mp4", words, [(0, 13)], None) == [(0, 13)]
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [4.6])
    assert story._before_stray("v.mp4", words, [(0, 13)], 5.0) == [(0, 13)], "nine words are too many"
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [1.0])
    assert story._before_stray("v.mp4", words, [(0, 13)], 6.0) == [(0, 13)], "no cut near it, and no sentence that ends there"
    melts = [{**word, "text": "little."} if i == 9 else word for i, word in enumerate(words)]
    assert story._before_stray("v.mp4", melts, [(0, 13)], 4.6) == [(0, 9)], "one scene melts into the next"
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [1.4])
    assert story._before_stray("v.mp4", words, [(0, 13)], 2.0) == [(0, 13)], "too much would go"


def test_a_last_sentence_from_the_next_match_goes_as_a_whole(monkeypatch):
    said = [("Four", 1.0, 1.4), ("down.", 1.5, 2.0), ("Unbelievable!", 2.4, 3.6), ("We", 7.2, 7.5), ("are", 7.5, 7.8), ("champions!", 7.8, 8.9)]
    words = [{"text": t, "start": a, "end": b} for t, a, b in said]
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [])
    assert story._before_stray("v.mp4", words, [(0, 2), (3, 5)], 8.2) == [(0, 2)]
    assert story._before_stray("v.mp4", words, [(3, 5)], 8.2) == [(3, 5)], "nothing else would be left"
    open_end = [{**w, "text": "and"} if i == 2 else w for i, w in enumerate(words)]
    assert story._before_stray("v.mp4", open_end, [(0, 2), (3, 5)], 8.2) == [(0, 2), (3, 5)], "what stays has to be a finished sentence"


def test_a_drawn_out_last_word_belongs_to_the_scene_it_was_said_in(monkeypatch):
    said = [("So", 3.4, 3.5), ("smooth.", 3.9, 5.3), ("Absolutely", 5.4, 6.9), ("unbelievable", 7.0, 8.3), ("lifting", 8.4, 9.1),
            ("there.", 9.1, 10.4), ("470", 10.5, 12.1), ("kilograms.", 12.4, 13.7)]
    words = [{"text": t, "start": a, "end": b} for t, a, b in said]
    monkeypatch.setattr(story, "_picture_cuts", lambda *a: [5.6, 7.3, 9.84])
    assert story._before_stray("v.mp4", words, [(0, 7)], 9.56) == [(0, 5)], "named a moment before the cut"


def test_a_last_word_nobody_heard_the_end_of_does_not_hold_another_scene():
    assert story._said_until({"text": "Spanish.", "start": 374.9, "end": 376.5}) == 374.9
    assert story._said_until({"text": "Spanish.", "start": 374.9, "end": 375.6}) == 375.6


def _joined(monkeypatch, text, played, *joins):
    words = [{"text": word, "start": i * 0.4, "end": i * 0.4 + 0.3} for i, word in enumerate(text.split())]
    asked = []
    monkeypatch.setattr(story, "ask", lambda system, parts, *a, **k: asked.append(parts[0]) or {"joins": list(joins)})
    return story._mended(played, words, "key", "model"), asked


def test_a_join_that_breaks_a_sentence_is_mended(monkeypatch):
    text = "He will be aiming for his second title of the year. We go on. His opponent is Taro."
    join = {"join": 1, "heard": "for his second his opponent", "broken": True, "ends": "title of the year.", "begins": ""}
    played, asked = _joined(monkeypatch, text, [(0, 6), (14, 17)], join)
    assert played == [(0, 10), (14, 17)] and "left out behind that: title of the year." in asked[0]
    assert _joined(monkeypatch, text, [(0, 6), (14, 17)], {**join, "broken": False})[0] == [(0, 6), (14, 17)]
    assert _joined(monkeypatch, text, [(0, 6), (14, 17)], {**join, "ends": "words nobody said"})[0] == [(0, 10), (14, 17)], "up to the next full stop"
    assert _joined(monkeypatch, text, [(0, 6), (14, 17)], {**join, "ends": ""})[0] == [(0, 10), (14, 17)]


def test_a_word_the_transcript_put_elsewhere_is_not_heard_before_the_first(monkeypatch):
    from src.media import edge_listen
    from src.media.sentence_bounds import QUIET_HOP_SECONDS as HOP, QUIET_WINDOW_SECONDS as WINDOW

    def heard(level):
        monkeypatch.setattr(edge_listen, "_levels_around",
                            lambda path, start, end: ([level(9.4 + WINDOW / 2 + i * HOP - 10.0) for i in range(int(1.4 / HOP))], 9.4))
        return story._lead_in("v.mp4", 10.0)

    assert heard(lambda t: -20 if t > 0 else -55) == story.LEAD_IN, "a pause"
    assert heard(lambda t: -20) == story.LEAD_IN, "music: no dip to begin in"
    assert heard(lambda t: -20 if t > 0 or t < -0.05 else -45) == pytest.approx(0.04, abs=0.02), "I | can"
    assert heard(lambda t: -20 if t > 0 else -38 if t < -0.05 else -55) == story.LEAD_IN, "a chair, far away"


def test_a_broken_sentence_goes_on_to_the_next_breath():
    words = [{"text": text, "start": at, "end": at + 0.2} for text, at in (("the", 0.0), ("issue", 0.2), ("has", 0.4), ("been", 0.6), ("fixed", 0.8), ("now", 1.5))]
    assert story._breath(words, 1, 5) == 4
    assert story._breath(words, 4, 5) == 4, "it stops at one"
    assert story._breath(words, 1, 3) == 1, "none within reach"


def test_whole_sentences_are_not_asked_about(monkeypatch):
    played, asked = _joined(monkeypatch, "One is here. Two is gone. Three is here.", [(0, 2), (6, 8)])
    assert played == [(0, 2), (6, 8)] and not asked


def test_a_join_does_not_grow_without_end(monkeypatch):
    text = "It starts " + "and goes on " * 12 + "until here. Next one."
    played, _ = _joined(monkeypatch, text, [(0, 1), (40, 41)], {"join": 1, "heard": "", "broken": True, "ends": "until here.", "begins": ""})
    assert played == [(0, 1), (40, 41)]


def test_a_weak_cut_goes_back_twice_at_the_most_and_the_best_one_is_taken(stage):
    plays = [{"play": [{"from": a, "to": b}], "headline": name} for a, b, name in ((1, 2, "one"), (2, 4, "two"), (3, 5, "three"), (2, 5, "four"))]
    _, headline, questions = stage(spoken(SENTENCES), *plays, marks=(4, 6, 5))
    assert headline == "two" and len(questions) == 3
    assert "no better" not in questions[1][-1] and stage(spoken(SENTENCES), *plays, marks=(5, 4, 8))[1] == "three"
    _, headline, questions = stage(spoken(SENTENCES), *plays, marks=(5, 8, 9))
    assert headline == "two" and len(questions) == 2


def test_a_cut_that_changed_after_it_was_watched_is_marked_again(stage, monkeypatch):
    from src.media.story_board import Board

    board = Board()
    monkeypatch.setattr(story, "_without_stray", lambda path, ranges, said, stray, spare=0.0: [*ranges[:-1], (ranges[-1][0], ranges[-1][1] - 0.5)])
    stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 4}]}, marks=(7, 9), board=board)
    assert board._marks == {0: 9}


def test_a_number_that_opens_a_short_keeps_its_first_syllables(monkeypatch):
    monkeypatch.setattr(story, "_begins_later", lambda *a: None)
    monkeypatch.setattr(story, "between", lambda *a: (12.5, 12.6))
    monkeypatch.setattr(story, "next_dip", lambda *a: None)
    monkeypatch.setattr(story, "register_word_fixes", lambda *a: None)
    monkeypatch.setattr(story, "quietest_instant", lambda path, start, end: (start + end) / 2 if end - start > 0.5 else end)

    def opening(word, before_ends):
        words = [{"text": "there.", "start": 11.1, "end": before_ends}, {"text": word, "start": 12.5, "end": 14.1}, {"text": "kilograms.", "start": 14.4, "end": 15.7}]
        story._by_ear("v.mp4", words, [(1, 2)])
        return words[1]["start"]
    assert 11.7 < opening("470", 12.4) < 12.3
    words = [{"text": "Lifting", "start": 10.0, "end": 11.0}, {"text": "there.", "start": 11.1, "end": 12.4}, {"text": "470", "start": 12.5, "end": 14.1}]
    story._by_ear("v.mp4", words, [(0, 1)])
    assert words[1]["end"] < 12.3, "and an end has none of them"
    assert opening("Heavy", 12.4) >= 12.5, "only a number is longer than it is written"
    assert opening("470", 11.6) >= 12.5, "the word before it is as long as it should be"


def test_a_broken_end_is_tried_without_its_last_sentence(stage, caplog):
    caplog.set_level("INFO")
    play = {"play": [{"from": 1, "to": 4}]}
    # The first look and both other cuts end badly; the same cut without its last sentence does not.
    cut, _, _ = stage(spoken(SENTENCES), play, play, play, marks=(4, 4, 4, 8))
    assert "story_sooner" in caplog.text
    whole, _, _ = stage(spoken(SENTENCES), play, play, play, marks=(4,))
    assert cut.keep_ranges[-1][1] < whole.keep_ranges[-1][1] and cut.keep_ranges[0][0] == whole.keep_ranges[0][0]
    assert story._sentence_less([(0, 2)], [{"text": t} for t in ("One", "only", "sentence.")]) == []


def test_a_short_does_not_open_on_a_verb_without_its_subject():
    def said(text):
        return [{"text": word, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, word in enumerate(text.split())]

    words = said("i think i forgot what it feels like")
    assert story._with_subject([(3, 7)], words) == [(2, 7)]
    assert story._with_subject([(4, 7)], words) == [(4, 7)]
    assert story._with_subject([(2, 7)], words) == [(2, 7)] and story._with_subject([(0, 7)], words) == [(0, 7)]
    assert story._with_subject([(3, 5)], said("so do I. Forget about it now")) == [(3, 5)], "a sentence of its own"
    assert story._with_subject([(3, 7), (0, 2)], words) == [(3, 7), (0, 2)], "it is said elsewhere"
    apart = said("i think i forgot")
    apart[3].update(start=3.0, end=3.4)
    assert story._with_subject([(3, 3)], apart) == [(3, 3)]


def test_a_short_of_two_unrelated_scenes_is_tried_as_one_of_them():
    words = [{"text": "word.", "start": float(i), "end": i + 0.9} for i in range(60)]
    first, second = (0, 11), (30, 41)
    assert story._halves([first, second], words, 31.2, 4) == [[first], [second]]
    assert story._halves([(0, 4), second], words, 31.2, 4) == [[second]], "five seconds are no short"
    assert story._halves([first, second], words, 31.2, 6) == [], "a good one stays whole"
    assert story._halves([first, second], words, 36.0, 4) == [], "it changes in the middle of a piece"
    assert story._halves([first, second], words, None, 3) == []
    assert story._halves([(0, 41)], words, 1.0, 3) == []


def test_the_editor_is_told_which_words_were_hardly_heard():
    line = [{"text": "I", "confidence": 0.1}, {"text": "did", "confidence": 0.95}, {"text": "98.", "confidence": 0.3}, {"text": "acres."}]
    assert story._unsure(line) == "   (hardly heard: 98.)"
    assert story._unsure(line[1:2]) == ""

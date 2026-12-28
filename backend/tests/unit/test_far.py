"""What a short leaves open, settled elsewhere in the same recording (``media/far.py``)."""

from __future__ import annotations

import pytest

from src.media import far, story
from src.segment_edges import STORY_FAR_KEY, far_passages
from src.youtube_source import TimeMap, TimeSpan, localize_segment, ranges_from_segments
from tests.unit.test_story import SENTENCES, spoken, stage  # noqa: F401 - the fixture

SETUP = ["I bought this broken kite for ninety dollars today.", "Its frame is snapped right in the middle here.", "Let us see whether anybody wants it."]
RESULT = ["Hello again from the workshop.", "The kite sold for three hundred dollars this morning.", "That is more than I hoped for."]


def two_parts():
    later = spoken(RESULT)
    for word in later:
        word["start"], word["end"] = round(word["start"] + 890, 2), round(word["end"] + 890, 2)
    return spoken(SETUP), later


def test_the_lines_that_settle_it_are_found_and_only_a_sure_answer_counts(monkeypatch):
    words = [w for part in two_parts() for w in part]
    asked = {}

    def ask(system, parts, schema, key, model, **options):
        asked["text"] = parts
        return {"raised": "What it sells for", "settled": "300 dollars", "passages": [{"from": 5, "to": 5}, {"from": 9, "to": 9}, {"from": 6, "to": 4}], "sure": asked["sure"], "cost": 0.1}

    monkeypatch.setattr(far, "ask", ask)
    asked["sure"] = 9
    found, outcome, cost = far.find(words, story.lines_of(words), "I bought", (0.0, 100.0), "What did it sell for?", "k", "m")
    assert len(found) == 1 and found[0][0] > 900 and outcome == "300 dollars" and cost == 0.1      # lines that do not exist are none
    assert "What did it sell for?" in asked["text"][1] and "5 [90" in asked["text"][0]
    asked["sure"] = 5
    assert far.find(words, story.lines_of(words), "I bought", (0.0, 100.0), "", "k", "m")[0] == []
    assert far.find([], [], "I bought", (0.0, 100.0), "", "k", "m") == ([], "", 0.0)


@pytest.mark.parametrize("marks, jumps", [((4, 4, 4, 8), True), ((4, 4, 4, 3), False), ((8,), False)])
def test_an_open_short_jumps_to_where_it_is_settled_when_that_is_better(stage, monkeypatch, marks, jumps):  # noqa: F811
    first, later = two_parts()
    stage.lasts = 1000.0
    asked = []

    def find(words, lines, short, around, open_, key, model):
        asked.append(short)
        return [(later[5]["start"], later[13]["end"])], "300 dollars", 0.0

    monkeypatch.setattr(far, "find", find)
    everything = {"play": [{"from": 1, "to": 3}]}
    with_result = {"play": [{"from": 1, "to": 1}, {"from": 5, "to": 5}]}
    answers = [everything] * (3 if marks[0] == 4 else 1) + ([with_result] if marks[0] == 4 else [])
    cut, _, questions = stage([*first, *later], *answers, segment={"start_time": "00:10", "end_time": "00:20", "hook_title": "Kites"}, marks=marks)
    assert bool(asked) is (marks[0] == 4)
    if jumps:
        assert cut.text == f"{SETUP[0]} {RESULT[1]}"
        assert len(cut.keep_ranges) == 2 and cut.keep_ranges[0][1] < 20 < 900 < cut.keep_ranges[1][0]
        lines = "\n".join(p for p in questions[-1] if isinstance(p, str))
        assert "later in the same recording" in lines and "5> [" in lines and "300 dollars" in lines and " s without words)" not in lines
    else:
        assert cut.keep_ranges[-1][1] < 30 and "sold" not in cut.text


def test_a_jump_that_ends_one_sentence_too_late_is_not_lost(stage, monkeypatch):  # noqa: F811
    first, later = two_parts()
    stage.lasts = 1000.0
    monkeypatch.setattr(far, "find", lambda *_args: ([(later[5]["start"], later[-1]["end"])], "300 dollars", 0.0))
    answers = [{"play": [{"from": 1, "to": 3}]}] * 3 + [{"play": [{"from": 1, "to": 1}, {"from": 5, "to": 6}]}]
    cut, _, _ = stage([*first, *later], *answers, segment={"start_time": "00:10", "end_time": "00:20", "hook_title": "Kites"}, marks=(4, 4, 4, 3, 8))
    assert cut.text == f"{SETUP[0]} {RESULT[1]}"


def test_a_result_the_editor_left_out_is_pointed_at(stage, monkeypatch):  # noqa: F811
    words = spoken([*SETUP, RESULT[1]])
    monkeypatch.setattr(far, "find", lambda *a: ([(words[-9]["start"], words[-1]["end"])], "300 dollars", 0.0))
    left_out = {"play": [{"from": 1, "to": 3}]}
    cut, _, questions = stage(words, *[left_out] * 3, {"play": [{"from": 1, "to": 1}, {"from": 4, "to": 4}]}, marks=(4, 4, 4, 8))
    assert cut.text == f"{SETUP[0]} {RESULT[1]}"
    lines = "\n".join(p for p in questions[-1] if isinstance(p, str))
    assert "\n4> [" in lines and "in the same recording, far from" not in lines


def test_a_run_never_goes_on_over_the_minutes_between_two_parts():
    assert story._apart([(0, 3), (5, 12)], {8: "later"}) == [(0, 3), (5, 7), (8, 12)]
    assert story._apart([(8, 12)], {8: "later"}) == [(8, 12)]


def test_a_partial_download_holds_the_passage_and_knows_its_place():
    segment = {"start_time": "01:00", "end_time": "01:30", STORY_FAR_KEY: {"settled": "300 dollars", "at": [[900.5, 906.0], [2000.0, 2004.0], ["x", 3], [5.0, 4.0]]}}
    assert ranges_from_segments([segment]) == [(60.0, 90.0), (894.0, 914.0), (1994.0, 2012.0)]
    local = localize_segment(segment, TimeMap((TimeSpan(50.0, 100.0, 0.0), TimeSpan(890.0, 920.0, 50.0))))
    assert far_passages(local) == [(60.5, 66.0, 50.0, 80.0)] and local[STORY_FAR_KEY]["settled"] == "300 dollars"
    assert segment[STORY_FAR_KEY]["at"][0] == [900.5, 906.0]


def test_the_room_around_a_passage_stays_in_its_part_and_clear_of_the_short():
    assert far.with_room([(105.0, 110.0), (900.0, 905.0)], (10.0, 100.0), 1000.0) == [(100.0, 118.0, 100.0, 1000.0), (894.0, 913.0, 100.0, 1000.0)]
    assert far.with_room([(60.5, 66.0, 58.0, 70.0), (20.0, 30.0)], (0.0, 50.0), 1000.0) == [(58.0, 70.0, 58.0, 70.0)]


def test_where_it_is_settled_is_noted_before_the_download(stage, monkeypatch, tmp_path):  # noqa: F811
    stage(spoken(SENTENCES), {"play": [{"from": 2, "to": 5}]})
    monkeypatch.setenv("STORY_CUT", "on")
    monkeypatch.setattr(story, "ask", lambda *a, **k: {"play": [{"from": 2, "to": 5}], "first_words": "", "last_words": ""})
    monkeypatch.setattr(far, "find", lambda *a: ([(700.0, 705.0)], "It flies", 0.0))
    segment = {"start_time": "00:20", "end_time": "00:24"}
    story.plan_reach(tmp_path / "a.m4a", [segment], 60.0, lambda s: True)
    assert segment[STORY_FAR_KEY] == {"settled": "It flies", "at": [[700.0, 705.0]]}
    assert (694.0, 713.0) in ranges_from_segments([segment])

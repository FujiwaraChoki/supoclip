"""Lines written into a film without a voice (``media.written``)."""

import pytest

from src.media import written
from src.media.caption_paint import PaintBox


def _box(x0, y0, x1, y1, start, end, line=0.05):
    return PaintBox(start=start, end=end, x0=x0, y0=y0, x1=x1, y1=y1, line=line)


def test_a_line_is_read_out_while_it_stands_and_its_last_word_stays():
    words = written.spread("Trim the ends", 2.0, 8.0)
    assert [w["text"] for w in words] == ["Trim", "the", "ends"]
    assert words[0]["start"] == 2.0 and words[1]["start"] == pytest.approx(2.42)
    assert words[-1]["end"] == 8.0


def test_a_short_stand_makes_the_words_quicker_and_never_longer_than_it():
    words = written.spread("one two three four five six seven eight nine ten", 0.0, 1.0)
    assert words[-1]["end"] == 1.0 and words[-1]["start"] < 1.0


def test_a_line_ends_where_the_next_begins_and_as_a_sentence():
    words = written.captions([{"text": "Lift the skin", "start": 0.0, "end": 5.0}, {"text": "Pull it through!", "start": 3.0, "end": 6.0}])
    assert words[2]["text"] == "skin." and words[2]["end"] == pytest.approx(3.0 - written.GAP)
    assert words[-1]["text"] == "through!"


def test_lines_headings_and_left_overs_go_and_a_logo_stays():
    line, heading, rest, logo = _box(.1, .8, .5, .86, 1.2, 4.0), _box(.0, .02, .3, .1, 1, 4, .06), _box(.3, .8, .6, .86, 5.0, 5.4), _box(.9, .02, .99, .06, 0, 10)
    answer = {"texts": [
        {"text": "Lift the skin", "kind": "line", "first": 2, "last": 4, "box": [100, 800, 500, 860]},
        {"text": "KNOT TIE", "kind": "heading", "first": 2, "last": 4, "box": [0, 20, 300, 100]},
        {"text": "CHANNEL", "kind": "other", "first": 1, "last": 10, "box": [900, 20, 990, 60]},
    ]}
    lines, gone = written.placed(answer, [i + 0.5 for i in range(10)], [line, heading, rest, logo])
    assert [(entry["text"], entry["start"], entry["end"]) for entry in lines] == [("Lift the skin", 1.2, 4.0)]
    assert gone == [line, heading, rest]


def test_a_place_without_any_writing_is_no_line():
    answer = {"texts": [{"text": "Lift", "kind": "line", "first": 1, "last": 2, "box": [100, 100, 200, 200]}]}
    assert written.placed(answer, [0.5, 1.5], []) == ([], [])


def test_a_film_that_cannot_be_read_stays_as_it_was(tmp_path):
    path = tmp_path / "a.mp4"
    path.write_bytes(b"nothing")
    assert written.take(path) == [] and path.read_bytes() == b"nothing"


def test_a_line_that_was_cut_into_goes_and_is_not_repeated():
    box = _box(.1, .8, .5, .86, 1.0, 2.0)
    answer = {"texts": [{"text": "Away from you around the holder", "kind": "part", "first": 1, "last": 2, "box": [100, 800, 500, 860]}]}
    assert written.placed(answer, [0.5, 1.5, 2.5], [box]) == ([], [box])

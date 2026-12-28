"""Subtitles written beside whoever speaks, at any height (``media/source_captions.roaming_captions``)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.media import source_captions as sc
from src.media.caption_paint import PaintBox

SAID = [["you", "want", "people"], ["the", "right", "thing"], ["your", "family"], ["some", "evil"], ["heartless", "person"], ["where", "she"], ["tell", "them"]]


def box(at, y0=0.4, tall=0.06, seconds=1.0):
    return PaintBox(at, at + seconds, 0.1, y0, 0.5, y0 + 0.1, tall)


def heard(moment):
    return SAID[min(int(moment // 2), len(SAID) - 1)]


def found(written, duration=14.0, colours={}):
    return sc.roaming_captions([*written], lambda one, moment: (written[one], colours.get(one, (250, 250, 250))), heard, duration)


def subtitles(tall=0.06):
    return {box(2.0 * i, 0.2 + 0.1 * (i % 5), tall): words for i, words in enumerate(SAID)}


def test_lines_that_say_the_speech_here_and_there_are_captions_to_paint_out():
    captions = found(subtitles())
    assert captions is not None and captions.kind == "speech" and captions.paintable == (captions,)
    assert captions.lines == tuple(subtitles()) and captions.band == sc.ROAMING_ROWS


def test_a_sign_beside_them_stays_and_a_line_nobody_could_read_goes():
    sign, unread, wall, far = box(5.0, 0.1), box(6.5, 0.7), box(6.5, 0.1, 0.03), box(40.0)
    captions = found({**subtitles(), sign: ["remains", "missing", "woman"], unread: [], wall: [], far: []})
    assert unread in captions.lines and not {sign, wall, far} & set(captions.lines)


def test_the_other_line_of_a_subtitle_goes_with_it():
    garbled, elsewhere = box(2.0, 0.39), PaintBox(2.0, 3.0, 0.7, 0.39, 0.95, 0.49, 0.06)
    captions = found({**subtitles(), garbled: ["wrn", "leters"], elsewhere: ["club", "duclay"]})
    assert garbled in captions.lines and elsewhere not in captions.lines


def test_the_colour_of_the_letters_tells_and_a_graphic_long_after_them_stays():
    missed, white, card = box(3.0, 0.8), box(9.0, 0.8), box(30.0)
    written = {**subtitles(), missed: ["didn", "let"], white: ["actual", "photo"], card: SAID[-1]}
    captions = found(written, colours={one: (20, 220, 250) for one in written if one is not white})
    assert missed in captions.lines and not {white, card} & set(captions.lines)


def test_an_explainers_key_words_are_no_subtitles():
    assert found({box(2.0 * i): words[:1] for i, words in enumerate(SAID)}) is None, "single words"
    assert found(dict(list(subtitles().items())[:5])) is None, "a few"
    assert found(subtitles(), duration=60.0) is None, "now and then"
    assert found({one: ["other", "words"] for one in subtitles()}) is None


def test_the_lines_that_were_read_are_the_ones_painted(tmp_path, monkeypatch):
    captions = found(subtitles())
    monkeypatch.setattr(sc, "track_caption_boxes", lambda *a, **k: 1 / 0)
    assert sc._follow_lines(tmp_path / "v.mp4", captions, 1920, 1080, 14.0, {}) == list(captions.lines)


def test_a_few_words_shouted_in_one_strong_colour_are_captions():
    """A creator writes two of thirty lines, large and yellow, at the lower edge. A label beside them is none."""
    def low(at, x0=0.3, x1=0.7):
        return PaintBox(at, at + 1.0, x0, 0.84, x1, 0.94, 0.06)

    one, two, label, short = low(0.0), low(4.0), low(8.0, 0.7, 0.98), low(6.0)
    written = {one: SAID[0], two: SAID[2], label: SAID[4], short: ["yeah"]}
    yellow = {each: (2, 248, 250) for each in written}
    captions = found(written, 60.0, yellow)
    assert captions is not None and captions.lines == (one, two, short) and captions.paintable == (captions,)
    assert sc.spoken_lines(captions) == captions
    assert found(written, 60.0) is None, "white words are too often part of the picture"
    assert found({one: SAID[0], short: ["yeah"]}, 60.0, yellow) is None, "one line alone"


def test_a_passage_with_the_creators_own_captions_is_captioned_once():
    """Some creators write along for a few sentences only, taller than a subtitle and in letters that are read badly."""
    def line(at, y0=0.72, tall=0.09, x0=0.3, x1=0.7):
        return PaintBox(at, at + 1.0, x0, y0, x1, y0 + tall, tall)

    row = [line(20.0 + 2 * i) for i in range(4)]
    pieces = [["fmily"], ["evil"], ["heartless"], ["thim"]]
    pieces[0], pieces[3] = ["family"], []
    said = {20: SAID[2], 22: SAID[3], 24: SAID[4], 26: SAID[6]}

    def seen(written):
        return sc.roaming_captions([*written], lambda one, moment: (written[one], (250, 250, 250)), lambda moment: said.get(int(moment // 2) * 2, []), 60.0)

    captions = seen(dict(zip(row, pieces)))
    assert captions is not None and captions.lines == tuple(row) and sc.spoken_lines(captions) == captions
    assert seen(dict(zip(row, [pieces[0], ["exit"], ["parking"], pieces[2]]))) is None, "signs that say something else"
    assert seen(dict(zip([line(20.0 + 2 * i, 0.3 + 0.12 * i) for i in range(4)], pieces))) is None, "labels at other heights"
    assert seen(dict(zip([line(20.0 + 2 * i, x0=0.05, x1=0.35) for i in range(4)], pieces))) is None, "at the side"


def _band(top, bottom, kind="speech", shown=(1.0, 2.0, 3.0), **more):
    return sc.SourceCaptions((top, bottom), 0.3, 0.7, kind, 0.6, 1.0 if kind == "speech" else 0.0, shown, (), **more)


def test_a_question_on_a_card_is_not_painted_over_while_it_is_read_out():
    card = replace(_band(0.71, 0.82), more=(_band(0.82, 0.93, "text"),))
    assert sc.spoken_lines(card) is None
    apart = replace(_band(0.71, 0.82), more=(_band(0.9, 0.97, "text", shown=(9.0, 11.0)),))
    assert sc.spoken_lines(apart).band == (0.71, 0.82)


def test_captions_at_the_very_bottom_can_go_with_the_rows_they_stand_on():
    assert sc.caption_strip(_band(0.87, 1.0)) == pytest.approx(0.142)
    assert sc.caption_strip(_band(0.7, 0.8)) == 0.0
    assert sc.caption_strip(_band(0.87, 1.0, "text")) > 0, "a fancy type that is hardly read"
    assert sc.caption_strip(_band(0.87, 1.0, "text", held=0.9)) == 0.0 == sc.caption_strip(_band(0.87, 1.0, "static"))
    assert sc.caption_strip(_band(0.87, 1.0, "text", mixed=True)) == 0.0, "a score bar"
    assert sc.caption_strip(replace(_band(0.87, 1.0), more=(_band(0.1, 0.2),))) == 0.0, "captions above as well"
    assert sc.caption_strip(None) == 0.0

"""Cutting what a clip can do without (``media/tighten.py``)."""

from __future__ import annotations

import pytest

from src.edit_fx.contracts import EditStyle
from src.media import tighten
from src.media.render_ranges import RenderRanges

WORDS = [{"text": text, "start": index * 0.5, "end": index * 0.5 + 0.4} for index, text in enumerate("so um kites crash because their tail is short".split())]


@pytest.fixture
def transcript(monkeypatch):
    def between(data, start, end):
        return [word for word in data["words"] if word["end"] > start and word["start"] < end]

    monkeypatch.setattr(tighten, "load_cached_transcript_data", lambda path: {"words": WORDS})
    monkeypatch.setattr(tighten, "get_absolute_words_in_range", between)
    monkeypatch.setattr(tighten, "keep_ranges_transcript_text", lambda path, ranges: " ".join(
        word["text"] for start, end in ranges for word in between({"words": WORDS}, start, end)))
    monkeypatch.setattr(tighten.fleece, "model_key", lambda: "test-key")


def resolved(*ranges, **more):
    return RenderRanges(keep_ranges=list(ranges), text="as it was", output_offsets=None, bounds=(ranges[0][0], ranges[-1][1]), **more)


def answering(monkeypatch, *cuts, asked=None):
    def run(stage, arguments, **options):
        if asked is not None:
            asked.append((stage, arguments, options["env"]))
        return {"ok": True, "cuts": [{"from": a, "to": b} for a, b in cuts], "usage": {"costUsd": 0.001}}

    monkeypatch.setattr(tighten.fleece, "_run", run)


def test_words_go_with_half_of_the_gap_around_them(transcript, monkeypatch, tmp_path):
    asked = []
    answering(monkeypatch, (0, 1), (5, 6), asked=asked)
    out = tighten.tighten(tmp_path / "talk.mp4", resolved((0.0, 4.4)), "Why kites crash")
    assert out.keep_ranges == [pytest.approx((0.95, 2.45)), pytest.approx((3.45, 4.4))]
    assert out.text == "kites crash because is short" or out.text.startswith("kites crash because")
    assert out.bounds == pytest.approx((0.95, 4.4))
    (stage, arguments, env), = asked
    assert stage == "tighten" and "--title=Why kites crash" in arguments and env == {"FLEECE_MODEL_KEY": "test-key"}


def test_ranges_that_are_already_cut_keep_their_edges():
    ranges = [(0.0, 1.95), (2.0, 4.4)]
    words = [{**word, "range": 0 if word["start"] < 1.95 else 1} for word in WORDS]
    assert tighten.without(ranges, words, [{"from": 2, "to": 3}]) == [pytest.approx((0.0, 0.95)), (2.0, 4.4)]
    assert tighten.without(ranges, words, [{"from": 0, "to": 3}]) == [(2.0, 4.4)], "a range that is empty goes"
    assert tighten.without(ranges, words, [{"from": 0, "to": 8}]) == []


@pytest.mark.parametrize("cuts", [[], [(0, 8)], [(3, 99)], [(4, 2)]])
def test_no_cut_or_an_impossible_one_leaves_the_clip_alone(transcript, monkeypatch, tmp_path, cuts):
    answering(monkeypatch, *cuts)
    before = resolved((0.0, 4.4))
    assert tighten.tighten(tmp_path / "talk.mp4", before, None) is before


def test_trouble_with_the_model_leaves_the_clip_alone(transcript, monkeypatch, tmp_path):
    def run(*_, **__):
        raise tighten.fleece.FleeceError("tighten", "timeout")

    monkeypatch.setattr(tighten.fleece, "_run", run)
    before = resolved((0.0, 4.4))
    assert tighten.tighten(tmp_path / "talk.mp4", before, None) is before


def test_a_teaser_from_later_in_the_clip_is_not_taken_for_a_repetition(transcript, monkeypatch, tmp_path):
    monkeypatch.setattr(tighten.fleece, "_run", lambda *_, **__: pytest.fail("asked"))
    before = resolved((3.0, 4.4), (0.0, 4.4))
    assert tighten.tighten(tmp_path / "talk.mp4", before, None) is before


def test_only_moments_the_analysis_chose_and_only_with_graphics(monkeypatch):
    monkeypatch.setattr(tighten.fleece, "available", lambda: True)
    style, cleanup = EditStyle(intensity="bold", graphics=True), {"cut_long_pauses": True}
    assert tighten.wanted({"start_time": "00:00"}, style, cleanup)
    for segment in ({"planned": True}, {"keep_ranges": [[0, 1]]}, {"source_ranges": [[0, 1]]}):
        assert not tighten.wanted(segment, style, cleanup)
    assert not tighten.wanted({}, EditStyle(intensity="bold"), cleanup)
    assert not tighten.wanted({}, EditStyle(intensity="subtle", graphics=True), cleanup)
    assert not tighten.wanted({}, style, {"cut_long_pauses": False}) and not tighten.wanted({}, style, None)
    monkeypatch.setattr(tighten.fleece, "available", lambda: False)
    assert not tighten.wanted({}, style, cleanup)

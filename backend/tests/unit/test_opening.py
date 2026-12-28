"""The first seconds of a short, read by a stranger (``media/opening.py``)."""

from __future__ import annotations

import pytest

from src.media import opening

SAID = "And now we put it in the water and wait. It took a week to build this one.".split()


@pytest.fixture
def read(monkeypatch):
    def run(answer, headline="Will it float?", title="I built a LEGO cruise ship", before=("Hello",)):
        monkeypatch.setattr(opening, "ask", lambda *a, **k: {"stranger": "What floats.", "from": 0, "ends": "", "headline": headline, "gives_away": False, "cost": 0.1, **answer})
        first, new, cost = opening.read(SAID, before, headline, title, "k", "m")
        assert cost == 0.1
        return first, new
    return run


def test_what_is_missing_goes_into_the_headline(read):
    assert read({"headline": "“Will the LEGO ship  float?”"}) == (0, "Will the LEGO ship float?")


@pytest.mark.parametrize("answer", [
    {"headline": "Model boats: will it float?"},
    {"headline": "The LEGO ship sinks", "gives_away": True},
    {"headline": "Will the LEGO ship float?", "stranger": ""},                  # nothing was missing
    {"headline": "Will the LEGO Titanic float?"},                               # nobody said that
    {"headline": "Will the 300 pound LEGO ship float?"},
    {"headline": "Schwimmt das? Плывёт ли корабль из кубиков"},                 # other letters
    {"headline": "Will the ship that he built out of LEGO in a week float?"},   # nobody reads that much
    {"headline": "Will the LEGO cruise ship built throughout one week float underwater?"},     # nor can it be drawn whole
    {"headline": ""},
])
def test_a_headline_that_is_no_better_is_not_taken(read, answer):
    assert read(answer) == (0, "Will it float?")


def test_names_are_known_from_what_was_said_and_what_a_sport_is_called_is_no_guess(read):
    assert read({"headline": "Will Marta's F1 boat float?"}, before=("Marta",))[1] == "Will Marta's F1 boat float?"


def test_only_a_short_wind_up_can_go(read):
    assert read({"from": 4})[0] == 4
    assert read({"from": 12})[0] == 0 and read({"from": -1})[0] == 0

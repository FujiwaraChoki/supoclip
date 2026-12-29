"""From observations to styles: the live guess, the checks on the model's answer, and the settings."""

import pytest

from src.style_learning.group import SAME_LOOK, Comparison, FoundStyle, LiveGroups, alike, apart, checked, find_styles
from src.style_learning.settings import style_settings
from tests.fixtures.style_learning import BIG, CARD, QUIET, observed


def named(name, clips, cannot=()):
    return FoundStyle(name=name, clips=list(clips), cannot_match=list(cannot), planner_note="Cuts on every sentence.")


def test_the_third_clip_of_a_look_completes_it_and_only_that_one():
    groups, told = LiveGroups(), []
    looks = [BIG, QUIET, {**BIG, "size": 92, "highlight_color": "#2BD96C"}, BIG, BIG, QUIET, QUIET]
    for number, captions in enumerate(looks):
        told.append(groups.add(str(number), observed(captions), len(looks) - number - 1)[:3])
    assert told == [(0, "look", "first"), (1, "look", "first"), (0, "look", "again"), (0, "found", "third"),
                    (0, "look", "again"), (1, "look", "again"), (1, "found", "third")]


def test_a_look_that_cannot_become_a_style_any_more_is_odd_until_it_finds_company():
    groups = LiveGroups()
    for number in range(3):
        groups.add(f"big-{number}", observed(BIG), 9 - number)
    assert groups.add("odd", observed(None), 1) == (None, "odd", "alone", [])
    assert groups.add("odd-too", observed(None), 0) == (1, "look", "again", ["odd"])


def test_a_restarted_job_goes_on_with_the_groups_it_had():
    groups = LiveGroups()
    for clip, captions, index in (("a", BIG, 0), ("b", QUIET, 1), ("c", BIG, 0), ("odd", None, None)):
        groups.restore(clip, observed(captions), index)
    assert groups.add("d", observed(BIG), 3)[:2] == (0, "found")
    assert groups.add("e", observed({**BIG, "background": "#000000", "case": "as_spoken", "color": "#FF0000"}), 5)[0] == 2


def test_the_models_styles_are_made_to_fit_the_rules():
    clips = [observed(BIG)] * 5 + [observed(QUIET)] * 6
    styles = checked([
        named("Big and green", [1, 2, 3, 3, 99, 0]), named("big AND green", [3, 6, 7, 8, 9], ["a", " ", "b", "c", "d"]),
        named("Too small", [4, 5]), named("Taken", [6, 7, 8])], clips, "en")
    # Clips it left out join the style they look like.
    assert [(style.name, style.clips) for style in styles] == [("big AND green", [5, 6, 7, 8, 9, 10]), ("Big and green 2", [0, 1, 2, 3, 4])]
    assert styles[0].cannot_match == ["a", "b", "c"]


def test_an_unusable_answer_falls_back_to_what_measures_alike():
    clips = [observed(BIG), observed(QUIET), observed(BIG), observed(QUIET), observed(BIG), observed(QUIET), observed(BIG), observed(None)]
    styles = checked([named("Nonsense", [40, 41, 42])], clips, "de")
    assert [(style.name, style.clips) for style in styles] == [("Stil 1", [0, 2, 4, 6]), ("Stil 2", [1, 3, 5])]
    assert alike([observed(BIG), observed(QUIET), observed(None)]) == [] and checked([], clips[:2], "en") == []


PINK = {**QUIET, "highlight": "spoken", "highlight_color": "#FE2B57"}
AMBER = {**QUIET, "highlight": "spoken", "highlight_color": "#FCB703"}


class Answers:
    """A model that finds these styles, one answer for each question."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    async def ask(self, _system, content, _answer, *, effort):
        self.asked.append(content)
        return Comparison(styles=self.answers.pop(0))


async def test_a_model_that_stops_at_the_first_style_is_asked_about_the_rest():
    looks = [BIG, PINK, AMBER] * 3 + [None]
    clips = [(f"{number}.mp4", observed(captions)) for number, captions in enumerate(looks)]
    model = Answers([named("Big", [1, 4, 7])], [named("Pink words", [1, 3, 5])])
    styles = await find_styles(model, clips, "en")
    # The second question is about the seven clips left; what it still leaves out is a style because it measures alike.
    assert [(style.name, style.clips) for style in styles] == [("Big", [0, 3, 6]), ("Pink words", [1, 4, 7]), ("Style 3", [2, 5, 8])]
    assert "measured_alike: [[1, 4, 7], [2, 5, 8], [3, 6, 9]]" in model.asked[0] and "0.mp4" not in model.asked[1]
    complete = Answers([named("Big", [1, 4, 7]), named("Pink", [2, 5, 8]), named("Amber", [3, 6, 9])])
    assert len(await find_styles(complete, clips, "en")) == 3 and len(complete.asked) == 1


def test_small_misreadings_dont_split_a_look_but_colours_do():
    misread = {**AMBER, "background": "#171719", "case": "lower"}
    assert apart(observed(AMBER), observed(misread)) < SAME_LOOK < apart(observed(AMBER), observed(PINK))


def test_a_styles_settings_are_what_most_of_its_clips_do():
    clips = [
        observed({**BIG, "size": 96, "highlight_color": "#22E06B"}, CARD), observed({**BIG, "size": 104, "highlight_color": "#25DD6B"}, CARD),
        observed({**BIG, "size": 100, "position": 0.73, "highlight_color": "#24DE6A"}, None, longest_pause=0.7),
        # One clip that is different in everything changes nothing.
        observed({**QUIET, "position": 0.3, "background": "#FF0000"}, {**CARD, "style": "plain", "stay": True}, cuts_per_minute=90.0, framing="borders", length_seconds=200.0, longest_pause=4.0),
    ]
    settings = style_settings(clips, "Cuts on every sentence.")
    look = settings["edit_style"]["look"]
    assert {key: look["captions"][key] for key in ("font", "case", "highlight", "highlight_color", "background", "outline", "max_words")} == {
        "font": "Anton", "case": "upper", "highlight": "spoken", "highlight_color": "#24DE6A", "background": None, "outline": 8, "max_words": 3}
    assert look["captions"]["size"] == 98 and look["captions"]["position"] == pytest.approx(0.72, abs=0.01)
    assert look["title"]["show"] and look["title"]["style"] == "card" and not look["title"]["stay"]
    assert look["pace"] == "normal" and look["notes"] == "Cuts on every sentence."
    assert settings["edit_style"]["intensity"] == "bold" and settings["caption_template"] == "hormozi"
    assert settings["output_format"] == "vertical" and settings["clip_length"] == "short"
    assert settings["cut_long_pauses"] and settings["pause_threshold_ms"] == 600
    assert settings["font_options"] == {"font_color": "#FFFFFF", "font_family": "Anton-Regular", "font_size": 72}


def test_clips_without_captions_or_with_wandering_ones():
    bare = style_settings([observed(None, cuts_per_minute=0.0, longest_pause=None, framing="original", length_seconds=length)
                           for length in (20.0, 50.0, 100.0)])
    assert bare["add_subtitles"] is False and bare["edit_style"]["look"]["title"]["show"] is False
    assert bare["edit_style"]["look"]["pace"] == "slow" and bare["edit_style"]["intensity"] == "subtle"
    assert bare["output_format"] == "original" and bare["clip_length"] == "auto" and "cut_long_pauses" not in bare
    wandering = style_settings([observed({**BIG, "position": place}) for place in (0.2, 0.5, 0.8)])
    assert wandering["edit_style"]["look"]["captions"]["position"] == "auto"


def test_values_out_of_range_are_brought_into_it():
    captions = {**BIG, "size": 400, "outline": 60, "position": 0.99, "max_words": 40}
    look = style_settings([observed(captions, {**CARD, "size": 10, "position": 0.0})] * 3)["edit_style"]["look"]
    assert (look["captions"]["size"], look["captions"]["outline"], look["captions"]["position"], look["captions"]["max_words"]) == (160, 16, 0.92, 10)
    assert (look["title"]["size"], look["title"]["position"]) == (36, 0.06)

"""The title review of a clip with Fleece's graphics: a true but dull title is replaced as well."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import ai, fleece_titles, hook_titles
from src.fleece_titles import ReviewedTitle, TitleReview
from src.hook_titles import SpokenLine, TitledClip


def _talk(title: str) -> TitledClip:
    """Thirty seconds that two people talk through."""
    return TitledClip(
        title,
        (
            SpokenLine(0.0, 9.0, "We have to drive back to the harbor tonight and find a buyer for the boat."),
            SpokenLine(9.0, 10.0, "Nobody there knows us, so we can walk in, sell it and be gone before morning."),
            SpokenLine(19.0, 11.0, "And if the first buyer says no, there are three more on the same street."),
        ),
        30.0,
    )


def _sanitize(raw, source_text=None):
    return ai.sanitize_hook_title(raw, source_text=source_text)


def _decision(clip: int, verdict: str, title: str = "") -> ReviewedTitle:
    return ReviewedTitle(clip=clip, evidence="checked", moment="told", options=[], risk="nothing", verdict=verdict, title=title)


def test_the_prompt_asks_for_the_truth_first_and_then_for_a_reason_to_stop():
    prompt = fleece_titles.build_title_review_system_prompt()
    assert "first write the evidence" in prompt and "exact spoken language and script" in prompt
    assert "worth stopping for" in prompt and "Reporting on the clip" in prompt
    assert "their own words from one line" in prompt
    assert list(ReviewedTitle.model_fields) == ["clip", "evidence", "moment", "options", "risk", "verdict", "title"]
    assert not any(field.is_required() is False for field in ReviewedTitle.model_fields.values())


def test_its_request_never_asks_for_the_other_reviews_verdicts():
    clip = TitledClip(
        "They are selling the boat tonight",
        (*_talk("").lines, SpokenLine(30.0, 4.0, "He said they are selling the boat tonight.")), 36.0)
    assert "rewritten\" or" in hook_titles.build_title_review_prompt([clip])
    prompt = fleece_titles.build_title_review_prompt([clip])
    assert prompt.startswith("Check these clip titles and write better ones.")
    assert "It cannot stay as it is." in prompt and "rewritten\" or" not in prompt


def test_the_review_keeps_replaces_and_withholds():
    clips = [_talk("Leaving the harbor with the boat"), _talk("Back to the harbor"), _talk("The boat sinks"), _talk("Four buyers on one street")]
    review = TitleReview(titles=[
        _decision(1, "show", '"Driving back to the harbor to sell the boat."'), _decision(2, "show", "Back to the harbor"), _decision(3, "none")])
    assert fleece_titles.apply_title_review(clips, review, _sanitize) == [
        "Driving back to the harbor to sell the boat", "Back to the harbor", None, "Four buyers on one street"]


@pytest.mark.asyncio
async def test_only_a_clip_with_graphics_gets_it(monkeypatch, fleece_clip):
    asked = AsyncMock(return_value=SimpleNamespace(output=TitleReview(titles=[_decision(1, "show", "Three more buyers on one street")])))
    monkeypatch.setenv("HOOK_TITLE_REVIEW", "on")
    monkeypatch.setattr(ai, "get_hook_title_agent", lambda: SimpleNamespace(run=asked))
    lines = ai._parse_transcript_lines("[00:00 - 00:30] And if the first buyer says no, there are three more on the same street, one next to the other.")
    segment = ai.TranscriptSegment(start_time="00:00", end_time="00:30", text="spoken text here", hook_title="A buyer says no")

    assert (await ai.review_hook_titles([segment], lines))[0].hook_title == "Three more buyers on one street"
    assert "write better ones" in asked.await_args.args[0]
    assert ai._title_reviewer() is fleece_titles


def test_every_other_clip_keeps_the_plain_review():
    assert ai._title_reviewer() is hook_titles

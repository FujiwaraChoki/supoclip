"""Editing on the source clock, including a story with no speaker labels."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
import json

import pytest

from src import highlight_review as review
from src.clip_duration import clip_duration
from src.media.render_ranges import resolve_render_ranges
from src.workflows.units import build_units


def _speech(lines):
    words = []
    for i, line in enumerate(lines):
        tokens = line.split()
        step = 3800 // len(tokens)
        for k, token in enumerate(tokens):
            start = i * 4000 + k * step
            words.append({"text": token, "start": start, "end": start + step - 20})
    return {"words": words}


def _demo():
    return _speech([
        "We tested a folding canoe.", "The parking lot was full.",
        "It started raining again.", "We went down a path.",
        "We found a nice beach.", "We pushed off from shore.",
        "It stayed afloat at first.", "The bottom started to leak.",
        "The hinge had split open.", "We swam back to shore.",
        "We dried off in the sun.", "Time for the next test.",
    ])


def _edit(**changes):
    return review.Edit(**{
        "draft": 1, "setup": 1, "attempt": 6, "payoff": 8,
        "runs": [{"first": 1, "last": 1}, {"first": 6, "last": 10}],
        "title": "A canoe that folds", "experience": None, **changes,
    })


def _draft():
    return {"start_time": "00:24", "end_time": "00:40", "text": "Rough cut",
            "hook_start_time": "00:27", "hook_end_time": "00:29"}


@pytest.mark.parametrize("long_proposal", [False, True])
async def test_setup_and_result_fit_with_no_padding_or_replayed_hook(tmp_path, monkeypatch, long_proposal):
    data = _demo()
    source = tmp_path / "example.mp4"
    source.with_suffix(".transcript_cache.json").write_text(json.dumps(data))
    edit = _edit()
    if long_proposal:
        edit.runs[0].last = 4
        edit.runs[1].last = 12
    ask = AsyncMock(return_value=[edit])
    monkeypatch.setattr(review, "_ask", ask)
    result, = await review.review_highlights(
        [_draft()], data, None, "short", "Show the failure.", SimpleNamespace(highlight_review=True)
    )
    assert json.loads(ask.await_args.args[-1])["creator_direction"] == "Show the failure."
    assert result["hook_start_time"] is None and result["hook_end_time"] is None
    assert result["editorial_cut"]
    assert len(result["source_ranges"]) == 2
    assert result["text"].startswith("We tested a folding canoe. We pushed off")
    assert result["text"].endswith("We swam back to shore.")
    assert "parking" not in result["text"]
    rendered = resolve_render_ranges(source, result, {}, 30)
    assert rendered.text == result["text"]
    assert 15 <= sum(b - a for a, b in rendered.keep_ranges) <= 30
    assert rendered.keep_ranges[-1][1] < 40


@pytest.mark.parametrize("changes", [
    {"setup": -2}, {"attempt": 15}, {"payoff": 88}, {"setup": 2},
    {"payoff": 4}, {"attempt": 3},
    {"runs": [{"first": 5, "last": 8}, {"first": 1, "last": 10}]},
    {"runs": [{"first": 1, "last": 6}, {"first": 6, "last": 10}]},
    {"runs": [{"first": 1, "last": 1}, {"first": 6, "last": 18}]},
    {"runs": [{"first": 1, "last": 9}]},
    {"setup": 7, "attempt": 0, "runs": [{"first": 7, "last": 8}]},
    {"setup": 1, "attempt": 0, "payoff": 5, "runs": [{"first": 1, "last": 5}]},
])
def test_unsafe_ungrounded_or_wrong_length_proposal_keeps_draft(changes):
    index = build_units(_demo(), "")
    original = _draft()
    draft, = review._drafts(index, [original])
    assert review._rebuild(index, draft, original, _edit(**changes), clip_duration("short")) is original


@pytest.mark.parametrize("enabled", [False, True])
async def test_reported_question_keeps_reply_even_without_speakers(monkeypatch, enabled):
    data = _speech([
        "I thought it was a costume party.", "I spent all week making my own outfit.",
        "I went to work dressed as a penguin.", "I ran into the boss outside.",
        "She asked, what are you doing here?", "And I said, looking for the fish.",
        "That was a long time ago.",
    ])
    edit = _edit(attempt=0, payoff=5, runs=[{"first": 1, "last": 5}])
    ask = AsyncMock(return_value=[edit])
    monkeypatch.setattr(review, "_ask", ask)
    original = {"start_time": "00:00", "end_time": "00:19"}
    cut, = await review.review_highlights(
        [original], data, None, "short", None, SimpleNamespace(highlight_review=enabled)
    )
    assert ask.await_count == int(enabled)
    assert cut["text"].endswith("And I said, looking for the fish.")
    assert cut["source_ranges"][-1][-1] < 24


def test_unrelated_question_and_new_topic_do_not_force_an_extension():
    data = _speech(["Are you ready for a surprise?", "This is a different topic."])
    assert review._reply(build_units(data, ""), 1) is None


def test_repeated_moments_are_compared_only_by_played_footage():
    first = {"source_ranges": [[0, 4], [30, 50]]}
    duplicate = {"source_ranges": [[31, 49]]}
    separate = {"source_ranges": [[6, 25]]}
    assert review._remove_repeats([first, duplicate, separate]) == [first, separate]


def test_explicit_cuts_and_action_do_not_enter_the_reviewer():
    index = build_units(_demo(), "")
    assert review._drafts(index, [
        {**_draft(), "source_ranges": [[1, 20]]}, {**_draft(), "hook_type": "action"},
    ]) == []


def _field_test():
    return build_units(_speech([
        "So, of course, we rented a folding boat.",
        "It was a long drive.", "There was a queue.",
        "I was worried about the hinges.", "We pushed off from shore.",
        "It floated perfectly.", "The water was clear.", "The lake was quiet.",
        "We started taking on water.", "The middle hinge cracked.",
        "The hinge really did crack.", "Tomorrow we are hiking.",
    ]), "")


def _field_edit(**changes):
    return _edit(
        attempt=5, payoff=9, title="The folding boat test",
        runs=[{"first": 1, "last": 3}, {"first": 5, "last": 11}],
        experience={"expectation": 4, "first_reaction": 6, "turn": 9, "detail": 10, **changes},
    )


def test_on_location_edit_sets_up_the_reversal_and_ends_on_the_evidence():
    index = _field_test()
    draft = review.Draft(1, 6, 11, 1, 12)
    cut = review._rebuild(index, draft, {}, _field_edit(), clip_duration("short"))
    assert cut["source_ranges"] == [list(index.range_seconds(a, b)) for a, b in [(1, 1), (4, 6), (9, 10)]]
    assert cut["text"].startswith("So, of course,")
    assert "worried" in cut["text"] and "floated perfectly" in cut["text"]
    assert "lake" not in cut["text"] and cut["text"].endswith("hinge cracked.")
    assert "floated" not in cut["experience_setup"]
    assert "cracked" in cut["experience_result"]
    # If there is space, keep the uninterrupted attempt and reaction.
    longer = review._rebuild(index, draft, {}, _field_edit(), clip_duration("auto"))
    assert len(longer["source_ranges"]) == 2 and "lake" in longer["text"]
    spoiler = _field_edit()
    spoiler.title = "The hinge cracked"
    assert not review._rebuild(index, draft, {}, spoiler, clip_duration("short"))["hook_title"]


@pytest.mark.parametrize("changes", [
    {"expectation": 0}, {"expectation": 5}, {"first_reaction": 10},
    {"turn": 4}, {"detail": 99}, {"detail": 7},
])
def test_inconsistent_on_location_beats_fall_back_to_regular_edit(changes):
    index = _field_test()
    draft = review.Draft(1, 6, 11, 1, 12)
    edit = _field_edit(**changes)
    expected = review._rebuild(index, draft, {}, edit.model_copy(update={"experience": None}), clip_duration("short"))
    assert review._rebuild(index, draft, {}, edit, clip_duration("short")) == expected


def test_prediction_before_the_attempt_is_hinted_only_when_visible_to_reviewer():
    index = build_units(_speech([
        "We thought the road would be empty.", "Now for the class.",
        "I figured making a bowl would be easy.", "I put clay on the wheel.",
        "It looked pretty good.", "Then the bottom fell out.",
    ]), "")
    draft = review.Draft(1, 4, 6, 2, 6)
    packet, _ = review._packet(index, [draft], clip_duration("short"), None)
    assert json.loads(packet)["possible_expectations"] == [3]
    assert review._rebuild(index, draft, {}, None, clip_duration("short")) == {}


def test_experiment_context_reaches_both_the_method_and_the_finding():
    lines = ["We tested two kinds of paint."] + ["We recorded the temperature."] * 16
    lines += ["The results surprised us.", "Only one panel faded.", "The others kept their color."]
    index = build_units(_speech(lines), "")
    setup, finding = review._drafts(index, [
        {"start_time": "00:00", "end_time": "00:23"},
        {"start_time": "01:08", "end_time": "01:19"},
    ])
    assert setup.right >= 18 and finding.left == 1
    data, _ = review._packet(index, [setup, finding], clip_duration("short"), None)
    packet = json.loads(data)
    assert "actual finding" in packet["key"]
    assert packet["duration_seconds"] == [15, 30]

    lines[17] = "We looked at both panels."
    other = build_units(_speech(lines), "")
    draft, = review._drafts(other, [{"start_time": "00:00", "end_time": "00:23"}])
    assert draft.right < 18


def test_budget_repair_requires_reviewed_split_and_all_anchors():
    lines = ["We tested two kinds of paint.", "We coated ten panels."] + ["We waited another day."] * 15
    lines += ["The results surprised us.", "Only one panel faded.", "The others kept their color."]
    index = build_units(_speech(lines), "")
    draft, = review._drafts(index, [{"start_time": "01:08", "end_time": "01:19"}])
    proposal = review.Edit(draft=1, setup=1, attempt=2, payoff=18, title="", experience=None,
                           runs=[review.Run(first=1, last=20)])
    bounds = clip_duration("short")
    assert review._fit_edit(index, draft, proposal, bounds) is None
    approved = proposal.model_copy(update={"approve_trial_split": True})
    runs, ranges = review._fit_edit(index, draft, approved, bounds)
    assert runs == [(1, 2), (18, 20)]
    declined = proposal.model_copy(update={"runs": [review.Run(first=a, last=b) for a, b in runs]})
    assert review._fit_edit(index, draft, declined, bounds) is None
    assert 15 <= sum(b - a for a, b in ranges) <= 30
    assert review._fit_edit(index, draft, approved.model_copy(update={"attempt": 5}), bounds) is None


async def test_trial_packet_requires_a_decision_in_the_existing_review(monkeypatch):
    lines = ["We tested two kinds of paint.", "We coated ten panels."] + ["We waited another day."] * 15
    lines += ["The results surprised us.", "Only one panel faded.", "The others kept their color."]
    index = build_units(_speech(lines), "")
    drafts = review._drafts(index, [{"start_time": "01:08", "end_time": "01:19"}])
    packet, shown = review._packet(index, drafts, clip_duration("short"), None)
    row, = json.loads(packet)["drafts"]
    assert row["trial_option"] == [[1, 2], [18, 20]]
    assert row["skip_units"] == [3, 17] and 15 <= row["play_seconds"] <= 30
    ask = AsyncMock(return_value=review.TrialReview(edits=[]))
    monkeypatch.setattr(review, "_run_review", ask)
    await review._ask(SimpleNamespace(), None, index, shown, packet)
    ask.assert_awaited_once()
    assert ask.await_args.args[1] is review.TrialReview
    assert review.TrialEdit.model_fields["approve_trial_split"].is_required()


def test_rounded_draft_keeps_complete_sentences_without_importing_a_rejected_jump():
    index = build_units(_demo(), "")
    draft = review.Draft(1, 2, 6, 1, 12)
    original = {"start_time": "00:04", "end_time": "00:23", "hook_title": "The boat"}
    cut = review._align_draft(index, draft, original, clip_duration("short"))
    assert cut["text"] == index.text(2, 6)
    assert cut["hook_title"] == original["hook_title"]
    assert len(cut["source_ranges"]) == 1 and cut["source_ranges"][0][1] > 23
    earlier = {**original, "start_time": "00:01"}
    assert review._align_draft(index, draft, earlier, clip_duration("short")) is earlier


def test_opening_teaser_can_use_a_single_reviewed_restatement_and_answer():
    question = "How do migrating birds navigate thousands of miles at night?"
    data = _speech(["An amazing annual journey.", "Let's look at the route.", "They leave each fall.",
                    question] + ["A different topic comes next."] * 22
                   + [question, "Some follow the stars.", "They learn the patterns.",
                      "Clouds can hide those patterns.", "Some also sense magnetic fields."])
    index = build_units(data, "")
    original = {"start_time": "00:00", "end_time": "00:15"}
    draft, = review._drafts(index, [original])
    assert draft.recap and draft.first == 27
    packet, _ = review._packet(index, [draft], clip_duration("short"), None)
    assert "different topic" not in packet
    edit = _edit(setup=27, attempt=0, payoff=28, runs=[{"first": 27, "last": 31}])
    cut = review._rebuild(index, draft, original, edit, clip_duration("short"))
    assert cut["text"] == index.text(27, 31)
    assert len(cut["source_ranges"]) == 1 and cut["source_ranges"][0][0] > 100

    jumps = [review.Run(first=27, last=28), review.Run(first=30, last=31)]
    for bad in (None, edit.model_copy(update={"runs": jumps}), edit.model_copy(update={"payoff": 27})):
        assert review._rebuild(index, draft, original, bad, clip_duration("short")) is original
    directed, = review._drafts(index, [original], allow_recap=False)
    assert not directed.recap and directed.first == 1


def test_already_answered_or_generic_questions_do_not_replace_the_original():
    for question in ("How do migrating birds navigate thousands of miles at night?", "Why is that?"):
        lines = [question, "They follow the stars."] + ["Another example."] * 22
        index = build_units(_speech(lines + [question] + ["Another detail."] * 6), "")
        assert review._question_recap(index, 1, 3) is None
    assert review._question_recap(index, 1, 1) is None

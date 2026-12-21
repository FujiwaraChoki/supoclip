"""Headline evidence, distant premises, audible starts and reaction timing."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import highlight_hooks as hooks, highlight_review as review
from src.clip_duration import clip_duration
from src.media.interview_layout import Segment, _reaction_push
from src.media.render_ranges import resolve_render_ranges
from src.workflows.units import build_units


def _hook(question, action=""):
    return hooks.Hook(clip=1, subject="canoe", tension="leak", question=question, action=action)


def _cut():
    return {"hook_title": "The test", "editorial_cut": True, "payoff_text": "The hinge split.",
            "text": "We tried a canoe. It started to leak. The hinge split."}


@pytest.mark.parametrize("bad", [
    "What happens next?", "The hinge split!", "We tried a canoe.",
    "Does this canoe cost $300?", "Where did the money go?",
    "How did this very very very very expensive little canoe start sinking?",
])
def test_rejects_generic_spoiler_replayed_and_unsubstantiated_headlines(bad):
    assert hooks._select_hook(_hook(bad), _cut()) is None


def test_common_words_do_not_supply_evidence_for_an_unrelated_hook():
    assert hooks._select_hook(_hook("Can this train fly?"), {"text": "Try this canoe."}) is None


def test_hook_question_uses_one_of_the_concrete_details():
    question = "Why did the canoe leak?"
    assert hooks._select_hook(_hook(question, "A canoe."), _cut()) == question
    assert hooks._select_hook(_hook("船はなぜ沈んだ？"), {"text": "この船は沈んだ。"}) == "船はなぜ沈んだ？"


def test_action_needs_a_repeated_unambiguous_objective_after_the_opening():
    goal = "Reach the summit"
    assert hooks._objective(["", goal, goal + "!"]) == "Can they reach the summit?"
    assert hooks._objective([goal] * 5) is None
    assert hooks._objective(["", goal, "Find the lake"]) is None
    assert hooks._objective(["", goal, ""]) is None
    assert hooks._objective(["", "Open the store", "Open the store"]) is None


async def test_hooks_cannot_change_story_and_never_use_unreliable_speech(monkeypatch):
    cfg = SimpleNamespace(highlight_review=True, highlight_hooks=True)
    drafts = [_cut(), {"text": "unreliable", "hook_type": "action", "action_reveal": 18}]
    question = "Why did the canoe leak?"
    proposal = AsyncMock(return_value=hooks.Hooks(hooks=[_hook(question)]))
    monkeypatch.setattr(hooks, "_run_review", proposal)
    result = await hooks.finish_hooks(drafts, None, "Short", cfg)
    assert result == [{**drafts[0], "hook_title": question}, drafts[1]]
    assert drafts[0]["hook_title"] == "The test"
    packet, = proposal.await_args.args[3]
    assert "unreliable" not in packet
    assert len(json.loads(packet)["clips"]) == 1
    cfg.highlight_review = False
    assert await hooks.finish_hooks(drafts, None, None, cfg) == drafts
    proposal.assert_awaited_once()


async def test_hook_timeout_preserves_the_reviewed_clip(monkeypatch):
    monkeypatch.setattr(hooks, "_run_review", AsyncMock(side_effect=TimeoutError))
    cfg = SimpleNamespace(highlight_review=True, highlight_hooks=True)
    assert await hooks.finish_hooks([_cut()], None, None, cfg) == [_cut()]


def _index(lines):
    words = []
    for i, line in enumerate(lines):
        step = 3800 // len(line.split())
        for k, word in enumerate(line.split()):
            start = i * 4000 + k * step
            words.append({"text": word, "start": start, "end": start + step - 100})
    return build_units({"language_code": "en", "words": words}, "")


def test_a_distant_premise_can_only_come_from_a_shown_standalone_sentence():
    index = _index([
        "We built a folding canoe.", "It was a sunny morning.",
        *(["We looked at the water."] * 24),
        "Our folding canoe hit a rock.", "Everyone went quiet.",
        "It began to leak.", "Then it sank.", "We had to swim.",
    ])
    draft, = review._drafts(index, [{"start_time": "01:44", "end_time": "02:03"}])
    assert draft.setup_options == [1]
    packet, _ = review._packet(index, [draft], clip_duration("short"), None)
    assert json.loads(packet)["units"][0][0] == 1
    edit = review.Edit(draft=1, experience=None, setup=1, attempt=27, payoff=30, title="",
                       runs=[review.Run(first=1, last=1), review.Run(first=27, last=30)])
    cut = review._rebuild(index, draft, {}, edit, clip_duration("short"))
    assert cut["text"].startswith("We built a folding canoe. Our folding canoe")
    assert cut["payoff_time"] == index.unit(30).start
    edit.runs[0].last = 2
    assert not review._validated_runs(index, draft, edit)


def test_trim_an_isolated_marker_only_after_a_breath_and_within_budget():
    index = _index(["Well, we brought the boat.", *(["The lake was calm."] * 4)])
    ranges = [(0., 19.9)]
    assert review._trim_lead(index, 1, ranges, clip_duration("short")) == 1
    assert 0 < ranges[0][0] < index.words[1].start
    assert review._trim_lead(index, 1, [(0, 15)], clip_duration("short")) == 0
    index = _index(["Well water is much colder."])
    assert review._trim_lead(index, 1, [(0, 19)], clip_duration("short")) == 0


def test_three_passages_keep_the_attempt_and_answer_inside_the_budget():
    index = _index(["We took a boat." for _ in range(14)])
    edit = review.Edit(draft=1, experience=None, setup=1, attempt=6, payoff=11, title="",
                       runs=[review.Run(first=1, last=4), review.Run(first=6, last=7),
                             review.Run(first=10, last=14)])
    runs, ranges = review._fit_edit(index, review.Draft(1, 6, 12, 1, 14), edit, clip_duration("short"))
    assert runs[:2] == [(1, 1), (6, 7)] and runs[-1][1] >= 11
    assert 15 <= sum(b-a for a, b in ranges) <= 30


def test_short_audio_overlap_preserves_the_beat_on_the_rendered_clock(tmp_path):
    shot = {"editorial_cut": True, "source_ranges": [[0, 3], [40, 58]]}
    result = resolve_render_ranges(tmp_path / "example.mp4", shot, {}, 30)
    assert result.output_offsets == pytest.approx([0, 2.965])
    assert result.output_time(7) is None
    assert result.output_time(53) == pytest.approx(15.965)


def test_only_a_verified_single_face_gets_a_push():
    shot = Segment(10, 16, "single", "one_person", tracks=[{t: (40, 22, 14, 30) for t in range(10, 17)}])
    assert "eval=frame:flags=bicubic" in _reaction_push(shot, 14, 100)
    assert not _reaction_push(shot, 15.95, 100)
    assert not _reaction_push(shot, 8, 100)
    shot.kind = "pair"
    assert not _reaction_push(shot, 14, 100)


async def test_experience_hook_uses_only_the_leadup_and_keeps_mild_doubt_mild(monkeypatch):
    cut = {**_cut(), "experience_setup": "I tried a folding canoe. I was unsure about the hinges.",
           "experience_result": "The canoe flooded."}
    cfg = SimpleNamespace(highlight_review=True, highlight_hooks=True)
    propose = AsyncMock(return_value=hooks.Hooks(hooks=[
        _hook("Can you try a canoe?", "I hate folding canoes and hinges."),
    ]))
    monkeypatch.setattr(hooks, "_run_review", propose)
    assert await hooks.finish_hooks([cut], None, None, cfg) == [cut]
    packet, = propose.await_args.args[3]
    assert json.loads(packet)["clips"][0]["dialogue"] == cut["experience_setup"]
    assert hooks._select_hook(_hook("Why the folding canoe flooded"), cut) is None
    question = "Can a folding canoe stay afloat?"
    assert hooks._select_hook(_hook(question), cut) == question


def test_comparison_must_be_grounded_in_what_the_speaker_said():
    hook = _hook("Why is this canoe faster?", "A canoe starts leaking")
    assert hooks._select_hook(hook, _cut()) == hook.action
    assert hooks._select_hook(hook, {"text": "This canoe went faster with two paddlers."}) == hook.question

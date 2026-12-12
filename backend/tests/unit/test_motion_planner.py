import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import motion_planner as planner
from src.repositories.edit_transaction import TaskCancelled


def words(text, start=2.0):
    return [
        {"text": token, "start": start + i * 0.3, "end": start + i * 0.3 + 0.25}
        for i, token in enumerate(text.split())
    ]


def fake_agent(monkeypatch, *choices):
    plan = planner._Plan(choices=[
        planner._Choice(kind=kind, first=first, last=last) for kind, first, last in choices
    ])
    run = AsyncMock(return_value=SimpleNamespace(output=plan))
    monkeypatch.setattr(planner.llm, "build_agent", lambda *args, **kwargs: SimpleNamespace(run=run))
    return run


async def test_offline_graphics_stay_on_the_spoken_words():
    transcript = (
        words("We made $100,000.", 4)
        + words("There are three reasons.", 11)
        + words("Revenue increased by 240%!", 18)
        + words("Here's the mistake.", 27)
        + words("Then everything changed.", 40)
    )
    cues = await planner.plan_motion_graphics(transcript, 48, use_ai=False)
    assert [(cue["start"], cue["kind"], cue["text"]) for cue in cues] == [
        (4.6, "counter", "$100,000"),
        (11.6, "list", "three reasons"),
        (18.9, "trend", "240%"),
        (27, "zoom", ""),
        (40, "callout", "Then everything changed"),
    ]
    assert len({cue["id"] for cue in cues}) == len(cues)
    assert all(1.4 <= cue["end"] - cue["start"] <= 2.5 for cue in cues)


@pytest.mark.parametrize(("text", "kind", "label"), [
    ("Revenue didn't increase by 40%.", "counter", "40%"),
    ("Shares increased. Losses were 20%.", "counter", "20%"),
    ("Revenue never increased by 30%", "counter", "30%"),
    ("Revenue increased from 25% to 35%", "counter", "25%"),
    ("Costs increased while demand fell 30%", "counter", "30%"),
    ("Revenue fell by 45 percent", "counter", "45 percent"),
    ("Revenue grew by 0%", "counter", "0%"),
    ("Sales increased by -24%", "counter", "-24%"),
    ("We earned $4 million.", "counter", "$4 million"),
    ("Der Umsatz stieg um 4,2 Prozent.", "trend", "4,2 Prozent"),
    ("Los ingresos subieron a 3 millones", "counter", "3 millones"),
    ("As vendas cresceram por três motivos", "list", "três motivos"),
    ("Ada tiga alasan", "list", "tiga alasan"),
    ("三 个 原因", "list", "三个原因"),
])
async def test_local_selection_preserves_language_and_qualifiers(text, kind, label):
    [cue] = await planner.plan_motion_graphics(words(text), 10, use_ai=False)
    assert (cue["kind"], cue["text"]) == (kind, label)


async def test_model_selects_ranges_only_and_cannot_assert_false_growth(monkeypatch):
    run = fake_agent(
        monkeypatch,
        ("list", -1, 1), ("list", 8, 99), ("trend", 2, 2), ("callout", 3, 4),
        ("callout", 5, 6), ("counter", 7, 7),
    )
    transcript = words("Sales dropped 50%") + words("Start small.", 9) + words("Dream big.", 10) + words("Again", 20)
    cues = await planner.plan_motion_graphics(transcript, 30)
    assert [(cue["kind"], cue["text"]) for cue in cues] == [("counter", "50%"), ("callout", "Start small")]
    run.assert_awaited_once()
    assert json.loads(run.call_args.args[0])["words"][2] == [2, 2.6, "50%"]
    assert run.call_args.kwargs["usage_limits"].request_limit == 1
    assert run.call_args.kwargs["model_settings"]["max_tokens"] < 1000


async def test_model_cannot_drop_currency_or_spoken_multiplier(monkeypatch):
    fake_agent(monkeypatch, ("counter", 3, 3), ("trend", 7, 7))
    transcript = words("We made $ 4 million.") + words("Revenue grew 25 percent.", 12)
    cues = await planner.plan_motion_graphics(transcript, 20)
    assert [cue["text"] for cue in cues] == ["$ 4 million", "25 percent"]


async def test_guard_title_tail_duplicates_and_spacing():
    transcript = (
        words("$10,000", 0) + words("€50", 3) + words("25%", 6)
        + words("10%", 7) + words("25%", 11) + words("5%", 19)
    )
    [cue] = await planner.plan_motion_graphics(transcript, 20, hook_end=4, use_ai=False)
    assert cue["text"] == "25%"
    assert cue["start"] == 6


async def test_no_suggestion_for_ordinary_speech_or_unusable_words(monkeypatch):
    run = fake_agent(monkeypatch)
    assert await planner.plan_motion_graphics([], 15) == []
    assert await planner.plan_motion_graphics(words("10%"), 2) == []
    assert await planner.plan_motion_graphics([{"text": "50%", "start": float("nan"), "end": 5}], 20) == []
    run.assert_not_awaited()
    assert await planner.plan_motion_graphics(words("One morning in 2026 we took the train."), 15, use_ai=False) == []


async def test_honors_local_mode_and_keeps_input_bounded(monkeypatch):
    run = fake_agent(monkeypatch)
    monkeypatch.setattr(planner.llm, "model_name", lambda **kwargs: "openai:example")
    transcript = [{"word": "$1,000", "start": 4, "end": 4.5}]
    [cue] = await planner.plan_motion_graphics(transcript, 10, local_only=True)
    assert cue["text"] == "$1,000"
    await planner.plan_motion_graphics(words("long " * 700), 500)
    run.assert_not_awaited()
    monkeypatch.setattr(planner.llm, "model_name", lambda **kwargs: "ollama:example")
    assert await planner.plan_motion_graphics(transcript, 10, local_only=True) == []
    run.assert_awaited_once()


async def test_provider_failure_uses_local_plan_without_logging_text(monkeypatch, caplog):
    run = fake_agent(monkeypatch)
    run.side_effect = RuntimeError("transcript detail")
    [cue] = await planner.plan_motion_graphics(words("Revenue increased by 45%"), 10)
    assert cue["kind"] == "trend"
    assert "transcript detail" not in caplog.text
    run.side_effect = TaskCancelled()
    with pytest.raises(TaskCancelled):
        await planner.plan_motion_graphics(words("Revenue increased by 45%"), 10)


async def test_provider_timeout_uses_local_plan(monkeypatch):
    async def slow_model(*args, **kwargs):
        await asyncio.sleep(30)

    fake_agent(monkeypatch).side_effect = slow_model
    monkeypatch.setattr(planner, "_TIMEOUT", 0.01)
    [cue] = await planner.plan_motion_graphics(words("Revenue increased by 45%"), 10)
    assert cue["kind"] == "trend"

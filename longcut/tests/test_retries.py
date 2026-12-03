"""Busy models: growing waits, then the fallback model; other errors go straight up."""

import asyncio
from types import SimpleNamespace

import pytest
from pydantic_ai.exceptions import ModelHTTPError

from longcut.planner import ResilientAgent, is_transient, normalize_model_name


class Flaky:
    def __init__(self, errors):
        self.errors, self.calls = list(errors), 0

    async def run(self, prompt, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return SimpleNamespace(output=prompt)


def busy(status=503):
    return ModelHTTPError(status_code=status, model_name="gemini", body={"error": "high demand"})


def make(agents, **kwargs):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    built = []

    def factory(output_model, system, name):
        built.append(name)
        return agents[name]

    agent = ResilientAgent(int, "sys", kwargs.pop("main", None), kwargs.pop("fallback", None),
                           factory=factory, sleep=sleep, delays=(1, 2, 4))
    return agent, waits, built


def test_retries_with_growing_waits_then_succeeds():
    main = Flaky([busy(503), busy(429)])
    agent, waits, _ = make({None: main})
    assert asyncio.run(agent.run("ok")).output == "ok"
    assert main.calls == 3 and waits == [1, 2]


def test_switches_to_fallback_after_the_retries():
    main, spare = Flaky([busy()] * 4), Flaky([])
    agent, waits, built = make({None: main, "google:gemini-2.5-flash": spare}, fallback="google-gla:gemini-2.5-flash")
    assert asyncio.run(agent.run("ok")).output == "ok"
    assert main.calls == 4 and spare.calls == 1 and waits == [1, 2, 4]
    assert built == [None, "google:gemini-2.5-flash"]


def test_gives_up_with_the_last_error_when_everything_is_busy():
    agent, waits, _ = make({None: Flaky([busy()] * 4)})
    with pytest.raises(ModelHTTPError):
        asyncio.run(agent.run("ok"))
    assert waits == [1, 2, 4]


def test_other_errors_are_not_retried():
    main = Flaky([ModelHTTPError(status_code=400, model_name="m", body="bad request")])
    agent, waits, _ = make({None: main})
    with pytest.raises(ModelHTTPError):
        asyncio.run(agent.run("ok"))
    assert main.calls == 1 and waits == []


def test_helpers(monkeypatch):
    assert normalize_model_name("google-gla:gemini-3-flash-preview") == "google:gemini-3-flash-preview"
    assert normalize_model_name("openrouter:a/b") == "openrouter:a/b" and normalize_model_name(" ") is None
    assert is_transient(busy(503)) and is_transient(busy(429)) and not is_transient(busy(401))
    assert not is_transient(ValueError("x"))
    monkeypatch.setenv("LONGCUT_FALLBACK_LLM", "anthropic:claude-haiku-5-5")
    assert ResilientAgent(int, "s", "google-gla:x").models == ["google:x", "anthropic:claude-haiku-5-5"]

import asyncio
import json
import logging

import pytest

from src.observability import JsonLogFormatter
from src.pipeline_profile import profile_async, stage


def test_disabled(monkeypatch, caplog):
    monkeypatch.delenv("PIPELINE_PROFILE", raising=False)
    with caplog.at_level(logging.INFO):
        with stage("test") as timing:
            assert timing is None
    assert not caplog.records


def test_metrics(monkeypatch, caplog):
    monkeypatch.setenv("PIPELINE_PROFILE", "1")
    with caplog.at_level(logging.INFO):
        with stage("test"):
            pass
    payload = json.loads(JsonLogFormatter().format(caplog.records[-1]))
    assert payload["pipeline_stage"] == "test"
    assert payload["pipeline_elapsed_ms"] >= 0
    assert payload["pipeline_outcome"] == "returned"


def test_nonzero(monkeypatch, caplog):
    monkeypatch.setenv("PIPELINE_PROFILE", "1")
    with caplog.at_level(logging.INFO):
        with stage("ffmpeg_command") as timing:
            timing["value"] = "nonzero_exit"
    assert caplog.records[-1].pipeline_outcome == "nonzero_exit"


def test_exception(monkeypatch, caplog):
    monkeypatch.setenv("PIPELINE_PROFILE", "1")
    with caplog.at_level(logging.INFO), pytest.raises(ValueError):
        with stage("test"):
            raise ValueError("synthetic private payload")
    assert caplog.records[-1].pipeline_outcome == "exception"
    assert "synthetic private payload" not in caplog.text


@pytest.mark.asyncio
async def test_async_return_and_cancel(monkeypatch, caplog):
    monkeypatch.setenv("PIPELINE_PROFILE", "1")
    @profile_async("test")
    async def operation(cancel=False):
        if cancel:
            raise asyncio.CancelledError()
        return 42
    with caplog.at_level(logging.INFO):
        assert await operation() == 42
        with pytest.raises(asyncio.CancelledError):
            await operation(True)
    assert [r.pipeline_outcome for r in caplog.records if hasattr(r, "pipeline_outcome")] == ["returned", "cancelled"]

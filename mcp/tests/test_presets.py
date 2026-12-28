import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from supoclip_mcp import server


def _body(monkeypatch, **kwargs):
    request = AsyncMock(return_value={"task_id": "task-1"})
    monkeypatch.setattr(server, "_client", lambda: SimpleNamespace(request=request))
    asyncio.run(server.supoclip_create_clip_task(url="https://youtu.be/abcdefghijk", **kwargs))
    body = request.await_args.kwargs["json_body"]
    body.pop("source")
    return body


def test_defaults_do_not_overrule_the_preset(monkeypatch):
    assert _body(monkeypatch, preset_id="preset-1") == {"preset_id": "preset-1"}


def test_an_argument_wins_over_the_preset(monkeypatch):
    body = _body(monkeypatch, preset_id="preset-1", clip_length="short", add_subtitles=False, use_logo=False)
    assert body == {"preset_id": "preset-1", "clip_length": "short", "add_subtitles": False, "logo": None}


def test_the_listed_defaults_are_the_real_ones(monkeypatch):
    assert _body(monkeypatch) == server.CREATE_DEFAULTS

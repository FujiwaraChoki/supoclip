import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from supoclip_mcp import server


def _list(monkeypatch, **kwargs):
    request = AsyncMock(return_value={"tasks": [], "total": 0})
    monkeypatch.setattr(server, "_client", lambda: SimpleNamespace(request=request))
    asyncio.run(server.supoclip_list_tasks(**kwargs))
    return request.await_args


def test_default_request_is_unchanged(monkeypatch):
    call = _list(monkeypatch)
    assert call.args == ("GET", "/tasks/")
    assert call.kwargs["params"] == {"limit": 50}


def test_offset_pages_through_older_tasks(monkeypatch):
    call = _list(monkeypatch, limit=20, offset=40)
    assert call.kwargs["params"] == {"limit": 20, "offset": 40}

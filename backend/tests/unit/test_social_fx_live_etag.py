"""Unit tests for conditional ETag/304 caching on FX, social, and live-session routes."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routes import fx as fx_route
from src.api.routes import live_sessions as live_route
from src.api.routes import social as social_route
from src.auth_headers import AuthContext


def test_fx_assets_manifest_returns_etag_and_304(monkeypatch):
    app = FastAPI()
    app.include_router(fx_route.router)
    app.dependency_overrides[fx_route.get_db] = lambda: MagicMock()
    monkeypatch.setattr(fx_route, "_authenticate", AsyncMock(return_value="user-1"))
    manifest = {
        "sfx": [{"id": f"sfx-{i}", "url": f"/api/fx/assets/{'a'*64}.wav", "duration": 0.4} for i in range(25)],
        "music": [{"id": f"bed-{i}", "url": f"/api/fx/assets/{'b'*64}.mp3", "duration": 60.0} for i in range(10)],
    }
    monkeypatch.setattr(fx_route.assets, "public_manifest", lambda: manifest)

    client = TestClient(app)
    first = client.get("/fx/assets")
    assert first.status_code == 200
    assert first.headers["cache-control"] == "private, no-cache"
    assert first.headers["etag"].startswith('W/"')
    assert first.json() == manifest

    second = client.get("/fx/assets", headers={"If-None-Match": first.headers["etag"]})
    assert second.status_code == 304
    assert second.content == b""


def test_social_get_routes_return_etag_and_304(monkeypatch):
    app = FastAPI()
    app.include_router(social_route.router)
    app.dependency_overrides[social_route.get_db] = lambda: MagicMock()

    ctx = AuthContext(user_id="user-1", team_id=None)
    monkeypatch.setattr(social_route, "_auth_context", AsyncMock(return_value=ctx))
    monkeypatch.setattr(social_route, "_allowed_context", AsyncMock(return_value=ctx))

    fake_service = SimpleNamespace(
        list_providers=lambda: [{"provider": "youtube", "configured": True}],
        has_access=AsyncMock(return_value=True),
        provider_flag_enabled=AsyncMock(return_value=True),
        can_schedule=AsyncMock(return_value=True),
        list_connections=AsyncMock(return_value=[{"id": "acc-1", "provider": "youtube"}]),
        list_posts=AsyncMock(
            return_value=[
                {"id": f"post-{i}", "status": "scheduled", "title": f"Clip Post #{i}"}
                for i in range(10)
            ]
        ),
        get_performance_summary=AsyncMock(return_value={"total_views": 12000, "groups": []}),
        get_views_timeseries=AsyncMock(return_value={"days": [{"date": "2026-12-09", "views": 500}]}),
        get_post=AsyncMock(return_value={"id": "post-1", "status": "published"}),
    )
    monkeypatch.setattr(social_route, "_service", lambda _req, _db: fake_service)

    client = TestClient(app)
    for path in (
        "/social/providers",
        "/social/connections",
        "/social/posts?task_id=task-1",
        "/social/posts/post-1",
        "/social/performance",
        "/social/performance/timeseries?days=30",
    ):
        first = client.get(path)
        assert first.status_code == 200, path
        assert first.headers["cache-control"] == "private, no-cache"
        etag = first.headers["etag"]
        assert etag.startswith('W/"')

        second = client.get(path, headers={"If-None-Match": etag})
        assert second.status_code == 304, path
        assert second.content == b""


def test_live_sessions_return_etag_and_304(monkeypatch):
    app = FastAPI()
    app.include_router(live_route.router)
    app.dependency_overrides[live_route.get_db] = lambda: MagicMock()

    ctx = AuthContext(user_id="user-1", team_id=None)
    monkeypatch.setattr(live_route, "_get_auth_context", AsyncMock(return_value=ctx))
    fake_row = SimpleNamespace(id="sess-1", status="active")
    monkeypatch.setattr(live_route, "list_sessions", AsyncMock(return_value=[fake_row]))
    monkeypatch.setattr(live_route, "load_session", AsyncMock(return_value=fake_row))
    monkeypatch.setattr(live_route, "session_parts", AsyncMock(return_value=[{"task_id": "t-1", "part_number": 1}]))
    monkeypatch.setattr(
        live_route,
        "session_public",
        lambda row, parts: {"id": row.id, "status": row.status, "parts": parts or []},
    )

    client = TestClient(app)
    for path in ("/live-sessions/", "/live-sessions/sess-1"):
        first = client.get(path)
        assert first.status_code == 200
        etag = first.headers["etag"]
        second = client.get(path, headers={"If-None-Match": etag})
        assert second.status_code == 304
        assert second.content == b""

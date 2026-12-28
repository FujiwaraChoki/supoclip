"""Clipping a whole long video in parts, through the API and the cron, against a real database.

Link metadata is faked (``_preflight_stream_source``); admission, billing rows,
task metadata, the session tables and the cron step are real.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text

from src import live_sessions
from tests.fixtures.factories import create_user

VOD = "https://www.twitch.tv/videos/2000000002"
EIGHT_HOURS = 8 * 3600.0


def headers_for(user_id: str) -> dict[str, str]:
    timestamp = str(int(time.time()))
    signature = hmac.new(
        b"test-backend-auth-secret", f"{user_id}:{timestamp}".encode(), hashlib.sha256
    ).hexdigest()
    return {"x-supoclip-user-id": user_id, "x-supoclip-ts": timestamp, "x-supoclip-signature": signature}


@pytest.fixture
def hosted(app):
    """Plan limits apply (the test app is self-hosted, which has none)."""
    config = app.state.config
    saved = (config.self_host, config.monetization_enabled)
    config.self_host, config.monetization_enabled = False, True
    yield config
    config.self_host, config.monetization_enabled = saved


@pytest.fixture
def vod_length(monkeypatch):
    preflight = AsyncMock(return_value={"duration": EIGHT_HOURS, "title": "Sunday stream"})
    monkeypatch.setattr("src.api.routes.tasks._preflight_stream_source", preflight)
    monkeypatch.setattr("src.api.routes.tasks._cached_source_facts", AsyncMock(return_value=None))
    monkeypatch.setattr("src.api.routes.tasks._cache_source_facts", AsyncMock(return_value=None))
    return preflight


@pytest.fixture
async def creator(db_session, feature_flag, app, hosted):
    await feature_flag("whole_video_parts", web_enabled=True)
    user = await create_user(db_session, user_id=str(uuid4()), plan="scale", subscription_status="active")
    app.state.queue_adapter.enqueued_jobs.clear()
    yield user
    await db_session.execute(text("DELETE FROM live_sessions WHERE user_id = :u"), {"u": user["id"]})
    await db_session.execute(text("DELETE FROM tasks WHERE user_id = :u"), {"u": user["id"]})
    await db_session.commit()


async def _metadata(db, task_id: str) -> dict:
    value = (await db.execute(text("SELECT source_metadata FROM tasks WHERE id = :id"), {"id": task_id})).scalar_one()
    return json.loads(value) if isinstance(value, str) else value


async def _task_count(db, user_id: str) -> int:
    return (await db.execute(text("SELECT COUNT(*) FROM tasks WHERE user_id = :u"), {"u": user_id})).scalar_one()


async def _make_due(db, session_id: str) -> None:
    await db.execute(text("UPDATE live_sessions SET next_check_at = NOW() WHERE id = :id"), {"id": session_id})
    await db.commit()


@pytest.mark.asyncio
async def test_the_paste_check_offers_the_whole_video_in_parts(client, creator, vod_length):
    response = await client.post("/tasks/source-check", json={"url": VOD}, headers=headers_for(creator["id"]))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["fits"] is False and body["max_duration_seconds"] == 10800
    assert body["parts_offer"] == {"parts": 9, "part_seconds": 3600, "minutes": 480, "allowed": True}


@pytest.mark.asyncio
async def test_pro_is_told_creator_clips_the_whole_video(client, db_session, feature_flag, hosted, vod_length):
    await feature_flag("whole_video_parts", web_enabled=True)
    user = await create_user(db_session, user_id=str(uuid4()), plan="pro", subscription_status="active")
    check = await client.post("/tasks/source-check", json={"url": VOD}, headers=headers_for(user["id"]))
    # Pro's limit is 2 hours, so a part is 1 h 50 min at most: still an hour.
    assert check.json()["parts_offer"]["allowed"] is False
    refused = await client.post("/tasks/", json={"source": {"url": VOD, "parts": "all"}}, headers=headers_for(user["id"]))
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "WHOLE_VIDEO_REQUIRES_CREATOR"
    assert await _task_count(db_session, user["id"]) == 0


@pytest.mark.asyncio
async def test_with_the_flag_off_there_is_no_offer_and_no_parts(client, db_session, feature_flag, hosted, vod_length):
    await feature_flag("whole_video_parts", web_enabled=False, admins_bypass=False)
    user = await create_user(db_session, user_id=str(uuid4()), plan="scale", subscription_status="active")
    check = await client.post("/tasks/source-check", json={"url": VOD}, headers=headers_for(user["id"]))
    assert "parts_offer" not in check.json()
    refused = await client.post("/tasks/", json={"source": {"url": VOD, "parts": "all"}}, headers=headers_for(user["id"]))
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "WHOLE_VIDEO_NOT_AVAILABLE"


@pytest.mark.asyncio
async def test_part_one_now_and_the_cron_adds_the_rest(client, db_session, creator, vod_length, initialized_database):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    maker = async_sessionmaker(initialized_database, class_=AsyncSession, expire_on_commit=False)
    started = await client.post(
        "/tasks/", json={"source": {"url": VOD, "parts": "all"}, "caption_template": "default"},
        headers=headers_for(creator["id"]),
    )
    assert started.status_code == 200, started.text
    body = started.json()
    session_id = body["parts"]["session_id"]
    assert body["parts"] == {"session_id": session_id, "count": 9, "part_seconds": 3600, "minutes": 480}
    first = body["task_id"]
    metadata = await _metadata(db_session, first)
    assert metadata["source_range"] == {"start_seconds": 0, "end_seconds": 3600.0, "source_duration_seconds": EIGHT_HOURS}
    first_row = (await db_session.execute(
        text("SELECT t.source_duration_seconds, s.title FROM tasks t JOIN sources s ON s.id = t.source_id WHERE t.id = :id"),
        {"id": first},
    )).fetchone()
    assert first_row.source_duration_seconds == 3600 and first_row.title == "Sunday stream · Part 1"

    again = await client.post(
        "/tasks/", json={"source": {"url": VOD, "parts": "all"}}, headers=headers_for(creator["id"]),
    )
    assert again.json()["already_clipping"] is True and again.json()["task_id"] == first
    assert await _task_count(db_session, creator["id"]) == 1

    # The session is due at once: four parts a step; the step that adds the last one ends it.
    assert await live_sessions.advance_live_sessions(maker) == {"due": 1, "part_created": 1}
    parts = await live_sessions.session_parts(db_session, session_id)
    assert [p["part_number"] for p in parts] == [1, 2, 3, 4, 5]
    second = await _metadata(db_session, parts[1]["task_id"])
    assert second["source_range"]["start_seconds"] == 3480
    assert second["source_range"]["end_seconds"] == 7080.0
    assert second["source_range"]["fresh_after_seconds"] == 3600.0
    assert "live" not in second["source_range"]
    billed = (await db_session.execute(
        text("SELECT t.source_duration_seconds, s.title FROM tasks t JOIN sources s ON s.id = t.source_id WHERE t.id = :id"),
        {"id": parts[1]["task_id"]},
    )).fetchone()
    assert billed.source_duration_seconds == 3480 and billed.title == "Sunday stream · Part 2"

    await _make_due(db_session, session_id)
    assert await live_sessions.advance_live_sessions(maker) == {"due": 1, "ended": 1}

    session = (await client.get(f"/live-sessions/{session_id}", headers=headers_for(creator["id"]))).json()
    assert session["kind"] == "recording" and session["parts_total"] == 9
    assert session["status"] == "ended" and session["stop_reason"] == "complete"
    assert [p["part_number"] for p in session["parts"]] == list(range(1, 10))
    assert session["parts"][-1]["end_seconds"] == EIGHT_HOURS
    total = (await db_session.execute(
        text("SELECT SUM(source_duration_seconds) FROM tasks WHERE user_id = :u"), {"u": creator["id"]},
    )).scalar_one()
    assert total == EIGHT_HOURS

    page = (await client.get(f"/tasks/{parts[1]['task_id']}", headers=headers_for(creator["id"]))).json()
    assert page["live_session"]["id"] == session_id and page["live_session"]["part_number"] == 2


@pytest.mark.asyncio
async def test_not_enough_minutes_for_the_whole_video_creates_nothing(client, db_session, creator, vod_length, hosted):
    hosted.scale_plan_minute_limit = 300
    try:
        response = await client.post(
            "/tasks/", json={"source": {"url": VOD, "parts": "all"}}, headers=headers_for(creator["id"]),
        )
    finally:
        hosted.scale_plan_minute_limit = 1500
    assert response.status_code == 402
    assert "480 minutes" in response.json()["detail"]["message"]
    assert await _task_count(db_session, creator["id"]) == 0


@pytest.mark.asyncio
async def test_a_video_the_plan_takes_whole_is_an_ordinary_task(client, db_session, creator, vod_length):
    vod_length.return_value = {"duration": 5400.0, "title": "Short stream"}
    response = await client.post(
        "/tasks/", json={"source": {"url": VOD, "parts": "all"}}, headers=headers_for(creator["id"]),
    )
    assert response.status_code == 200, response.text
    assert "parts" not in response.json()
    assert "source_range" not in await _metadata(db_session, response.json()["task_id"])
    sessions = (await db_session.execute(
        text("SELECT COUNT(*) FROM live_sessions WHERE user_id = :u"), {"u": creator["id"]},
    )).scalar_one()
    assert sessions == 0


@pytest.mark.asyncio
async def test_stopping_keeps_the_parts_made_and_adds_no_more(client, db_session, creator, vod_length, initialized_database):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    maker = async_sessionmaker(initialized_database, class_=AsyncSession, expire_on_commit=False)
    started = await client.post(
        "/tasks/", json={"source": {"url": VOD, "parts": "all"}}, headers=headers_for(creator["id"]),
    )
    session_id = started.json()["parts"]["session_id"]
    stopped = await client.post(f"/live-sessions/{session_id}/stop", headers=headers_for(creator["id"]))
    assert stopped.json()["status"] == "stopped" and len(stopped.json()["parts"]) == 1
    assert (await live_sessions.advance_live_sessions(maker))["due"] == 0
    assert await _task_count(db_session, creator["id"]) == 1


@pytest.mark.asyncio
async def test_parts_and_a_picked_range_are_not_mixed(client, creator, vod_length):
    response = await client.post(
        "/tasks/", json={"source": {"url": VOD, "parts": "all", "start_seconds": 0, "end_seconds": 600}},
        headers=headers_for(creator["id"]),
    )
    assert response.status_code == 422

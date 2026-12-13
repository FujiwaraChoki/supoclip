from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from src import creator_channels as channels, creator_reminders as mail
from src.api.routes import tasks
from src.workers.job_queue import JobQueue
from tests.fixtures.factories import create_user

pytestmark = pytest.mark.asyncio
CHANNEL = "UC" + "a" * 22


async def test_review_budget_and_ownership(client, db_session, auth_headers, monkeypatch):
    await create_user(db_session, user_id="user-1")
    await create_user(db_session, user_id="other-user")
    monkeypatch.setattr(channels, "feed", AsyncMock(return_value=("Demo channel", [])))
    monkeypatch.setattr("src.api.routes.creator.feed", channels.feed)
    monkeypatch.setattr(tasks, "_preflight_youtube_source", AsyncMock(return_value={"duration": 61}))
    enqueue = AsyncMock(return_value="queued")
    monkeypatch.setattr(JobQueue, "enqueue_processing_job", enqueue)
    config = dict(channel=CHANNEL, clips=2, budget=2)
    assert (await client.post("/creator/channel", headers=auth_headers, json=config)).status_code == 200
    now = datetime.now(timezone.utc)
    channels.feed.return_value = "Demo channel", [("a" * 11, "Past", now - timedelta(days=1)),
                                  ("b" * 11, "First", now), ("c" * 11, "Next", now)]
    await channels.poll_channels({})
    home = (await client.get("/creator/home", headers=auth_headers)).json()
    assert len(home["uploads"]) == 2
    assert home["prefs"]["channel_name"] == "Demo channel"
    updated = await client.post("/creator/limits", headers=auth_headers, json={**config, "automatic": True, "clips": 1})
    assert updated.is_success
    refreshed = (await client.get("/creator/home", headers=auth_headers)).json()
    assert refreshed["prefs"]["automatic"]
    assert refreshed["uploads"] == home["uploads"]
    first, other = home["uploads"]
    with pytest.raises(HTTPException, match="409"):
        await channels.make_clips(db_session, "other-user", first["id"])

    async def approve(item):
        return await client.post("/creator/action", headers=auth_headers, json={"action": "approve", "id": item["id"]})

    result = await approve(first)
    assert result.status_code == 200, result.text
    assert (await approve(first)).status_code == 409
    assert (await approve(other)).status_code == 409
    assert enqueue.await_count == 1
    assert await db_session.scalar(text("SELECT source_metadata->>'channel_limit' FROM tasks WHERE id=:id"),
                                   {"id": result.json()["task_id"]}) == "1"
    await client.post("/creator/action", headers=auth_headers, json={"action": "stop"})
    assert (await approve(other)).status_code == 409
    home = (await client.get("/creator/home", headers=auth_headers)).json()
    assert not home["uploads"] and home["prefs"]["spent"] == 2


async def test_mail_requires_enrollment(client, db_session, auth_headers, monkeypatch):
    await create_user(db_session, user_id="user-1", plan="pro", subscription_status="active")
    monkeypatch.setenv("CREATOR_REMINDER_PERCENT", "0")
    assert (await client.post("/creator/action", headers=auth_headers, json={"action":"enable"})).status_code == 403
    monkeypatch.setenv("CREATOR_REMINDER_PERCENT", "100")
    assert (await client.post("/creator/action", headers=auth_headers, json={"action":"enable"})).is_success
    await mail.send_creator_reminders({})
    assert (await client.get("/creator/home", headers=auth_headers)).json()["prefs"]["reminders"]


async def test_opt_in_cadence_and_opt_out(client, db_session, auth_headers, monkeypatch):
    from tests.fixtures.factories import create_source, create_task, create_clip

    monkeypatch.setenv("CREATOR_REMINDER_PERCENT", "100")
    sender = AsyncMock()
    monkeypatch.setattr(mail.ProductUpdateEmailService, "send_product_update", sender)
    await create_user(db_session, user_id="user-1", plan="pro", subscription_status="active")
    source = await create_source(db_session)
    task = await create_task(db_session, user_id="user-1", source_id=source["id"])
    await create_clip(db_session, task_id=task["id"])
    await client.post("/creator/action", headers=auth_headers, json={"action": "enable"})
    await db_session.execute(text("UPDATE creator_preferences SET reminders_since=now()-interval '49 hours' WHERE user_id='user-1'"))
    await db_session.execute(text("""
        UPDATE tasks SET created_at=now()-interval '50 hours',completed_at=now()-interval '49 hours'
        WHERE id=:id
    """), task)
    await db_session.commit()
    await mail.send_creator_reminders({})
    await mail.send_creator_reminders({})
    assert sender.await_count == 1
    assert task["id"] in sender.await_args.args[1].text
    await client.post("/creator/action", headers=auth_headers, json={"action": "disable"})
    assert not (await client.get("/creator/home", headers=auth_headers)).json()["prefs"]["reminders"]
    await client.post("/creator/action", headers=auth_headers, json={"action": "download", "id":task["id"]})
    assert (await client.get("/creator/home", headers=auth_headers)).json()["preferred"] == task["id"]
    assert (await client.get("/creator/style/" + task["id"], headers=auth_headers)).is_success


async def test_automatic_only_for_new_uploads(client, db_session, auth_headers, monkeypatch):
    await create_user(db_session, user_id="user-1")
    monkeypatch.setattr(channels, "feed", AsyncMock(return_value=("Demo channel", [])))
    monkeypatch.setattr("src.api.routes.creator.feed", channels.feed)
    monkeypatch.setattr(tasks, "_preflight_youtube_source", AsyncMock(return_value={"duration": 120}))
    enqueue = AsyncMock(return_value="queued")
    monkeypatch.setattr(JobQueue, "enqueue_processing_job", enqueue)
    config = dict(channel=CHANNEL, clips=3, budget=2, automatic=True)
    assert (await client.post("/creator/channel", headers=auth_headers, json=config)).is_success
    now = datetime.now(timezone.utc)
    channels.feed.return_value = "Demo channel", [("a" * 11, "Past", now - timedelta(days=2)),
                                  ("b" * 11, "One", now), ("c" * 11, "Two", now)]
    for _ in range(2):
        await db_session.execute(text("UPDATE creator_preferences SET next_poll=now() WHERE user_id='user-1'"))
        await db_session.commit()
        await channels.poll_channels({})
    home = (await client.get("/creator/home", headers=auth_headers)).json()
    assert enqueue.await_count == 1
    assert home["prefs"]["spent"] == 2
    assert [entry["title"] for entry in home["uploads"]] in (["One"], ["Two"])


async def test_existing_users_can_always_stop(client, db_session, auth_headers, monkeypatch):
    await create_user(db_session, user_id="user-1", plan="pro", subscription_status="active")
    monkeypatch.setenv("CREATOR_REMINDER_PERCENT", "100")
    assert (await client.post("/creator/action", headers=auth_headers, json={"action": "enable"})).is_success
    monkeypatch.setenv("CREATOR_TOOLS_PERCENT", "0")
    home = (await client.get("/creator/home", headers=auth_headers)).json()
    assert home["prefs"]["reminders"]
    assert (await client.post("/creator/action", headers=auth_headers, json={"action": "disable"})).is_success
    assert (await client.get("/creator/home", headers=auth_headers)).json() == {"variant": "control"}

"""A suspended account: its API keys, its background work and its one email (docs/account-suspension.md)."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text

from src import live_sessions
from src.agent import store as agent_store
from src.auth_headers import hash_api_key
from src.repositories.api_key_repository import ApiKeyRepository
from src.services.email_service import SesEmailService
from tests.fixtures.factories import create_user


async def _suspend(db, user_id, suspended=True):
    await db.execute(
        text(
            "UPDATE users SET suspended_at = CASE WHEN :on THEN NOW() END, suspension_notified_at = NULL WHERE id = :id"
        ),
        {"on": suspended, "id": user_id},
    )
    await db.commit()


async def test_api_keys_stop_while_suspended_and_work_again_after(client, db_session):
    user = await create_user(db_session)
    raw = f"sk_{uuid4().hex}"
    await ApiKeyRepository.create_api_key(db_session, user["id"], "Automation", hash_api_key(raw), raw[:8])
    headers = {"Authorization": f"Bearer {raw}"}
    assert (await client.get("/tasks/", headers=headers)).status_code == 200

    await _suspend(db_session, user["id"])
    refused = await client.get("/tasks/", headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "ACCOUNT_SUSPENDED"

    await _suspend(db_session, user["id"], False)
    assert (await client.get("/tasks/", headers=headers)).status_code == 200


async def test_live_clipping_and_agent_jobs_wait_for_the_suspension_to_end(db_session, initialized_database):
    user = await create_user(db_session)
    live_id, conversation, job_id = str(uuid4()), str(uuid4()), str(uuid4())
    params = {"live": live_id, "conv": conversation, "job": job_id, "user": user["id"]}
    for statement in (
        "INSERT INTO live_sessions (id, user_id, platform, channel_url, title, recording_id, recording_url, options, next_check_at) "
        "VALUES (:live, :user, 'twitch', 'https://www.twitch.tv/example', 'Live', :live, 'https://example.com/v', '{}', NOW() - INTERVAL '1 minute')",
        "INSERT INTO agent_conversations (id, user_id) VALUES (:conv, :user)",
        "INSERT INTO agent_jobs (id, conversation_id, user_id, kind, payload, next_check_at) "
        "VALUES (:job, :conv, :user, 'clip_edit', '{}', NOW() - INTERVAL '1 minute')",
    ):
        await db_session.execute(text(statement), {k: v for k, v in params.items() if f":{k}" in statement})
    await db_session.commit()

    async def claimed():
        lives = [str(row.id) for row in await live_sessions._claim_due(db_session)]
        jobs = [job["id"] for job in await agent_store.claim_due_jobs(limit=100)]
        return live_id in lives, job_id in jobs

    try:
        await _suspend(db_session, user["id"])
        assert await claimed() == (False, False)
        await _suspend(db_session, user["id"], False)
        assert await claimed() == (True, True)
    finally:
        await db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user["id"]})
        await db_session.commit()


async def test_the_email_goes_only_to_a_suspended_person_and_once(client, db_session, auth_headers, monkeypatch):
    send = AsyncMock(side_effect=[RuntimeError("SES is not configured"), {"MessageId": "m"}])
    monkeypatch.setattr(SesEmailService, "send_email", send)
    await create_user(db_session, user_id="user-1", email="person@example.com", name="<Ada> Example")
    assert (await client.post("/account/suspension-email", headers=auth_headers)).status_code == 409

    await _suspend(db_session, "user-1")
    # A failed send doesn't count as sent.
    assert (await client.post("/account/suspension-email", headers=auth_headers)).status_code == 503
    assert (await client.post("/account/suspension-email", headers=auth_headers)).status_code == 200
    assert (await client.post("/account/suspension-email", headers=auth_headers)).status_code == 409

    recipient, content = send.await_args.args
    assert recipient == "person@example.com"
    assert "&lt;Ada&gt;" in content.html and "<Ada>" not in content.html
    assert content.reply_to == ("support@supoclip.com",)

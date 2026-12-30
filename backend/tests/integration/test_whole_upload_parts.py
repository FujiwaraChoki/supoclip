"""Clipping a whole long upload in parts, through the API and the cron, against a real database.

Only the file's length is faked (``_preflight_upload_source``): ownership, admission, billing rows,
the session tables, the cron step and media cleanup are real.
"""
from __future__ import annotations

import json
import math
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src import live_sessions
from src.media_storage import owner_key
from src.workers.media_cleanup import _expire_finished_upload_sessions, reference_index, referenced
from tests.fixtures.factories import create_user
from tests.integration.test_media_deletion_transactions import media_backend  # noqa: F401
from tests.integration.test_whole_video_parts import _make_due, _metadata, _task_count, creator, headers_for, hosted

HOUR = 3600.0


async def _uploaded(db, user_id: str) -> str:
    """A finished upload of this account, as the upload route records it."""
    name = f"{uuid4()}.mp4"
    url = f"upload://{name}"
    await db.execute(text("""
        INSERT INTO media_upload_sessions (id, user_id, size, state, video_path, storage_reference)
        VALUES (:id, :owner, 1000, 'completed', :url, :reference)
    """), {"id": str(uuid4()), "owner": user_id, "url": url, "reference": f"s3://media/uploads/{name}"})
    await db.commit()
    return url


@pytest.fixture
def length(monkeypatch):
    preflight = AsyncMock(return_value=8 * HOUR)
    monkeypatch.setattr("src.api.routes.tasks._preflight_upload_source", preflight)
    return preflight


@pytest.fixture
def maker(initialized_database):
    return async_sessionmaker(initialized_database, class_=AsyncSession, expire_on_commit=False)


def _whole(url: str) -> dict:
    return {"source": {"url": url, "title": "Workshop.mp4", "parts": "all"}, "caption_template": "default"}


async def _add_every_part(db, maker, session_id: str) -> None:
    for _ in range(8):
        await _make_due(db, session_id)
        if "ended" in await live_sessions.advance_live_sessions(maker):
            return
    pytest.fail("the session never finished")


async def _charges(db, user_id: str) -> list[float]:
    rows = await db.execute(
        text("SELECT source_duration_seconds FROM tasks WHERE user_id = :u ORDER BY created_at"), {"u": user_id})
    return [row.source_duration_seconds for row in rows]


@pytest.mark.parametrize("seconds,parts", [
    (7 * HOUR, 8), (28_800.0213333, 9), (10 * HOUR, 11), (46_825.44, 14),
])
async def test_the_whole_upload_becomes_parts_and_every_second_is_charged_once(
    client, db_session, creator, length, maker, seconds, parts,
):
    length.return_value = seconds
    url = await _uploaded(db_session, creator["id"])
    headers = headers_for(creator["id"])
    started = await client.post("/tasks/", json=_whole(url), headers=headers)
    assert started.status_code == 200, started.text
    info = started.json()["parts"]
    assert info["count"] == parts and info["minutes"] == math.ceil(seconds / 60)

    again = await client.post("/tasks/", json=_whole(url), headers=headers)
    assert again.json()["already_clipping"] is True and again.json()["task_id"] == started.json()["task_id"]
    measured = length.await_count

    await _add_every_part(db_session, maker, info["session_id"])
    # The machine running the cron may not have the file: nothing is measured again.
    assert length.await_count == measured

    session = (await client.get(f"/live-sessions/{info['session_id']}", headers=headers)).json()
    assert (session["platform"], session["kind"], session["status"], session["stop_reason"]) == (
        "upload", "recording", "ended", "complete")
    assert session["parts_total"] == parts and session["channel_url"] is None and url not in json.dumps(session)
    assert [part["part_number"] for part in session["parts"]] == list(range(1, parts + 1))

    covered = 0.0
    for part in session["parts"]:
        stored = (await _metadata(db_session, part["task_id"]))["source_range"]
        assert stored["source_duration_seconds"] == pytest.approx(seconds)
        # Each part opens a little before the last one closed, and only what is new is charged.
        assert stored["start_seconds"] <= covered and stored["end_seconds"] > covered
        assert stored["end_seconds"] - stored["start_seconds"] <= 3 * HOUR
        covered = stored["end_seconds"]
    assert covered == pytest.approx(seconds, abs=0.001)

    charges = await _charges(db_session, creator["id"])
    assert len(charges) == parts and sum(charges) == pytest.approx(seconds, abs=parts)

    # A late repeat of the request finds the finished parts instead of making, and charging, a second set.
    # The minutes for all of it are checked first, so the longest video has none left to ask with.
    repeated = await client.post("/tasks/", json=_whole(url), headers=headers)
    if 2 * info["minutes"] <= 1500:
        assert repeated.json()["already_clipping"] is True
    else:
        assert repeated.status_code == 402
    assert await _task_count(db_session, creator["id"]) == parts


async def test_the_check_offers_parts_by_length_and_for_a_stored_file(client, db_session, creator, length):
    headers = headers_for(creator["id"])
    offer = {"parts": 9, "part_seconds": 3600, "minutes": 480, "allowed": True}
    # Before the upload, from the length the browser read.
    by_length = (await client.post("/tasks/source-check", json={"duration_seconds": 28_800}, headers=headers)).json()
    assert by_length["source_type"] == "upload" and by_length["fits"] is False
    assert by_length["max_duration_seconds"] == 10_800 and by_length["parts_offer"] == offer
    length.assert_not_awaited()

    url = await _uploaded(db_session, creator["id"])
    stored = (await client.post("/tasks/source-check", json={"url": url}, headers=headers)).json()
    assert stored["parts_offer"] == offer
    short = (await client.post("/tasks/source-check", json={"duration_seconds": 5400}, headers=headers)).json()
    assert short["fits"] is True and "parts_offer" not in short
    assert await _task_count(db_session, creator["id"]) == 0


@pytest.mark.parametrize("seconds", [0, -1, True, "28800"])
async def test_a_length_that_is_none_is_refused(client, creator, seconds):
    response = await client.post(
        "/tasks/source-check", json={"duration_seconds": seconds}, headers=headers_for(creator["id"]))
    assert response.status_code == 400


async def test_pro_is_offered_creator_and_refused(client, db_session, feature_flag, hosted, length):
    await feature_flag("whole_video_parts", web_enabled=True)
    user = await create_user(db_session, user_id=str(uuid4()), plan="pro", subscription_status="active")
    headers = headers_for(user["id"])
    check = await client.post("/tasks/source-check", json={"duration_seconds": 28_800}, headers=headers)
    assert check.json()["parts_offer"]["allowed"] is False
    refused = await client.post("/tasks/", json=_whole(await _uploaded(db_session, user["id"])), headers=headers)
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "WHOLE_VIDEO_REQUIRES_CREATOR"
    assert await _task_count(db_session, user["id"]) == 0


async def test_with_the_flag_off_nothing_changes_for_uploads(client, db_session, creator, feature_flag, length):
    await feature_flag("whole_video_parts", web_enabled=False, admins_bypass=False)
    headers = headers_for(creator["id"])
    check = await client.post("/tasks/source-check", json={"duration_seconds": 28_800}, headers=headers)
    assert check.json()["fits"] is False and "parts_offer" not in check.json()
    refused = await client.post("/tasks/", json=_whole(await _uploaded(db_session, creator["id"])), headers=headers)
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "WHOLE_VIDEO_NOT_AVAILABLE"


async def test_too_few_minutes_for_all_of_it_creates_nothing(client, db_session, creator, length, hosted):
    length.return_value = 13 * HOUR
    url = await _uploaded(db_session, creator["id"])
    hosted.scale_plan_minute_limit = 700
    try:
        response = await client.post("/tasks/", json=_whole(url), headers=headers_for(creator["id"]))
    finally:
        hosted.scale_plan_minute_limit = 1500
    assert response.status_code == 402 and "780 minutes" in response.json()["detail"]["message"]
    assert await _task_count(db_session, creator["id"]) == 0


async def test_an_upload_past_the_part_limit_offers_a_part(client, db_session, creator, length, hosted):
    length.return_value = 30 * HOUR
    hosted.scale_plan_minute_limit = 5000
    try:
        response = await client.post(
            "/tasks/", json=_whole(await _uploaded(db_session, creator["id"])), headers=headers_for(creator["id"]))
    finally:
        hosted.scale_plan_minute_limit = 1500
    assert response.status_code == 422 and response.json()["detail"]["code"] == "VIDEO_TOO_LONG"
    assert await _task_count(db_session, creator["id"]) == 0


async def test_somebody_elses_upload_is_not_found(client, db_session, creator, length):
    other = await create_user(db_session, user_id=str(uuid4()), plan="scale", subscription_status="active")
    url = await _uploaded(db_session, other["id"])
    headers = headers_for(creator["id"])
    assert (await client.post("/tasks/", json=_whole(url), headers=headers)).status_code == 404
    assert (await client.post("/tasks/source-check", json={"url": url}, headers=headers)).status_code == 404
    length.assert_not_awaited()


async def test_a_file_the_plan_takes_whole_is_an_ordinary_task(client, db_session, creator, length):
    length.return_value = 5400.0
    response = await client.post(
        "/tasks/", json=_whole(await _uploaded(db_session, creator["id"])), headers=headers_for(creator["id"]))
    assert response.status_code == 200 and "parts" not in response.json()
    assert "source_range" not in await _metadata(db_session, response.json()["task_id"])
    assert length.await_count == 1


async def test_the_file_stays_while_parts_are_still_to_come(client, db_session, creator, length, media_backend):  # noqa: F811
    # A file sent straight to the bucket, as the website sends long videos.
    storage = media_backend
    storage.config.self_host, storage.config.monetization_enabled = False, True
    url = f"upload://s3/{owner_key(creator['id'])}/{uuid4()}/video.mp4"
    reference = storage.source_reference(url)
    storage.client.objects[storage.parse(reference)] = b"video"
    await db_session.execute(text(
        "INSERT INTO media_upload_sessions (id, user_id, size, state, video_path) VALUES (:id, :owner, 5, 'aborted', :url)"
    ), {"id": str(uuid4()), "owner": creator["id"], "url": url})
    await db_session.commit()
    started = (await client.post("/tasks/", json=_whole(url), headers=headers_for(creator["id"]))).json()

    async def ownership_kept() -> bool:
        return (await db_session.execute(
            text("SELECT COUNT(*) FROM media_upload_sessions WHERE video_path = :url"), {"url": url})).scalar_one() == 1

    # Part 1 is deleted before the cron made part 2, and the upload is old enough to expire.
    await db_session.execute(text("DELETE FROM tasks WHERE id = :id"), {"id": started["task_id"]})
    await db_session.execute(text(
        "UPDATE media_upload_sessions SET created_at = NOW() - INTERVAL '30 days' WHERE video_path = :url"), {"url": url})
    await db_session.commit()
    assert url in (await reference_index(db_session, storage))["sources"]
    assert await referenced(db_session, reference, storage)
    await _expire_finished_upload_sessions(db_session, storage)
    assert await ownership_kept()

    await client.post(f"/live-sessions/{started['parts']['session_id']}/stop", headers=headers_for(creator["id"]))
    await _expire_finished_upload_sessions(db_session, storage)
    assert not await ownership_kept()
    assert not await referenced(db_session, reference, storage)

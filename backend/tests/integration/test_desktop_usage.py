"""What the desktop app reports about its use, and who may report it."""

import pytest
from sqlalchemy import text

from src import analytics
from src.services.desktop_session_service import DesktopSessionService
from tests.fixtures.factories import create_source, create_task, create_user


class FakePostHog:
    def __init__(self):
        self.calls = []

    def capture(self, event, *, distinct_id, properties):
        self.calls.append((event, distinct_id, {k: v for k, v in properties.items() if k != "trace_id"}))


@pytest.fixture
async def posthog(app, db_session, monkeypatch):
    fake = FakePostHog()
    monkeypatch.setattr(analytics, "get_posthog_client", lambda: fake)
    await create_user(db_session, user_id="user-1", email="user-1@example.com")
    await create_user(db_session, user_id="user-2", email="user-2@example.com")
    yield fake
    await db_session.execute(text("DELETE FROM desktop_sessions WHERE user_id IN ('user-1', 'user-2')"))
    await db_session.commit()


async def app_headers(db_session, user_id="user-1"):
    tokens = await DesktopSessionService(db_session).create(user_id, "Mac")
    return {"Authorization": f"Bearer {tokens['access_token']}", "User-Agent": "supoclip-desktop/0.1.0 (Mac)"}


async def test_signing_in_and_opening_belong_to_the_account(client, db_session, posthog):
    headers = await app_headers(db_session)
    assert (await client.post("/desktop/usage", headers=headers, json={"action": "opened"})).status_code == 204
    assert posthog.calls == [
        ("desktop_signed_in", "user-1", {
            "client": "desktop", "device": "Mac", "$set": {"desktop_app": True, "desktop_device": "Mac"}}),
        ("desktop_app_opened", "user-1", {
            "client": "desktop", "app_version": "0.1.0", "device": "Mac",
            "$set": {"desktop_app": True, "desktop_app_version": "0.1.0", "desktop_device": "Mac"}}),
    ]


async def test_clips_that_leave_the_app_are_exports_of_their_owner(client, db_session, posthog):
    source = await create_source(db_session)
    task = await create_task(db_session, user_id="user-1", source_id=source["id"])
    mine, other = await app_headers(db_session), await app_headers(db_session, "user-2")
    posthog.calls.clear()
    for headers, body in (
        (mine, {"action": "saved", "task_id": task["id"], "clip_count": 6}),
        (mine, {"action": "dragged", "task_id": task["id"]}),
        (other, {"action": "saved", "task_id": task["id"]}),
        (mine, {"action": "saved", "task_id": "gone"}),
    ):
        assert (await client.post("/desktop/usage", headers=headers, json=body)).status_code == 204
    assert [(e, who, p["surface"], p["clip_count"], p["client"], p["device"]) for e, who, p in posthog.calls] == [
        ("clip_exported", "user-1", "original", 6, "desktop", "Mac"),
        ("clip_exported", "user-1", "drag", 1, "desktop", "Mac"),
    ]


async def test_only_the_app_may_report(client, db_session, posthog, auth_headers):
    assert (await client.post("/desktop/usage", headers=auth_headers, json={"action": "opened"})).status_code == 403
    assert (await client.post("/desktop/usage", json={"action": "opened"})).status_code == 401
    headers = await app_headers(db_session)
    posthog.calls.clear()
    for body in ({"action": "typed"}, {"action": "saved", "clip_count": 0}):
        assert (await client.post("/desktop/usage", headers=headers, json=body)).status_code == 422
    assert posthog.calls == []


async def test_without_posthog_nothing_is_missing(client, db_session, posthog, monkeypatch):
    monkeypatch.setattr(analytics, "get_posthog_client", lambda: None)
    headers = await app_headers(db_session)
    assert (await client.post("/desktop/usage", headers=headers, json={"action": "opened"})).status_code == 204

"""GET /tasks/ pages through a library larger than one page.

Callers that send no parameters (API keys, MCP, the iOS app) keep the old
response: the newest 50 tasks, with ``total`` counting the tasks returned.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from tests.fixtures.factories import create_source, create_task, create_user


async def _seed_library(db_session, count: int, *, user_id: str = "user-1") -> list[str]:
    """``count`` tasks for ``user_id``; returns their ids newest first."""
    source = await create_source(db_session, title="Library source")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ids = []
    for index in range(count):
        task_id = f"task-{index:04d}"
        await create_task(db_session, task_id=task_id, user_id=user_id, source_id=source["id"])
        ids.append(task_id)
    # Spread creation times one minute apart; the last two share a timestamp so
    # the order of tied tasks is pinned by the id tiebreaker.
    for index, task_id in enumerate(ids):
        created = start + timedelta(minutes=min(index, count - 2))
        await db_session.execute(
            text("UPDATE tasks SET created_at = :created WHERE id = :id"),
            {"created": created, "id": task_id},
        )
    await db_session.commit()
    # Newest first; of the tied pair the larger id comes first.
    return list(reversed(ids))


@pytest.mark.asyncio
async def test_default_request_returns_the_newest_fifty_unchanged(client, db_session, auth_headers):
    await create_user(db_session, user_id="user-1", email="owner@example.com")
    newest_first = await _seed_library(db_session, 73)

    response = await client.get("/tasks/", headers=auth_headers)

    assert response.status_code == 200
    payload = response.json()
    assert [task["id"] for task in payload["tasks"]] == newest_first[:50]
    # ``total`` keeps its old meaning (tasks in this response) for existing clients.
    assert payload["total"] == 50
    assert payload["team_id"] is None
    assert payload["total_count"] == 73
    assert payload["limit"] == 50
    assert payload["offset"] == 0
    assert payload["has_more"] is True
    assert payload["next_offset"] == 50


@pytest.mark.asyncio
async def test_pages_reach_the_oldest_task_without_gaps_or_repeats(client, db_session, auth_headers):
    await create_user(db_session, user_id="user-1", email="owner@example.com")
    newest_first = await _seed_library(db_session, 73)

    seen = []
    offset = 0
    while offset is not None:
        response = await client.get(f"/tasks/?limit=20&offset={offset}", headers=auth_headers)
        assert response.status_code == 200
        page = response.json()
        assert page["total_count"] == 73
        assert page["offset"] == offset
        assert page["total"] == len(page["tasks"])
        seen.extend(task["id"] for task in page["tasks"])
        offset = page["next_offset"]
        assert page["has_more"] is (offset is not None)

    assert seen == newest_first
    assert seen[-1] == "task-0000"


@pytest.mark.asyncio
async def test_offset_past_the_end_returns_an_empty_page(client, db_session, auth_headers):
    await create_user(db_session, user_id="user-1", email="owner@example.com")
    await _seed_library(db_session, 3)

    payload = (await client.get("/tasks/?offset=10", headers=auth_headers)).json()

    assert payload["tasks"] == []
    assert payload["total"] == 0
    assert payload["total_count"] == 3
    assert payload["has_more"] is False
    assert payload["next_offset"] is None


@pytest.mark.asyncio
async def test_large_limit_still_returns_everything_in_one_page(client, db_session, auth_headers):
    """The iOS app asks for ``limit=500``; that must keep working."""
    await create_user(db_session, user_id="user-1", email="owner@example.com")
    newest_first = await _seed_library(db_session, 60)

    payload = (await client.get("/tasks/?limit=500", headers=auth_headers)).json()

    assert [task["id"] for task in payload["tasks"]] == newest_first
    assert payload["total"] == 60
    assert payload["total_count"] == 60
    assert payload["has_more"] is False


@pytest.mark.asyncio
async def test_total_count_only_counts_the_callers_tasks(client, db_session, auth_headers):
    await create_user(db_session, user_id="user-1", email="owner@example.com")
    await create_user(db_session, user_id="user-2", email="other@example.com")
    await _seed_library(db_session, 4)
    source = await create_source(db_session, title="Other source")
    await create_task(db_session, user_id="user-2", source_id=source["id"])

    payload = (await client.get("/tasks/?limit=2", headers=auth_headers)).json()

    assert payload["total_count"] == 4
    assert payload["next_offset"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["limit=-1", "offset=-1", "limit=abc"])
async def test_invalid_paging_parameters_are_rejected(client, auth_headers, query):
    response = await client.get(f"/tasks/?{query}", headers=auth_headers)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_list_still_works_when_the_count_fails(client, db_session, auth_headers, monkeypatch):
    from src.services.task_service import TaskService

    await create_user(db_session, user_id="user-1", email="owner@example.com")
    newest_first = await _seed_library(db_session, 3)

    async def broken_count(*_args, **_kwargs):
        raise RuntimeError("count unavailable")

    monkeypatch.setattr(TaskService, "count_user_tasks", broken_count)
    payload = (await client.get("/tasks/?limit=2", headers=auth_headers)).json()

    assert [task["id"] for task in payload["tasks"]] == newest_first[:2]
    assert payload["total"] == 2
    assert payload["total_count"] is None
    assert payload["has_more"] is True
    assert payload["next_offset"] == 2

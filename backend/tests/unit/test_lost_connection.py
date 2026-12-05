"""Which database failures count as a lost connection, and the progress write's single retry."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from asyncpg.exceptions import InternalClientError, UniqueViolationError
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeoutError

from src.repositories import lost_connection
from src.repositories.edit_transaction import TaskCancelled
from src.services.task_service import TaskService


@pytest.mark.parametrize("exc", [
    TimeoutError(),
    asyncio.TimeoutError(),
    PoolTimeoutError("QueuePool limit reached"),
    InternalClientError("cannot switch to state 15; another operation (2) is in progress"),
    ConnectionResetError(),
    DBAPIError("SELECT 1", {}, TimeoutError()),
])
def test_connect_timeouts_and_dead_connections_count_as_lost(exc):
    assert lost_connection.connection_lost(exc)


@pytest.mark.parametrize("exc", [
    TaskCancelled(),
    ValueError("bad patch"),
    DBAPIError("INSERT", {}, UniqueViolationError("duplicate key")),
])
def test_a_write_that_failed_on_its_own_is_not_lost(exc):
    assert not lost_connection.connection_lost(exc)


@pytest.fixture()
def service(monkeypatch):
    monkeypatch.setattr(lost_connection, "RETRY_DELAY_SECONDS", 0)
    fresh = MagicMock(name="fresh session")
    sessions = MagicMock()
    sessions.return_value.__aenter__ = AsyncMock(return_value=fresh)
    sessions.return_value.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("src.database.AsyncSessionLocal", sessions)
    task_db = SimpleNamespace(info={})
    svc = TaskService.__new__(TaskService)
    svc.db = task_db
    svc.task_repo = SimpleNamespace(update_task_status=AsyncMock())
    return svc, task_db, fresh


async def test_progress_retries_once_on_a_fresh_session_with_the_same_condition(service):
    svc, task_db, fresh = service
    svc.task_repo.update_task_status.side_effect = [TimeoutError(), True]

    assert await svc._write_progress("t", "processing", 40, "Working...") is True

    first, retry = svc.task_repo.update_task_status.await_args_list
    assert first.args[0] is task_db and retry.args[0] is fresh
    assert first.kwargs == retry.kwargs
    assert retry.kwargs["expected_statuses"] == ["processing"]


async def test_progress_is_skipped_when_the_retry_also_loses_its_connection(service):
    svc, _, _ = service
    svc.task_repo.update_task_status.side_effect = [TimeoutError(), TimeoutError()]

    assert await svc._write_progress("t", "processing", 40, "Working...") is None
    assert svc.task_repo.update_task_status.await_count == 2


async def test_progress_raises_other_failures_without_a_retry(service):
    svc, _, _ = service
    svc.task_repo.update_task_status.side_effect = ValueError("bad progress")

    with pytest.raises(ValueError):
        await svc._write_progress("t", "processing", 40, "Working...")
    assert svc.task_repo.update_task_status.await_count == 1


async def test_progress_inside_an_edit_transaction_is_not_retried_elsewhere(service):
    svc, task_db, _ = service
    # Another session would wait on this session's own row lock.
    task_db.info["supoclip_edit_task"] = "t"
    svc.task_repo.update_task_status.side_effect = TimeoutError()

    with pytest.raises(TimeoutError):
        await svc._write_progress("t", "processing", 40, "Working...")
    assert svc.task_repo.update_task_status.await_count == 1

from unittest.mock import AsyncMock

import pytest
from arq.constants import in_progress_key_prefix, job_key_prefix
from sqlalchemy import text

from src.repositories import task_repository
from src.repositories.task_repository import TaskRepository
from src.repositories.task_run_guard import task_run_guard
from src.services.task_service import TaskService
from src.workers.job_queue import JobQueue
from src.workers.tasks import sweep_stale_tasks
from tests.fixtures.factories import create_clip, create_source, create_user


@pytest.fixture(autouse=True)
def recovery_timeouts(monkeypatch):
    monkeypatch.setenv("PROCESSING_TASK_TIMEOUT_SECONDS", "14400")
    monkeypatch.setenv("QUEUED_TASK_TIMEOUT_SECONDS", "180")


async def charged_task(db, status, *, fresh=False, with_clip=False):
    owner = await create_user(db)
    source = await create_source(db)
    task_id = await TaskRepository.create_task(
        db, owner["id"], source["id"], status=status,
        source_duration_seconds=90, charge_minutes=True,
    )
    if with_clip:
        await create_clip(db, task_id=task_id)
    await TaskRepository.save_source_metadata(db, task_id, {"processing_job_id": task_id})
    if not fresh:
        await db.execute(text("""
            UPDATE tasks SET created_at = NOW() - INTERVAL '7 hours',
                             updated_at = NOW() - INTERVAL '6 hours'
            WHERE id = :id
        """), {"id": task_id})
        await db.commit()
    return task_id


async def read_charge(db, task_id):
    result = await db.execute(text("""
        SELECT t.status, t.error_code, e.refunded_at
        FROM tasks t JOIN minute_usage_events e ON e.task_id = t.id
        WHERE t.id = :id
    """), {"id": task_id})
    return result.one()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["processing", "queued"])
async def test_read_returns_stalled_error_and_refunds_once(db_session, monkeypatch, status):
    task_id = await charged_task(db_session, status)
    redis = AsyncMock()
    redis.exists.return_value = 0
    monkeypatch.setattr(JobQueue, "get_pool", AsyncMock(return_value=redis))
    service = TaskService(db_session)

    task = await service.get_task_with_clips(task_id)
    assert task["status"] == "error"
    assert task["error_code"] == "task_stalled"
    assert "retry" in task["progress_message"].lower()
    refunded = await read_charge(db_session, task_id)
    assert refunded.refunded_at is not None

    await service.get_task_with_clips(task_id)
    assert await read_charge(db_session, task_id) == refunded
    redis.exists.assert_awaited_once()


@pytest.mark.asyncio
async def test_cron_recovers_abandoned_tasks_and_preserves_saved_clips_and_live_runs(
    db_session, monkeypatch
):
    queued = await charged_task(db_session, "queued")
    stopped = await charged_task(db_session, "processing")
    partial = await charged_task(db_session, "processing", with_clip=True)
    fresh = await charged_task(db_session, "queued", fresh=True)
    running = await charged_task(db_session, "processing")
    locked = await charged_task(db_session, "processing")
    redis = AsyncMock()
    keys = {in_progress_key_prefix + running, job_key_prefix + stopped}
    redis.exists.side_effect = lambda *requested: len(keys.intersection(requested))

    # Keep the fake Redis state scoped to this test's rows in the shared database.
    find_candidates = TaskRepository.stale_task_candidates
    seeded = {queued, stopped, partial, fresh, running, locked}

    async def candidates(db, queued_seconds, processing_seconds):
        rows = await find_candidates(db, queued_seconds, processing_seconds)
        return [row for row in rows if row["id"] in seeded]

    monkeypatch.setattr(TaskRepository, "stale_task_candidates", staticmethod(candidates))
    async with task_run_guard(db_session, locked):
        assert await sweep_stale_tasks({"redis": redis}) == {"stale_failed": 3}
        refunds = [await read_charge(db_session, task) for task in (queued, stopped)]
        for row in refunds:
            assert row.status == "error" and row.error_code == "task_stalled"
            assert row.refunded_at is not None
        assert await read_charge(db_session, partial) == ("error", "task_stalled", None)
        assert await read_charge(db_session, fresh) == ("queued", None, None)
        for task in (running, locked):
            assert await read_charge(db_session, task) == ("processing", None, None)

        assert await sweep_stale_tasks({"redis": redis}) == {"stale_failed": 0}
        assert [await read_charge(db_session, task) for task in (queued, stopped)] == refunds


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["progress", "deferral"])
async def test_stale_check_cannot_fail_a_refreshed_attempt(db_session, change):
    status = "processing" if change == "progress" else "queued"
    task_id = await charged_task(db_session, status)
    service = TaskService(db_session)
    task = await service.task_repo.get_task_by_id(db_session, task_id)

    async def update_during_check(*keys):
        if change == "progress":
            await TaskRepository.update_task_status(db_session, task_id, status, progress=80)
        else:
            await TaskRepository.save_source_metadata(
                db_session, task_id, {"processing_job_id": "replacement"}
            )
        return 0

    redis = AsyncMock()
    redis.exists.side_effect = update_during_check
    assert await service._fail_stale_task(task, redis) is False
    assert await read_charge(db_session, task_id) == (status, None, None)


@pytest.mark.asyncio
async def test_refund_failure_rolls_back_stalled_status_and_code(db_session, monkeypatch):
    task_id = await charged_task(db_session, "processing")
    service = TaskService(db_session)
    task = await service.task_repo.get_task_by_id(db_session, task_id)
    redis = AsyncMock()
    redis.exists.return_value = 0
    monkeypatch.setattr(
        task_repository, "refund_failed_minute_usage", AsyncMock(side_effect=RuntimeError("refund failed"))
    )

    with pytest.raises(RuntimeError, match="refund failed"):
        await service._fail_stale_task(task, redis)
    assert await read_charge(db_session, task_id) == ("processing", None, None)

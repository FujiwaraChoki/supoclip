from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, call

import pytest
from arq.constants import in_progress_key_prefix, job_key_prefix

from src.repositories import task_repository
from src.services.task_service import TaskService
from src.workers.job_queue import JobQueue


def candidate(status, job_id, *, age_hours=6):
    now = datetime.now(timezone.utc)
    return {
        "id": f"task-{job_id}",
        "processing_job_id": job_id,
        "status": status,
        "created_at": now - timedelta(days=1),
        "updated_at": now - timedelta(hours=age_hours),
    }


@pytest.fixture
def recovery(monkeypatch):
    db = AsyncMock(info={})
    db.execute.return_value = Mock(rowcount=1)
    service = TaskService(db)
    service.config.queued_task_timeout_seconds = 180
    service.config.processing_task_timeout_seconds = 14400
    service._task_run_guard = lambda _: nullcontext()
    refund = AsyncMock()
    monkeypatch.setattr(task_repository, "refund_failed_minute_usage", refund)
    return service, refund


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["processing", "queued"])
async def test_read_fails_stalled_generation_and_requests_conditional_refund(
    recovery, monkeypatch, status
):
    service, refund = recovery
    task = candidate(status, "lost")
    job_id = task.pop("processing_job_id")
    service.task_repo.load_source_metadata = AsyncMock(return_value={"processing_job_id": job_id})
    service.task_repo.get_task_by_id = AsyncMock(side_effect=[task, {**task, "status": "error"}])
    service._load_task_source_settings = AsyncMock(return_value={})
    service.clip_repo.get_clips_by_task = AsyncMock(return_value=[])
    redis = AsyncMock()
    redis.exists.return_value = 0
    monkeypatch.setattr(JobQueue, "get_pool", AsyncMock(return_value=redis))

    result = await service.get_task_with_clips(task["id"])

    assert result["status"] == "error"
    _, params = service.db.execute.await_args.args
    assert params["expected_statuses"] == [status]
    assert params["job_id"] == job_id
    assert params["last_update"] == task["updated_at"]
    assert params["error_code"] == "task_stalled"
    message = params["progress_message"].lower()
    assert "retry" in message and "docker" not in message and "worker" not in message
    refund.assert_awaited_once_with(service.db, task["id"])
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_sweep_checks_redis_only_for_overdue_tasks_and_skips_live_jobs(recovery):
    service, refund = recovery
    service.task_repo.stale_task_candidates = AsyncMock(return_value=[
        candidate("queued", "fresh", age_hours=0),
        candidate("processing", "recent", age_hours=1),
        candidate("queued", "waiting"),
        candidate("processing", "running"),
        candidate("processing", "unknown"),
        candidate("queued", "lost"),
        candidate("processing", "stopped"),
    ])
    redis = AsyncMock()
    redis.exists.side_effect = [1, 1, ConnectionError(), 0, 0]

    assert await service.sweep_stale_tasks(redis) == 2

    service.task_repo.stale_task_candidates.assert_awaited_once_with(service.db, 180, 14400)
    assert redis.exists.await_args_list == [
        call(job_key_prefix + "waiting", in_progress_key_prefix + "waiting"),
        call(in_progress_key_prefix + "running"),
        call(in_progress_key_prefix + "unknown"),
        call(job_key_prefix + "lost", in_progress_key_prefix + "lost"),
        call(in_progress_key_prefix + "stopped"),
    ]
    assert refund.await_args_list == [
        call(service.db, "task-lost"), call(service.db, "task-stopped")
    ]


@pytest.mark.asyncio
async def test_sweep_skips_lost_race_and_continues_after_refund_failure(recovery):
    service, refund = recovery
    service.task_repo.stale_task_candidates = AsyncMock(return_value=[
        candidate("processing", job) for job in ("changed", "failed", "next")
    ])
    service.db.execute.side_effect = [Mock(rowcount=n) for n in (0, 1, 1)]
    refund.side_effect = [RuntimeError("refund failed"), None]
    redis = AsyncMock()
    redis.exists.return_value = 0

    assert await service.sweep_stale_tasks(redis) == 1
    assert refund.await_args_list == [
        call(service.db, "task-failed"), call(service.db, "task-next")
    ]
    service.db.rollback.assert_awaited()

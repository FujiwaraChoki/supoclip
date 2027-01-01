"""A video job's cancel check survives a slow Redis and still honours a real cancel."""

from unittest.mock import AsyncMock

import pytest
from redis.exceptions import TimeoutError as RedisTimeoutError

from src.repositories.edit_transaction import TaskCancelled
from src.repositories.task_repository import TaskRepository
from src.services.task_service import TaskService
from src.workers import tasks as worker_tasks
from src.workers import video_admission
from tests.fixtures.factories import create_source, create_task, create_user

pytestmark = pytest.mark.asyncio


class FlakyRedis:
    """Redis whose cancel-flag reads time out `failures` times before answering."""

    def __init__(self, failures, flag=None):
        self.failures = failures
        self.flag = flag
        self.reads = 0

    async def get(self, key):
        assert key.startswith("task_cancel:")
        self.reads += 1
        if self.reads <= self.failures:
            raise RedisTimeoutError("Timeout reading from redis")
        return self.flag


@pytest.fixture()
def worker(monkeypatch):
    """Run process_video_task up to the pipeline, whose stand-in checks for a cancel."""
    for name in ("admit_video_job", "hold_for_upload"):
        monkeypatch.setattr(video_admission, name, AsyncMock(return_value="run"))
    monkeypatch.setattr(video_admission, "release_video_slot", AsyncMock())
    monkeypatch.setattr(video_admission, "wake_next_video_jobs", AsyncMock())
    monkeypatch.setattr("src.workers.progress.ProgressTracker", lambda *_args: AsyncMock())
    monkeypatch.setattr(worker_tasks, "CANCEL_CHECK_RETRY_SECONDS", 0, raising=False)
    checks = []

    async def pipeline(self, **kwargs):
        cancelled = await kwargs["should_cancel"]()
        checks.append(cancelled)
        if cancelled:
            raise TaskCancelled()
        return {"task_id": kwargs["task_id"], "clips_count": 1}

    monkeypatch.setattr(TaskService, "process_task", pipeline)

    async def run(task_id, redis):
        return await worker_tasks.process_video_task(
            {"redis": redis, "job_try": 1}, task_id, "upload://input.mp4", "upload", "user"
        )

    run.checks = checks
    return run


async def make_task(db_session, status="processing"):
    owner = await create_user(db_session)
    source = await create_source(db_session, source_type="video_url", url="upload://input.mp4")
    return (await create_task(db_session, user_id=owner["id"], source_id=source["id"], status=status))["id"]


async def test_a_redis_timeout_in_the_cancel_check_does_not_fail_the_video(db_session, worker):
    task_id = await make_task(db_session)
    redis = FlakyRedis(failures=10)

    result = await worker(task_id, redis)

    assert result["clips_count"] == 1
    assert worker.checks == [False]
    assert redis.reads == worker_tasks.CANCEL_CHECK_ATTEMPTS


async def test_a_cancel_is_still_honoured_once_redis_answers(db_session, worker):
    task_id = await make_task(db_session)
    redis = FlakyRedis(failures=1, flag="1")

    with pytest.raises(TaskCancelled):
        await worker(task_id, redis)

    assert worker.checks == [True]
    assert redis.reads == 2


async def test_with_redis_down_a_cancelled_task_in_the_database_stops(db_session, worker):
    task_id = await make_task(db_session)
    await TaskRepository.update_task_status(db_session, task_id, "cancelled")
    await db_session.commit()

    with pytest.raises(TaskCancelled):
        await worker(task_id, FlakyRedis(failures=10))

    assert worker.checks == [True]

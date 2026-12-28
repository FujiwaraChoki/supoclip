from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.workers import canary
from src.workers.job_queue import DEFAULT_QUEUE_NAME, JobQueue

VIDEO_JOB = ("process_video_task", ("task-1", "https://example.com/v", "youtube", "user-1"))


@pytest.fixture
def routing(monkeypatch):
    monkeypatch.setenv("CANARY_QUEUE", "supoclip_canary")
    chosen = AsyncMock(return_value=True)
    monkeypatch.setattr(canary, "_chosen", chosen)
    return SimpleNamespace(chosen=chosen, redis=SimpleNamespace(exists=AsyncMock(return_value=1)))


async def queue(routing, name=VIDEO_JOB[0], args=VIDEO_JOB[1]):
    return await canary.queue_for(routing.redis, name, args, DEFAULT_QUEUE_NAME)


async def test_a_chosen_accounts_renders_go_to_the_canary(routing):
    assert await queue(routing) == "supoclip_canary"
    routing.chosen.assert_awaited_with("user-1")
    routing.redis.exists.assert_awaited_with("supoclip_canary:health-check")
    assert await queue(routing, "fx_clip_job", ({"job_id": "j", "user_id": "user-2"},)) == "supoclip_canary"
    routing.chosen.assert_awaited_with("user-2")


async def test_other_jobs_and_other_accounts_stay_on_the_normal_queue(routing):
    assert await queue(routing, "prepare_editor", ("task-1", "clip-1", "clip.mp4")) == DEFAULT_QUEUE_NAME
    routing.chosen.assert_not_awaited()
    routing.chosen.return_value = False
    assert await queue(routing) == DEFAULT_QUEUE_NAME
    routing.redis.exists.assert_not_awaited()


async def test_nothing_is_asked_without_a_canary_queue(routing, monkeypatch):
    monkeypatch.setenv("CANARY_QUEUE", "")
    assert await queue(routing) == DEFAULT_QUEUE_NAME
    routing.chosen.assert_not_awaited()


async def test_a_stopped_canary_or_a_failed_check_costs_no_clip(routing):
    routing.redis.exists.return_value = 0
    assert await queue(routing) == DEFAULT_QUEUE_NAME
    routing.redis.exists.side_effect = ConnectionError
    assert await queue(routing) == DEFAULT_QUEUE_NAME
    routing.chosen.side_effect = RuntimeError
    assert await queue(routing) == DEFAULT_QUEUE_NAME


async def test_a_worker_reads_the_queue_it_is_told_to(monkeypatch):
    monkeypatch.delenv("VIDEO_QUEUE_NAME", raising=False)
    assert canary.video_queue(DEFAULT_QUEUE_NAME) == DEFAULT_QUEUE_NAME
    monkeypatch.setenv("VIDEO_QUEUE_NAME", "supoclip_canary")
    assert canary.video_queue(DEFAULT_QUEUE_NAME) == "supoclip_canary"


async def test_enqueueing_and_deferring_both_ask(routing, monkeypatch):
    pool = SimpleNamespace(exists=routing.redis.exists, enqueue_job=AsyncMock(return_value=SimpleNamespace(job_id="j")))
    monkeypatch.setattr(JobQueue, "get_pool", AsyncMock(return_value=pool))
    await JobQueue.enqueue_processing_job(VIDEO_JOB[0], "fast", *VIDEO_JOB[1])
    await JobQueue.enqueue_job(VIDEO_JOB[0], *VIDEO_JOB[1], _queue_name=DEFAULT_QUEUE_NAME, _defer_by=20)
    await JobQueue.enqueue_job(VIDEO_JOB[0], *VIDEO_JOB[1], _queue_name="supoclip_ai")
    assert [call.kwargs["_queue_name"] for call in pool.enqueue_job.await_args_list] == ["supoclip_canary", "supoclip_canary", "supoclip_ai"]


class Queues:
    """The few Redis commands ``hand_back`` needs."""

    def __init__(self, queues, keys=()):
        self.queues, self.keys = queues, set(keys)

    async def exists(self, key):
        return int(key in self.keys)

    async def zrange(self, queue, start, end, withscores):
        return list(self.queues[queue].items())

    async def zrem(self, queue, job):
        return int(self.queues[queue].pop(job, None) is not None)

    async def zadd(self, queue, jobs):
        self.queues[queue].update(jobs)


async def test_a_stopping_canary_hands_its_waiting_jobs_back(monkeypatch):
    from arq import worker as arq_worker

    monkeypatch.setenv("VIDEO_QUEUE_NAME", "supoclip_canary")
    recorded = AsyncMock()
    monkeypatch.setattr(arq_worker.Worker, "record_health", recorded)
    monkeypatch.setattr(arq_worker.Worker, "_supoclip_canary", False, raising=False)
    canary.install(DEFAULT_QUEUE_NAME)
    redis = Queues({"supoclip_canary": {b"running": 1.0, b"waiting": 2.0}, DEFAULT_QUEUE_NAME: {}},
                   {"arq:in-progress:running", "supoclip_canary:health-check"})
    worker = SimpleNamespace(queue_name="supoclip_canary", allow_pick_jobs=True, pool=redis)
    record = arq_worker.Worker.record_health

    await record(worker)
    recorded.assert_awaited_once()
    worker.allow_pick_jobs = False
    await record(worker)            # another canary worker, or its own last report, is still there
    assert redis.queues[DEFAULT_QUEUE_NAME] == {}
    redis.keys.discard("supoclip_canary:health-check")
    await record(worker)
    assert redis.queues == {"supoclip_canary": {b"running": 1.0}, DEFAULT_QUEUE_NAME: {b"waiting": 2.0}}
    recorded.assert_awaited_once()


async def test_a_normal_worker_is_left_as_it_is(monkeypatch):
    from arq import worker as arq_worker

    monkeypatch.delenv("VIDEO_QUEUE_NAME", raising=False)
    monkeypatch.setattr(arq_worker.Worker, "_supoclip_canary", False, raising=False)
    before = arq_worker.Worker.record_health
    canary.install(DEFAULT_QUEUE_NAME)
    assert arq_worker.Worker.record_health is before

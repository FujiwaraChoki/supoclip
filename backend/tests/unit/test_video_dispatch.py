"""Exercise assignment and ARQ ownership against a real, isolated Redis queue."""

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from arq import create_pool
from arq.connections import RedisSettings
from arq.constants import in_progress_key_prefix
from arq.worker import Worker, func
from redis.exceptions import ConnectionError as RedisError

from src.workers import arq_resilience, dispatch, job_queue, overflow


@pytest.fixture
async def queue(monkeypatch):
    name = f"test-dispatch-{uuid4().hex}"
    settings = RedisSettings()
    settings.host = os.getenv("REDIS_HOST", settings.host)
    settings.port = int(os.getenv("REDIS_PORT", str(settings.port)))
    pool = await create_pool(settings, default_queue_name=name)
    monkeypatch.setattr(job_queue, "DEFAULT_QUEUE_NAME", name)
    monkeypatch.setattr(job_queue.JobQueue, "_pool", pool)
    monkeypatch.setenv("VIDEO_WORKER_DISPATCH", "1")
    monkeypatch.setattr(dispatch, "_pressure", lambda: 0)
    try:
        yield pool, name
    finally:
        keys = await pool.keys(f"*{name}*")
        if keys:
            await pool.delete(*keys)
        await pool.aclose()


async def register(queue, tier=0, slots=1):
    pool, name = queue
    inbox = dispatch.Inbox(name, tier)
    worker = SimpleNamespace(pool=pool, queue_name=name, allow_pick_jobs=True,
                             max_jobs=slots, job_counter=0, in_progress_timeout_s=300,
                             ctx={dispatch.CONTEXT_KEY: inbox})
    await inbox.advertise(worker)
    return inbox, worker


async def test_burst_reserves_each_slot_once_and_skips_stale_or_draining_workers(queue):
    pool, name = queue
    stale, _ = await register(queue)
    await pool.zadd(stale.registry, {stale.id: 1})
    draining, worker = await register(queue)
    worker.allow_pick_jobs = False
    await draining.advertise(worker)
    first, _ = await register(queue, slots=2)
    second, _ = await register(queue, tier=2)
    jobs = [f"{name}-{i}" for i in range(8)]
    await pool.zadd(name, dict.fromkeys(jobs, 1))
    sent = await asyncio.gather(*(dispatch.notify(pool, name, job, "render") for job in jobs * 2))
    assert sum(sent) == 3
    assert await pool.xlen(first.stream) == 2
    assert await pool.xlen(second.stream) == 1
    assert await pool.zcard(name) == len(jobs)
    assert not await pool.exists(stale.stream, draining.stream)


async def test_push_expires_and_polling_recovers_if_worker_disappears(queue, monkeypatch):
    pool, name = queue
    monkeypatch.setattr(dispatch, "LEASE_MS", 100)
    lost, _ = await register(queue)
    job = await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-lost")
    assert await pool.xlen(lost.stream) == 1
    other, worker = await register(queue)
    assert await other.unreserved(pool, [job.encode()]) == []
    assert await arq_resilience._claim(worker, job) is None
    await asyncio.sleep(0.15)
    assert await other.unreserved(pool, [job.encode()]) == [job.encode()]
    assert await arq_resilience._claim(worker, job) is not None


async def test_no_push_for_disabled_deferred_canary_or_already_claimed_jobs(queue, monkeypatch):
    pool, name = queue
    inbox, _ = await register(queue)
    deferred = await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-later", _defer_by=60)
    assert await pool.zscore(name, deferred)
    await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-private", _queue_name=name + "-canary")
    await pool.zadd(name, {name: 1})
    await pool.set(in_progress_key_prefix + name, "other")
    assert not await dispatch.notify(pool, name, name, "render")
    monkeypatch.delenv("VIDEO_WORKER_DISPATCH")
    await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-disabled")
    assert await pool.xlen(inbox.stream) == 0


async def test_failed_notification_does_not_fail_durable_enqueue(queue, monkeypatch):
    pool, name = queue

    async def offline(*args):
        raise RedisError("offline")

    monkeypatch.setattr(pool, "eval", offline)
    job = await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-durable")
    assert await pool.zscore(name, job) is not None


async def test_pressure_cost_and_cached_source_break_ties_within_a_tier(queue, monkeypatch):
    pool, name = queue
    busy, _ = await register(queue, slots=10)
    idle, _ = await register(queue, slots=10)
    await pool.hset(busy.key, "pressure", 0.4)
    url = "https://example.com/watch"
    monkeypatch.setattr("src.youtube_utils.get_youtube_video_id", lambda url: "synthetic")
    digest = dispatch._source(url)[1]
    await pool.set(busy.key + ":cache:" + digest, "1", ex=10)
    job = name + "-heavy"
    await pool.zadd(name, {job: 1})
    assert await dispatch.notify(pool, name, job, "process_video_task", ("task", url))
    assert await pool.xlen(idle.stream) == 1
    await pool.hset(busy.key, "pressure", 0.2)
    job = name + "-warm"
    await pool.zadd(name, {job: 1})
    assert await dispatch.notify(pool, name, job, "process_video_task", ("task", url))
    assert await pool.xlen(busy.stream) == 1


@pytest.mark.parametrize("late", [True, False])
async def test_lost_push_reply_fences_late_delivery_and_releases_only_our_claim(queue, late):
    pool, name = queue
    inbox, worker = await register(queue)
    job = await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-claim")
    fields = (await pool.xrange(inbox.stream))[0][1]
    token = fields[b"token"] + b":test"
    if not late:
        assert await inbox.claim(worker, job, token)
        assert await inbox.claim(worker, job, token)  # same command retried
        assert not await inbox.claim(worker, job, fields[b"token"] + b":replay")
    arq_resilience._unsettled_claims(worker)[job] = token
    await arq_resilience._settle_abandoned_claims(worker)
    assert not await inbox.claim(worker, job, token)
    assert await arq_resilience._claim(worker, job)
    arq_resilience._unsettled_claims(worker)[job] = token
    await arq_resilience._settle_abandoned_claims(worker)
    assert await pool.get(in_progress_key_prefix + job) not in (None, token)


async def test_real_worker_accepts_push_before_overflow_delay_and_runs_once(queue):
    pool, name = queue
    arq_resilience.install()
    inbox = dispatch.Inbox(name, 60)
    overflow.take_only_overflow(pool, name, 60)
    ran = asyncio.Event()
    started = []

    async def render(ctx):
        started.append(ctx["job_id"])
        ran.set()

    worker = Worker([func(render, name="render")], redis_pool=pool, queue_name=name, handle_signals=False,
                    ctx={dispatch.CONTEXT_KEY: inbox}, max_jobs=1, keep_result=0)
    task = asyncio.create_task(worker.main())
    try:
        async with asyncio.timeout(3):
            while not await pool.exists(inbox.key):
                await asyncio.sleep(0.01)
            job = await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-live")
            await ran.wait()
            while worker.job_counter:
                await asyncio.sleep(0.01)
        assert started == [job]
        assert await pool.zcard(name) == 0
        assert worker.jobs_complete == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await worker.close()


async def test_claim_counts_each_slot_once_before_the_next_heartbeat(queue):
    pool, name = queue
    primary, worker = await register(queue, slots=2)
    backup, _ = await register(queue, tier=2)
    first = await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-one")
    fields = (await pool.xrange(primary.stream))[0][1]
    assert await primary.claim(worker, first, fields[b"token"] + b":one")
    assert await pool.zcard(primary.key + ":pending") == 0
    await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-two")
    assert await pool.xlen(primary.stream) == 2
    assert await pool.xlen(backup.stream) == 0
    await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-three")
    assert await pool.xlen(backup.stream) == 1


async def test_notification_cannot_revive_a_removed_or_postponed_job(queue):
    pool, name = queue
    inbox, worker = await register(queue)
    job = await job_queue.JobQueue.enqueue_job("render", _job_id=name + "-old")
    fields = (await pool.xrange(inbox.stream))[0][1]
    await pool.zrem(name, job)
    assert not await inbox.claim(worker, job, fields[b"token"] + b":removed")
    await pool.zadd(name, {job: 10**15})
    assert not await inbox.claim(worker, job, fields[b"token"] + b":later")
    assert not await pool.exists(in_progress_key_prefix + job)

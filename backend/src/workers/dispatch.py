"""Optional push delivery for the ordinary ARQ video queue.

The sorted set stays authoritative. A notification reserves capacity briefly,
but starts no work until the worker acquires ARQ's normal in-progress key.
Each worker process has its own stream, including during rolling deploys.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from pathlib import Path
from uuid import uuid4

from arq.constants import in_progress_key_prefix

logger = logging.getLogger(__name__)
LEASE_MS = 1000
LIVE_MS = 3000
MAX_WORKERS = 64
CONTEXT_KEY = "video_dispatch"


def enabled() -> bool:
    return os.getenv("VIDEO_WORKER_DISPATCH", "").strip().lower() in {"1", "true", "yes", "on"}


def reservation(queue: str, job_id: str) -> str:
    return f"{queue}:dispatch:lease:{job_id}"


# Match ARQ timestamp_ms rounding, including jobs submitted in this millisecond.
_CLOCK = """
local clock = redis.call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000 + 0.5)
"""

_REGISTER = _CLOCK + """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
redis.call('ZADD', KEYS[1], now + ARGV[2], ARGV[1])
redis.call('PEXPIRE', KEYS[1], ARGV[2] * 2)
redis.call('HSET', KEYS[2], 'free', ARGV[3], 'capacity', ARGV[4],
           'tier', ARGV[5], 'pressure', ARGV[6])
redis.call('PEXPIRE', KEYS[2], ARGV[2])
"""

# Bound both the candidate list and the stream. Rank by priority tier, then
# spare capacity, with a source-cache bonus and a higher pressure penalty for
# full renders. Counts include reservations made since the last heartbeat.
_ASSIGN = _CLOCK + """
local due = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not due or tonumber(due) > now or redis.call('EXISTS', KEYS[2], KEYS[3]) > 0 then
    return false
end
local best, bestTier, bestScore
local workers = redis.call('ZRANGEBYSCORE', KEYS[4], '(' .. now, '+inf', 'LIMIT', 0, ARGV[4])
for _, id in ipairs(workers) do
    local key = KEYS[4] .. ':' .. id
    local stats = redis.call('HMGET', key, 'free', 'capacity', 'tier', 'pressure')
    if stats[1] then
        local pending = key .. ':pending'
        redis.call('ZREMRANGEBYSCORE', pending, '-inf', now)
        local free = tonumber(stats[1]) - redis.call('ZCARD', pending)
        local tier = tonumber(stats[3])
        local score = free / tonumber(stats[2]) - tonumber(stats[4]) * tonumber(ARGV[5])
        if ARGV[6] ~= '' and redis.call('EXISTS', key .. ':cache:' .. ARGV[6]) == 1 then
            score = score + 0.25
        end
        if free > 0 and (not best or tier < bestTier or (tier == bestTier and score > bestScore)) then
            best, bestTier, bestScore = key, tier, score
        end
    end
end
if not best then return false end
local pending, stream = best .. ':pending', best .. ':stream'
redis.call('SET', KEYS[3], ARGV[2], 'PX', ARGV[3])
redis.call('ZADD', pending, now + ARGV[3], ARGV[2])
redis.call('PEXPIRE', pending, ARGV[3] * 2)
redis.call('XADD', stream, 'MAXLEN', 128, '*', 'job', ARGV[1], 'token', ARGV[2])
redis.call('EXPIRE', stream, 30)
return best
"""

# Use the same token across transparent network retries. On an ambiguous
# result, the poller's settlement script revokes both lease and claim.
_CLAIM = _CLOCK + """
local lease = string.match(ARGV[2], '^[^:]+')
local due = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not due or tonumber(due) > now then return false end
if redis.call('GET', KEYS[2]) == ARGV[2] then return due end
if redis.call('GET', KEYS[3]) ~= lease or redis.call('PTTL', KEYS[4]) <= 0 then
    return false
end
if not redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return false end
redis.call('DEL', KEYS[3])
redis.call('ZREM', KEYS[4] .. ':pending', lease)
redis.call('HINCRBY', KEYS[4], 'free', -1)
return due
"""


def _source(url: str) -> tuple[str, str] | None:
    from ..youtube_utils import get_youtube_video_id

    video_id = get_youtube_video_id(url)
    if video_id:
        return video_id, hashlib.sha256(video_id.encode()).hexdigest()
    return None


async def notify(redis, queue: str, job_id: str, function: str, args=()) -> bool:
    """Best effort after durable enqueue or wake. Never fail a submitted task."""
    from .job_queue import DEFAULT_QUEUE_NAME

    if queue != DEFAULT_QUEUE_NAME or not enabled():
        return False
    try:
        full_render = function == "process_video_task"
        source = _source(args[1]) if full_render and len(args) > 1 else None
        async with asyncio.timeout(0.1):
            return bool(await redis.eval(
                _ASSIGN, 4, queue, in_progress_key_prefix + job_id,
                reservation(queue, job_id), queue + ":dispatch",
                job_id, uuid4().hex, LEASE_MS, MAX_WORKERS, 1 if full_render else 0.5,
                source[1] if source else "",
            ))
    except Exception:
        logger.warning("Video dispatch unavailable, leaving job for normal pickup", exc_info=True)
        return False


def _pressure() -> float:
    """Approximate host pressure, including work outside the render process."""
    try:
        load = os.getloadavg()[0] / (os.cpu_count() or 1)
    except (AttributeError, OSError):
        load = 0
    try:
        memory = {row.split()[0]: int(row.split()[1]) for row in Path("/proc/meminfo").read_text().splitlines()
                  if row.startswith(("MemAvailable:", "MemTotal:"))}
        return max(load, 1 - memory["MemAvailable:"] / memory["MemTotal:"])
    except (OSError, ValueError, IndexError, KeyError, ZeroDivisionError):
        return load


class Inbox:
    def __init__(self, queue: str, tier: float):
        self.queue = queue
        self.tier = tier
        self.registry = queue + ":dispatch"
        self.id = uuid4().hex
        self.key = self.registry + ":" + self.id
        self.stream = self.key + ":stream"
        self.cursor = "0-0"

    async def advertise(self, worker) -> None:
        if not worker.allow_pick_jobs:
            await self.close(worker.pool)
            return
        await worker.pool.eval(
            _REGISTER, 2, self.registry, self.key, self.id, LIVE_MS,
            worker.max_jobs - worker.job_counter, worker.max_jobs, self.tier, _pressure(),
        )

    async def close(self, redis) -> None:
        async with redis.pipeline() as pipe:
            await pipe.zrem(self.registry, self.id).delete(self.key, self.stream, self.key + ":pending").execute()

    async def remember_cache(self, redis, url: str) -> None:
        try:
            from ..youtube_source import MANIFEST_NAME, cache_dir_for

            source = _source(url)
            if source and (cache_dir_for(source[0]) / MANIFEST_NAME).is_file():
                async with asyncio.timeout(0.1):
                    await redis.set(self.key + ":cache:" + source[1], "1", ex=600)
        except Exception:
            logger.debug("Could not advertise a cached video", exc_info=True)

    async def unreserved(self, redis, jobs: list[bytes]) -> list[bytes]:
        """Avoid serial remote WATCH calls on jobs already running or reserved."""
        keys = []
        for job in jobs:
            name = job.decode()
            keys.extend((in_progress_key_prefix + name, reservation(self.queue, name)))
        values = await redis.mget(keys)
        return [job for i, job in enumerate(jobs) if not any(values[i * 2:i * 2 + 2])]

    async def claim(self, worker, job_id: str, token: bytes) -> int | None:
        score = await worker.pool.eval(
            _CLAIM, 4, self.queue, in_progress_key_prefix + job_id, reservation(self.queue, job_id),
            self.key, job_id, token, int(worker.in_progress_timeout_s * 1000),
        )
        return int(score) if score is not None else None

    async def listen(self, worker, until: float) -> None:
        """Spend the remainder of ARQ's normal poll period waiting for pushes."""
        while worker.allow_pick_jobs and worker.job_counter < worker.max_jobs:
            remaining = int((until - time.monotonic()) * 1000)
            if remaining <= 0:
                return
            batches = await worker.pool.xread(
                {self.stream: self.cursor}, block=remaining, count=worker.max_jobs - worker.job_counter,
            )
            if not batches:
                return
            for _, entries in batches:
                for self.cursor, fields in entries:
                    if not worker.allow_pick_jobs:
                        return
                    await worker.start_jobs([fields[b"job"]], dispatch_token=fields[b"token"])

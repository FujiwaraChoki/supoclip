"""Send chosen accounts' render jobs to a canary worker first.

A canary worker is an ordinary video worker that reads its own queue (``VIDEO_QUEUE_NAME``) and can run another
release than the rest. ``CANARY_QUEUE`` names that queue for everything that enqueues jobs; empty, the default,
switches this off. The ``canary_worker`` feature flag says whose jobs go there.

It never costs anybody a clip: with the flag off, without a live canary worker, or when any check fails, the job goes
to the normal queue. See "Trying a release on some accounts first" in docs/render-worker.md.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional, Sequence

from arq import worker as arq_worker
from arq.constants import health_check_key_suffix, in_progress_key_prefix

logger = logging.getLogger(__name__)


def canary_queue() -> str:
    """The canary worker's queue, or "" when there is none."""
    return (os.getenv("CANARY_QUEUE") or "").strip()


def video_queue(default: str) -> str:
    """The queue this video worker reads."""
    return (os.getenv("VIDEO_QUEUE_NAME") or "").strip() or default


def video_queues(default: str) -> list[str]:
    """Every queue a video job may wait on."""
    queue = canary_queue()
    return [default, queue] if queue and queue != default else [default]


def job_owner(function_name: str, args: Sequence[Any]) -> Optional[str]:
    """Whose clips a job renders. None for a job that always goes to the normal queue."""
    if function_name == "process_video_task" and len(args) > 3:
        return args[3] or None
    if function_name == "fx_clip_job" and args and isinstance(args[0], dict):
        return args[0].get("user_id") or None
    return None


async def _chosen(user_id: str) -> bool:
    from ..database import AsyncSessionLocal
    from ..feature_flags import CANARY_WORKER, is_enabled

    async with AsyncSessionLocal() as db:
        return await is_enabled(db, CANARY_WORKER, platform="web", user_id=user_id)


async def queue_for(redis: Any, function_name: str, args: Sequence[Any], default: str) -> str:
    """The queue for this job: the canary's for a chosen account while its worker is alive, else ``default``."""
    queue = canary_queue()
    user_id = job_owner(function_name, args) if queue and queue != default else None
    if not user_id:
        return default
    try:
        if not await _chosen(user_id):
            return default
        if not await redis.exists(queue + health_check_key_suffix):
            logger.warning("Canary worker is not running; %s goes to %s", function_name, default)
            return default
    except Exception:  # noqa: BLE001 - the normal queue is always right
        logger.warning("Could not choose a queue for %s; it goes to %s", function_name, default, exc_info=True)
        return default
    return queue


async def hand_back(redis: Any, queue: str, default: str) -> int:
    """Move the jobs nobody has started from ``queue`` to ``default``, with the time they are due. A job's data does not name
    its queue, so any video worker can run it."""
    moved = 0
    for job_id, due in await redis.zrange(queue, 0, -1, withscores=True):
        name = job_id.decode() if isinstance(job_id, bytes) else job_id
        if await redis.exists(in_progress_key_prefix + name):
            continue
        # Whoever removes it owns it: another canary worker may be claiming it right now.
        if await redis.zrem(queue, job_id):
            await redis.zadd(default, {job_id: due})
            moved += 1
    if moved:
        logger.info("Canary worker is stopping: %d waiting jobs went back to %s", moved, default)
    return moved


def install(default: str) -> None:
    """On a canary worker: stop reporting as alive as soon as it is told to stop, although it still finishes its jobs, and
    hand the waiting ones back once no other worker reads its queue."""
    queue = video_queue(default)
    if queue == default or getattr(arq_worker.Worker, "_supoclip_canary", False):
        return
    record_health = arq_worker.Worker.record_health

    async def record_or_hand_back(worker: Any) -> None:
        if worker.queue_name != queue or worker.allow_pick_jobs:
            await record_health(worker)
        elif not await worker.pool.exists(queue + health_check_key_suffix):
            await hand_back(worker.pool, queue, default)

    arq_worker.Worker.record_health = record_or_hand_back
    arq_worker.Worker._supoclip_canary = True

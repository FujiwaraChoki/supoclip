"""Daily counts per person, in Redis like the app's other ones, for what a run doesn't limit by itself."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from ..workers.job_queue import JobQueue

logger = logging.getLogger(__name__)


def _key(what: str, user_id: str) -> str:
    return f"style-learning:{what}:{user_id}:{datetime.now(timezone.utc):%Y%m%d}"


async def spend(what: str, user_id: str, limit: int) -> bool:
    """Count one, False when the day's (UTC) are used up. Raises when Redis can't be reached."""
    redis = await JobQueue.get_pool()
    key = _key(what, user_id)
    count = int(await redis.incr(key))
    if count == 1:
        await redis.expire(key, 2 * 86400)
    return count <= limit


async def spend_if_counted(what: str, user_id: str, limit: int) -> bool:
    """``spend`` for what costs little: Redis trouble doesn't stop anybody."""
    try:
        return await spend(what, user_id, limit)
    except Exception:  # noqa: BLE001
        logger.warning("Could not count %s", what, exc_info=True)
        return True


async def give_back(what: str, user_id: str) -> None:
    """Nothing came of it."""
    try:
        await (await JobQueue.get_pool()).decr(_key(what, user_id))
    except Exception:  # noqa: BLE001
        logger.warning("Could not give back one of %s", what, exc_info=True)

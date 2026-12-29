"""Live updates of one learning run, through a Redis stream.

The worker and the API append, and every open page reads over SSE from any API process. A page that
reconnects passes the last id it saw and misses nothing. Same design as ``agent/events.py``.
"""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator, Optional

from ..config import get_config
from ..workers.job_queue import JobQueue
from .contracts import Event

logger = logging.getLogger(__name__)

STREAM_TTL_SECONDS = 24 * 3600
STREAM_MAX_LEN = 1000


def stream_key(run_id: str) -> str:
    return f"style-learning:{run_id}:events"


async def publish(run_id: str, event: Event, data: dict[str, Any]) -> Optional[str]:
    """Append an event. Never raises: a lost one is made up for on the next load."""
    try:
        redis = await JobQueue.get_pool()
        key = stream_key(run_id)
        event_id = await redis.xadd(
            key, {"event": event, "data": json.dumps(data, default=str)}, maxlen=STREAM_MAX_LEN, approximate=True,
        )
        await redis.expire(key, STREAM_TTL_SECONDS)
        return event_id.decode() if isinstance(event_id, bytes) else str(event_id)
    except Exception:  # noqa: BLE001
        logger.warning("Could not publish learning event %s", event, exc_info=True)
        return None


async def latest_id(run_id: str) -> str:
    """The newest event's id. Read it before the run itself, then listen from it."""
    try:
        redis = await JobQueue.get_pool()
        entries = await redis.xrevrange(stream_key(run_id), count=1)
        if entries:
            entry_id = entries[0][0]
            return entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
    except Exception:  # noqa: BLE001
        logger.warning("Could not read the learning event stream", exc_info=True)
    return "0-0"


async def listen(run_id: str, after: str, *, block_ms: int = 15000) -> AsyncIterator[tuple[str, str, dict[str, Any]]]:
    """Yield ``(id, event, data)`` after ``after``, and ``("", "ping", {})`` while idle.

    A blocking read holds its connection, so each listener has its own client."""
    from redis import asyncio as redis

    config = get_config()
    client = redis.Redis(
        host=config.redis_host, port=config.redis_port, password=config.redis_password, decode_responses=True
    )
    cursor = after or "0-0"
    try:
        while True:
            response = await client.xread({stream_key(run_id): cursor}, count=200, block=block_ms)
            if not response:
                yield "", "ping", {}
                continue
            for _stream, entries in response:
                for entry_id, fields in entries:
                    cursor = entry_id
                    try:
                        data = json.loads(fields.get("data") or "{}")
                    except ValueError:
                        data = {}
                    yield entry_id, fields.get("event", "message"), data
    finally:
        await client.aclose()

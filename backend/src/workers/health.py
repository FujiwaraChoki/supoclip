"""Container healthcheck of a worker: is its heartbeat in Redis?

``python -m src.workers.health [video|cron|ai]`` exits 0 when it is and 1 when it is not, like ``arq --check``. That
command imports the worker's settings first, and with them the whole video pipeline: seconds of CPU, every 30 seconds,
in every worker container, to read one key. Keep this module free of imports from the application for the same reason.
"""

from __future__ import annotations

import os
import sys

import redis

# Equal to the workers' own constants and to arq's key suffix; test_worker_healthcheck.py compares them.
HEARTBEAT_SUFFIX = ":health-check"
QUEUES = {"video": "supoclip_tasks", "cron": "supoclip_cron", "ai": "supoclip_ai"}
TIMEOUT_SECONDS = 5


def heartbeat_key(worker: str) -> str:
    queue = QUEUES[worker]
    if worker == "video":  # a canary worker reads a queue of its own (workers/canary.py)
        queue = (os.getenv("VIDEO_QUEUE_NAME") or "").strip() or queue
    return queue + HEARTBEAT_SUFFIX


def alive(worker: str) -> bool:
    with redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        password=(os.getenv("REDIS_PASSWORD") or "").strip() or None,
        socket_connect_timeout=TIMEOUT_SECONDS,
        socket_timeout=TIMEOUT_SECONDS,
    ) as client:
        return bool(client.exists(heartbeat_key(worker)))


def main(arguments: list[str]) -> int:
    worker = arguments[0] if arguments else "video"
    if worker not in QUEUES:
        print(f"Unknown worker {worker!r}; choose one of {', '.join(QUEUES)}", file=sys.stderr)
        return 2
    try:
        if alive(worker):
            return 0
        print(f"No heartbeat from the {worker} worker", file=sys.stderr)
    except redis.RedisError as error:
        print(f"Could not read the heartbeat: {type(error).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

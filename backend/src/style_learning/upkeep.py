"""What the cron worker does for learning runs."""

from __future__ import annotations

import logging
from typing import Any

from ..database import AsyncSessionLocal
from ..repositories.style_learning_repository import StyleLearningRepository
from ..workers.job_queue import DuplicateJobError
from . import events, learner, notify
from .contracts import MAX_ATTEMPTS, tries

logger = logging.getLogger(__name__)


async def continue_learning_runs(_ctx: dict[str, Any]) -> None:
    """Hand runs whose worker went away to another one, and fail them after ``MAX_ATTEMPTS`` workers."""
    async with AsyncSessionLocal() as db:
        for run in await StyleLearningRepository.stalled_runs(db):
            try:
                if tries(run) < MAX_ATTEMPTS:
                    await learner.enqueue_learning(run["id"], run["attempts"])
                    continue
                failed = await StyleLearningRepository.give_up(db, run, "internal")
                if failed is None:
                    continue
                logger.error("A learning run was given up after %s workers", MAX_ATTEMPTS)
                await events.publish(run["id"], "run", {"run": await StyleLearningRepository.run_view(db, failed)})
                await notify.run_finished(db, failed)
            except DuplicateJobError:
                pass  # Still waiting in the queue.
            except Exception:  # noqa: BLE001 - one run must not hold up the others
                logger.exception("Could not continue a learning run")
                await db.rollback()


async def delete_expired_learning_media(_ctx: dict[str, Any]) -> None:
    async with AsyncSessionLocal() as db:
        await StyleLearningRepository.expire_media(db)

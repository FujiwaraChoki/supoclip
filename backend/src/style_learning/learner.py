"""The learner: looks at a run's clips with Claude and turns them into styles. The one door to it for the API and workers."""

from __future__ import annotations

from typing import Any

from ..services.ai_edit_service import AI_EDIT_QUEUE
from ..workers.job_queue import JobQueue

LEARN_JOB = "learn_styles_job"


class LearnerError(Exception):
    """The learner can't answer. ``code`` is ``learner_unavailable`` (try again later) or ``not_possible``."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


async def enqueue_learning(run_id: str, attempts: int) -> None:
    """Hand a run to the AI worker. Asking twice for the same attempt queues it once."""
    await JobQueue.enqueue_job(LEARN_JOB, run_id, _queue_name=AI_EDIT_QUEUE, _job_id=f"{LEARN_JOB}:{run_id}:{attempts}")


async def learn_styles_job(_ctx: dict[str, Any], run_id: str) -> None:
    """The job on the AI worker. Built in the learner's pull request."""
    raise LearnerError("learner_unavailable", f"Nothing can learn run {run_id} yet.")


async def correct_settings(settings: dict[str, Any], instruction: str, locale: str) -> tuple[dict[str, Any], str]:
    """Preset settings changed the way ``instruction`` asks, and one sentence on what changed, in ``locale``."""
    raise LearnerError("learner_unavailable", "Corrections aren't available yet.")

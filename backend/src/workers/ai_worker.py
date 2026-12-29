"""ARQ worker for AI editing.

Runs on its own queue and container so a creator's edit request answers in
seconds even while the main worker is busy rendering. It imports only the
editor and AI modules, not the video pipeline.

Run with: arq src.workers.ai_worker.AIWorkerSettings
"""

import os

# Before observability reads it: logs and errors from here are the AI worker's.
os.environ["SUPOCLIP_SERVICE"] = "ai-worker"

from arq.worker import func  # noqa: E402

from ..config import Config  # noqa: E402
from ..observability import configure_logging  # noqa: E402
from ..edit_fx.env import edit_plan_timeout  # noqa: E402
from .redis_settings import arq_redis_settings, on_arq_startup  # noqa: E402
from . import arq_resilience
from ..services.ai_edit_service import (  # noqa: E402
    AI_EDIT_QUEUE,
    AI_EDIT_TIMEOUT_SECONDS,
    ai_edit_job,
    edit_fx_plan_job,
)
from ..style_learning.learner import LEARN_TIMEOUT_SECONDS, learn_styles_job  # noqa: E402

configure_logging()


arq_resilience.install()


class AIWorkerSettings:
    config = Config()
    # One try: the browser shows the failure and the creator can resend.
    functions = [
        func(ai_edit_job, timeout=AI_EDIT_TIMEOUT_SECONDS * 3, max_tries=1, keep_result=0),
        # Dynamic edits: beat tagging for the studio. plan_beats bounds its own LLM call by
        # EDIT_PLAN_TIMEOUT_SECONDS and falls back to heuristics, so this only guards a stuck job.
        func(edit_fx_plan_job, timeout=edit_plan_timeout() * 2 + 30, max_tries=1, keep_result=0),
        # Learn from your clips. One try here as well: a run whose worker is gone is queued again by a cron.
        func(learn_styles_job, timeout=LEARN_TIMEOUT_SECONDS, max_tries=1, keep_result=0),
    ]
    queue_name = AI_EDIT_QUEUE
    redis_settings = arq_redis_settings(config)
    on_startup = on_arq_startup
    # Jobs are network-bound (Claude, Pexels search), so many can run at once.
    max_jobs = 16
    health_check_interval = 30

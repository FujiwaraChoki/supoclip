"""Maintenance jobs on their own queue.

Video renders share a few CPU slots and can run for hours. Cron jobs used to
be appended to that same queue, so a busy worker accumulated one new copy of
each schedule every time it came due. This worker drains ``supoclip_cron``
only. Each schedule uses one stable job id: while that job is queued or
running, arq refuses another copy.

The worker container starts this process next to the video worker. The
optional ``cron-worker`` Compose service (profile ``cron``) is the same
process on its own; set ``EMBED_CRON_WORKER=0`` on the video worker when
using it.

Run it on the machine that hosts the API. Uploads and user fonts are written
to that machine's disk first, and ``copy_pending_uploads`` and
``cleanup_media`` are what move the leftovers into object storage. A video
worker on another machine sets ``EMBED_CRON_WORKER=0`` and keeps its own disk
tidy with ``maintain_local_scratch``.
"""

import os

os.environ["SUPOCLIP_SERVICE"] = "cron-worker"

from arq import cron  # noqa: E402

from ..config import Config  # noqa: E402
from ..observability import configure_logging  # noqa: E402
from ..cancellation_reviews.runner import process_cancellation_reviews  # noqa: E402
from ..feedback.delivery import deliver_feedback_webhooks  # noqa: E402
from ..style_learning.upkeep import continue_learning_runs, delete_expired_learning_media  # noqa: E402
from .media_cleanup import cleanup_media, copy_pending_uploads, sweep_orphaned_media  # noqa: E402
from .redis_settings import arq_redis_settings, on_arq_startup  # noqa: E402
from .media_replication import check_media_storage, replicate_pending_media  # noqa: E402
from .tasks import (  # noqa: E402
    advance_live_sessions,
    dispatch_scheduled_social_posts,
    enforce_youtube_data_retention,
    forget_old_preview_inboxes,
    refresh_social_metrics,
    sweep_stale_tasks,
    unlock_paid_previews,
)

configure_logging()

CRON_QUEUE_NAME = "supoclip_cron"


def scheduled(coroutine, **kwargs):
    """One pending job per cron function, across every schedule tick."""
    name = f"cron:{coroutine.__name__}"
    return cron(coroutine, name=name, job_id=name, unique=True, **kwargs)


class CronWorkerSettings:
    config = Config()
    functions = []
    queue_name = CRON_QUEUE_NAME
    redis_settings = arq_redis_settings(config)
    on_startup = on_arq_startup
    max_jobs = 4
    max_tries = 1
    job_timeout = 3600
    health_check_interval = 30
    cron_jobs = [
        scheduled(check_media_storage, second=20, run_at_startup=True, timeout=120),
        scheduled(replicate_pending_media, second=40, run_at_startup=True, timeout=1800),
        scheduled(
            cleanup_media,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            run_at_startup=True,
        ),
        scheduled(sweep_orphaned_media, hour={0, 6, 12, 18}, minute=15),
        scheduled(copy_pending_uploads, second=10, run_at_startup=True, timeout=1800),
        scheduled(sweep_stale_tasks, minute=set(range(0, 60, 5)), second=30, timeout=300),
        scheduled(dispatch_scheduled_social_posts, second=0, timeout=300),
        # Continuous live clipping: the next part of every stream that is due.
        scheduled(advance_live_sessions, second=35, timeout=900),
        # Free previews the owner paid to unlock, when the tab that would do it is gone.
        scheduled(unlock_paid_previews, second=25, timeout=300),
        scheduled(refresh_social_metrics, minute=7, second=0, timeout=1800),
        # Stored YouTube API data is refreshed or deleted within 30 days.
        scheduled(enforce_youtube_data_retention, minute=37, second=0, timeout=3000),
        scheduled(forget_old_preview_inboxes, hour=4, minute=22, second=0, timeout=300),
        # Off unless CANCELLATION_REVIEWS_ENABLED; a run handles at most three reviews.
        scheduled(process_cancellation_reviews, second=30, timeout=1800),
        # Retries feedback webhook deliveries the API's first attempt didn't send.
        scheduled(deliver_feedback_webhooks, second=50, timeout=600),
        # Learn from your clips: runs whose worker went away, and clips whose time is up.
        scheduled(continue_learning_runs, second=15, timeout=300),
        scheduled(delete_expired_learning_media, minute=47, second=0, timeout=600),
    ]

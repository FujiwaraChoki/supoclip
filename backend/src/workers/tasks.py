"""
Worker tasks - background jobs processed by arq workers.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional
import json
from arq import Retry
from arq.worker import func
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from ..repositories.task_run_guard import TaskRunBusy
from ..youtube_proxy_trial import run_trial_job

from ..observability import configure_logging, set_trace_id, set_user_id

configure_logging()

logger = logging.getLogger(__name__)

# A slow or briefly unreachable Redis must not end a render: the cancel flag is
# read again a few times, then the task's own status in the database decides.
CANCEL_CHECK_ATTEMPTS = 3
CANCEL_CHECK_RETRY_SECONDS = 0.5
_REDIS_UNAVAILABLE = (RedisTimeoutError, RedisConnectionError, TimeoutError, ConnectionError)


async def _cancelled_in_database(task_id: str) -> bool:
    from sqlalchemy import text

    from ..database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            status = (
                await db.execute(text("SELECT status FROM tasks WHERE id = :id"), {"id": task_id})
            ).scalar_one_or_none()
    except Exception:
        logger.warning("Cancel check for task %s could not read the task; continuing", task_id, exc_info=True)
        return False
    return status == "cancelled"


async def task_cancel_requested(redis, task_id: str) -> bool:
    """Whether the user cancelled this task, tolerating a Redis outage."""
    for attempt in range(CANCEL_CHECK_ATTEMPTS):
        try:
            return bool(await redis.get(f"task_cancel:{task_id}"))
        except _REDIS_UNAVAILABLE as exc:
            error = exc
            if attempt + 1 < CANCEL_CHECK_ATTEMPTS:
                await asyncio.sleep(CANCEL_CHECK_RETRY_SECONDS)
    logger.warning(
        "Cancel flag for task %s unreadable after %d tries (%s); using the task status",
        task_id, CANCEL_CHECK_ATTEMPTS, error,
    )
    return await _cancelled_in_database(task_id)


async def process_video_task(
    ctx: Dict[str, Any],
    task_id: str,
    url: str,
    source_type: str,
    user_id: str,
    font_family: Optional[str] = None,
    font_size: Optional[int] = None,
    font_color: Optional[str] = None,
    caption_template: str = "default",
    processing_mode: str = "fast",
    output_format: str = "vertical",
    add_subtitles: bool = True,
    cleanup_settings: Dict[str, Any] | None = None,
    clip_length: str = "auto",
) -> Dict[str, Any]:
    """
    Background worker task to process a video.

    Args:
        ctx: arq context (provides Redis connection and other utilities)
        task_id: Task ID to update
        url: Video URL or file path
        source_type: "youtube" or "upload"
        user_id: User ID who created the task
        font_family: Font family for subtitles
        font_size: Font size for subtitles
        font_color: Font color for subtitles

    Returns:
        Dict with processing results
    """
    from ..database import AsyncSessionLocal
    from ..runtime_settings import load_runtime_settings_cache
    from ..services.task_service import TaskService
    from ..workers.progress import ProgressTracker

    set_trace_id(f"task-{task_id}")
    set_user_id(user_id)
    logger.info(f"Worker processing task {task_id}")

    from ..font_registry import fetch_user_font
    from ..utils.async_helpers import run_in_thread
    from .video_admission import (
        UPLOAD_LOST_MESSAGE,
        UPLOAD_WAIT_MESSAGE,
        admit_video_job,
        hold_for_upload,
        release_video_slot,
        wake_next_video_jobs,
    )

    job_args = (
        task_id,
        url,
        source_type,
        user_id,
        font_family,
        font_size,
        font_color,
        caption_template,
        processing_mode,
        output_format,
        add_subtitles,
        cleanup_settings,
        clip_length,
    )

    # Create progress tracker
    progress = ProgressTracker(ctx["redis"], task_id)

    async with AsyncSessionLocal() as db:
        from ..repositories.task_repository import TaskRepository

        await load_runtime_settings_cache(db)
        task_record = await TaskRepository.get_task_by_id(db, task_id)
        task_team_id = task_record.get("team_id") if task_record else None
        decision = await admit_video_job(
            ctx, db, task_id=task_id, user_id=user_id, job_args=job_args, url=url
        )
        if decision != "run":
            logger.info("Video task %s admission=%s", task_id, decision)
            return {"task_id": task_id, "admission": decision}

        # An upload this machine cannot read yet goes back on the queue.
        decision = await hold_for_upload(
            ctx,
            db,
            task_id=task_id,
            user_id=user_id,
            url=url,
            job_args=job_args,
            team_id=task_team_id,
        )
        if decision != "run":
            if decision == "failed":
                await progress.error(UPLOAD_LOST_MESSAGE)
            else:
                await progress.update(0, UPLOAD_WAIT_MESSAGE, "queued")
            return {"task_id": task_id, "admission": decision}

        # Admission only read. Close that transaction before the render writes.
        await db.commit()
        task_service = TaskService(db)
        if font_family:
            try:
                # A font the user uploaded lives on the API's disk and in object storage.
                await run_in_thread(fetch_user_font, font_family, user_id)
            except Exception:
                logger.warning("Could not fetch font for task %s; captions use the default", task_id, exc_info=True)

        try:
            # Progress callback
            async def update_progress(
                percent: int, message: str, status: str = "processing"
            ):
                await progress.update(percent, message, status)
                logger.info(f"Task {task_id}: {percent}% - {message}")

            async def should_cancel() -> bool:
                return await task_cancel_requested(ctx["redis"], task_id)

            async def clip_ready_callback(
                clip_index: int, total_clips: int, clip_data: dict
            ):
                await progress.clip_ready(clip_index, total_clips, clip_data)

            # Process the video
            result = await run_trial_job(
                task_service.process_task, ctx["redis"], task_id, source_type,
                task_id=task_id,
                url=url,
                source_type=source_type,
                user_id=user_id,
                font_family=font_family,
                font_size=font_size,
                font_color=font_color,
                caption_template=caption_template,
                processing_mode=processing_mode,
                output_format=output_format,
                add_subtitles=add_subtitles,
                progress_callback=update_progress,
                should_cancel=should_cancel,
                clip_ready_callback=clip_ready_callback,
                cleanup_settings=cleanup_settings,
                clip_length=clip_length,
            )

            if source_type == "youtube" and (inbox := ctx.get(dispatch.CONTEXT_KEY)):
                await inbox.remember_cache(ctx["redis"], url)
            logger.info(f"Task {task_id} completed successfully")
            return result

        except TaskRunBusy:
            # A resume request may still own the guard while publishing this job.
            # Retry without rewriting task state or creating a dead-letter entry.
            raise Retry(defer=2)
        except Exception as e:
            logger.error(f"Task {task_id} failed: {e}", exc_info=True)
            try:
                job_try = int(ctx.get("job_try", 1))
                max_tries = int(getattr(WorkerSettings, "max_tries", 3))
                if job_try >= max_tries:
                    payload = {
                        "task_id": task_id,
                        "error": str(e),
                        "tries": job_try,
                    }
                    await ctx["redis"].set(
                        f"dead_letter:{task_id}", json.dumps(payload)
                    )
                    await ctx["redis"].sadd("tasks:dead_letter", task_id)
                    await progress.error("Task failed permanently after retries")
            except Exception:
                logger.exception("Failed to persist dead-letter payload")
            # Error will be caught by arq and task status will be updated
            raise
        finally:
            # The slot is held only while this process is actually rendering.
            await release_video_slot(ctx["redis"], user_id, task_id, team_id=task_team_id)
            # Hand it to the workspace's next task now instead of after its deferral.
            try:
                async with AsyncSessionLocal() as wake_db:
                    await wake_next_video_jobs(
                        wake_db, ctx["redis"], user_id, team_id=task_team_id
                    )
            except Exception:
                logger.exception("Could not wake the next video task after task %s", task_id)


async def sweep_stale_tasks(ctx: Dict[str, Any]) -> Dict[str, int]:
    """Cron: fail abandoned video jobs and release unused minutes."""
    from ..database import AsyncSessionLocal
    from ..services.task_service import TaskService

    async with AsyncSessionLocal() as db:
        recovered = await TaskService(db).sweep_stale_tasks(ctx["redis"])
    return {"stale_failed": recovered}


async def _social_service(db):
    from ..runtime_settings import load_runtime_settings_cache
    from ..services.social_service import SocialService

    await load_runtime_settings_cache(db)
    return SocialService(db)


async def publish_social_post(ctx: Dict[str, Any], post_id: str) -> Dict[str, Any]:
    """Upload one queued social post to its platform."""
    from ..database import AsyncSessionLocal

    set_trace_id(f"social-{post_id}")
    logger.info("Worker publishing social post %s", post_id)
    async with AsyncSessionLocal() as db:
        service = await _social_service(db)
        try:
            post = await service.publish_post(post_id)
        except Exception as exc:
            # Failures are recorded on the post row; never let arq retry blindly.
            # Cancellation (job timeout, shutdown) propagates; the stale
            # publishing sweep fails that post. Logged without a traceback
            # because provider errors can carry request URLs.
            from ..social.base import redact

            logger.error(
                "Publishing social post %s crashed (%s): %s",
                post_id,
                type(exc).__name__,
                redact(exc),
            )
            return {"post_id": post_id, "status": "error"}
    return {"post_id": post_id, "status": post.get("status")}


async def dispatch_scheduled_social_posts(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: move due scheduled posts onto the publish queue."""
    from ..database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        service = await _social_service(db)
        dispatched = await service.dispatch_scheduled_posts()
        resolved = await service.resolve_pending_posts()
        # Covers workers that crashed or were cancelled mid-upload.
        swept = await service.sweep_stale_publishing()
    return {
        "dispatched": len(dispatched),
        "pending_checked": resolved,
        "stale_failed": len(swept),
    }


UNLOCKS_PER_RUN = 50


async def advance_live_sessions(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: add the next part to every continuous live session that is due (live_sessions.py)."""
    from ..live_sessions import advance_live_sessions as advance

    return await advance()


async def unlock_paid_previews(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: unlock free previews whose owner asked to before checkout, once the plan is active.

    The page that came back from checkout usually does this first; this covers a closed tab, an
    App Store purchase finishing in the background, and a webhook that landed late.
    """
    from sqlalchemy import text

    from ..api.routes.tasks import unlock_requested_preview
    from ..database import AsyncSessionLocal
    from ..services.billing_service import active_grant, grants_paid_access

    async with AsyncSessionLocal() as db:
        pending = (
            await db.execute(
                text(
                    """
                    SELECT t.id, u.plan, u.subscription_status, u.subscription_provider,
                           u.pending_plan, u.pending_plan_invoice_id,
                           u.grant_plan, u.grant_start, u.grant_end
                    FROM tasks t JOIN users u ON u.id = t.user_id
                    WHERE t.preview IS NOT NULL
                      AND t.preview ? 'unlock_requested_at'
                      AND NOT t.preview ? 'unlocked_at'
                      AND t.status = 'completed'
                      AND (t.preview->>'unlock_requested_at')::timestamptz > NOW() - INTERVAL '14 days'
                    ORDER BY (t.preview->>'unlock_requested_at')::timestamptz ASC
                    """
                )
            )
        ).fetchall()
        await db.commit()
    # Most people who ask never pay. Only owners with a plan are tried, oldest first, so a buyer is never
    # stuck behind a page of requests that will never unlock.
    rows = [
        row for row in pending
        if grants_paid_access(row.plan, row.subscription_status, row.subscription_provider)
        or active_grant(row, datetime.now(timezone.utc))
    ][:UNLOCKS_PER_RUN]
    unlocked = 0
    for row in rows:
        async with AsyncSessionLocal() as db:
            try:
                if await unlock_requested_preview(db, str(row.id)):
                    unlocked += 1
            except Exception:  # noqa: BLE001 - one preview must not stop the others
                logger.exception("Could not unlock preview %s", row.id)
    return {"pending": len(pending), "checked": len(rows), "unlocked": unlocked}


async def refresh_social_metrics(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: pull fresh audience metrics for recently published posts."""
    from ..database import AsyncSessionLocal
    from ..repositories.social_repository import SocialRepository

    async with AsyncSessionLocal() as db:
        service = await _social_service(db)
        refreshed = await service.refresh_due_metrics()
        purged = await SocialRepository.purge_expired_oauth_states(db)
    return {"refreshed": refreshed, "purged_oauth_states": purged}


async def forget_old_preview_inboxes(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: the privacy policy keeps used-preview hashes for at most a year (onboarding/preview_inbox.py)."""
    from ..database import AsyncSessionLocal
    from ..onboarding.preview_inbox import forget_old_inboxes

    async with AsyncSessionLocal() as db:
        return {"forgotten": await forget_old_inboxes(db)}


async def enforce_youtube_data_retention(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: refresh stored YouTube API data or delete it (docs/youtube-data-retention.md)."""
    from ..database import AsyncSessionLocal
    from ..services.youtube_data_retention import run_youtube_data_retention

    async with AsyncSessionLocal() as db:
        return await run_youtube_data_retention(db, social=await _social_service(db))


SCRATCH_SWEEP_SECONDS = 10 * 60
ORPHAN_SWEEP_EVERY = 36  # passes, about six hours


async def check_media_volume(redis) -> None:
    """Refuse to render into a disk the API cannot read.

    With local storage, finished clips are files the API serves from its own
    disk. That only works when this worker mounts the same volume. A worker
    on another machine needs MEDIA_STORAGE=s3.
    """
    from ..config import get_config
    from ..local_volume import API_VOLUME_KEY, volume_id

    config = get_config()
    if config.media_storage == "s3":
        return
    api_volume = await redis.get(API_VOLUME_KEY)
    if isinstance(api_volume, bytes):
        api_volume = api_volume.decode()
    if api_volume and api_volume != volume_id(config.temp_dir):
        raise RuntimeError(
            "This worker does not share the API's media volume (TEMP_DIR). "
            "Mount the same volume, or set MEDIA_STORAGE=s3 on the API and every worker "
            "so they exchange media through object storage."
        )


async def _maintain_scratch_forever() -> None:
    """Each machine cleans its own disk; the scheduler only sees the one it runs on."""
    import asyncio
    import random

    from .media_cleanup import maintain_local_scratch

    passes = 0
    # Workers started together should not all sweep in the same second.
    await asyncio.sleep(random.uniform(30, 120))
    while True:
        try:
            await maintain_local_scratch(orphans=passes % ORPHAN_SWEEP_EVERY == 0)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Local scratch cleanup failed; it runs again next pass")
        passes += 1
        await asyncio.sleep(SCRATCH_SWEEP_SECONDS)


async def on_worker_startup(ctx: Dict[str, Any]) -> None:
    import asyncio

    from .redis_settings import use_socket_options

    await use_socket_options(ctx["redis"])
    await check_media_volume(ctx["redis"])
    hold = overflow.overflow_after_seconds()
    if dispatch.enabled() and canary.video_queue(DEFAULT_QUEUE_NAME) == DEFAULT_QUEUE_NAME:
        ctx[dispatch.CONTEXT_KEY] = dispatch.Inbox(DEFAULT_QUEUE_NAME, hold)
    if hold:
        overflow.take_only_overflow(ctx["redis"], DEFAULT_QUEUE_NAME, hold)
        logger.info("Overflow worker: polls for unassigned video jobs after %s s", hold)
    ctx["scratch_maintenance"] = asyncio.create_task(_maintain_scratch_forever())


async def on_worker_shutdown(ctx: Dict[str, Any]) -> None:
    import asyncio

    if inbox := ctx.pop(dispatch.CONTEXT_KEY, None):
        try:
            async with asyncio.timeout(1):
                await inbox.close(ctx["redis"])
        except Exception:
            logger.warning("Letting video dispatch registration expire", exc_info=True)
    maintenance = ctx.get("scratch_maintenance")
    if maintenance is not None:
        maintenance.cancel()
        try:
            await maintenance
        except asyncio.CancelledError:
            pass


from ..services.editor_service import prepare_editor, export_editor, apply_editor_export, combine_editor
from ..services.editor_fx_analysis import ANALYSIS_JOB_TIMEOUT_SECONDS, editor_fx_analysis
from ..services.fx_clip_jobs import FX_CLIP_JOB_TIMEOUT_SECONDS, fx_clip_job
from ..services.clip_export_service import (
    CLIP_EXPORT_JOB_TIMEOUT_SECONDS,
    export_clip_preset,
)
from ..services.social_service import PUBLISH_JOB_TIMEOUT_SECONDS
from . import arq_resilience, canary, dispatch, host_jobs, overflow
from .job_queue import DEFAULT_QUEUE_NAME
from .queue_delay import on_video_job_start

# A Redis blip while claiming a job must not end the worker (arq_resilience.py).
arq_resilience.install()
canary.install(DEFAULT_QUEUE_NAME)


async def on_video_job_begin(ctx) -> None:
    await on_video_job_start(ctx)
    # Lets the render autoscaler see that this machine is busy (host_jobs.py).
    await host_jobs.record_job_start(ctx)


# Worker configuration for arq
class WorkerSettings:
    """Configuration for arq worker."""

    from ..config import Config
    from .redis_settings import arq_redis_settings

    config = Config()

    # Functions to run
    functions = [
        process_video_task,
        prepare_editor,
        export_editor,
        apply_editor_export,
        combine_editor,
        # Studio face track and person matte (dynamic edits). Idempotent per media version, so a retry is safe.
        func(editor_fx_analysis, timeout=ANALYSIS_JOB_TIMEOUT_SECONDS, max_tries=2),
        # Clip edits that re-render dynamic-edits clips (settings, captions, trim, split, merge; §13.0). One try:
        # a retry would render the edit twice. The job keeps its own max(1800, 120 x clips) budget inside this cap.
        func(fx_clip_job, timeout=FX_CLIP_JOB_TIMEOUT_SECONDS, max_tries=1),
        # One try: a lost running export is failed by the heartbeat sweep, and a
        # retry would start a second encode for the same row.
        func(
            export_clip_preset,
            timeout=CLIP_EXPORT_JOB_TIMEOUT_SECONDS,
            max_tries=1,
        ),
        # Results are not kept so a finished job's id ("social:{post}:{attempt}")
        # frees up; a dead job's post is failed by the stale-publishing sweep.
        func(publish_social_post, timeout=PUBLISH_JOB_TIMEOUT_SECONDS, keep_result=0),
    ]
    queue_name = canary.video_queue(DEFAULT_QUEUE_NAME)
    health_check_interval = 30

    # Redis settings from environment
    redis_settings = arq_redis_settings(config)

    # Retry settings
    max_tries = 3  # Retry failed jobs up to 3 times
    job_timeout = 10800  # 3 hour timeout for video processing

    # Worker pool settings. Cron jobs live on CronWorkerSettings so they never
    # take one of these slots or pile up behind a long render.
    max_jobs = 4  # Process up to 4 jobs simultaneously
    cron_jobs = []

    on_job_start = on_video_job_begin
    on_job_end = host_jobs.record_job_end

    on_startup = on_worker_startup
    on_shutdown = on_worker_shutdown

"""
Task repository - handles all database operations for tasks.
"""

from ..api.clip_thumbnails import clip_thumbnail_url
from .clip_repository import REBUILD_PROTECTED_SQL
from .edit_transaction import commit_unless_editing
from .minute_usage_repository import charged_duration, record_minute_usage, refund_failed_minute_usage
from .task_idempotency_repository import TaskIdempotencyReplay, claim_key
from sqlalchemy.exc import DBAPIError


from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Optional, Dict, Any, List
from datetime import datetime
import logging
import json
import hashlib

logger = logging.getLogger(__name__)


class _KeepEditStyle:
    """Sentinel: leave ``tasks.edit_style`` as stored."""

    def __repr__(self) -> str:
        return "KEEP_EDIT_STYLE"


KEEP_EDIT_STYLE: Any = _KeepEditStyle()


class TaskRepository:
    """Repository for task-related database operations."""

    @staticmethod
    async def create_task(
        db: AsyncSession,
        user_id: str,
        source_id: str,
        status: str = "processing",
        font_family: Optional[str] = None,
        font_size: Optional[int] = None,
        font_color: Optional[str] = None,
        caption_template: str = "default",
        include_broll: bool = False,
        processing_mode: str = "fast",
        source_duration_seconds: Optional[int] = None,
        charge_minutes: bool = False,
        workflow: str = "highlights",
        workflow_options: Optional[Dict[str, Any]] = None,
        edit_style: Optional[Dict[str, Any]] = None,
        idempotency: Optional[tuple[str, str]] = None,
        team_id: Optional[str] = None,
        preview: Optional[Dict[str, Any]] = None,
        source_metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Create a new task and return its ID.

        ``preview`` marks a free preview project (set in the same transaction, never charged).

        ``edit_style`` is ``EditStyle.to_json()``. Only a non-empty style adds the column, with a third INSERT
        shape, so tasks without dynamic edits keep the two legacy statements byte for byte (and NULL in the row).

        ``idempotency`` is ``(key, request_hash)``. The key is bound in the same
        transaction as the task and its charge; if another request already
        holds it, nothing is created and ``TaskIdempotencyReplay`` is raised.
        """
        source_duration_seconds = charged_duration(source_duration_seconds)
        task_id = str(uuid4())
        params = {
            "task_id": task_id,
            "user_id": user_id,
            "source_id": source_id,
            "status": status,
            "font_family": font_family,
            "font_size": font_size,
            "font_color": font_color,
            "caption_template": caption_template,
            "include_broll": include_broll,
            "processing_mode": processing_mode,
            "source_duration_seconds": source_duration_seconds,
        }
        try:
            if edit_style:
                # Dynamic edits: the column exists from the same migration as the flag that admits the style.
                result = await db.execute(
                    text("""
                        INSERT INTO tasks (
                            id, user_id, source_id, status, font_family, font_size, font_color,
                            caption_template, include_broll, processing_mode,
                            source_duration_seconds, workflow, workflow_options, edit_style, created_at, updated_at
                        )
                        VALUES (
                            :task_id, :user_id, :source_id, :status, :font_family, :font_size, :font_color,
                            :caption_template, :include_broll, :processing_mode,
                            :source_duration_seconds, :workflow, CAST(:workflow_options AS JSONB),
                            CAST(:edit_style AS JSONB), NOW(), NOW()
                        )
                        RETURNING id
                    """),
                    {
                        **params,
                        "workflow": workflow,
                        "workflow_options": json.dumps(workflow_options or {}),
                        "edit_style": json.dumps(edit_style, sort_keys=True),
                    },
                )
            elif workflow == "highlights" and not workflow_options:
                # Plain highlights rely on the column defaults, so the insert is
                # unchanged and still works before the workflows migration.
                result = await db.execute(
                    text("""
                        INSERT INTO tasks (
                            id, user_id, source_id, status, font_family, font_size, font_color,
                            caption_template, include_broll, processing_mode,
                            source_duration_seconds, created_at, updated_at
                        )
                        VALUES (
                            :task_id, :user_id, :source_id, :status, :font_family, :font_size, :font_color,
                            :caption_template, :include_broll, :processing_mode,
                            :source_duration_seconds, NOW(), NOW()
                        )
                        RETURNING id
                    """),
                    params,
                )
            else:
                # No fallback without the columns: the task would run as highlights.
                result = await db.execute(
                    text("""
                        INSERT INTO tasks (
                            id, user_id, source_id, status, font_family, font_size, font_color,
                            caption_template, include_broll, processing_mode,
                            source_duration_seconds, workflow, workflow_options, created_at, updated_at
                        )
                        VALUES (
                            :task_id, :user_id, :source_id, :status, :font_family, :font_size, :font_color,
                            :caption_template, :include_broll, :processing_mode,
                            :source_duration_seconds, :workflow, CAST(:workflow_options AS JSONB), NOW(), NOW()
                        )
                        RETURNING id
                    """),
                    {**params, "workflow": workflow, "workflow_options": json.dumps(workflow_options or {})},
                )
            returned_id = result.scalar()
            if not returned_id:
                raise RuntimeError("Failed to create task: no ID returned")
            if team_id:
                # The workspace is set in the same transaction, so the three INSERT
                # shapes above stay exactly what a personal task has always used.
                await db.execute(
                    text("UPDATE tasks SET team_id = :team_id WHERE id = :task_id"),
                    {"team_id": team_id, "task_id": task_id},
                )
            if preview is not None:
                await db.execute(
                    text("UPDATE tasks SET preview = CAST(:preview AS JSONB) WHERE id = :task_id"),
                    {"preview": json.dumps(preview), "task_id": task_id},
                )
            if source_metadata:
                await db.execute(
                    text("UPDATE tasks SET source_metadata = CAST(:metadata AS JSONB) WHERE id = :task_id"),
                    {"metadata": json.dumps(source_metadata), "task_id": task_id},
                )
            if charge_minutes:
                await record_minute_usage(
                    db, user_id, task_id, source_duration_seconds, team_id=team_id
                )
            if idempotency and not await claim_key(db, user_id, idempotency[0], idempotency[1], task_id):
                raise TaskIdempotencyReplay()
            # The task, its charge and its key become visible together, before enqueueing.
            await commit_unless_editing(db)
        except Exception:
            await db.rollback()
            raise
        logger.info(f"Created task {task_id} for user {user_id} (team={team_id})")
        return str(task_id)

    @staticmethod
    async def save_source_metadata(db: AsyncSession, task_id: str, metadata: Dict[str, Any]) -> None:
        try:
            await db.execute(
                text("UPDATE tasks SET source_metadata = source_metadata || CAST(:metadata AS JSONB) WHERE id = :task_id"),
                {"task_id": task_id, "metadata": json.dumps(metadata)},
            )
            await commit_unless_editing(db)
        except BaseException:
            await db.rollback()
            raise

    @staticmethod
    async def save_workflow_plan(
        db: AsyncSession, task_id: str, plan: Optional[Dict[str, Any]]
    ) -> None:
        """Store the workflow plan, replacing any earlier one (never merged)."""
        try:
            await db.execute(
                text("UPDATE tasks SET workflow_plan = CAST(:plan AS JSONB) WHERE id = :task_id"),
                {"task_id": task_id, "plan": None if plan is None else json.dumps(plan)},
            )
            await commit_unless_editing(db)
        except BaseException:
            await db.rollback()
            raise

    @staticmethod
    async def merge_preview(db: AsyncSession, task_id: str, fields: Dict[str, Any]) -> None:
        """Add or replace some of a free preview's fields, keeping the others (an unlock request made
        while the worker runs must survive the worker writing what it found)."""
        try:
            await db.execute(
                text("UPDATE tasks SET preview = preview || CAST(:fields AS JSONB) WHERE id = :task_id AND preview IS NOT NULL"),
                {"task_id": task_id, "fields": json.dumps(fields)},
            )
            await commit_unless_editing(db)
        except BaseException:
            await db.rollback()
            raise

    @staticmethod
    async def save_preview(db: AsyncSession, task_id: str, preview: Dict[str, Any]) -> None:
        """Store a free preview's state (what was found, which clip rendered, the locked rest)."""
        try:
            await db.execute(
                text("UPDATE tasks SET preview = CAST(:preview AS JSONB) WHERE id = :task_id AND preview IS NOT NULL"),
                {"task_id": task_id, "preview": json.dumps(preview)},
            )
            await commit_unless_editing(db)
        except BaseException:
            await db.rollback()
            raise

    @staticmethod
    async def merge_workflow_plan_error(
        db: AsyncSession, task_id: str, code: str, details: Optional[Dict[str, Any]]
    ) -> None:
        """Record a workflow failure as ``workflow_plan.error``, keeping the rest of the plan."""
        try:
            await db.execute(
                text("""
                    UPDATE tasks
                    SET workflow_plan = COALESCE(workflow_plan, '{}'::jsonb)
                        || jsonb_build_object('error', CAST(:err AS JSONB))
                    WHERE id = :task_id
                """),
                {"task_id": task_id, "err": json.dumps({"code": code, "details": details or {}})},
            )
            await commit_unless_editing(db)
        except BaseException:
            await db.rollback()
            raise

    @staticmethod
    async def load_source_metadata(db: AsyncSession, task_id: str) -> Dict[str, Any]:
        result = await db.execute(
            text("SELECT source_metadata FROM tasks WHERE id = :task_id"),
            {"task_id": task_id},
        )
        metadata = result.scalar_one_or_none()
        return metadata if isinstance(metadata, dict) else {}

    @staticmethod
    async def find_recent_upload_task(
        db: AsyncSession, user_id: str, key: str, *, team_id: Optional[str] = None
    ):
        """In-progress upload task for this request, or one completed in the last 2 minutes."""
        if not key:
            return None
        scope = "t.team_id = :team_id" if team_id else "t.user_id = :user AND t.team_id IS NULL"
        result = await db.execute(
            text(f"""
                SELECT t.id, t.source_metadata->>'processing_job_id' AS job_id
                FROM tasks t
                WHERE {scope}
                  AND t.source_metadata->>'upload_request_key' = :key
                  AND (
                    t.status IN ('queued', 'processing', 'pending')
                    OR (t.status = 'completed' AND t.completed_at > NOW() - INTERVAL '2 minutes')
                  )
                ORDER BY t.created_at DESC
                LIMIT 1
            """),
            {"user": user_id, "team_id": team_id, "key": key},
        )
        return result.first()

    @staticmethod
    async def find_active_source_task(
        db: AsyncSession,
        user_id: str,
        source_key: str,
        *,
        edit_identity: Optional[tuple[Dict[str, Any], str]] = None,
        output_format: Optional[str] = None,
        team_id: Optional[str] = None,
    ):
        """This workspace's queued or processing task for the same video, if any.

        Tasks created before ``source_key`` was stored are matched by
        recomputing the key from the saved source URL.

        ``output_format`` scopes deduplication to the requested layout
        (``vertical``, ``vertical_split``, ``vertical_fit``, ``original``, etc.); older rows
        missing ``source_metadata.output_format`` default to ``vertical``.

        ``edit_identity`` = ``(EditStyle.to_json(), caption_template)`` for a
        request with dynamic edits: only an in-flight task with that same stored
        style and template is the same job. Without it the request has no dynamic
        edits, so an in-flight task that renders them is a different job and is
        passed over; with no such task the lookup is unchanged.
        """
        if not user_id or not source_key:
            return None
        params = {"user": user_id, "team_id": team_id, "key": source_key}
        render_filter = ""
        if output_format is not None:
            params["output_format"] = output_format
            render_filter = """
                AND COALESCE(t.source_metadata->>'output_format', 'vertical') = :output_format
            """
        if edit_identity is not None:
            return await TaskRepository._find_active_source_task_with_style(
                db, user_id, source_key, edit_identity, team_id=team_id,
                render_filter=render_filter, params=params,
            )
        scope = TaskRepository._workspace_scope(team_id)
        direct = await db.execute(
            text(
                f"""
                SELECT t.id, t.source_metadata->>'processing_job_id' AS job_id,
                       t.edit_style, t.caption_template
                FROM tasks t
                WHERE {scope}
                  AND t.status IN ('queued', 'processing')
                  AND t.source_metadata->>'source_key' = :key
                  {render_filter}
                ORDER BY t.created_at ASC
                """
            ),
            params,
        )
        for found in direct.all():
            if not TaskRepository._renders_dynamic_edits(found):
                return found

        from ..source_identity import source_key_for_url

        rows = await db.execute(
            text(
                f"""
                SELECT t.id, t.source_metadata->>'processing_job_id' AS job_id, s.url AS source_url,
                       t.edit_style, t.caption_template
                FROM tasks t
                JOIN sources s ON s.id = t.source_id
                WHERE {scope}
                  AND t.status IN ('queued', 'processing')
                  AND COALESCE(t.source_metadata->>'source_key', '') = ''
                  {render_filter}
                ORDER BY t.created_at ASC
                """
            ),
            params,
        )
        for row in rows:
            if TaskRepository._renders_dynamic_edits(row):
                continue
            if await source_key_for_url(db, user_id, row.source_url or "") == source_key:
                return row
        return None

    @staticmethod
    def _workspace_scope(team_id: Optional[str]) -> str:
        """WHERE fragment for one workspace's tasks; binds ``:team_id`` or ``:user``."""
        return "t.team_id = :team_id" if team_id else "t.user_id = :user AND t.team_id IS NULL"

    @staticmethod
    def _renders_dynamic_edits(row: Any) -> bool:
        """Was this task made with dynamic edits (an active intensity or an animated caption style)?"""
        from ..edit_fx.jobs import fx_active
        from ..edit_fx.settings import read_edit_style

        return fx_active(read_edit_style(getattr(row, "edit_style", None)), getattr(row, "caption_template", None))

    @staticmethod
    async def _find_active_source_task_with_style(
        db: AsyncSession,
        user_id: str,
        source_key: str,
        edit_identity: tuple[Dict[str, Any], str],
        *,
        render_filter: str,
        params: Dict[str, Any],
        team_id: Optional[str] = None,
    ):
        from ..edit_fx.settings import read_edit_style
        from ..source_identity import source_key_for_url

        style, template = edit_identity
        rows = await db.execute(
            text(
                f"""
                SELECT t.id, t.source_metadata->>'processing_job_id' AS job_id,
                       COALESCE(t.source_metadata->>'source_key', '') AS stored_key,
                       t.edit_style, t.caption_template, s.url AS source_url
                FROM tasks t
                LEFT JOIN sources s ON s.id = t.source_id
                WHERE {TaskRepository._workspace_scope(team_id)}
                  AND t.status IN ('queued', 'processing')
                  {render_filter}
                ORDER BY t.created_at ASC
                """
            ),
            params,
        )
        for row in rows.all():
            if (row.caption_template or "default") != template:
                continue
            if read_edit_style(row.edit_style).to_json() != style:
                continue
            if row.stored_key:
                if row.stored_key == source_key:
                    return row
            elif await source_key_for_url(db, user_id, row.source_url or "") == source_key:
                return row
        return None

    @staticmethod
    async def has_fx_clips(db: Optional[AsyncSession], task_id: str) -> bool:
        """Does any clip of this task carry dynamic edits (``generated_clips.fx_meta``)?

        Such clips re-render on the video worker (``fx_clip_job``), never in an API request. False before the
        migration, and for callers that unit-test a route without a database.
        """
        if db is None:
            return False
        try:
            async with db.begin_nested():
                result = await db.execute(
                    text(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM generated_clips WHERE task_id = :task_id AND fx_meta IS NOT NULL
                        )
                        """
                    ),
                    {"task_id": task_id},
                )
                return bool(result.scalar())
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42703":
                raise
            return False

    @staticmethod
    async def render_caption_preferences(db: AsyncSession, task_id: str) -> dict:
        """Fetch once per render, outside analysis caches and public task responses."""
        result = await db.execute(
            text("""
                SELECT u.studio_settings->'corrections' AS corrections,
                       t.source_metadata->'caption_position' AS position
                FROM tasks t JOIN users u ON u.id = t.user_id
                WHERE t.id = :task_id
            """),
            {"task_id": task_id},
        )
        row = result.fetchone()
        preferences = {}
        if row is not None:
            if isinstance(row.corrections, list) and row.corrections:
                preferences["corrections"] = row.corrections
            if isinstance(row.position, (int, float)) and .1 <= row.position <= .9:
                preferences["position"] = row.position
        return preferences

    @staticmethod
    async def get_task_by_id(
        db: AsyncSession, task_id: str
    ) -> Optional[Dict[str, Any]]:
        """Get task by ID with source information."""
        try:
            async with db.begin_nested():
                result = await db.execute(
                    text(f"""
                        SELECT t.*, s.title as source_title, s.type as source_type, s.url as source_url,
                            CASE WHEN t.status = 'completed' THEN (
                                SELECT jsonb_build_object(
                                    'id', j.id, 'status', j.status, 'progress', j.progress,
                                    'start', j.request->'start', 'end', j.request->'end'
                                )
                                FROM editor_jobs j
                                WHERE j.moment_task_id = t.id AND j.status IN ('queued', 'rendering')
                            ) END AS active_moment,
                            CASE WHEN t.status = 'completed' THEN {REBUILD_PROTECTED_SQL} END AS rebuild_protected
                        FROM tasks t
                        LEFT JOIN sources s ON t.source_id = s.id
                        WHERE t.id = :task_id
                    """),
                    {"task_id": task_id},
                )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42703":
                raise
            result = await db.execute(
                text("""
                    SELECT t.*, s.title as source_title, s.type as source_type
                    FROM tasks t
                    LEFT JOIN sources s ON t.source_id = s.id
                    WHERE t.id = :task_id
                """),
                {"task_id": task_id},
            )
        row = result.fetchone()

        if not row:
            return None

        return {
            "id": row.id,
            "user_id": row.user_id,
            "team_id": getattr(row, "team_id", None),
            "source_id": row.source_id,
            "source_title": row.source_title,
            "source_type": row.source_type,
            "status": row.status,
            "progress": getattr(row, "progress", None),
            "progress_message": getattr(row, "progress_message", None),
            "generated_clips_ids": row.generated_clips_ids,
            "font_family": row.font_family,
            "font_size": row.font_size,
            "font_color": row.font_color,
            "caption_template": getattr(row, "caption_template", "default"),
            "include_broll": getattr(row, "include_broll", False),
            "processing_mode": getattr(row, "processing_mode", "fast"),
            "cache_hit": getattr(row, "cache_hit", False),
            "error_code": getattr(row, "error_code", None),
            "stage_timings_json": getattr(row, "stage_timings_json", None),
            "started_at": getattr(row, "started_at", None),
            "completed_at": getattr(row, "completed_at", None),
            "completion_notification_sent_at": getattr(
                row, "completion_notification_sent_at", None
            ),
            "source_url": getattr(row, "source_url", None),
            "source_duration_seconds": getattr(row, "source_duration_seconds", None),
            "share_enabled": getattr(row, "share_enabled", None),
            "share_all": bool(getattr(row, "share_enabled", False) and getattr(row, "share_token", None)),
            "active_moment": getattr(row, "active_moment", None),
            "rebuild_protected": bool(getattr(row, "rebuild_protected", False)),
            "workflow": getattr(row, "workflow", None) or "highlights",
            "workflow_options": getattr(row, "workflow_options", None) or {},
            "workflow_plan": getattr(row, "workflow_plan", None),
            "edit_style": getattr(row, "edit_style", None),
            "preview": getattr(row, "preview", None),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    @staticmethod
    async def update_task_runtime_metadata(
        db: AsyncSession,
        task_id: str,
        cache_hit: Optional[bool] = None,
        error_code: Optional[str] = None,
        stage_timings_json: Optional[str] = None,
        started_at: Optional[datetime] = None,
        completed_at: Optional[datetime] = None,
    ) -> None:
        params: Dict[str, Any] = {"task_id": task_id}
        set_parts = []

        if cache_hit is not None:
            set_parts.append("cache_hit = :cache_hit")
            params["cache_hit"] = cache_hit

        if error_code is not None:
            set_parts.append("error_code = :error_code")
            params["error_code"] = error_code

        if stage_timings_json is not None:
            set_parts.append("stage_timings_json = :stage_timings_json")
            params["stage_timings_json"] = stage_timings_json

        if started_at is not None:
            set_parts.append("started_at = :started_at")
            params["started_at"] = started_at

        if completed_at is not None:
            set_parts.append("completed_at = :completed_at")
            params["completed_at"] = completed_at

        if not set_parts:
            return

        set_parts.append("updated_at = NOW()")
        query = f"UPDATE tasks SET {', '.join(set_parts)} WHERE id = :task_id"
        await db.execute(text(query), params)
        await commit_unless_editing(db)

    @staticmethod
    async def get_performance_metrics(db: AsyncSession) -> Dict[str, Any]:
        result = await db.execute(
            text(
                """
                SELECT
                    processing_mode,
                    COUNT(*) AS total_tasks,
                    AVG(EXTRACT(EPOCH FROM (completed_at - started_at))) AS avg_seconds,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (completed_at - started_at))) AS p50_seconds,
                    PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (completed_at - started_at))) AS p95_seconds,
                    SUM(CASE WHEN cache_hit THEN 1 ELSE 0 END) AS cache_hits
                FROM tasks
                WHERE started_at IS NOT NULL AND completed_at IS NOT NULL
                GROUP BY processing_mode
                ORDER BY processing_mode
                """
            )
        )

        rows = result.fetchall()
        metrics = []
        for row in rows:
            total = int(row.total_tasks or 0)
            cache_hits = int(row.cache_hits or 0)
            metrics.append(
                {
                    "processing_mode": row.processing_mode,
                    "total_tasks": total,
                    "avg_seconds": float(row.avg_seconds or 0),
                    "p50_seconds": float(row.p50_seconds or 0),
                    "p95_seconds": float(row.p95_seconds or 0),
                    "cache_hit_rate": (cache_hits / total) if total else 0,
                }
            )

        return {"modes": metrics}

    @staticmethod
    async def update_task_settings(
        db: AsyncSession,
        task_id: str,
        font_family: Optional[str],
        font_size: Optional[int],
        font_color: Optional[str],
        caption_template: str,
        include_broll: bool,
        *,
        edit_style: Any = KEEP_EDIT_STYLE,
    ) -> None:
        """Update task styling settings.

        ``edit_style`` (``EditStyle.to_json()``) is written only when passed: ``{}`` stores NULL (off), and the
        default ``KEEP_EDIT_STYLE`` leaves the column and the legacy statement untouched.
        """
        params = {
            "task_id": task_id,
            "font_family": font_family,
            "font_size": font_size,
            "font_color": font_color,
            "caption_template": caption_template,
            "include_broll": include_broll,
        }
        if edit_style is not KEEP_EDIT_STYLE:
            async with db.begin_nested():
                await db.execute(
                    text(
                        """
                        UPDATE tasks
                        SET font_family = :font_family,
                            font_size = :font_size,
                            font_color = :font_color,
                            caption_template = :caption_template,
                            include_broll = :include_broll,
                            edit_style = CAST(:edit_style AS JSONB),
                            updated_at = NOW()
                        WHERE id = :task_id
                        """
                    ),
                    {
                        **params,
                        "edit_style": json.dumps(edit_style, sort_keys=True) if edit_style else None,
                    },
                )
            await commit_unless_editing(db)
            return
        try:
            async with db.begin_nested():
                await db.execute(
                    text(
                        """
                        UPDATE tasks
                        SET font_family = :font_family,
                            font_size = :font_size,
                            font_color = :font_color,
                            caption_template = :caption_template,
                            include_broll = :include_broll,
                            updated_at = NOW()
                        WHERE id = :task_id
                        """
                    ),
                    params,
                )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42703":
                raise
            await db.execute(
                text(
                    """
                    UPDATE tasks
                    SET font_family = :font_family,
                        font_size = :font_size,
                        font_color = :font_color,
                        updated_at = NOW()
                    WHERE id = :task_id
                    """
                ),
                {
                    "task_id": task_id,
                    "font_family": font_family,
                    "font_size": font_size,
                    "font_color": font_color,
                },
            )
        await commit_unless_editing(db)

    @staticmethod
    async def update_task_status(
        db: AsyncSession,
        task_id: str,
        status: str,
        progress: Optional[int] = None,
        progress_message: Optional[str] = None,
        expected_statuses: Optional[List[str]] = None,
    ) -> bool:
        """Update task status and optional progress."""
        params = {
            "task_id": task_id,
            "status": status,
            "progress": progress,
            "progress_message": progress_message,
        }

        # Build dynamic query based on what's provided
        set_parts = ["status = :status"]

        if progress is not None:
            set_parts.append("progress = :progress")

        if progress_message is not None:
            set_parts.append("progress_message = :progress_message")

        set_parts.append("updated_at = NOW()")

        query = f"UPDATE tasks SET {', '.join(set_parts)} WHERE id = :task_id"

        if expected_statuses is not None:
            query += " AND status = ANY(:expected_statuses)"
            params["expected_statuses"] = expected_statuses
        try:
            result = await db.execute(text(query), params)
            changed = result.rowcount != 0
            if changed and status in {"error", "failed", "cancelled", "canceled"}:
                await refund_failed_minute_usage(db, task_id)
            # Publish the terminal state and its refund together. A failed or
            # stale status update must never refund another attempt's charge.
            await commit_unless_editing(db)
        except Exception:
            await db.rollback()
            raise
        if not changed:
            return False
        logger.info(
            f"Updated task {task_id} status to {status}"
            + (f" (progress: {progress}%)" if progress else "")
        )
        return True

    @staticmethod
    async def update_task_clips(
        db: AsyncSession, task_id: str, clip_ids: List[str]
    ) -> None:
        """Update task with generated clip IDs."""
        await db.execute(
            text(
                "UPDATE tasks SET generated_clips_ids = :clip_ids, updated_at = NOW() WHERE id = :task_id"
            ),
            {"clip_ids": clip_ids, "task_id": task_id},
        )
        await commit_unless_editing(db)
        logger.info(f"Updated task {task_id} with {len(clip_ids)} clips")

    @staticmethod
    async def get_user_tasks(
        db: AsyncSession,
        user_id: str,
        limit: int = 50,
        *,
        team_id: Optional[str] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """One page of a personal or team workspace's tasks, newest first."""
        params: Dict[str, Any] = {
            "user_id": user_id,
            "team_id": team_id,
            "limit": limit,
            "offset": offset,
        }
        where_clause = (
            "t.team_id = :team_id"
            if team_id
            else "t.user_id = :user_id AND t.team_id IS NULL"
        )
        try:
            async with db.begin_nested():
                # Project only list-view columns (avoid pulling large JSONB columns
                # like source_metadata, workflow_plan, preview, edit_style, and
                # stage_timings_json for up to 50 rows) and aggregate clip stats in
                # one lateral pass instead of 3 correlated subqueries per row.
                # Series, recap and trailer covers are the first output (Part 1),
                # not the best-scored one: they have no scores.
                result = await db.execute(
                    text(f"""
                        SELECT t.id, t.user_id, t.team_id, t.source_id, t.status,
                               t.processing_mode, t.completion_notification_sent_at,
                               t.workflow,
                               t.workflow_plan->>'title' AS workflow_title,
                               CASE
                                   WHEN jsonb_typeof(t.workflow_plan->'parts') = 'array'
                                   THEN NULLIF(jsonb_array_length(t.workflow_plan->'parts'), 0)
                                   ELSE NULL
                               END AS part_count,
                               t.created_at, t.updated_at,
                               s.title AS source_title, s.type AS source_type, s.url AS source_url,
                               u.name AS created_by_name,
                               COALESCE(clip_stats.clips_count, 0) AS clips_count,
                               clip_stats.top_virality_score,
                               clip_stats.cover_clip_id
                        FROM tasks t
                        LEFT JOIN sources s ON t.source_id = s.id
                        LEFT JOIN users u ON t.user_id = u.id
                        LEFT JOIN LATERAL (
                            SELECT COUNT(*) AS clips_count,
                                   MAX(gc.virality_score) AS top_virality_score,
                                   (ARRAY_AGG(
                                       gc.id
                                       ORDER BY CASE WHEN t.workflow IN ('series', 'recap', 'trailer') THEN gc.clip_order END ASC NULLS LAST,
                                                gc.virality_score DESC NULLS LAST,
                                                gc.clip_order ASC
                                   ))[1] AS cover_clip_id
                            FROM generated_clips gc
                            WHERE gc.task_id = t.id
                        ) clip_stats ON TRUE
                        WHERE {where_clause}
                        ORDER BY t.created_at DESC, t.id DESC
                        LIMIT :limit OFFSET :offset
                    """),
                    params,
                )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42703":
                raise
            fallback_where = "t.team_id = :team_id" if team_id else "t.user_id = :user_id"
            result = await db.execute(
                text(f"""
                    SELECT t.id, t.user_id, t.source_id, t.status,
                           t.created_at, t.updated_at,
                           s.title AS source_title, s.type AS source_type, s.url AS source_url,
                           COALESCE(clip_stats.clips_count, 0) AS clips_count,
                           clip_stats.top_virality_score,
                           clip_stats.cover_clip_id
                    FROM tasks t
                    LEFT JOIN sources s ON t.source_id = s.id
                    LEFT JOIN LATERAL (
                        SELECT COUNT(*) AS clips_count,
                               MAX(gc.virality_score) AS top_virality_score,
                               (ARRAY_AGG(
                                   gc.id
                                   ORDER BY gc.virality_score DESC NULLS LAST, gc.clip_order ASC
                               ))[1] AS cover_clip_id
                        FROM generated_clips gc
                        WHERE gc.task_id = t.id
                    ) clip_stats ON TRUE
                    WHERE {fallback_where}
                    ORDER BY t.created_at DESC, t.id DESC
                    LIMIT :limit OFFSET :offset
                """),
                params,
            )

        tasks = []
        for row in result.fetchall():
            workflow_title = getattr(row, "workflow_title", None)
            part_count = getattr(row, "part_count", None)
            if workflow_title is None and part_count is None:
                plan = getattr(row, "workflow_plan", None)
                if isinstance(plan, dict):
                    workflow_title = plan.get("title")
                    parts = plan.get("parts")
                    part_count = (len(parts) if isinstance(parts, list) else 0) or None
            tasks.append(
                {
                    "id": row.id,
                    "user_id": row.user_id,
                    "team_id": getattr(row, "team_id", None),
                    "created_by_name": getattr(row, "created_by_name", None),
                    "source_id": row.source_id,
                    "source_title": row.source_title,
                    "source_type": row.source_type,
                    "status": row.status,
                    "processing_mode": getattr(row, "processing_mode", "fast"),
                    "completion_notification_sent_at": getattr(
                        row, "completion_notification_sent_at", None
                    ),
                    "clips_count": row.clips_count,
                    "source_url": row.source_url,
                    "top_virality_score": row.top_virality_score,
                    "cover_clip_id": row.cover_clip_id,
                    "cover_thumbnail_url": (
                        clip_thumbnail_url(
                            row.id,
                            row.cover_clip_id,
                            row.updated_at.isoformat() if getattr(row, "updated_at", None) else row.cover_clip_id,
                        )
                        if row.cover_clip_id
                        else None
                    ),
                    "workflow": getattr(row, "workflow", None) or "highlights",
                    "workflow_title": workflow_title,
                    "part_count": part_count,
                    "created_at": row.created_at,
                    "updated_at": row.updated_at,
                }
            )

        return tasks

    @staticmethod
    async def count_user_tasks(
        db: AsyncSession, user_id: str, *, team_id: Optional[str] = None
    ) -> int:
        """How many tasks the workspace that ``get_user_tasks`` pages through holds."""
        params: Dict[str, Any] = {"user_id": user_id, "team_id": team_id}
        where_clause = (
            "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        )
        try:
            async with db.begin_nested():
                result = await db.execute(
                    text(f"SELECT COUNT(*) FROM tasks WHERE {where_clause}"), params
                )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42703":
                raise
            fallback_where = "team_id = :team_id" if team_id else "user_id = :user_id"
            result = await db.execute(
                text(f"SELECT COUNT(*) FROM tasks WHERE {fallback_where}"), params
            )
        return int(result.scalar_one())

    @staticmethod
    async def enable_sharing(
        db: AsyncSession, task_id: str, share_token: str
    ) -> Optional[str]:
        """Enable public sharing and return the token.

        The token is stable while sharing stays enabled (repeat calls keep the
        same URL), but rotates when re-enabling after a revoke so previously
        leaked links stay dead.
        """
        result = await db.execute(
            text(
                """
                UPDATE tasks
                SET share_token = CASE
                        WHEN share_enabled THEN COALESCE(share_token, :share_token)
                        ELSE :share_token
                    END,
                    share_enabled = TRUE,
                    updated_at = NOW()
                WHERE id = :task_id
                RETURNING share_token
                """
            ),
            {"task_id": task_id, "share_token": share_token},
        )
        await commit_unless_editing(db)
        row = result.fetchone()
        return str(row.share_token) if row else None

    @staticmethod
    async def share_selection(
        db: AsyncSession, task_id: str, clip_ids: list[str], token: str,
    ) -> Optional[str]:
        """Freeze membership under a distinct token, without enabling a full link."""
        # Serialize link creation and revocation. Older revocations left the
        # disabled token on the task, so forget it before enabling selections.
        task = await db.execute(text("""
            UPDATE tasks SET share_token = CASE WHEN share_enabled THEN share_token END,
                share_enabled = TRUE, updated_at = NOW()
            WHERE id = :task_id AND status = 'completed' RETURNING id
        """), {"task_id": task_id})
        if not task.scalar_one_or_none():
            return None
        ids = sorted(set(clip_ids))
        digest = hashlib.sha256(json.dumps(ids).encode()).hexdigest()
        result = await db.execute(text("""
            INSERT INTO clip_selections (task_id, token, clip_ids, digest)
            SELECT CAST(:task_id AS varchar), :token, CAST(:ids AS varchar[]), :digest
            WHERE (SELECT COUNT(*) FROM generated_clips
                   WHERE task_id = :task_id AND id = ANY(CAST(:ids AS varchar[]))) = :count
            ON CONFLICT (task_id, digest) DO UPDATE SET digest = EXCLUDED.digest
            RETURNING token
        """), {"task_id": task_id, "token": token, "ids": ids, "digest": digest, "count": len(ids)})
        saved = result.scalar_one_or_none()
        if not saved:
            await db.rollback()
            return None
        await commit_unless_editing(db)
        return str(saved)

    @staticmethod
    async def disable_sharing(db: AsyncSession, task_id: str) -> bool:
        """Disable an existing share URL without changing private task access."""
        result = await db.execute(
            text(
                """
                UPDATE tasks
                SET share_enabled = FALSE, share_token = NULL,
                    updated_at = NOW()
                WHERE id = :task_id
                RETURNING id
                """
            ),
            {"task_id": task_id},
        )
        await db.execute(text("DELETE FROM clip_selections WHERE task_id = :task_id"), {"task_id": task_id})
        await commit_unless_editing(db)
        return result.fetchone() is not None

    @staticmethod
    async def get_shared_access(
        db: AsyncSession, share_token: str
    ) -> Optional[tuple[str, set[str] | None]]:
        """Only a full-project token has unrestricted clip access."""
        result = await db.execute(
            text(
                """
                SELECT id, NULL::varchar[] AS clip_ids
                FROM tasks
                WHERE share_token = :share_token
                  AND share_enabled = TRUE
                  AND status = 'completed'
                UNION ALL
                SELECT t.id, s.clip_ids FROM clip_selections s JOIN tasks t ON t.id = s.task_id
                WHERE s.token = :share_token AND t.share_enabled AND t.status = 'completed'
                LIMIT 1
                """
            ),
            {"share_token": share_token},
        )
        row = result.fetchone()
        if row is None:
            return None
        return str(row.id), set(row.clip_ids) if row.clip_ids is not None else None

    @staticmethod
    async def user_exists(db: AsyncSession, user_id: str) -> bool:
        """Check if a user exists in the database."""
        result = await db.execute(
            text("SELECT 1 FROM users WHERE id = :user_id"), {"user_id": user_id}
        )
        return result.fetchone() is not None

    @staticmethod
    async def delete_task(db: AsyncSession, task_id: str) -> None:
        """Delete a task by ID."""
        await db.execute(
            text("DELETE FROM tasks WHERE id = :task_id"), {"task_id": task_id}
        )
        await commit_unless_editing(db)
        logger.info(f"Deleted task {task_id}")

    @staticmethod
    async def get_task_notification_context(
        db: AsyncSession, task_id: str
    ) -> Optional[Dict[str, Any]]:
        result = await db.execute(
            text(
                """
                SELECT
                    t.id,
                    u.notify_on_completion,
                    t.completion_notification_sent_at,
                    s.title AS source_title,
                    u.email AS user_email,
                    u.name AS user_name,
                    u.first_name AS user_first_name
                FROM tasks t
                JOIN users u ON u.id = t.user_id
                LEFT JOIN sources s ON s.id = t.source_id
                WHERE t.id = :task_id
                """
            ),
            {"task_id": task_id},
        )
        row = result.fetchone()
        if not row:
            return None

        return {
            "task_id": row.id,
            "notify_on_completion": getattr(row, "notify_on_completion", False),
            "completion_notification_sent_at": getattr(
                row, "completion_notification_sent_at", None
            ),
            "source_title": getattr(row, "source_title", None),
            "user_email": getattr(row, "user_email", None),
            "user_name": getattr(row, "user_name", None),
            "user_first_name": getattr(row, "user_first_name", None),
        }

    @staticmethod
    async def mark_completion_notification_sent(
        db: AsyncSession, task_id: str
    ) -> bool:
        result = await db.execute(
            text(
                """
                UPDATE tasks
                SET completion_notification_sent_at = NOW(),
                    updated_at = NOW()
                WHERE id = :task_id
                  AND completion_notification_sent_at IS NULL
                RETURNING completion_notification_sent_at
                """
            ),
            {"task_id": task_id},
        )
        await commit_unless_editing(db)
        return result.fetchone() is not None

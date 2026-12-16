"""
Clip repository - handles all database operations for generated clips.
"""

from ..api.clip_thumbnails import clip_thumbnail_url
from .clip_export_repository import ClipExportRepository
from .edit_transaction import commit_unless_editing
from .media_repository import persist_clip, queue_clip_delete
from .social_repository import SocialRepository
from sqlalchemy.exc import DBAPIError


from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text as sa_text
from typing import List, Dict, Any, Optional, Sequence, Tuple
import json
import logging
from uuid import uuid4

logger = logging.getLogger(__name__)


async def _execute_newest_supported(
    db: AsyncSession, attempts: Sequence[Tuple[str, Dict[str, Any]]]
):
    """Run the first statement the schema supports, newest first.

    Each later statement drops columns added by a newer migration. A worker can
    run ahead of the API's migrations, and sqlstate 42703 (undefined column)
    then moves on to the next statement inside its own savepoint, so the outer
    transaction and its task lock survive.
    """
    for statement, params in attempts[:-1]:
        try:
            async with db.begin_nested():
                return await db.execute(sa_text(statement), params)
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42703":
                raise
    statement, params = attempts[-1]
    return await db.execute(sa_text(statement), params)


def _workflow_meta(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _fx_meta(row: Any) -> Dict[str, Any]:
    """``{"fx_meta": …}`` for a clip rendered with dynamic edits, else nothing: legacy payloads stay unchanged."""
    value = getattr(row, "fx_meta", None)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    return {"fx_meta": value} if isinstance(value, dict) and value else {}


def _with_fx_meta(statement: str) -> str:
    """The newest clip INSERT with ``fx_meta`` added (column, value and upsert)."""
    out = statement.replace(
        "workflow_meta, created_at)", "workflow_meta, fx_meta, created_at)"
    ).replace(
        "CAST(:workflow_meta AS JSONB), NOW())", "CAST(:workflow_meta AS JSONB), CAST(:fx_meta AS JSONB), NOW())"
    ).replace(
        "workflow_meta = EXCLUDED.workflow_meta,", "workflow_meta = EXCLUDED.workflow_meta,\n                    fx_meta = EXCLUDED.fx_meta,"
    )
    if out.count("fx_meta") != 4:
        raise RuntimeError("clip insert statement changed; cannot add fx_meta")
    return out


_CLIP_COLUMNS = """id, task_id, filename, file_path, start_time, end_time, duration,
       text, relevance_score, reasoning, clip_order, created_at"""
_SCORE_COLUMNS = """virality_score, hook_score, engagement_score, value_score, shareability_score, hook_type,
       hook_title"""
_WORKFLOW_COLUMNS = "workflow_role, part_number, workflow_meta"
_FX_COLUMNS = "fx_meta"
# Read the latest explicit save in the same snapshot as the file path.
# Both the task page and settings writes must agree on whether a rebuild
# would discard work. The enclosing query aliases the tasks row as t.
REBUILD_PROTECTED_SQL = """(
    EXISTS (
        SELECT 1 FROM generated_clips c
        WHERE c.task_id = t.id AND (
            c.review_status IS NOT NULL
            OR EXISTS (
                SELECT 1 FROM editor_sessions s WHERE s.clip_id = c.id AND s.task_id = t.id
                AND (s.draft_backup IS NOT NULL OR (s.asset->>'appliedRevision')::int > 0
                     OR s.draft IS DISTINCT FROM s.original OR s.asset->>'status' = 'preparing'
                     OR EXISTS (SELECT 1 FROM editor_jobs j WHERE j.session_id = s.id
                                AND j.status IN ('queued', 'rendering')))
            )
        )
    ) OR EXISTS (SELECT 1 FROM clip_selections WHERE task_id = t.id)
    OR EXISTS (SELECT 1 FROM editor_jobs WHERE moment_task_id = t.id AND status IN ('queued', 'rendering'))
)"""

# Only report state for the current rendition's session. A restyle replaces
# the filename and can leave an older session around pending cleanup.
_EDITOR_STATUS = """(
    SELECT CASE
        WHEN latest.status IN ('queued', 'rendering') THEN 'saving'
        WHEN s.draft_revision > COALESCE((s.asset->>'appliedRevision')::integer, 0)
            AND ((s.asset->>'appliedRevision')::int > 0 OR s.draft IS DISTINCT FROM s.original)
            AND (s.asset->>'draftHash' = s.asset->>'appliedHash') IS NOT TRUE
            THEN CASE WHEN latest.status = 'failed' AND NOT latest.restyle THEN 'failed' ELSE 'draft' END
        WHEN latest.restyle AND latest.status = 'failed' THEN 'restyle_failed'
        WHEN s.asset->>'restyled' = 'true' THEN 'restyled'
        WHEN (s.asset->>'appliedRevision')::integer > 0 THEN 'edited'
    END
    FROM editor_sessions s
    LEFT JOIN LATERAL (
        SELECT j.status, j.request ? 'restyle' AS restyle FROM editor_jobs j
        WHERE j.session_id = s.id AND j.request ? 'saveRevision'
        ORDER BY j.created_at DESC LIMIT 1
    ) latest ON TRUE
    WHERE s.clip_id = generated_clips.id AND s.task_id = generated_clips.task_id
      AND s.filename = generated_clips.filename
      AND (s.asset->>'status' = 'ready' OR latest.restyle)
    LIMIT 1
) AS editor_status"""


def _clip_select(where: str, *, scores: bool, workflow: bool, fx: bool = False, editor: bool = False) -> str:
    columns = [_CLIP_COLUMNS]
    if scores:
        columns.append(_SCORE_COLUMNS)
    if workflow:
        columns.append(_WORKFLOW_COLUMNS)
    if fx:
        columns.append(_FX_COLUMNS)
    if editor:
        columns.extend([_EDITOR_STATUS, "review_status"])
    return f"SELECT {', '.join(columns)} FROM generated_clips WHERE {where}"


def _clip_selects(where: str, *, editor: bool = False) -> List[str]:
    """Newest schema first: dynamic edits, workflow columns, then scores, then the base columns."""
    return [
        _clip_select(where, scores=True, workflow=True, fx=True, editor=editor),
        _clip_select(where, scores=True, workflow=True, editor=editor),
        _clip_select(where, scores=True, workflow=False),
        _clip_select(where, scores=False, workflow=False),
    ]


_UNSET = object()


class ClipRepository:
    """Repository for clip-related database operations."""

    @staticmethod
    async def create_clip(
        db: AsyncSession,
        task_id: str,
        filename: str,
        file_path: str,
        start_time: str,
        end_time: str,
        duration: float,
        text: str,
        relevance_score: float,
        reasoning: str,
        clip_order: int,
        virality_score: int = 0,
        hook_score: int = 0,
        engagement_score: int = 0,
        value_score: int = 0,
        shareability_score: int = 0,
        hook_type: Optional[str] = None,
        hook_title: Optional[str] = None,
        clip_id: Optional[str] = None,
        workflow_role: Optional[str] = None,
        part_number: Optional[int] = None,
        workflow_meta: Optional[Dict[str, Any]] = None,
        fx_meta: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Create a new clip record and return its ID.

        ``fx_meta`` (dynamic edits: level, timing, intensity, template) is written
        only when given; legacy clips keep the statements they always used.
        """
        previous = await db.execute(sa_text(
            "SELECT id, task_id, filename, file_path FROM generated_clips "
            "WHERE task_id = :task_id AND clip_order = :clip_order"
        ), {"task_id": task_id, "clip_order": clip_order})
        old_clip = previous.mappings().first()
        file_path = await persist_clip(db, file_path, task_id)
        if old_clip and old_clip["file_path"] != file_path:
            await queue_clip_delete(db, old_clip)
        base_params = {
            "id": clip_id or str(uuid4()),
            "task_id": task_id,
            "filename": filename,
            "file_path": file_path,
            "start_time": start_time,
            "end_time": end_time,
            "duration": duration,
            "text": text,
            "relevance_score": relevance_score,
            "reasoning": reasoning,
            "clip_order": clip_order,
        }
        score_params = {
            **base_params,
            "virality_score": virality_score,
            "hook_score": hook_score,
            "engagement_score": engagement_score,
            "value_score": value_score,
            "shareability_score": shareability_score,
            "hook_type": hook_type,
            "hook_title": hook_title,
        }
        attempts = [
            (
                """
                INSERT INTO generated_clips
                (id, task_id, filename, file_path, start_time, end_time, duration,
                 text, relevance_score, reasoning, clip_order,
                 virality_score, hook_score, engagement_score, value_score, shareability_score, hook_type,
                 hook_title, workflow_role, part_number, workflow_meta, created_at)
                VALUES
                (:id, :task_id, :filename, :file_path, :start_time, :end_time, :duration,
                 :text, :relevance_score, :reasoning, :clip_order,
                 :virality_score, :hook_score, :engagement_score, :value_score, :shareability_score, :hook_type,
                 :hook_title, :workflow_role, :part_number, CAST(:workflow_meta AS JSONB), NOW())
                ON CONFLICT (task_id, clip_order) DO UPDATE SET
                    filename = EXCLUDED.filename,
                    file_path = EXCLUDED.file_path,
                    start_time = EXCLUDED.start_time,
                    end_time = EXCLUDED.end_time,
                    duration = EXCLUDED.duration,
                    text = EXCLUDED.text,
                    relevance_score = EXCLUDED.relevance_score,
                    reasoning = EXCLUDED.reasoning,
                    virality_score = EXCLUDED.virality_score,
                    hook_score = EXCLUDED.hook_score,
                    engagement_score = EXCLUDED.engagement_score,
                    value_score = EXCLUDED.value_score,
                    shareability_score = EXCLUDED.shareability_score,
                    hook_type = EXCLUDED.hook_type,
                    hook_title = EXCLUDED.hook_title,
                    workflow_role = EXCLUDED.workflow_role,
                    part_number = EXCLUDED.part_number,
                    workflow_meta = EXCLUDED.workflow_meta,
                    updated_at = NOW()
                RETURNING id
                """,
                {
                    **score_params,
                    "workflow_role": workflow_role,
                    "part_number": part_number,
                    "workflow_meta": json.dumps(workflow_meta or {}),
                },
            ),
            (
                """
                INSERT INTO generated_clips
                (id, task_id, filename, file_path, start_time, end_time, duration,
                 text, relevance_score, reasoning, clip_order,
                 virality_score, hook_score, engagement_score, value_score, shareability_score, hook_type,
                 hook_title, created_at)
                VALUES
                (:id, :task_id, :filename, :file_path, :start_time, :end_time, :duration,
                 :text, :relevance_score, :reasoning, :clip_order,
                 :virality_score, :hook_score, :engagement_score, :value_score, :shareability_score, :hook_type,
                 :hook_title, NOW())
                ON CONFLICT (task_id, clip_order) DO UPDATE SET
                    filename = EXCLUDED.filename,
                    file_path = EXCLUDED.file_path,
                    start_time = EXCLUDED.start_time,
                    end_time = EXCLUDED.end_time,
                    duration = EXCLUDED.duration,
                    text = EXCLUDED.text,
                    relevance_score = EXCLUDED.relevance_score,
                    reasoning = EXCLUDED.reasoning,
                    virality_score = EXCLUDED.virality_score,
                    hook_score = EXCLUDED.hook_score,
                    engagement_score = EXCLUDED.engagement_score,
                    value_score = EXCLUDED.value_score,
                    shareability_score = EXCLUDED.shareability_score,
                    hook_type = EXCLUDED.hook_type,
                    hook_title = EXCLUDED.hook_title,
                    updated_at = NOW()
                RETURNING id
                """,
                score_params,
            ),
            (
                """
                INSERT INTO generated_clips
                (id, task_id, filename, file_path, start_time, end_time, duration,
                 text, relevance_score, reasoning, clip_order, created_at)
                VALUES
                (:id, :task_id, :filename, :file_path, :start_time, :end_time, :duration,
                 :text, :relevance_score, :reasoning, :clip_order, NOW())
                ON CONFLICT (task_id, clip_order) DO UPDATE SET
                    filename = EXCLUDED.filename,
                    file_path = EXCLUDED.file_path,
                    start_time = EXCLUDED.start_time,
                    end_time = EXCLUDED.end_time,
                    duration = EXCLUDED.duration,
                    text = EXCLUDED.text,
                    relevance_score = EXCLUDED.relevance_score,
                    reasoning = EXCLUDED.reasoning,
                    updated_at = NOW()
                RETURNING id
                """,
                base_params,
            ),
        ]
        if fx_meta is not None:
            statement, params = attempts[0]
            attempts.insert(0, (_with_fx_meta(statement), {**params, "fx_meta": json.dumps(fx_meta) if fx_meta else None}))
        result = await _execute_newest_supported(db, attempts)
        clip_id = result.scalar()
        if not clip_id:
            raise RuntimeError("Failed to create clip: no ID returned")
        logger.debug(f"Created clip {clip_id} for task {task_id}")
        return str(clip_id)

    @staticmethod
    async def get_clips_by_task(db: AsyncSession, task_id: str) -> List[Dict[str, Any]]:
        """Get all clips for a specific task, ordered by clip_order."""
        params = {"task_id": task_id}
        result = await _execute_newest_supported(db, [
            (f"{statement} ORDER BY clip_order ASC", params)
            for statement in _clip_selects("task_id = :task_id", editor=True)
        ])

        clips = []
        for row in result.fetchall():
            clips.append(
                {
                    "id": row.id,
                    "filename": row.filename,
                    "file_path": row.file_path,
                    "start_time": row.start_time,
                    "end_time": row.end_time,
                    "duration": row.duration,
                    "text": row.text,
                    "relevance_score": row.relevance_score,
                    "reasoning": row.reasoning,
                    "clip_order": row.clip_order,
                    "created_at": row.created_at.isoformat(),
                    "video_url": f"/tasks/{task_id}/clips/{row.id}/file",
                    "thumbnail_url": clip_thumbnail_url(task_id, row.id, row.file_path or row.filename),
                    "virality_score": getattr(row, "virality_score", 0) or 0,
                    "hook_score": getattr(row, "hook_score", 0) or 0,
                    "engagement_score": getattr(row, "engagement_score", 0) or 0,
                    "value_score": getattr(row, "value_score", 0) or 0,
                    "shareability_score": getattr(row, "shareability_score", 0) or 0,
                    "hook_type": getattr(row, "hook_type", None),
                    "hook_title": getattr(row, "hook_title", None),
                    "workflow_role": getattr(row, "workflow_role", None),
                    "part_number": getattr(row, "part_number", None),
                    "workflow_meta": _workflow_meta(getattr(row, "workflow_meta", None)),
                    **_fx_meta(row),
                    "editor_status": getattr(row, "editor_status", None),
                    "review_status": getattr(row, "review_status", None),
                }
            )

        return clips

    @staticmethod
    async def review_clip(
        db: AsyncSession, task_id: str, clip_id: str, status: str | None,
    ) -> bool:
        row = await db.execute(sa_text(
            "UPDATE generated_clips SET review_status = :status "
            "WHERE id = :clip_id AND task_id = :task_id RETURNING id"
        ), {"task_id": task_id, "clip_id": clip_id, "status": status})
        await commit_unless_editing(db)
        return row.scalar_one_or_none() is not None

    @staticmethod
    async def get_clips_count(db: AsyncSession, task_id: str) -> int:
        """Get the count of clips for a task."""
        result = await db.execute(
            sa_text(
                "SELECT COUNT(*) as count FROM generated_clips WHERE task_id = :task_id"
            ),
            {"task_id": task_id},
        )
        return result.scalar()

    @staticmethod
    async def guard_full_regeneration(db: AsyncSession, task_id: str) -> None:
        """Old clients can still request a destructive rebuild. Preserve work
        and links created after generation, including drafts in another tab.
        """
        protected = await db.scalar(
            sa_text(f"SELECT {REBUILD_PROTECTED_SQL} FROM tasks t WHERE t.id = :task"),
            {"task": task_id},
        )
        if protected:
            raise ValueError("A full rebuild would discard edits or selections. Use Restyle on selected clips.")

    @staticmethod
    async def delete_clips_by_task(db: AsyncSession, task_id: str) -> int:
        """Delete all clips for a task. Returns count of deleted clips."""
        rows = await db.execute(sa_text(
            "SELECT id, task_id, filename, file_path FROM generated_clips WHERE task_id = :task_id"
        ), {"task_id": task_id})
        for clip in rows.mappings():
            await queue_clip_delete(db, clip)
        await ClipExportRepository.queue_file_deletes(db, task_id=task_id)
        await SocialRepository.cancel_unpublished_for_clips(db, task_id=task_id)
        result = await db.execute(
            sa_text("DELETE FROM generated_clips WHERE task_id = :task_id"),
            {"task_id": task_id},
        )
        await commit_unless_editing(db)
        deleted_count = result.rowcount
        logger.info(f"Deleted {deleted_count} clips for task {task_id}")
        return deleted_count

    @staticmethod
    async def delete_clip(db: AsyncSession, clip_id: str) -> None:
        """Delete a single clip by ID."""
        rows = await db.execute(sa_text(
            "SELECT id, task_id, filename, file_path FROM generated_clips WHERE id = :clip_id"
        ), {"clip_id": clip_id})
        clip = rows.mappings().first()
        if clip:
            await queue_clip_delete(db, clip)
            await ClipExportRepository.queue_file_deletes(db, clip_id=clip_id)
            await SocialRepository.cancel_unpublished_for_clips(db, clip_id=clip_id)
        await db.execute(
            sa_text("DELETE FROM generated_clips WHERE id = :clip_id"),
            {"clip_id": clip_id},
        )
        await commit_unless_editing(db)
        logger.info(f"Deleted clip {clip_id}")

    @staticmethod
    async def get_clip_by_id(
        db: AsyncSession, clip_id: str
    ) -> Optional[Dict[str, Any]]:
        """Get one clip by ID."""
        params = {"clip_id": clip_id}
        result = await _execute_newest_supported(db, [
            (statement, params) for statement in _clip_selects("id = :clip_id")
        ])
        row = result.fetchone()
        if not row:
            return None

        return {
            "id": row.id,
            "task_id": row.task_id,
            "filename": row.filename,
            "file_path": row.file_path,
            "start_time": row.start_time,
            "end_time": row.end_time,
            "duration": row.duration,
            "text": row.text,
            "relevance_score": row.relevance_score,
            "reasoning": row.reasoning,
            "clip_order": row.clip_order,
            "virality_score": getattr(row, "virality_score", 0) or 0,
            "hook_score": getattr(row, "hook_score", 0) or 0,
            "engagement_score": getattr(row, "engagement_score", 0) or 0,
            "value_score": getattr(row, "value_score", 0) or 0,
            "shareability_score": getattr(row, "shareability_score", 0) or 0,
            "hook_type": getattr(row, "hook_type", None),
            "hook_title": getattr(row, "hook_title", None),
            "workflow_role": getattr(row, "workflow_role", None),
            "part_number": getattr(row, "part_number", None),
            "workflow_meta": _workflow_meta(getattr(row, "workflow_meta", None)),
            "created_at": row.created_at.isoformat(),
            "video_url": f"/tasks/{row.task_id}/clips/{row.id}/file",
            "thumbnail_url": clip_thumbnail_url(row.task_id, row.id, row.file_path or row.filename),
            **_fx_meta(row),
        }

    @staticmethod
    async def update_clip(
        db: AsyncSession,
        clip_id: str,
        filename: str,
        file_path: str,
        start_time: str,
        end_time: str,
        duration: float,
        text: str,
        workflow_meta: Optional[Dict[str, Any]] = None,
        fx_meta: Optional[Dict[str, Any]] = None,
        hook_title: Any = _UNSET,
    ) -> None:
        """Update core clip metadata and file path.

        ``workflow_meta``, when given, replaces the clip's workflow metadata
        (a split narrows a planned clip's ranges to the half it kept).
        ``fx_meta``, when given, replaces the clip's dynamic-edits metadata (an
        edited FX clip keeps it non-null).
        ``hook_title``, when given (including None), updates the clip's headline.
        """
        rows = await db.execute(sa_text(
            "SELECT id, task_id, filename, file_path FROM generated_clips WHERE id = :clip_id"
        ), {"clip_id": clip_id})
        previous = rows.mappings().first()
        if not previous:
            raise ValueError("Clip not found")
        file_path = await persist_clip(db, file_path, previous["task_id"])
        if previous["file_path"] != file_path:
            await queue_clip_delete(db, previous)
        params: Dict[str, Any] = {
            "clip_id": clip_id,
            "filename": filename,
            "file_path": file_path,
            "start_time": start_time,
            "end_time": end_time,
            "duration": duration,
            "text": text,
        }
        statement = """
                UPDATE generated_clips
                SET filename = :filename,
                    file_path = :file_path,
                    start_time = :start_time,
                    end_time = :end_time,
                    duration = :duration,
                    text = :text,{meta}
                    updated_at = NOW()
                WHERE id = :clip_id
                """
        optional_columns: List[Tuple[str, str, Any]] = []
        if hook_title is not _UNSET:
            optional_columns.append(("hook_title", "\n                    hook_title = :hook_title,", hook_title))
        if workflow_meta is not None:
            optional_columns.append((
                "workflow_meta",
                "\n                    workflow_meta = CAST(:workflow_meta AS JSONB),",
                json.dumps(workflow_meta),
            ))
        if fx_meta is not None:
            optional_columns.append((
                "fx_meta",
                "\n                    fx_meta = CAST(:fx_meta AS JSONB),",
                json.dumps(fx_meta),
            ))
        # Build progressive fallback statements from newest schema down to base columns.
        attempts: List[Tuple[str, Dict[str, Any]]] = []
        for count in range(len(optional_columns), -1, -1):
            subset = optional_columns[:count]
            meta_sql = "".join(frag for _, frag, _ in subset)
            attempt_params = {**params, **{name: val for name, _, val in subset}}
            attempts.append((statement.format(meta=meta_sql), attempt_params))
        await _execute_newest_supported(db, attempts)
        await commit_unless_editing(db)

    @staticmethod
    async def make_room_for_clip(db: AsyncSession, task_id: str, clip_order: int) -> None:
        """Shift following clips without colliding with the unique order key."""
        result = await db.execute(
            sa_text("SELECT id FROM generated_clips WHERE task_id = :task_id "
                    "AND clip_order >= :clip_order ORDER BY clip_order DESC FOR UPDATE"),
            {"task_id": task_id, "clip_order": clip_order},
        )
        for row in result.fetchall():
            await db.execute(
                sa_text("UPDATE generated_clips SET clip_order = clip_order + 1 WHERE id = :id"),
                {"id": row.id},
            )


    @staticmethod
    async def reorder_task_clips(db: AsyncSession, task_id: str) -> None:
        """Normalize clip_order sequence after edits."""
        result = await db.execute(
            sa_text(
                "SELECT id FROM generated_clips WHERE task_id = :task_id ORDER BY clip_order ASC, created_at ASC"
            ),
            {"task_id": task_id},
        )
        clip_ids = [row.id for row in result.fetchall()]
        for idx, cid in enumerate(clip_ids, start=1):
            await db.execute(
                sa_text(
                    "UPDATE generated_clips SET clip_order = :clip_order, updated_at = NOW() WHERE id = :clip_id"
                ),
                {"clip_order": idx, "clip_id": cid},
            )
        await db.execute(
            sa_text("UPDATE tasks SET generated_clips_ids = :ids, updated_at = NOW() WHERE id = :task_id"),
            {"ids": clip_ids, "task_id": task_id},
        )
        await commit_unless_editing(db)

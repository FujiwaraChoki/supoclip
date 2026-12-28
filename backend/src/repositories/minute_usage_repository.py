"""Durable minute charges and failure refunds, independent of task deletion."""

import math
from typing import Optional
from uuid import uuid4

from sqlalchemy import text


def charged_duration(duration_seconds: float | None) -> int:
    """Persist whole seconds without rounding a started minute down."""
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not math.isfinite(duration_seconds)
        or duration_seconds <= 0
    ):
        raise ValueError("A verified positive source duration is required")
    return math.ceil(duration_seconds)


async def record_minute_usage(
    db,
    user_id: str,
    task_id: str,
    duration_seconds: float,
    *,
    team_id: Optional[str] = None,
) -> None:
    """Insert once per task. Duplicate delivery must never undo a refund."""
    seconds = charged_duration(duration_seconds)
    await db.execute(
        text("""
            INSERT INTO minute_usage_events (
                id, user_id, team_id, task_id, minutes, source_duration_seconds, created_at
            ) VALUES (
                :id, :user_id, :team_id, :task_id, :minutes, :seconds, CURRENT_TIMESTAMP
            )
            ON CONFLICT (task_id) DO NOTHING
        """),
        {
            "id": str(uuid4()),
            "user_id": user_id,
            "team_id": team_id,
            "task_id": task_id,
            "minutes": (seconds + 59) // 60,
            "seconds": seconds,
        },
    )


async def credit_short_highlights(db, task_id: str, generated_seconds: float) -> None:
    """Store a completed task's original output and credit it when it is short.

    Runs in the transaction that wins the completion transition. A credited task
    costs 75% of its source time, rounded up once (one minute per 80 seconds).
    The original charge also determines which allowance window gets the credit.
    A part of a whole video clipped in parts is only credited with the others.
    """
    if not math.isfinite(generated_seconds) or generated_seconds <= 0:
        return
    await db.execute(
        text("""
            UPDATE minute_usage_events e
            SET generated_seconds = CAST(:generated_seconds AS double precision),
                credited_minutes = CASE
                    WHEN e.source_duration_seconds > 3600
                     AND CAST(:generated_seconds AS double precision)::numeric * 10 < e.source_duration_seconds
                     AND t.source_metadata->>'whole_video_part' IS NULL
                     AND NOT EXISTS (
                         SELECT 1 FROM live_session_parts p JOIN live_sessions s ON s.id = p.session_id
                         WHERE p.task_id = t.id AND s.kind = 'recording'
                     )
                    THEN e.minutes - (e.source_duration_seconds::bigint + 79) / 80
                    ELSE e.credited_minutes END
            FROM tasks t
            WHERE t.id = :task_id AND t.status = 'completed'
              AND t.workflow = 'highlights'
              AND t.source_metadata->>'live' IS NULL
              AND t.source_metadata#>>'{source_range,live}' IS DISTINCT FROM 'true'
              AND e.task_id = t.id AND e.user_id = t.user_id
              AND e.team_id IS NOT DISTINCT FROM t.team_id
              AND e.refunded_at IS NULL AND e.generated_seconds IS NULL
        """),
        {"task_id": task_id, "generated_seconds": float(generated_seconds)},
    )
    sessions = await db.execute(
        text("""
            SELECT s.id FROM live_session_parts p JOIN live_sessions s ON s.id = p.session_id
            WHERE p.task_id = :task_id AND s.kind = 'recording' ORDER BY s.id
        """),
        {"task_id": task_id},
    )
    for session_id in sessions.scalars().all():
        await credit_short_recording(db, session_id)


async def credit_short_recording(db, session_id: str) -> None:
    """Credit a whole video clipped in parts as one video, once its last part completes.

    Called, before the commit, by every step that can be the last one: a part
    completing and the session ending. The lock makes whichever commits second
    see the other, so exactly one of them finds the video finished. A part that
    is missing, unfinished or refunded leaves every charge as it is.

    The parts' net minutes are differences of one running total, so they add up
    to one minute per 80 seconds of the whole video, and each part's credit stays
    in the allowance window that part was charged to.
    """
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:session_id, 913466))"), {"session_id": session_id}
    )
    await db.execute(
        text("""
            WITH parts AS (
                SELECT s.parts_created, e.id AS event_id, e.generated_seconds,
                       e.source_duration_seconds::bigint AS seconds,
                       SUM(e.source_duration_seconds::bigint) OVER (ORDER BY p.part_number) AS through
                FROM live_sessions s
                JOIN live_session_parts p ON p.session_id = s.id
                LEFT JOIN minute_usage_events e
                    ON e.task_id = COALESCE(p.billed_task_id, p.task_id)
                   AND e.team_id IS NOT DISTINCT FROM s.team_id
                   AND (s.team_id IS NOT NULL OR e.user_id = s.user_id)
                   AND e.refunded_at IS NULL
                WHERE s.id = :session_id AND s.kind = 'recording'
                  AND (s.stop_reason = 'complete' OR s.covered_until_seconds >= s.recording_seconds)
            ), video AS (
                SELECT 1 FROM parts
                HAVING COUNT(*) = MAX(parts_created) AND COUNT(generated_seconds) = COUNT(*)
                   AND SUM(seconds) > 3600
                   AND SUM(generated_seconds::numeric) * 10 < SUM(seconds)
            )
            UPDATE minute_usage_events e
            SET credited_minutes = e.minutes
                - (CEIL(parts.through / 80.0) - CEIL((parts.through - parts.seconds) / 80.0))::integer
            FROM parts, video
            WHERE e.id = parts.event_id
        """),
        {"session_id": session_id},
    )


async def refund_failed_minute_usage(db, task_id: str) -> None:
    """Refund only terminal failures without saved output, never task deletion.

    The caller holds the task row lock from the status UPDATE until commit, so
    clip saves (which also lock the task) cannot race the output check.
    """
    await db.execute(
        text("""
            UPDATE minute_usage_events SET refunded_at = CURRENT_TIMESTAMP
            WHERE task_id = :task_id AND refunded_at IS NULL
              AND EXISTS (
                  SELECT 1 FROM tasks t
                  WHERE t.id = :task_id
                    AND t.user_id = minute_usage_events.user_id
                    AND (
                        t.team_id = minute_usage_events.team_id
                        OR (t.team_id IS NULL AND minute_usage_events.team_id IS NULL)
                    )
                    AND t.status IN ('error', 'failed', 'cancelled', 'canceled')
                    AND NOT EXISTS (SELECT 1 FROM generated_clips c WHERE c.task_id = t.id)
              )
        """),
        {"task_id": task_id},
    )


async def reactivate_minute_usage(
    db, user_id: str, task_id: str, *, team_id: Optional[str] = None
) -> None:
    """Re-charge one refunded row after a locked allowance check.

    The new charge belongs to the retry's current billing period, even if the
    original attempt was refunded in an earlier period.
    """
    if team_id:
        await db.execute(
            text("""
                UPDATE minute_usage_events
                SET refunded_at = NULL, created_at = CURRENT_TIMESTAMP
                WHERE task_id = :task_id AND team_id = :team_id AND refunded_at IS NOT NULL
            """),
            {"task_id": task_id, "team_id": team_id},
        )
        return
    await db.execute(
        text("""
            UPDATE minute_usage_events
            SET refunded_at = NULL, created_at = CURRENT_TIMESTAMP
            WHERE task_id = :task_id AND user_id = :user_id AND team_id IS NULL
              AND refunded_at IS NOT NULL
        """),
        {"task_id": task_id, "user_id": user_id},
    )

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


async def credited_minutes(db, task_id: str) -> int:
    result = await db.execute(
        text("""
            SELECT credited_minutes FROM minute_usage_events
            WHERE task_id = :task_id AND refunded_at IS NULL
        """),
        {"task_id": task_id},
    )
    return result.scalar_one_or_none() or 0


async def credit_short_highlights(db, task_id: str, generated_seconds: float) -> None:
    """Apply the credit in the transaction that wins the completion transition.

    Charge 75% of source time, rounded up once (one minute per 80 seconds).
    The original charge also determines which allowance window gets the credit.
    """
    if not math.isfinite(generated_seconds) or generated_seconds <= 0:
        return
    await db.execute(
        text("""
            UPDATE minute_usage_events e
            SET credited_minutes = e.minutes - (e.source_duration_seconds::bigint + 79) / 80
            FROM tasks t
            WHERE t.id = :task_id AND t.status = 'completed'
              AND t.workflow = 'highlights'
              AND t.source_metadata->>'live' IS NULL
              AND t.source_metadata#>>'{source_range,live}' IS DISTINCT FROM 'true'
              AND e.task_id = t.id AND e.user_id = t.user_id
              AND e.team_id IS NOT DISTINCT FROM t.team_id
              AND e.refunded_at IS NULL AND e.credited_minutes = 0
              AND e.source_duration_seconds > 3600
              AND CAST(:generated_seconds AS numeric) * 10 < e.source_duration_seconds
        """),
        {"task_id": task_id, "generated_seconds": generated_seconds},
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

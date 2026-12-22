"""Durable, task-private results from completed processing stages."""

import hashlib
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..transcription_profile import transcription_profile
from .edit_transaction import TaskCancelled, commit_unless_editing


def checkpoint_input_key(url: str, source_type: str, processing_mode: str,
                         clip_length: str, config: Any) -> str:
    # Provider/language changes invalidate word timings. Rendering preferences
    # don't: retries keep completed clips and apply current styling to new ones.
    inputs = {
        "version": 1, "url": url.strip(), "source_type": source_type,
        "processing_mode": processing_mode, "clip_length": clip_length,
        "transcription_provider": getattr(config, "transcription_provider", "assemblyai"),
        "transcription_language": getattr(config, "transcription_language", ""),
        "whisper_model": getattr(config, "whisper_model", ""),
    }
    # Preserve deployed keys for existing retries on the default models.
    profile = transcription_profile(config, processing_mode)
    if (profile["provider"] == "assemblyai" and profile["model"] == "universal-2") or (
        profile["provider"] == "soniox" and profile["model"] != "stt-async-v6"
    ):
        inputs["transcription_model"] = profile["model"]
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


class TaskCheckpointRepository:
    @staticmethod
    async def transcript(db: AsyncSession, task_id: str) -> tuple[dict, str, dict | None]:
        """Keep the selected part even when the task has no transcript checkpoint."""
        row = (await db.execute(text("""
            SELECT c.payload->'transcript_data' AS timings, c.payload->>'transcript' AS transcript,
                   t.source_metadata->'source_range' AS part
            FROM tasks t LEFT JOIN task_processing_checkpoints c ON c.task_id = t.id
            WHERE t.id = :task
        """), {"task": task_id})).first()
        if row is None:
            return {}, "", None
        return row.timings if isinstance(row.timings, dict) else {}, row.transcript or "", row.part

    @staticmethod
    async def get(db: AsyncSession, task_id: str, input_key: str) -> dict[str, Any]:
        result = await db.execute(text("""
            SELECT payload FROM task_processing_checkpoints
            WHERE task_id = :task_id AND input_key = :input_key
        """), {"task_id": task_id, "input_key": input_key})
        return result.scalar_one_or_none() or {}

    @staticmethod
    async def save(db: AsyncSession, task_id: str, input_key: str,
                   patch: dict[str, Any]) -> None:
        result = await db.execute(text("""
            INSERT INTO task_processing_checkpoints (task_id, input_key, payload)
            SELECT id, :input_key, CAST(:payload AS jsonb) FROM tasks WHERE id = :task_id
            ON CONFLICT (task_id) DO UPDATE SET
                input_key = EXCLUDED.input_key,
                payload = CASE WHEN task_processing_checkpoints.input_key = EXCLUDED.input_key
                    THEN task_processing_checkpoints.payload || EXCLUDED.payload
                    ELSE EXCLUDED.payload END,
                updated_at = CURRENT_TIMESTAMP
            RETURNING task_id
        """), {"task_id": task_id, "input_key": input_key, "payload": json.dumps(patch)})
        if result.scalar_one_or_none() is None:
            raise TaskCancelled()
        await commit_unless_editing(db)

    @staticmethod
    async def forget_completed_positions(db: AsyncSession, task_id: str) -> None:
        await db.execute(text("""
            UPDATE task_processing_checkpoints
            SET payload = payload - 'completed_positions', updated_at = CURRENT_TIMESTAMP
            WHERE task_id = :task_id
        """), {"task_id": task_id})
        await commit_unless_editing(db)

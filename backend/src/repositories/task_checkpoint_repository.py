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


# Changing transcription settings invalidates the transcript and plan. Preserve
# the duration of clips already rendered, including an explicit null when older
# checkpoints recorded positions without durations.
_CARRIED_OUTPUT = """
    CASE WHEN checkpoint.payload->'generated_seconds' IS NOT NULL
         THEN jsonb_build_object('generated_seconds', checkpoint.payload->'generated_seconds')
         WHEN COALESCE(checkpoint.payload->'completed_positions', '[]'::jsonb) <> '[]'::jsonb
         THEN '{"generated_seconds": null}'::jsonb
         ELSE '{}'::jsonb END
"""


class TaskCheckpointRepository:
    @staticmethod
    async def get(db: AsyncSession, task_id: str, input_key: str) -> dict[str, Any]:
        result = await db.execute(text(f"""
            SELECT CASE WHEN input_key = :input_key THEN payload ELSE {_CARRIED_OUTPUT} END
            FROM task_processing_checkpoints checkpoint WHERE task_id = :task_id
        """), {"task_id": task_id, "input_key": input_key})
        return result.scalar_one_or_none() or {}

    @staticmethod
    async def save(db: AsyncSession, task_id: str, input_key: str,
                   patch: dict[str, Any]) -> None:
        result = await db.execute(text(f"""
            INSERT INTO task_processing_checkpoints AS checkpoint (task_id, input_key, payload)
            SELECT id, :input_key, CAST(:payload AS jsonb) FROM tasks WHERE id = :task_id
            ON CONFLICT (task_id) DO UPDATE SET
                input_key = EXCLUDED.input_key,
                payload = CASE WHEN checkpoint.input_key = EXCLUDED.input_key
                    THEN checkpoint.payload ELSE {_CARRIED_OUTPUT} END || EXCLUDED.payload,
                updated_at = CURRENT_TIMESTAMP
            RETURNING task_id
        """), {"task_id": task_id, "input_key": input_key, "payload": json.dumps(patch)})
        if result.scalar_one_or_none() is None:
            raise TaskCancelled()
        await commit_unless_editing(db)

    @staticmethod
    async def seed_preview_output(db: AsyncSession, task_id: str) -> None:
        """Give an older free preview the total its checkpoint lacks, from the clip it kept.

        Call it while the preview is still locked. A plan already allows edits then,
        so only the one clip saved with that checkpoint, never changed since, counts.
        """
        await db.execute(text("""
            UPDATE task_processing_checkpoints checkpoint
            SET payload = payload || jsonb_build_object('generated_seconds', clip.duration)
            FROM (
                SELECT MAX(duration) AS duration, MAX(created_at) AS created_at
                FROM generated_clips WHERE task_id = :task_id
                HAVING COUNT(*) = 1 AND MAX(duration) > 0 AND MAX(updated_at) = MAX(created_at)
            ) clip
            WHERE checkpoint.task_id = :task_id
              AND checkpoint.payload->'generated_seconds' IS NULL
              AND jsonb_array_length(checkpoint.payload->'completed_positions') = 1
              AND clip.created_at <= checkpoint.updated_at
        """), {"task_id": task_id})
        await commit_unless_editing(db)

    @staticmethod
    async def forget_completed_positions(db: AsyncSession, task_id: str) -> None:
        await db.execute(text("""
            UPDATE task_processing_checkpoints
            SET payload = payload - 'completed_positions' - 'generated_seconds', updated_at = CURRENT_TIMESTAMP
            WHERE task_id = :task_id
        """), {"task_id": task_id})
        await commit_unless_editing(db)

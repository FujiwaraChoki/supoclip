"""Durable, task-private results from completed processing stages."""

import hashlib
import json
import logging
from typing import Any, Callable

from asyncpg.exceptions import InterfaceError, InternalClientError, PostgresConnectionError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from .edit_transaction import TaskCancelled, commit_unless_editing

logger = logging.getLogger(__name__)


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
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def _connection_lost(exc: BaseException) -> bool:
    """Whether the write failed because its connection was gone, not because of the write.

    PostgreSQL ends idle connections. If asyncpg has read the termination notice but not yet the
    socket's close, the pool's pre-ping fails with a raw ``InternalClientError`` ("cannot switch to
    state 15; another operation (2) is in progress") that SQLAlchemy doesn't count as a disconnect.
    It does discard that connection, so a second attempt gets a new one.
    """
    while exc is not None:
        if isinstance(exc, DBAPIError) and exc.connection_invalidated:
            return True
        if isinstance(exc, (InterfaceError, InternalClientError, PostgresConnectionError, ConnectionError)):
            return True
        exc = getattr(exc, "orig", None) or exc.__cause__
    return False


class TaskCheckpointRepository:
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

    @classmethod
    async def save_in_own_transaction(cls, sessions: Callable[[], AsyncSession], task_id: str,
                                      input_key: str, patch: dict[str, Any]) -> None:
        """``save`` on a short session of its own, retried once on a fresh connection.

        Merging the same patch twice leaves the same row, so a retry after a lost commit is safe.
        """
        try:
            async with sessions() as db:
                await cls.save(db, task_id, input_key, patch)
            return
        except Exception as exc:
            if not _connection_lost(exc):
                raise
            logger.warning("Checkpoint write for task %s lost its connection; retrying once: %s", task_id, exc)
        async with sessions() as db:
            await cls.save(db, task_id, input_key, patch)

    @staticmethod
    async def forget_completed_positions(db: AsyncSession, task_id: str) -> None:
        await db.execute(text("""
            UPDATE task_processing_checkpoints
            SET payload = payload - 'completed_positions', updated_at = CURRENT_TIMESTAMP
            WHERE task_id = :task_id
        """), {"task_id": task_id})
        await commit_unless_editing(db)

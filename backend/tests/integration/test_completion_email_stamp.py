from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.services import task_service as task_service_module
from src.services.task_service import TaskService
from tests.integration.test_clip_edit_atomicity import config_for, make_task


def email_service(initialized_database, sent, spared_pid):
    """A configured email service whose send takes long enough for Postgres to
    close every connection left idle in a transaction, as
    idle_in_transaction_session_timeout does."""

    class SlowEmailService:
        is_configured = True

        def __init__(self, _config):
            pass

        async def send_task_completed_email(self, **kwargs):
            async with initialized_database.connect() as connection:
                killed = list(await connection.scalars(
                    text(
                        "SELECT pid FROM pg_stat_activity "
                        "WHERE datname = current_database() AND state = 'idle in transaction' "
                        "AND pid NOT IN (pg_backend_pid(), :spared)"
                    ),
                    {"spared": spared_pid},
                ))
                for pid in killed:
                    await connection.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            sent.append((kwargs["task_id"], killed))

    return SlowEmailService


async def stamp_of(sessions, task_id):
    async with sessions() as session:
        return await session.scalar(
            text("SELECT completion_notification_sent_at FROM tasks WHERE id = :id"),
            {"id": task_id},
        )


@pytest.mark.asyncio
async def test_completion_email_is_stamped_when_the_task_connection_is_closed_during_the_send(
    db_session, initialized_database, tmp_path, monkeypatch
):
    task_id, _, _ = await make_task(db_session, tmp_path, count=0)
    spared = await db_session.scalar(text("SELECT pg_backend_pid()"))
    sent = []
    monkeypatch.setattr(
        task_service_module, "TaskCompletionEmailService",
        email_service(initialized_database, sent, spared),
    )
    sessions = async_sessionmaker(initialized_database, expire_on_commit=False)

    async with sessions() as worker:
        service = TaskService(worker, config=config_for(tmp_path))
        await service._send_completion_notification_if_needed(task_id=task_id, clips_count=1)
        assert len(sent) == 1
        # Nothing held a transaction open across the send.
        assert sent[0][1] == []
        assert await stamp_of(sessions, task_id) is not None

        # A retry of the same task does not email again.
        await service._send_completion_notification_if_needed(task_id=task_id, clips_count=1)
        assert len(sent) == 1


@pytest.mark.asyncio
async def test_already_stamped_task_gets_no_second_completion_email(
    db_session, initialized_database, tmp_path, monkeypatch
):
    task_id, _, _ = await make_task(db_session, tmp_path, count=0)
    stamped_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    await db_session.execute(
        text("UPDATE tasks SET completion_notification_sent_at = :at WHERE id = :id"),
        {"at": stamped_at, "id": task_id},
    )
    await db_session.commit()
    spared = await db_session.scalar(text("SELECT pg_backend_pid()"))
    sent = []
    monkeypatch.setattr(
        task_service_module, "TaskCompletionEmailService",
        email_service(initialized_database, sent, spared),
    )
    sessions = async_sessionmaker(initialized_database, expire_on_commit=False)

    async with sessions() as worker:
        service = TaskService(worker, config=config_for(tmp_path))
        await service._send_completion_notification_if_needed(task_id=task_id, clips_count=1)

    assert sent == []
    assert await stamp_of(sessions, task_id) == stamped_at

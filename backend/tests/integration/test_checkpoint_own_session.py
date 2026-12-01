"""Processing checkpoints are written on a short session of their own, at the real call site."""

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.database import configure_database
from src.repositories import lost_connection
from src.repositories.edit_transaction import TaskCancelled
from src.repositories.task_checkpoint_repository import TaskCheckpointRepository, checkpoint_input_key
from src.repositories.task_repository import TaskRepository
from tests.integration.test_clip_edit_atomicity import make_task
from tests.integration.test_processing_cancellation import setup_worker

SEGMENTS = [{"start_time": "00:01", "end_time": "00:20", "text": "a moment"}]


@pytest.fixture(autouse=True)
def local_media_only(monkeypatch):
    monkeypatch.setenv("MEDIA_STORAGE", "local")


class CloseLosingProxy:
    """Forwards PostgreSQL traffic but never passes the server's close on to the client.

    asyncpg then reads a terminated connection's FATAL notice without seeing it close, the state
    an ended connection is in until its close arrives.
    """

    def __init__(self, host: str, port: int):
        self.upstream = (host, port)
        self.closed_upstream = asyncio.Event()
        self._clients = []

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def _handle(self, client_reader, client_writer):
        upstream_reader, upstream_writer = await asyncio.open_connection(*self.upstream)
        self._clients.append(client_writer)

        async def to_server():
            while data := await client_reader.read(65536):
                upstream_writer.write(data)
                await upstream_writer.drain()
            upstream_writer.close()

        async def to_client():
            while data := await upstream_reader.read(65536):
                client_writer.write(data)
                await client_writer.drain()
            self.closed_upstream.set()

        await asyncio.gather(to_server(), to_client(), return_exceptions=True)

    async def stop(self):
        for writer in self._clients:
            writer.close()
        self.server.close()


@pytest.fixture()
async def lossy_engine(initialized_database):
    url = initialized_database.url
    proxy = CloseLosingProxy(url.host or "127.0.0.1", url.port or 5432)
    port = await proxy.start()
    # A real pool with pre-ping, like the worker's.
    engine = create_async_engine(
        make_url(url).set(host="127.0.0.1", port=port),
        pool_size=1, max_overflow=1, pool_pre_ping=True, pool_use_lifo=True,
    )
    # Its own session maker: the module's default one is built once and cached.
    configure_database(engine=engine, session_maker=async_sessionmaker(engine, expire_on_commit=False))
    try:
        yield engine, proxy
    finally:
        configure_database(engine=initialized_database)
        # First: closing a connection waits for a close that this proxy would never pass on.
        await proxy.stop()
        await engine.dispose()


async def test_checkpoint_write_survives_a_connection_postgres_already_ended(db_session, lossy_engine, tmp_path):
    engine, proxy = lossy_engine
    task_id, _, original = await make_task(db_session, tmp_path, count=0, status="queued")
    await db_session.commit()

    async with async_sessionmaker(engine, expire_on_commit=False)() as worker_db:
        service, _, _ = setup_worker(worker_db, tmp_path, original)

        async def pipeline(**kwargs):
            await kwargs["progress_callback"](60, "Downloading the selected segments...")
            pid = (await worker_db.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            await worker_db.commit()
            # The pooled connection idles through the download and PostgreSQL ends it.
            await db_session.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            await db_session.commit()
            await asyncio.wait_for(proxy.closed_upstream.wait(), 5)
            await asyncio.sleep(0.1)
            await kwargs["checkpoint_callback"]({"segments": SEGMENTS})
            return {"video_path": str(original), "segments_to_render": [{}], "segments": SEGMENTS}

        service.video_service.process_video_complete = AsyncMock(side_effect=pipeline)
        result = await service.process_task(task_id, "upload://input.mp4", "upload")

    assert result["clips_count"] == 1
    assert (await TaskRepository.get_task_by_id(db_session, task_id))["status"] == "completed"
    key = checkpoint_input_key("upload://input.mp4", "upload", "fast", "auto", service.config)
    assert (await TaskCheckpointRepository.get(db_session, task_id, key))["segments"] == SEGMENTS


async def test_checkpoint_and_progress_never_share_a_session(db_session, initialized_database, tmp_path, monkeypatch):
    task_id, _, original = await make_task(db_session, tmp_path, count=0, status="queued")
    await db_session.commit()
    busy: dict[int, int] = {}
    overlaps = []
    execute = AsyncSession.execute

    async def watched_execute(self, *args, **kwargs):
        if busy.get(id(self)):
            overlaps.append(str(args[0])[:60])
        busy[id(self)] = busy.get(id(self), 0) + 1
        try:
            await asyncio.sleep(0.02)
            return await execute(self, *args, **kwargs)
        finally:
            busy[id(self)] -= 1

    async with async_sessionmaker(initialized_database, expire_on_commit=False)() as worker_db:
        service, _, _ = setup_worker(worker_db, tmp_path, original)

        async def pipeline(**kwargs):
            # A progress notice and a checkpoint from concurrent pipeline steps.
            await asyncio.gather(
                kwargs["progress_callback"](40, "Finding the best moments..."),
                kwargs["checkpoint_callback"]({"segments": SEGMENTS}),
            )
            return {"video_path": str(original), "segments_to_render": [{}], "segments": SEGMENTS}

        service.video_service.process_video_complete = AsyncMock(side_effect=pipeline)
        monkeypatch.setattr(AsyncSession, "execute", watched_execute)
        try:
            await service.process_task(task_id, "upload://input.mp4", "upload")
        finally:
            monkeypatch.setattr(AsyncSession, "execute", execute)

    assert overlaps == []
    key = checkpoint_input_key("upload://input.mp4", "upload", "fast", "auto", service.config)
    assert (await TaskCheckpointRepository.get(db_session, task_id, key))["segments"] == SEGMENTS


async def test_a_checkpoint_write_that_fails_for_its_own_reason_is_not_retried(initialized_database):
    sessions = async_sessionmaker(initialized_database, expire_on_commit=False)
    opened = []

    def counted():
        opened.append(True)
        return sessions()

    with pytest.raises(TaskCancelled):
        await TaskCheckpointRepository().save_in_own_transaction(counted, str(uuid4()), "input", {"segments": []})
    assert len(opened) == 1


class ConnectStall:
    """The next ``remaining`` connections time out while connecting, as asyncpg does: a bare ``TimeoutError``."""

    def __init__(self):
        self.remaining = 0
        self.stalled = 0

    def __call__(self, *_args):
        if self.remaining:
            self.remaining -= 1
            self.stalled += 1
            raise TimeoutError()


@pytest.fixture()
async def stalling_engine(initialized_database, monkeypatch):
    monkeypatch.setattr(lost_connection, "RETRY_DELAY_SECONDS", 0)
    # No pool: every transaction connects, so an armed stall hits the next write, whichever session makes it.
    engine = create_async_engine(initialized_database.url, poolclass=NullPool)
    stall = ConnectStall()
    event.listen(engine.sync_engine, "do_connect", stall)
    configure_database(engine=engine, session_maker=async_sessionmaker(engine, expire_on_commit=False))
    try:
        yield engine, stall
    finally:
        configure_database(engine=initialized_database)
        await engine.dispose()


async def run_with_stall(db_session, engine, tmp_path, pipeline_step):
    task_id, _, original = await make_task(db_session, tmp_path, count=0, status="queued")
    await db_session.commit()
    async with async_sessionmaker(engine, expire_on_commit=False)() as worker_db:
        service, _, _ = setup_worker(worker_db, tmp_path, original)

        async def pipeline(**kwargs):
            await pipeline_step(task_id, kwargs)
            return {"video_path": str(original), "segments_to_render": [{}], "segments": SEGMENTS}

        service.video_service.process_video_complete = AsyncMock(side_effect=pipeline)
        result = await service.process_task(task_id, "upload://input.mp4", "upload")
    return task_id, service, result


async def task_progress(db_session, task_id):
    row = (await db_session.execute(
        text("SELECT status, progress, progress_message FROM tasks WHERE id = :id"), {"id": task_id}
    )).one()
    await db_session.commit()
    return tuple(row)


async def test_checkpoint_write_survives_a_connect_timeout(db_session, stalling_engine, tmp_path):
    engine, stall = stalling_engine

    async def step(_task_id, kwargs):
        stall.remaining = 1
        await kwargs["checkpoint_callback"]({"segments": SEGMENTS})

    task_id, service, result = await run_with_stall(db_session, engine, tmp_path, step)

    assert stall.stalled == 1
    assert result["clips_count"] == 1
    assert (await TaskRepository.get_task_by_id(db_session, task_id))["status"] == "completed"
    key = checkpoint_input_key("upload://input.mp4", "upload", "fast", "auto", service.config)
    assert (await TaskCheckpointRepository.get(db_session, task_id, key))["segments"] == SEGMENTS


async def test_progress_update_survives_a_connect_timeout(db_session, stalling_engine, tmp_path):
    engine, stall = stalling_engine
    seen = []

    async def step(task_id, kwargs):
        stall.remaining = 1
        await kwargs["progress_callback"](60, "Downloading the selected segments...")
        seen.append(await task_progress(db_session, task_id))

    task_id, _, result = await run_with_stall(db_session, engine, tmp_path, step)

    assert stall.stalled == 1
    # The retry wrote it.
    assert seen == [("processing", 60, "Downloading the selected segments...")]
    assert result["clips_count"] == 1
    assert (await TaskRepository.get_task_by_id(db_session, task_id))["status"] == "completed"


async def test_a_progress_update_the_database_never_gets_does_not_fail_the_video(db_session, stalling_engine, tmp_path):
    engine, stall = stalling_engine
    seen = []

    async def step(task_id, kwargs):
        before = await task_progress(db_session, task_id)
        stall.remaining = 2
        await kwargs["progress_callback"](60, "Downloading the selected segments...")
        seen.append((before, await task_progress(db_session, task_id)))

    task_id, _, result = await run_with_stall(db_session, engine, tmp_path, step)

    assert stall.stalled == 2
    before, after = seen[0]
    assert after == before
    assert result["clips_count"] == 1
    assert (await TaskRepository.get_task_by_id(db_session, task_id))["status"] == "completed"


async def test_a_retried_progress_update_never_overwrites_a_cancel(db_session, stalling_engine, tmp_path):
    engine, stall = stalling_engine
    tasks = []

    async def step(task_id, kwargs):
        tasks.append(task_id)
        await db_session.execute(text("UPDATE tasks SET status = 'cancelled' WHERE id = :id"), {"id": task_id})
        await db_session.commit()
        stall.remaining = 1
        await kwargs["progress_callback"](60, "Downloading the selected segments...")
        pytest.fail("a cancelled task kept processing")

    with pytest.raises(TaskCancelled):
        await run_with_stall(db_session, engine, tmp_path, step)

    assert stall.stalled == 1
    [task_id] = tasks
    status, _, message = await task_progress(db_session, task_id)
    assert status == "cancelled"
    assert message != "Downloading the selected segments..."

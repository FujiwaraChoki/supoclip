"""A render worker's scratch pass survives a pooled connection PostgreSQL already ended.

The pass sleeps about as long as PostgreSQL's ``idle_session_timeout``, so on an
idle worker its pooled connection is often one the server has just closed.
"""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.database import configure_database
from src.repositories.media_repository import queue_delete
from src.workers import media_cleanup
from src.workers.media_cleanup import maintain_local_scratch
from tests.integration.test_media_deletion_transactions import media_backend  # noqa: F401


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
async def lossy_engine(initialized_database, monkeypatch):
    monkeypatch.setattr(media_cleanup, "LOST_CONNECTION_RETRY_DELAY_SECONDS", 0, raising=False)
    url = initialized_database.url
    proxy = CloseLosingProxy(url.host or "127.0.0.1", url.port or 5432)
    port = await proxy.start()
    # A real pool with pre-ping and LIFO, like the worker's.
    engine = create_async_engine(
        make_url(url).set(host="127.0.0.1", port=port),
        pool_size=1, max_overflow=0, pool_pre_ping=True, pool_use_lifo=True,
    )
    configure_database(engine=engine, session_maker=async_sessionmaker(engine, expire_on_commit=False))
    try:
        yield engine, proxy
    finally:
        configure_database(engine=initialized_database)
        # First: closing a connection waits for a close that this proxy would never pass on.
        await proxy.stop()
        await engine.dispose()


async def test_scratch_pass_survives_a_pooled_connection_postgres_already_ended(
    db_session, media_backend, lossy_engine
):
    engine, proxy = lossy_engine
    storage = media_backend
    stale = Path(storage.config.temp_dir) / "clips" / "abandoned.mp4"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"abandoned render")

    # An earlier pass leaves its connection in the pool.
    await maintain_local_scratch()
    async with engine.connect() as connection:
        pid = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()

    await queue_delete(db_session, str(stale))
    await db_session.commit()

    # The worker sleeps between passes and PostgreSQL ends the idle session.
    await db_session.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
    await db_session.commit()
    await asyncio.wait_for(proxy.closed_upstream.wait(), 5)
    await asyncio.sleep(0.1)

    await maintain_local_scratch()

    assert not stale.exists()
    left = (await db_session.execute(
        text("SELECT COUNT(*) FROM media_deletions WHERE file_path = :path"), {"path": str(stale)}
    )).scalar_one()
    assert left == 0


async def test_scratch_pass_does_not_retry_other_errors(media_backend, monkeypatch):
    calls = []

    async def failing_pass(storage, *, orphans):
        calls.append(orphans)
        raise ValueError("not a connection problem")

    monkeypatch.setattr(media_cleanup, "_scratch_database_pass", failing_pass, raising=False)
    with pytest.raises(ValueError):
        await maintain_local_scratch()
    assert calls == [False]

"""Telling a write that never reached the database from one that failed on its own."""

import asyncio

from asyncpg.exceptions import InterfaceError, InternalClientError, PostgresConnectionError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

# Pause before the one retry: long enough for a brief connect stall to pass, short enough not to hold up a video.
RETRY_DELAY_SECONDS = 0.5


def connection_lost(exc: BaseException) -> bool:
    """Whether the write failed because its connection was gone or never came, not because of the write.

    PostgreSQL ends idle connections. If asyncpg has read the termination notice but not yet the
    socket's close, the pool's pre-ping fails with a raw ``InternalClientError`` ("cannot switch to
    state 15; another operation (2) is in progress") that SQLAlchemy doesn't count as a disconnect.
    It does discard that connection, so a second attempt gets a new one.

    Opening a connection can also stall: asyncpg's connect raises a bare ``TimeoutError`` (the same
    class as ``asyncio.TimeoutError``), which SQLAlchemy passes through unwrapped, and a pool with
    no free connection raises its own ``TimeoutError``. Neither reached the server, so nothing was written.
    """
    while exc is not None:
        if isinstance(exc, DBAPIError) and exc.connection_invalidated:
            return True
        if isinstance(exc, (InterfaceError, InternalClientError, PostgresConnectionError, ConnectionError,
                            TimeoutError, asyncio.TimeoutError, PoolTimeoutError)):
            return True
        exc = getattr(exc, "orig", None) or exc.__cause__
    return False

"""Updating an older self-hosted database: created by a past init.sql, it never ran the Prisma migrations."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src import database

REPO = Path(__file__).resolve().parents[3]
COLUMNS = "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'"

# What an init.sql from early March 2026 did not have and no other backend migration adds.
OLDER_DATABASE = """
DROP TABLE user_acquisition, announcements, revenuecat_webhook_events CASCADE;
ALTER TABLE users DROP COLUMN is_admin, DROP COLUMN notify_on_completion,
    DROP COLUMN subscription_provider, DROP COLUMN subscription_cancel_at CASCADE;
ALTER TABLE tasks DROP COLUMN completion_notification_sent_at;
ALTER TABLE affiliates DROP COLUMN app_store_code_added_at;
"""


@pytest.fixture
async def scratch_url():
    url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL or TEST_DATABASE_URL must be set for database tests")
    asyncpg = pytest.importorskip("asyncpg")
    base = make_url(url)
    admin_dsn = base.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    name = f"selfhost_{uuid4().hex[:12]}"
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
        yield base.set(database=name)
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def test_update_restores_schema_that_only_prisma_migrations_added(scratch_url):
    """The two database steps of update.sh, twice, as after a failed health check."""
    asyncpg = pytest.importorskip("asyncpg")
    saved = (database._database_url_override, database._engine_override, database._session_maker_override)
    engine = create_async_engine(scratch_url.render_as_string(hide_password=False), poolclass=NullPool)
    connection = await asyncpg.connect(
        scratch_url.set(drivername="postgresql").render_as_string(hide_password=False)
    )
    try:
        await connection.execute((REPO / "init.sql").read_text())
        expected = {tuple(row) for row in await connection.fetch(COLUMNS)}
        await connection.execute(OLDER_DATABASE)
        assert {tuple(row) for row in await connection.fetch(COLUMNS)} < expected

        database.configure_database(engine=engine)
        for _ in range(2):
            await database.init_db()
            await connection.execute((REPO / "scripts/selfhost-schema-repair.sql").read_text())

        assert expected - {tuple(row) for row in await connection.fetch(COLUMNS)} == set()
    finally:
        database.configure_database(database_url=saved[0], engine=saved[1], session_maker=saved[2])
        await engine.dispose()
        await connection.close()

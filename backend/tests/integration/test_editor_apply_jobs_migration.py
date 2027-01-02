"""The editor job kind check: the original table rejected "Save to clip" jobs, the forward migration allows them.

Builds a throwaway database on the TEST_DATABASE_URL server with only the editor state migration, so the old
constraint is really in place, then applies the new migration on top of it.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from src.sql_statements import split_sql_statements

MIGRATIONS = Path(__file__).resolve().parents[2] / "src/migrations/sql"
EDITOR_STATE = MIGRATIONS / "20261110_0001_editor_state.sql"
APPLY_JOBS = MIGRATIONS / "20261204_0001_editor_apply_jobs.sql"


def test_migration_sorts_after_the_table_it_changes():
    names = sorted(path.name for path in MIGRATIONS.glob("*.sql"))
    assert names.index(EDITOR_STATE.name) < names.index(APPLY_JOBS.name)
    assert "$$" not in APPLY_JOBS.read_text()


@pytest.fixture
async def scratch():
    """A connection to a fresh, empty database on the test server; dropped afterwards."""
    url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL or TEST_DATABASE_URL must be set for database tests")
    asyncpg = pytest.importorskip("asyncpg")
    base = make_url(url).set(drivername="postgresql")
    admin_dsn = base.set(database="postgres").render_as_string(hide_password=False)
    name = f"editor_kind_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()
    conn = await asyncpg.connect(base.set(database=name).render_as_string(hide_password=False))
    try:
        yield conn
    finally:
        await conn.close()
        admin = await asyncpg.connect(admin_dsn)
        try:
            await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await admin.close()


async def _migrate(conn, path: Path) -> None:
    # One transaction per file, statement by statement, as init_db runs it.
    async with conn.transaction():
        for statement in split_sql_statements(path.read_text()):
            if statement.strip():
                await conn.execute(statement)


async def _insert_job(conn, kind: str) -> None:
    await conn.execute(
        "INSERT INTO editor_jobs (id, session_id, kind, status) VALUES ($1, 'session', $2, 'queued')",
        uuid.uuid4().hex, kind,
    )


async def test_apply_jobs_are_rejected_before_and_accepted_after_the_migration(scratch):
    asyncpg = pytest.importorskip("asyncpg")
    await _migrate(scratch, EDITOR_STATE)
    await scratch.execute("""
        INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset)
        VALUES ('session', 'task', 'clip', 'clip.mp4', '{}')
    """)
    await _insert_job(scratch, "export")
    with pytest.raises(asyncpg.CheckViolationError):
        await _insert_job(scratch, "apply")

    await _migrate(scratch, APPLY_JOBS)

    for kind in ("export", "combine", "apply"):
        await _insert_job(scratch, kind)
    with pytest.raises(asyncpg.CheckViolationError):
        await _insert_job(scratch, "unknown")
    assert await scratch.fetchval("SELECT COUNT(*) FROM editor_jobs") == 4
    checks = await scratch.fetch("""
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'editor_jobs'::regclass AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%kind%'
    """)
    assert [row["conname"] for row in checks] == ["editor_jobs_kind_check"]
    # Running it again is harmless.
    await _migrate(scratch, APPLY_JOBS)


async def test_only_one_save_of_an_export_can_be_in_progress(scratch):
    asyncpg = pytest.importorskip("asyncpg")
    await _migrate(scratch, EDITOR_STATE)
    await _migrate(scratch, APPLY_JOBS)
    await scratch.execute("""
        INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset)
        VALUES ('session', 'task', 'clip', 'clip.mp4', '{}')
    """)

    async def save(export: str, status: str = "queued") -> str:
        job = uuid.uuid4().hex
        await scratch.execute(
            "INSERT INTO editor_jobs (id, session_id, kind, status, request)"
            " VALUES ($1, 'session', 'apply', $2, jsonb_build_object('source_job_id', $3::text))",
            job, status, export,
        )
        return job

    first = await save("export-a")
    with pytest.raises(asyncpg.UniqueViolationError):
        await save("export-a")
    await save("export-b")
    await scratch.execute("UPDATE editor_jobs SET status = 'rendering' WHERE id = $1", first)
    with pytest.raises(asyncpg.UniqueViolationError):
        await save("export-a")
    # A finished or failed save no longer blocks the next one.
    await scratch.execute("UPDATE editor_jobs SET status = 'failed' WHERE id = $1", first)
    await save("export-a")
    await save("export-a", status="completed")

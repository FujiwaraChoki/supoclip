"""Saving an export to its clip queues one job, however often or concurrently the request is retried.

Runs the route against PostgreSQL and the in-memory test double, like ``test_editor_state``.
"""

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src import editor_state
from src.api.routes import editor
from src.database import get_db
from src.editor_document import EditDocument
from src.editor_state import EditorStore, editor_dir, editor_key
from tests.fixtures.editor_store import MemoryEditorStore

DOCUMENT = EditDocument.model_validate({
    "segments": [{"id": "s1", "start": 0.0, "end": 4.0}],
    "words": [{"id": "w1", "start": 0.2, "end": 1.0, "text": "Hello", "highlight": False}],
}).model_dump()
ASSET = {"status": "ready", "duration": 4, "width": 320, "height": 180, "hasLayout": True,
         "sourceRanges": [[10.0, 14.0]], "sourceOffsets": [0.0]}


@pytest.fixture(params=["postgres", "memory"])
def store(request, initialized_database):
    chosen = EditorStore() if request.param == "postgres" else MemoryEditorStore()
    editor_state.set_store(chosen)
    yield chosen
    editor_state.set_store(None)


@pytest.fixture
async def studio(store, tmp_path, monkeypatch):
    """A prepared session with one completed export, and a client for the editor routes."""
    task_id, clip_id, filename = str(uuid.uuid4()), str(uuid.uuid4()), "clip.mp4"
    task = {"id": task_id, "user_id": "owner", "status": "completed"}
    clip = {"id": clip_id, "task_id": task_id, "filename": filename,
            "file_path": str(tmp_path / "clips" / filename), "duration": 4.0}
    service = SimpleNamespace(
        task_repo=SimpleNamespace(get_task_by_id=AsyncMock(return_value=task)),
        clip_repo=SimpleNamespace(get_clip_by_id=AsyncMock(side_effect=lambda db, cid: dict(clip))),
        config=SimpleNamespace(temp_dir=str(tmp_path)),
    )
    monkeypatch.setattr(editor, "TaskService", lambda db: service)
    monkeypatch.setattr("src.api.routes.tasks._get_user_id_from_headers", AsyncMock(return_value="owner"))
    enqueue = AsyncMock(return_value="queued")
    monkeypatch.setattr(editor.JobQueue, "enqueue_job", enqueue)
    editor_dir(str(tmp_path), task_id, clip_id, filename).mkdir(parents=True, exist_ok=True)

    key = editor_key(task_id, clip_id, filename)
    await store.finish_prepare(key, task_id, clip_id, filename, ASSET, DOCUMENT)
    export = uuid.uuid4().hex
    assert await store.create_job(key, export, "export", {"document": DOCUMENT, "preset": "tiktok"})
    claim = (await store.start_job(export))["claim"]
    assert await store.finish_job(export, claim, "completed", result={"draft_revision": 0})

    app = FastAPI()
    app.include_router(editor.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(close=AsyncMock())
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as http:
        yield SimpleNamespace(
            http=http, store=store, key=key, export=export, enqueue=enqueue,
            apply_url=f"/tasks/{task_id}/clips/{clip_id}/editor/exports/{export}/apply",
        )


async def apply_jobs(store, key) -> list[str]:
    if isinstance(store, MemoryEditorStore):
        return [job["id"] for job in store.jobs_by_id.values() if job["session_id"] == key and job["kind"] == "apply"]
    async with store._session() as db:
        rows = await db.execute(
            text("SELECT id FROM editor_jobs WHERE session_id = :key AND kind = 'apply'"), {"key": key}
        )
        return [row.id for row in rows]


async def test_a_retry_while_the_save_is_pending_gets_the_same_job(studio):
    first = await studio.http.post(studio.apply_url)
    assert first.status_code == 202
    assert first.json() == {"id": first.json()["id"], "status": "queued", "progress": 0}

    again = await studio.http.post(studio.apply_url)
    assert again.status_code == 202
    assert again.json() == first.json()

    # Also while the worker is already saving it.
    apply_id = first.json()["id"]
    claim = (await studio.store.start_job(apply_id))["claim"]
    assert await studio.store.beat_job(apply_id, claim, 30)
    running = await studio.http.post(studio.apply_url)
    assert running.status_code == 202
    assert running.json() == {"id": apply_id, "status": "rendering", "progress": 30}

    assert await apply_jobs(studio.store, studio.key) == [apply_id]
    assert studio.enqueue.await_count == 1


async def test_a_failed_save_can_be_retried_with_a_new_job(studio):
    first = (await studio.http.post(studio.apply_url)).json()["id"]
    assert await studio.store.fail_job(first, "worker gone", expected="queued")

    retry = await studio.http.post(studio.apply_url)
    assert retry.status_code == 202
    assert retry.json()["id"] != first
    assert sorted(await apply_jobs(studio.store, studio.key)) == sorted([first, retry.json()["id"]])
    assert studio.enqueue.await_count == 2


@pytest.mark.parametrize("attempt", range(30))
async def test_two_concurrent_saves_of_one_export_queue_one_job(studio, attempt):
    responses = await asyncio.gather(studio.http.post(studio.apply_url), studio.http.post(studio.apply_url))
    assert [response.status_code for response in responses] == [202, 202]
    ids = {response.json()["id"] for response in responses}
    assert len(ids) == 1
    assert await apply_jobs(studio.store, studio.key) == list(ids)
    assert studio.enqueue.await_count == 1


# --------------------------------------------------------------------------- the index, when the lock is bypassed


async def insert_save(store, key, export, status="queued", progress=0) -> str:
    """A save of ``export`` written straight to the table, as a writer that skips the lock would."""
    job = uuid.uuid4().hex
    async with store._session() as db:
        await db.execute(text("""
            INSERT INTO editor_jobs (id, session_id, kind, status, progress, request)
            VALUES (:id, :key, 'apply', :status, :progress, jsonb_build_object('source_job_id', CAST(:export AS TEXT)))
        """), {"id": job, "key": key, "status": status, "progress": progress, "export": export})
        await db.commit()
    return job


def blind_lookups(monkeypatch, times):
    """The store's next ``times`` lookups of an active save see nothing, so its insert reaches the index."""
    real = editor_state.text
    left = [times]

    def text_(sql, *args, **kwargs):
        if left[0] and sql.lstrip().startswith("SELECT") and "request->>'source_job_id' = :source" in sql:
            left[0] -= 1
            sql = sql.rstrip() + " AND FALSE"
        return real(sql, *args, **kwargs)

    monkeypatch.setattr(editor_state, "text", text_)
    return left


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
async def test_a_save_that_loses_on_the_index_gets_the_winning_job(studio, monkeypatch):
    winner = await insert_save(studio.store, studio.key, studio.export, status="rendering", progress=40)
    left = blind_lookups(monkeypatch, 1)

    response = await studio.http.post(studio.apply_url)
    assert left == [0]
    assert response.status_code == 202
    assert response.json() == {"id": winner, "status": "rendering", "progress": 40}
    assert await apply_jobs(studio.store, studio.key) == [winner]
    assert studio.enqueue.await_count == 0

    # The connection went back clean: once the winner fails, the next save is a new job.
    assert await studio.store.fail_job(winner, "worker gone", expected="rendering")
    again = await studio.http.post(studio.apply_url)
    assert again.status_code == 202 and again.json()["id"] != winner
    assert studio.enqueue.await_count == 1


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
async def test_a_winner_gone_by_the_reread_sends_the_request_round_again(studio, monkeypatch):
    winner = await insert_save(studio.store, studio.key, studio.export)
    # Neither the first look nor the reread after the violation sees it; the second round does.
    left = blind_lookups(monkeypatch, 2)

    response = await studio.http.post(studio.apply_url)
    assert left == [0]
    assert response.status_code == 202
    assert response.json() == {"id": winner, "status": "queued", "progress": 0}
    assert await apply_jobs(studio.store, studio.key) == [winner]
    assert studio.enqueue.await_count == 0


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
async def test_a_winner_that_already_saved_the_export_returns_the_saved_clip(studio, monkeypatch):
    await insert_save(studio.store, studio.key, studio.export)
    blind_lookups(monkeypatch, 2)
    real = studio.store.job_with_request
    calls = []

    async def job_with_request(key, job_id):
        calls.append(job_id)
        job = await real(key, job_id)
        if len(calls) > 1:   # the winner finished and saved the export in between
            job = {**job, "applied": True, "filename": "saved.mp4", "duration": 4.0}
        return job

    monkeypatch.setattr(studio.store, "job_with_request", job_with_request)
    response = await studio.http.post(studio.apply_url)
    assert response.status_code == 200
    assert response.json()["applied"] is True and response.json()["filename"] == "saved.mp4"
    assert len(calls) == 2
    assert studio.enqueue.await_count == 0


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
async def test_other_integrity_errors_are_not_mistaken_for_a_lost_race(studio):
    # Reusing an existing job id breaks the primary key, not the save index: that must still fail.
    with pytest.raises(IntegrityError):
        await studio.store.create_apply_job(studio.key, studio.export, uuid.uuid4().hex)

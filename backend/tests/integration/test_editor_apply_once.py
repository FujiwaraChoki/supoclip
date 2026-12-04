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
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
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

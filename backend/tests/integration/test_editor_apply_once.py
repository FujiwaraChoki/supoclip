"""Saving an export to its clip queues one job, however often or concurrently the request is retried.

Runs the route against PostgreSQL and the in-memory test double, like ``test_editor_state``.
"""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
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
from src.editor_state import ApplyRaceLost, EditorStore, editor_dir, editor_key
from src.services import editor_service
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
            http=http, store=store, key=key, export=export, enqueue=enqueue, clip=clip, service=service,
            task_id=task_id, clip_id=clip_id, tmp_path=tmp_path,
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
async def test_other_integrity_errors_are_not_mistaken_for_a_lost_race(studio):
    # Reusing an existing job id breaks the primary key, not the save index: that must still fail.
    with pytest.raises(IntegrityError):
        await studio.store.create_apply_job(studio.key, studio.export, uuid.uuid4().hex)


# --------------------------------------------------------------------------- after a save moved the session


def install_save_runtime(studio, monkeypatch):
    """Let the worker's real ``apply_editor_export`` run: the store, the job rows and the session move are real;
    the clip row, the task lock, ffprobe and the bucket are stand-ins."""
    clip = studio.clip

    class ClipRepo:
        async def get_clip_by_id(self, db, cid):
            return dict(clip)

        async def update_clip(self, db, cid, filename, file_path, *args, **kwargs):
            clip.update(filename=filename, file_path=file_path)

    class Storage:
        enabled = False
        bucket = ""

        def persist_clip(self, path, task_id):
            return str(path)

        def copy_editor_media(self, old_dir, new_dir, *, extra_names=()):
            Path(new_dir).mkdir(parents=True, exist_ok=True)

        def local_path(self, path, metadata_only=False):
            return Path(path)

    @asynccontextmanager
    async def task_edit_transaction(db, task_id):
        yield
        await db.commit()

    monkeypatch.setattr("src.services.task_service.TaskService", lambda db: SimpleNamespace(
        clip_repo=ClipRepo(), _seconds_to_mmss=lambda seconds: "00:03"))
    monkeypatch.setattr("src.repositories.edit_transaction.task_edit_transaction", task_edit_transaction)
    monkeypatch.setattr("src.repositories.media_repository.queue_delete", AsyncMock())
    monkeypatch.setattr("src.config.get_config", lambda: SimpleNamespace(temp_dir=str(studio.tmp_path)))
    monkeypatch.setattr("src.media.ffmpeg.ffprobe_duration", lambda path: 3.0)
    monkeypatch.setattr(editor_service, "MediaStorage", Storage)
    directory = editor_dir(str(studio.tmp_path), studio.task_id, studio.clip_id, "clip.mp4")
    (directory / f"export-{studio.export}.mp4").write_bytes(b"rendered")


async def save_with(studio, apply_job: str) -> str:
    """Run the save worker for ``apply_job``; returns the clip's new file name."""
    await editor_service.apply_editor_export({}, studio.task_id, studio.clip_id, "clip.mp4", studio.export, apply_job)
    assert (await studio.store.job(studio.key, apply_job) or await studio.store.job_with_request_for_clip(
        studio.task_id, studio.clip_id, apply_job))["status"] == "completed"
    assert studio.clip["filename"] != "clip.mp4"
    return studio.clip["filename"]


def read_clip_before_the_save(studio):
    """The request read the clip row before the save changed its file, so it opens the old session."""
    before = dict(studio.clip)
    studio.service.clip_repo.get_clip_by_id = AsyncMock(side_effect=lambda db, cid: dict(before))


async def test_a_retry_from_before_a_finished_save_returns_the_saved_clip(studio, monkeypatch):
    install_save_runtime(studio, monkeypatch)
    first = await studio.http.post(studio.apply_url)
    assert first.status_code == 202
    read_clip_before_the_save(studio)
    new_filename = await save_with(studio, first.json()["id"])
    assert await apply_jobs(studio.store, studio.key) == []   # the jobs moved with the session

    stale = await studio.http.post(studio.apply_url)
    assert stale.status_code == 200
    assert stale.json()["applied"] is True and stale.json()["filename"] == new_filename
    assert studio.enqueue.await_count == 1


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
async def test_a_save_that_finishes_after_the_index_race_is_found_in_its_new_session(studio, monkeypatch):
    install_save_runtime(studio, monkeypatch)
    winner = await insert_save(studio.store, studio.key, studio.export)
    left = blind_lookups(monkeypatch, 2)   # lose on the index, and miss the winner on the reread
    real_create = studio.store.create_apply_job
    saved = []

    async def create_apply_job(key, job_id, source_job_id, **kwargs):
        try:
            return await real_create(key, job_id, source_job_id, **kwargs)
        except ApplyRaceLost:
            # The winner finishes its save before the request checks the export again.
            saved.append(await save_with(studio, winner))
            raise

    monkeypatch.setattr(studio.store, "create_apply_job", create_apply_job)
    response = await studio.http.post(studio.apply_url)
    assert left == [0] and len(saved) == 1
    assert response.status_code == 200
    assert response.json()["applied"] is True and response.json()["filename"] == saved[0]
    assert studio.enqueue.await_count == 0


async def move_session(studio) -> tuple[str, str]:
    """What a save commits first: the clip's new session, with the export and its save moved there."""
    new_filename = "edited.mp4"
    new_key = editor_key(studio.task_id, studio.clip_id, new_filename)
    assert await studio.store.clone_session(studio.key, new_key, studio.task_id, studio.clip_id, new_filename)
    assert await studio.store.migrate_jobs(studio.key, new_key) >= 1
    return new_key, new_filename


async def test_a_retry_after_the_session_moved_gets_the_save_in_progress(studio):
    winner = (await studio.http.post(studio.apply_url)).json()["id"]
    new_key, _ = await move_session(studio)

    again = await studio.http.post(studio.apply_url)
    assert again.status_code == 202
    assert again.json() == {"id": winner, "status": "queued", "progress": 0}
    assert await apply_jobs(studio.store, new_key) == [winner]
    assert await apply_jobs(studio.store, studio.key) == []
    assert studio.enqueue.await_count == 1


async def test_a_retry_after_the_session_moved_and_the_save_failed_saves_in_the_new_session(studio):
    winner = (await studio.http.post(studio.apply_url)).json()["id"]
    new_key, new_filename = await move_session(studio)
    assert await studio.store.fail_job(winner, "worker gone", expected="queued")

    again = await studio.http.post(studio.apply_url)
    assert again.status_code == 202 and again.json()["id"] != winner
    assert sorted(await apply_jobs(studio.store, new_key)) == sorted([winner, again.json()["id"]])
    assert await apply_jobs(studio.store, studio.key) == []
    # The worker is pointed at the session that holds the export now.
    assert studio.enqueue.await_args.args[3] == new_filename
    assert studio.enqueue.await_count == 2


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
async def test_a_retry_after_the_session_moved_that_loses_on_the_index_gets_the_winner(studio, monkeypatch):
    new_key, _ = await move_session(studio)
    winner = await insert_save(studio.store, new_key, studio.export, status="rendering", progress=20)
    left = blind_lookups(monkeypatch, 1)

    response = await studio.http.post(studio.apply_url)
    assert response.status_code == 202
    assert left == [0]
    assert response.json() == {"id": winner, "status": "rendering", "progress": 20}
    assert await apply_jobs(studio.store, new_key) == [winner]

"""Regression tests for Clip Studio save-to-clip, state safety, FX, and API fixes."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from src.api.routes import editor
from src.clip_editor import _caption_words_with_timings
from src.database import get_db
from src.edit_fx.contracts import EditStyle, FreezeCue
from src.editor_document import (
    BROLL_MIN_SECONDS,
    BRollClip,
    BRollFootage,
    DocFx,
    EditDocument,
    NeedsPlan,
    editor_dir,
    resolve_document_fx,
)
from src.editor_fx_render import _head_without_broll
from src.editor_state import editor_key
from src.services import editor_service


def _sample_doc(**overrides) -> dict:
    base = {
        "segments": [{"id": "s1", "start": 0.0, "end": 4.0}],
        "words": [
            {"id": "w1", "start": 0.2, "end": 1.0, "text": "Hello", "highlight": False},
            {"id": "w2", "start": 1.1, "end": 2.0, "text": "world", "highlight": False},
        ],
        "hookTitle": "Edited hook",
    }
    base.update(overrides)
    return EditDocument.model_validate(base).model_dump()


@pytest.fixture
async def api_client(tmp_path, monkeypatch, editor_store):
    task = {"id": "task-1", "user_id": "owner-1", "status": "completed"}
    clip = {
        "id": "clip-1",
        "task_id": "task-1",
        "filename": "clip.mp4",
        "file_path": str(tmp_path / "task-1" / "clips" / "clip.mp4"),
        "start_time": "00:00:10",
        "end_time": "00:00:14",
        "duration": 4.0,
        "text": "Hello world",
        "hook_title": "Old hook",
    }
    service = SimpleNamespace(
        task_repo=SimpleNamespace(get_task_by_id=AsyncMock(return_value=task)),
        clip_repo=SimpleNamespace(get_clip_by_id=AsyncMock(return_value=clip)),
        config=SimpleNamespace(temp_dir=str(tmp_path)),
    )
    monkeypatch.setattr(editor, "TaskService", lambda db: service)
    monkeypatch.setattr(
        "src.api.routes.tasks._get_user_id_from_headers",
        AsyncMock(return_value="owner-1"),
    )
    monkeypatch.setattr(editor.JobQueue, "enqueue_job", AsyncMock(return_value="job-1"))

    db = SimpleNamespace(close=AsyncMock())
    app = FastAPI()
    app.include_router(editor.router)
    app.dependency_overrides[get_db] = lambda: db

    directory = editor_dir(str(tmp_path), "task-1", "clip-1", "clip.mp4")
    directory.mkdir(parents=True, exist_ok=True)
    doc = _sample_doc()
    editor_store.put_ready("task-1", "clip-1", "clip.mp4", {"duration": 4.0}, doc)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http, service, clip, doc, directory, editor_store


async def test_apply_rendered_export_to_clip_updates_clip_and_clones_session(
    tmp_path, monkeypatch, editor_store
):
    task_id, clip_id = "task-1", "clip-1"
    old_filename = "clip.mp4"
    old_key = editor_key(task_id, clip_id, old_filename)
    old_dir = editor_dir(str(tmp_path), task_id, clip_id, old_filename)
    old_dir.mkdir(parents=True, exist_ok=True)
    (old_dir / "clean.mp4").write_bytes(b"clean-video")
    (old_dir / "thumbnails.jpg").write_bytes(b"thumbs")

    rendered = old_dir / "export-job123.mp4"
    rendered.write_bytes(b"rendered-mp4-bytes")

    original = _sample_doc(hookTitle="Original hook")
    edited = _sample_doc(hookTitle="New hook", segments=[{"id": "s1", "start": 0.0, "end": 3.0}])
    editor_store.put_ready(task_id, clip_id, old_filename, {"duration": 4.0}, original)
    saved_rev = await editor_store.save_draft(old_key, edited, 0)
    assert saved_rev == 1

    # Before applying, the clip is flagged as having unapplied edits.
    unapplied = await editor_store.unapplied_clip_ids(task_id, {clip_id: old_filename})
    assert clip_id in unapplied

    updated_calls: list[dict] = []

    class FakeClipRepo:
        async def get_clip_by_id(self, db, cid):
            return {
                "id": cid,
                "task_id": task_id,
                "filename": old_filename,
                "file_path": str(tmp_path / task_id / "clips" / old_filename),
                "start_time": "00:00",
                "duration": 4.0,
                "hook_title": "Original hook",
            }

        async def update_clip(self, db, cid, filename, file_path, start_time, end_time, duration, text, **kwargs):
            updated_calls.append(
                {
                    "clip_id": cid,
                    "filename": filename,
                    "file_path": file_path,
                    "start_time": start_time,
                    "end_time": end_time,
                    "duration": duration,
                    "text": text,
                    **kwargs,
                }
            )
            return {"id": cid, "filename": filename}

    class FakeTaskService:
        def __init__(self, db):
            self.clip_repo = FakeClipRepo()

        def _seconds_to_mmss(self, sec):
            m, s = divmod(int(round(sec)), 60)
            return f"{m:02d}:{s:02d}"

    class _Tx:
        async def __aenter__(self):
            return SimpleNamespace()

        async def __aexit__(self, *args):
            return False

    class _DbCtx:
        async def __aenter__(self):
            return SimpleNamespace(commit=AsyncMock())

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr("src.database.AsyncSessionLocal", lambda: _DbCtx())
    monkeypatch.setattr("src.services.task_service.TaskService", FakeTaskService)
    monkeypatch.setattr("src.repositories.edit_transaction.task_edit_transaction", lambda db, tid: _Tx())
    monkeypatch.setattr("src.config.get_config", lambda: SimpleNamespace(temp_dir=str(tmp_path)))
    monkeypatch.setattr("src.media.ffmpeg.ffprobe_duration", lambda path: 3.0)
    monkeypatch.setattr("src.clip_source_map.load_clip_output_offsets", lambda *a, **kw: None)
    published_files: list[str] = []
    published_dirs: list[str] = []

    class FakeStorage:
        enabled = False

        def persist_clip(self, path, tid):
            published_files.append((str(path), tid))
            return f"media/{tid}/{Path(path).name}"

        def publish_editor_media(self, path, names):
            published_dirs.append(str(path))

        def local_path(self, path, metadata_only=False):
            return path

    monkeypatch.setattr("src.media_storage.MediaStorage", FakeStorage)

    result = await editor_service.apply_rendered_export_to_clip(
        task_id,
        clip_id,
        old_filename,
        old_dir,
        rendered,
        EditDocument.model_validate(edited),
        applied_revision=1,
        storage=FakeStorage(),
    )

    new_filename = result["filename"]
    assert new_filename.startswith("edited_") and new_filename.endswith(".mp4")
    assert result["applied"] is True
    assert result["duration"] == pytest.approx(3.0)
    assert len(updated_calls) == 1
    assert updated_calls[0]["filename"] == new_filename
    assert updated_calls[0]["hook_title"] == "New hook"
    assert updated_calls[0]["text"] == "Hello world"
    assert updated_calls[0]["end_time"] == "00:03"

    # Cloned session exists under the new filename with appliedRevision == 1 and copied clean.mp4.
    new_key = editor_key(task_id, clip_id, new_filename)
    cloned = await editor_store.load(new_key)
    assert cloned is not None
    assert cloned["asset"]["appliedRevision"] == 1
    assert cloned["draft"]["revision"] == 1
    new_dir = editor_dir(str(tmp_path), task_id, clip_id, new_filename)
    assert (new_dir / "clean.mp4").read_bytes() == b"clean-video"
    assert published_files
    assert published_dirs

    # After applying, the clip is no longer flagged as having unapplied edits.
    assert await editor_store.unapplied_clip_ids(task_id, {clip_id: new_filename}) == set()


async def test_export_route_supports_apply_to_clip_and_apply_endpoint(api_client, monkeypatch):
    http, service, clip, doc, directory, store = api_client
    key = editor_key("task-1", "clip-1", "clip.mp4")

    resp = await http.post(
        "/tasks/task-1/clips/clip-1/editor/exports",
        json={"basis": "clip.mp4", "preset": "tiktok", "document": doc, "apply_to_clip": True},
    )
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    job_with_req = await store.job_with_request(key, job_id)
    assert job_with_req is not None
    assert job_with_req["request"]["apply_to_clip"] is True

    # Simulate completed export that wasn't applied yet, then apply via POST .../apply.
    (directory / "clean.mp4").write_bytes(b"clean")
    (directory / "thumbnails.jpg").write_bytes(b"thumbs")
    rendered = directory / f"export-{job_id}.mp4"
    rendered.write_bytes(b"mp4-data")
    started = await store.start_job(job_id)
    assert started is not None
    await store.finish_job(job_id, started["claim"], "completed", result={"applied": False})

    apply_mock = AsyncMock(
        return_value={"filename": "edited_abc.mp4", "duration": 4.0, "applied": True}
    )
    monkeypatch.setattr(editor_service, "apply_rendered_export_to_clip", apply_mock)

    apply_resp = await http.post(f"/tasks/task-1/clips/clip-1/editor/exports/{job_id}/apply")
    assert apply_resp.status_code == 200
    assert apply_resp.json()["filename"] == "edited_abc.mp4"
    assert apply_mock.await_count == 1

    # Second apply is idempotent and does not re-apply.
    second = await http.post(f"/tasks/task-1/clips/clip-1/editor/exports/{job_id}/apply")
    assert second.status_code == 200
    assert second.json()["filename"] == "edited_abc.mp4"
    assert apply_mock.await_count == 1


async def test_start_export_enforces_fx_hold_budget(api_client, monkeypatch):
    http, service, clip, doc, directory, store = api_client
    monkeypatch.setattr(editor, "_fx_flag", AsyncMock(return_value=True))
    # 4s clip has a 0.16s freeze budget; a 2.0s freeze exceeds it.
    over_budget = _sample_doc(
        fx=DocFx(
            cues=[FreezeCue(id="u1", start=1.0, end=1.0, hold=2.0, label="WAIT", origin="user")]
        ).model_dump(mode="json")
    )
    resp = await http.post(
        "/tasks/task-1/clips/clip-1/editor/exports",
        json={"basis": "clip.mp4", "preset": "tiktok", "document": over_budget},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "FX_HOLD_BUDGET"


async def test_fx_flag_uses_actor_user_id_not_task_owner(api_client, monkeypatch):
    http, service, clip, doc, directory, store = api_client
    # Team member editing another owner's task.
    task = {"id": "task-1", "user_id": "owner-1", "status": "completed"}
    monkeypatch.setattr(
        editor,
        "_require_task_access",
        AsyncMock(return_value=(SimpleNamespace(user_id="member-2"), task)),
    )
    seen_users: list[str] = []

    async def fake_flag(db, request, user_id):
        seen_users.append(user_id)
        return True

    monkeypatch.setattr(editor, "_fx_flag", fake_flag)
    fx_doc = _sample_doc(captions={"template": "highlighter_swipe"})
    resp = await http.post(
        "/tasks/task-1/clips/clip-1/editor/fx/resolve",
        json={"document": fx_doc, "style": EditStyle().model_dump(mode="json")},
    )
    assert resp.status_code == 200
    assert seen_users == ["member-2"]


async def test_ai_edit_status_refunds_stale_queued_job(api_client, monkeypatch):
    http, service, clip, doc, directory, store = api_client
    job_id = "a" * 32
    old_ts = int(time.time()) - editor.AI_EDIT_STALE_SECONDS - 60
    owner_payload = json.dumps({"owner": "task-1:clip-1", "queued_at": old_ts})

    class FakePool:
        async def get(self, key):
            if key == f"ai_edit:owner:{job_id}":
                return owner_payload
            return None

        async def set(self, *args, **kwargs):
            return True

    monkeypatch.setattr(editor.JobQueue, "get_pool", AsyncMock(return_value=FakePool()))
    refund = AsyncMock()
    monkeypatch.setattr(editor, "refund_ai_edit_usage", refund)
    monkeypatch.setattr(
        editor,
        "AIEditAllowanceService",
        lambda db: SimpleNamespace(summary=AsyncMock(return_value={"used": 0, "limit": 10, "allowed": True})),
    )

    resp = await http.get(f"/tasks/task-1/clips/clip-1/editor/ai/{job_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed"
    refund.assert_awaited_once_with(job_id)


def test_caption_words_with_timings_handles_empty_words():
    assert _caption_words_with_timings([], 0.0, 2.0) == []


def test_resolve_document_fx_style_only_preserves_unplanned_mood():
    doc = EditDocument.model_validate(
        {
            "segments": [{"id": "s1", "start": 0.0, "end": 4.0}],
            "words": [{"id": "w1", "start": 0.2, "end": 1.0, "text": "Hello", "highlight": False}],
            "captions": {"template": "highlighter_swipe"},
        }
    )
    resolved = resolve_document_fx(doc, EditStyle(intensity="off"), seed=1, layout_has_zoompan=False)
    assert resolved.fx is not None
    assert resolved.fx.mood is None
    # Turning on active intensity later must still request a plan instead of skipping with mood="hype".
    with pytest.raises(NeedsPlan):
        resolve_document_fx(resolved, EditStyle(intensity="bold"), seed=1, layout_has_zoompan=False)


def test_rebased_broll_drops_fade_out_when_shorter_than_min_seconds():
    clip = BRollClip(
        id="b1",
        start=0.0,
        end=0.20,
        offset=0.0,
        query="city",
        footage=BRollFootage(
            id=1,
            width=1080,
            height=1920,
            duration=5.0,
            fileUrl="https://videos.pexels.com/video-files/1/v.mp4",
            pageUrl="https://www.pexels.com/video/1/",
            thumbnail="https://images.pexels.com/t.jpg",
            credit="Author",
        ),
        fadeIn=True,
        fadeOut=True,
    )
    # Segment trims < 20ms from each end so both fades stay eligible while duration drops to 0.19s (< BROLL_MIN_SECONDS).
    doc = EditDocument.model_validate(
        {"segments": [{"id": "s1", "start": 0.005, "end": 0.195}], "broll": [clip.model_dump()]}
    )
    rebased = editor_service.rebased_broll(doc, 0.0)
    assert len(rebased) == 1
    assert rebased[0]["end"] - rebased[0]["start"] < BROLL_MIN_SECONDS
    assert rebased[0]["fadeIn"] is True
    assert rebased[0]["fadeOut"] is False


def test_combined_fx_sidecar_preserves_style_only_fx():
    doc = EditDocument.model_validate(
        {
            "segments": [{"id": "s1", "start": 0.0, "end": 4.0}],
            "captions": {"template": "kinetic_impact"},
            "fx": None,
        }
    )
    outcome = SimpleNamespace(level="full")
    sidecar = editor_service.combined_fx_sidecar(doc, [], outcome)
    assert sidecar is not None
    assert sidecar["fx_level"] == "full"
    assert sidecar["plan"] is not None


def test_head_without_broll_strips_broll_inputs_for_analysis():
    doc = EditDocument.model_validate({"segments": [{"id": "s1", "start": 0.0, "end": 4.0}]})
    head, label = _head_without_broll(
        doc,
        [("s1", 0.0, 4.0)],
        out_w=1080,
        out_h=1920,
        source_w=1080,
        source_h=1920,
    )
    assert "[1:v]" not in head
    assert "[0:v]" in head
    assert label == "[fxs_head]"


async def test_store_create_job_rejects_non_ready_and_stale_reap_guards(editor_store):
    key = editor_key("task-1", "clip-1", "clip.mp4")
    await editor_store.claim_prepare(key, "task-1", "clip-1", "clip.mp4", "prep-1")
    created = await editor_store.create_job(key, "job-1", "export", {"preset": "tiktok"})
    assert created is False

    # A fresh preparing job must NOT be killed by fail_prepare with only_stale=True and min_idle_seconds=60.
    await editor_store.fail_prepare(
        key,
        "task-1",
        "clip-1",
        "clip.mp4",
        "stale",
        only_stale=True,
        expected_job="prep-1",
        min_idle_seconds=60,
    )
    state = await editor_store.load(key)
    assert state is not None
    assert state["asset"]["status"] == "preparing"

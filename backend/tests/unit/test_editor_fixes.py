"""Regression tests for Clip Studio save-to-clip, state safety, FX, and API fixes."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from src.api.routes import editor
from src.clip_editor import _caption_words_with_timings
from src.clip_source_map import load_clip_source_ranges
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
from src.media_storage import STORAGE_ERRORS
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
        clip_repo=SimpleNamespace(get_clip_by_id=AsyncMock(side_effect=lambda db, cid: dict(clip))),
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
    editor_store.put_ready(
        "task-1",
        "clip-1",
        "clip.mp4",
        {"duration": 4.0, "sourceRanges": [[10.0, 14.0]], "sourceOffsets": [0.0]},
        doc,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http, service, clip, doc, directory, editor_store, tmp_path


def _install_fake_apply_runtime(tmp_path, monkeypatch, clip_state, updated_calls, published_files, copied_media):
    class FakeClipRepo:
        async def get_clip_by_id(self, db, cid):
            return dict(clip_state)

        async def update_clip(self, db, cid, filename, file_path, start_time, end_time, duration, text, **kwargs):
            clip_state["filename"] = filename
            clip_state["file_path"] = file_path
            clip_state["duration"] = duration
            clip_state["text"] = text
            clip_state["hook_title"] = kwargs.get("hook_title")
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
            return dict(clip_state)

    class FakeTaskService:
        def __init__(self, db):
            self.clip_repo = FakeClipRepo()

        def _seconds_to_mmss(self, sec):
            m, s = divmod(int(round(sec)), 60)
            return f"{m:02d}:{s:02d}"

        def _get_clip_source_ranges(self, clip):
            return [(10.0, 14.0)]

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

    class FakeStorage:
        enabled = False
        bucket = ""

        def persist_clip(self, path, tid):
            published_files.append((str(path), tid))
            return str(path)

        def copy_editor_media(self, old_dir, new_dir, *, extra_names=()):
            import shutil

            Path(new_dir).mkdir(parents=True, exist_ok=True)
            for name in ("clean.mp4", "layout.mp4", "thumbnails.jpg", "matte.mp4", *extra_names):
                src = Path(old_dir) / name
                if src.is_file():
                    shutil.copy2(src, Path(new_dir) / name)
            copied_media.append((str(old_dir), str(new_dir), tuple(extra_names)))

        def local_path(self, path, metadata_only=False):
            return Path(path)

    monkeypatch.setattr("src.database.AsyncSessionLocal", lambda: _DbCtx())
    monkeypatch.setattr("src.services.task_service.TaskService", FakeTaskService)
    monkeypatch.setattr("src.repositories.edit_transaction.task_edit_transaction", lambda db, tid: _Tx())
    monkeypatch.setattr("src.config.get_config", lambda: SimpleNamespace(temp_dir=str(tmp_path), anthropic_api_key=""))
    monkeypatch.setattr("src.media.ffmpeg.ffprobe_duration", lambda path: 3.0)
    monkeypatch.setattr("src.clip_source_map.load_clip_output_offsets", lambda *a, **kw: None)
    monkeypatch.setattr("src.media_storage.MediaStorage", FakeStorage)
    return FakeStorage()


async def test_save_clip_end_to_end_poll_download_concurrent_patch_and_second_save(api_client, monkeypatch):
    """Un-mocked C1 + H1 + H2 verification: after filename flips, job status/file/jobs work,
    concurrent PATCH with old basis succeeds and returns new basis, and a 2nd save slices S0 ranges."""
    http, service, clip, doc, directory, store, tmp_path = api_client
    old_filename = clip["filename"]
    old_key = editor_key("task-1", "clip-1", old_filename)
    (directory / "clean.mp4").write_bytes(b"clean-video")
    (directory / "thumbnails.jpg").write_bytes(b"thumbs")

    edited_v1 = _sample_doc(hookTitle="First save", segments=[{"id": "s1", "start": 1.0, "end": 4.0}])
    rev1 = await store.save_draft(old_key, edited_v1, 0)
    assert rev1 == 1
    assert "clip-1" in await store.unapplied_clip_ids("task-1", {"clip-1": old_filename})

    # Queue apply-to-clip export via HTTP route.
    start_resp = await http.post(
        "/tasks/task-1/clips/clip-1/editor/exports",
        json={"basis": old_filename, "preset": "tiktok", "document": edited_v1, "apply_to_clip": True},
    )
    assert start_resp.status_code == 202
    job_id = start_resp.json()["id"]

    # Simulate worker finishing render and applying to clip (flipping clip["filename"]!).
    started = await store.start_job(job_id)
    assert started is not None
    rendered = directory / f"export-{job_id}.mp4"
    rendered.write_bytes(b"rendered-v1-mp4")

    updated_calls: list[dict] = []
    published_files: list = []
    copied_media: list = []
    fake_storage = _install_fake_apply_runtime(
        tmp_path, monkeypatch, clip, updated_calls, published_files, copied_media
    )

    applied_v1 = await editor_service.apply_rendered_export_to_clip(
        "task-1",
        "clip-1",
        old_filename,
        directory,
        rendered,
        EditDocument.model_validate(edited_v1),
        job_id=job_id,
        applied_revision=rev1,
        storage=fake_storage,
    )
    await store.finish_job(job_id, started["claim"], "completed", result=applied_v1)

    new_filename_v1 = applied_v1["filename"]
    assert clip["filename"] == new_filename_v1
    assert applied_v1["applied_revision"] == 1
    assert published_files
    assert copied_media[0][2] == (f"export-{job_id}.mp4",)

    # C1: Polling status, downloading export file, and listing state.jobs MUST work after filename changed!
    status_resp = await http.get(f"/tasks/task-1/clips/clip-1/editor/exports/{job_id}")
    assert status_resp.status_code == 200
    status_body = status_resp.json()
    assert status_body["status"] == "completed"
    assert status_body["applied"] is True
    assert status_body["filename"] == new_filename_v1
    assert status_body["applied_revision"] == 1

    file_resp = await http.get(f"/tasks/task-1/clips/clip-1/editor/exports/{job_id}/file")
    assert file_resp.status_code == 200
    assert file_resp.content == b"rendered-v1-mp4"

    editor_resp = await http.get("/tasks/task-1/clips/clip-1/editor")
    assert editor_resp.status_code == 200
    assert any(j["id"] == job_id and j["applied"] is True for j in editor_resp.json()["jobs"])

    # Unapplied warning is cleared after save!
    assert await store.unapplied_clip_ids("task-1", {"clip-1": new_filename_v1}) == set()

    # H2: Concurrent autosave still carrying old_filename as basis MUST succeed and return the new basis!
    edited_v2 = _sample_doc(hookTitle="Second save", segments=[{"id": "s1", "start": 0.5, "end": 2.5}])
    patch_resp = await http.patch(
        "/tasks/task-1/clips/clip-1/editor",
        json={"basis": old_filename, "revision": 1, "document": edited_v2},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["revision"] == 2
    assert patch_resp.json()["basis"] == new_filename_v1
    assert "clip-1" in await store.unapplied_clip_ids("task-1", {"clip-1": new_filename_v1})

    # H1: A second save slices from the immutable S0 sourceRanges [10.0, 14.0] -> [10.5, 12.5],
    # NOT from the first save's edited clip ranges [11.0, 14.0]!
    dir_v1 = editor_dir(str(tmp_path), "task-1", "clip-1", new_filename_v1)
    rendered_v2 = dir_v1 / "export-job2.mp4"
    rendered_v2.write_bytes(b"rendered-v2-mp4")
    applied_v2 = await editor_service.apply_rendered_export_to_clip(
        "task-1",
        "clip-1",
        new_filename_v1,
        dir_v1,
        rendered_v2,
        EditDocument.model_validate(edited_v2),
        job_id="job2",
        applied_revision=2,
        storage=fake_storage,
    )
    saved_v2_path = Path(tmp_path) / "clips" / applied_v2["filename"]
    ranges_v2 = load_clip_source_ranges(saved_v2_path)
    assert ranges_v2 == [(10.5, 12.5)]


async def test_apply_export_queues_worker_job_and_is_idempotent(api_client, monkeypatch):
    """M2: POST .../exports/{id}/apply queues apply_editor_export (202), excludes apply jobs from state.jobs,
    runs apply_editor_export cleanly, and returns 200 idempotently on repeat calls under the new filename."""
    http, service, clip, doc, directory, store, tmp_path = api_client
    (directory / "clean.mp4").write_bytes(b"clean")
    (directory / "thumbnails.jpg").write_bytes(b"thumbs")

    resp = await http.post(
        "/tasks/task-1/clips/clip-1/editor/exports",
        json={"basis": "clip.mp4", "preset": "tiktok", "document": doc, "apply_to_clip": False},
    )
    assert resp.status_code == 202
    job_id = resp.json()["id"]

    # Complete the export with fx_outcome + draft_revision stored in result.
    started = await store.start_job(job_id)
    assert started is not None
    (directory / f"export-{job_id}.mp4").write_bytes(b"mp4-data")
    await store.finish_job(
        job_id,
        started["claim"],
        "completed",
        result={"draft_revision": 0, "fx_outcome": {"level": "full", "applied_warp": []}},
    )

    apply_resp = await http.post(f"/tasks/task-1/clips/clip-1/editor/exports/{job_id}/apply")
    assert apply_resp.status_code == 202
    apply_job_id = apply_resp.json()["id"]

    # Apply job is hidden from GET .../editor state.jobs (no bogus Download row).
    state_resp = await http.get("/tasks/task-1/clips/clip-1/editor")
    assert all(j["id"] != apply_job_id for j in state_resp.json()["jobs"])

    # Run the apply worker job end-to-end.
    updated_calls: list[dict] = []
    published_files: list = []
    copied_media: list = []
    _install_fake_apply_runtime(tmp_path, monkeypatch, clip, updated_calls, published_files, copied_media)
    await editor_service.apply_editor_export({}, "task-1", "clip-1", "clip.mp4", job_id, apply_job_id)

    poll_apply = await http.get(f"/tasks/task-1/clips/clip-1/editor/exports/{apply_job_id}")
    assert poll_apply.status_code == 200
    assert poll_apply.json()["status"] == "completed"
    new_filename = poll_apply.json()["filename"]
    assert clip["filename"] == new_filename

    # Repeat POST .../apply on the migrated source job returns 200 immediately without re-queuing.
    second = await http.post(f"/tasks/task-1/clips/clip-1/editor/exports/{job_id}/apply")
    assert second.status_code == 200
    assert second.json()["applied"] is True
    assert second.json()["filename"] == new_filename


async def test_apply_aborts_on_storage_error_for_legacy_source_ranges(tmp_path, monkeypatch, editor_store):
    """H1: A storage error reading legacy source ranges must abort apply rather than commit empty ranges."""
    task_id, clip_id, filename = "task-1", "clip-1", "clip.mp4"
    old_dir = editor_dir(str(tmp_path), task_id, clip_id, filename)
    old_dir.mkdir(parents=True, exist_ok=True)
    rendered = old_dir / "export-j1.mp4"
    rendered.write_bytes(b"mp4")
    doc = _sample_doc()
    # Legacy session has no sourceRanges in asset.
    editor_store.put_ready(task_id, clip_id, filename, {"duration": 4.0}, doc)

    clip_state = {
        "id": clip_id,
        "task_id": task_id,
        "filename": filename,
        "file_path": "s3://bucket/clips/clip.mp4",
    }
    _install_fake_apply_runtime(tmp_path, monkeypatch, clip_state, [], [], [])

    class FailingStorage:
        enabled = False
        bucket = ""

        def local_path(self, path, metadata_only=False):
            raise STORAGE_ERRORS[0]("bucket offline")

    with pytest.raises(STORAGE_ERRORS):
        await editor_service.apply_rendered_export_to_clip(
            task_id,
            clip_id,
            filename,
            old_dir,
            rendered,
            EditDocument.model_validate(doc),
            storage=FailingStorage(),
        )


async def test_start_export_enforces_fx_hold_budget(api_client, monkeypatch):
    http, service, clip, doc, directory, store, _ = api_client
    monkeypatch.setattr(editor, "_fx_flag", AsyncMock(return_value=True))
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
    http, service, clip, doc, directory, store, _ = api_client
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


async def test_ai_edit_status_atomic_stale_refund_and_no_double_refund(api_client, monkeypatch):
    http, service, clip, doc, directory, store, _ = api_client
    job_id = "a" * 32
    old_ts = int(time.time()) - editor.AI_EDIT_STALE_SECONDS - 60
    owner_payload = json.dumps({"owner": "task-1:clip-1", "queued_at": old_ts})
    kv: dict[str, str] = {f"ai_edit:owner:{job_id}": owner_payload}

    class FakePool:
        async def get(self, key):
            return kv.get(key)

        async def set(self, key, value, ex=None, nx=False):
            if nx and key in kv:
                return False
            kv[key] = value
            return True

    monkeypatch.setattr(editor.JobQueue, "get_pool", AsyncMock(return_value=FakePool()))
    refund = AsyncMock()
    monkeypatch.setattr(editor, "refund_ai_edit_usage", refund)
    monkeypatch.setattr(
        editor,
        "AIEditAllowanceService",
        lambda db: SimpleNamespace(summary=AsyncMock(return_value={"used": 0, "limit": 10, "allowed": True})),
    )

    # First poll claims terminal lock atomically and refunds once.
    resp = await http.get(f"/tasks/task-1/clips/clip-1/editor/ai/{job_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "failed"
    refund.assert_awaited_once_with(job_id)

    # Second poll sees already-stored failed result and never refunds again.
    resp2 = await http.get(f"/tasks/task-1/clips/clip-1/editor/ai/{job_id}")
    assert resp2.status_code == 200
    assert resp2.json()["status"] == "failed"
    assert refund.await_count == 1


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
    doc = EditDocument.model_validate(
        {"segments": [{"id": "s1", "start": 0.005, "end": 0.195}], "broll": [clip.model_dump()]}
    )
    rebased = editor_service.rebased_broll(doc, 0.0)
    assert len(rebased) == 1
    assert rebased[0]["end"] - rebased[0]["start"] < BROLL_MIN_SECONDS
    assert rebased[0]["fadeIn"] is True
    assert rebased[0]["fadeOut"] is False


def test_a_studio_render_leaves_the_animated_graphics_behind():
    doc = EditDocument.model_validate({
        "segments": [{"id": "s1", "start": 0.0, "end": 4.0}],
        "fx": {"style": {"intensity": "bold", "graphics": True}},
    })
    assert doc.fx.style.graphics
    sidecar = editor_service.combined_fx_sidecar(doc, [], SimpleNamespace(level="full"))
    assert not sidecar["style"].get("graphics") and not sidecar["plan"]["style"].get("graphics")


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


async def test_unapplied_clip_ids_flags_restore_to_original_after_apply(editor_store):
    """Low #1: restoring original draft after an earlier apply must still warn until re-saved."""
    key = editor_key("task-1", "clip-1", "edited_1.mp4")
    original = _sample_doc(hookTitle="Original")
    edited = _sample_doc(hookTitle="Edited")
    editor_store.put_ready("task-1", "clip-1", "edited_1.mp4", {"duration": 4.0, "appliedRevision": 1}, original)
    await editor_store.save_draft(key, edited, 0)
    assert await editor_store.unapplied_clip_ids("task-1", {"clip-1": "edited_1.mp4"}) == set()
    # Now user restores original (rev 2 != appliedRevision 1): still unapplied!
    await editor_store.save_draft(key, original, 1)
    assert await editor_store.unapplied_clip_ids("task-1", {"clip-1": "edited_1.mp4"}) == {"clip-1"}


async def test_prepare_editor_partial_download_stores_original_source_ranges(tmp_path, monkeypatch, editor_store):
    """H1 regression: prepare_editor on a partial YouTube download must record original-video
    sourceRanges (not local_ranges), so Save clip writes original-video source_map ranges."""
    task = {
        "id": "task-partial",
        "user_id": "owner-1",
        "source_url": "https://youtube.com/watch?v=abc123",
        "source_type": "youtube",
        "processing_mode": "standard",
        "source_duration_seconds": 3600.0,
    }
    clip_path = tmp_path / "clips" / "clip_partial.mp4"
    clip_path.parent.mkdir(parents=True, exist_ok=True)
    clip_path.write_bytes(b"clip")
    clip = {
        "id": "clip-partial",
        "task_id": "task-partial",
        "filename": "clip_partial.mp4",
        "file_path": str(clip_path),
        "start_time": "20:03",
        "end_time": "20:18",
        "duration": 15.0,
        "text": "Hello world",
    }
    original_ranges = [(1203.0, 1218.0)]
    local_ranges = [(3.0, 18.0)]  # Partial proxy download starts at 1200s!
    partial_source = tmp_path / "partial_source.mp4"
    partial_source.write_bytes(b"source")

    class FakeTaskService:
        def __init__(self, db):
            self.config = SimpleNamespace(default_processing_mode="standard", temp_dir=str(tmp_path))
            self.task_repo = SimpleNamespace(get_task_by_id=AsyncMock(return_value=task))
            self.clip_repo = SimpleNamespace(get_clip_by_id=AsyncMock(return_value=clip))
            self.cache_repo = SimpleNamespace(get_cache=AsyncMock(return_value=None))

        def _get_clip_source_ranges(self, c):
            return list(original_ranges)

        async def _media_limits(self, user_id, team_id=None):
            return "1080p", 1080

        def _build_cache_key(self, *a):
            return "cache-key"

        async def _load_task_source_settings(self, tid):
            return {"output_format": "original"}

        def _cleanup_source_video(self, *a):
            pass

    class _DbCtx:
        async def __aenter__(self):
            return SimpleNamespace(close=AsyncMock())

        async def __aexit__(self, *args):
            return False

    class FakeStorage:
        enabled = False
        bucket = ""

        def local_path(self, path, metadata_only=False):
            return Path(path)

        def publish_editor_media(self, directory):
            pass

        def save_source_metadata(self, source):
            pass

    def fake_create_clip(src, start, end, out, **kw):
        Path(out).write_bytes(b"clean")
        return True

    monkeypatch.setattr("src.database.AsyncSessionLocal", lambda: _DbCtx())
    monkeypatch.setattr("src.services.task_service.TaskService", FakeTaskService)
    monkeypatch.setattr("src.config.get_config", lambda: SimpleNamespace(temp_dir=str(tmp_path)))
    monkeypatch.setattr(editor_service, "MediaStorage", FakeStorage)
    monkeypatch.setattr(
        editor_service,
        "_editor_source",
        AsyncMock(return_value=(partial_source, None, local_ranges)),
    )
    monkeypatch.setattr("src.video_utils.create_optimized_clip", fake_create_clip)
    monkeypatch.setattr(
        editor_service,
        "make_assets",
        lambda d: {"status": "ready", "duration": 15.0, "width": 1080, "height": 1920, "fps": 30.0},
    )
    # A later run on the same recording changed the shared timings.
    from src.youtube_source import build_time_map, save_time_map

    save_time_map(partial_source, build_time_map([(1200.0, 1220.0)]))
    shared = {"transcription_profile": {"language": "de"}, "words": [{"text": "Hallo"}]}
    saved = {"transcription_profile": {"language": "en"}, "words": [
        {"text": "Hello", "start": 1204000, "end": 1204500},
        {"text": "world", "start": 1205000, "end": 1205500},
    ]}
    monkeypatch.setattr("src.video_utils.load_cached_transcript_data", lambda s: shared)
    monkeypatch.setattr(editor_service, "range_transcript", AsyncMock(return_value=saved))
    from src.video_utils import get_words_for_keep_ranges

    read_words = Mock(wraps=get_words_for_keep_ranges)
    monkeypatch.setattr("src.video_utils.get_words_for_keep_ranges", read_words)
    monkeypatch.setattr("src.clip_source_map.load_clip_caption_settings", lambda p: {})
    monkeypatch.setattr("src.clip_source_map.load_clip_broll", lambda p: None)
    monkeypatch.setattr("src.clip_source_map.load_clip_edit_fx", lambda p: None)

    await editor_service.prepare_editor({}, "task-partial", "clip-partial", "clip_partial.mp4")

    selected = read_words.call_args.args[0]
    assert selected["words"][0]["text"] == "Hello"
    assert selected["words"][0]["start"] == 4000
    key = editor_key("task-partial", "clip-partial", "clip_partial.mp4")
    state = await editor_store.load(key)
    assert state is not None
    assert state["asset"]["status"] == "ready"
    # Must store original-video coordinates (1203..1218), NOT partial-file local_ranges (3..18)!
    assert state["asset"]["sourceRanges"] == [[1203.0, 1218.0]]

    # Saving a trimmed segment [2.0, 10.0] of the clip must map to [1205.0, 1213.0] in the original video.
    edited = _sample_doc(segments=[{"id": "s1", "start": 2.0, "end": 10.0}])
    directory = editor_dir(str(tmp_path), "task-partial", "clip-partial", "clip_partial.mp4")
    rendered = directory / "export-partial.mp4"
    rendered.write_bytes(b"rendered-partial")

    updated_calls: list[dict] = []
    published_files: list = []
    copied_media: list = []
    fake_apply_storage = _install_fake_apply_runtime(
        tmp_path, monkeypatch, clip, updated_calls, published_files, copied_media
    )
    applied = await editor_service.apply_rendered_export_to_clip(
        "task-partial",
        "clip-partial",
        "clip_partial.mp4",
        directory,
        rendered,
        EditDocument.model_validate(edited),
        applied_revision=1,
        storage=fake_apply_storage,
    )
    saved_ranges = load_clip_source_ranges(Path(updated_calls[-1]["file_path"]))
    assert saved_ranges == [(1205.0, 1213.0)]
    assert applied["filename"] == clip["filename"]


async def test_concurrent_export_persists_to_migrated_session_prefix(api_client, monkeypatch):
    """M-a: if a Save clip migrates the session while another export is rendering,
    the concurrent export persists its file under the new session directory so /file succeeds."""
    http, service, clip, doc, directory, store, tmp_path = api_client
    old_filename = clip["filename"]
    old_key = editor_key("task-1", "clip-1", old_filename)
    (directory / "clean.mp4").write_bytes(b"clean")

    # Queue an independent download export (apply_to_clip=False).
    job_id = "c" * 32
    created = await store.create_job(
        old_key,
        job_id,
        "export",
        {"preset": "tiktok", "document": doc, "apply_to_clip": False, "draft_revision": 0},
    )
    assert created

    new_filename = "edited_migrated.mp4"
    new_key = editor_key("task-1", "clip-1", new_filename)
    persisted_dirs: list[Path] = []

    class FakeStorage:
        enabled = False
        bucket = ""

        def persist_editor_export(self, d, jid):
            persisted_dirs.append(Path(d))

    class FakeTaskService:
        def __init__(self, db):
            self.clip_repo = SimpleNamespace(get_clip_by_id=AsyncMock(return_value=dict(clip)))

    class _DbCtx:
        async def __aenter__(self):
            return SimpleNamespace(commit=AsyncMock())

        async def __aexit__(self, *args):
            return False

    def fake_render(d, jid, document, preset, broll, **kw):
        (Path(d) / f"export-{jid}.mp4").write_bytes(b"concurrent-mp4")
        # Simulate another Save clip committing and migrating the session mid-render!
        store.sessions[new_key] = {**store.sessions[old_key], "filename": new_filename}
        store.jobs_by_id[jid]["session_id"] = new_key
        clip["filename"] = new_filename
        return None

    monkeypatch.setattr("src.database.AsyncSessionLocal", lambda: _DbCtx())
    monkeypatch.setattr("src.services.task_service.TaskService", FakeTaskService)
    monkeypatch.setattr("src.config.get_config", lambda: SimpleNamespace(temp_dir=str(tmp_path)))
    monkeypatch.setattr(editor_service, "MediaStorage", FakeStorage)
    monkeypatch.setattr(editor_service, "restore_session_media", AsyncMock())
    monkeypatch.setattr(editor_service, "document_footage", AsyncMock(return_value={}))
    monkeypatch.setattr(editor_service, "render_document", fake_render)
    monkeypatch.setattr(editor_service, "cap_export_for_plan", AsyncMock())

    await editor_service.export_editor({}, "task-1", "clip-1", old_filename, job_id)

    new_dir = editor_dir(str(tmp_path), "task-1", "clip-1", new_filename)
    assert persisted_dirs == [new_dir]
    assert (new_dir / f"export-{job_id}.mp4").read_bytes() == b"concurrent-mp4"

    file_resp = await http.get(f"/tasks/task-1/clips/clip-1/editor/exports/{job_id}/file")
    assert file_resp.status_code == 200
    assert file_resp.content == b"concurrent-mp4"


async def test_duplicate_apply_job_succeeds_idempotently_after_migration(api_client, monkeypatch):
    """M-b: a second apply_editor_export for an already-applied export finds the migrated
    source job by (task_id, clip_id, job_id) and completes idempotently instead of failing."""
    http, service, clip, doc, directory, store, tmp_path = api_client
    old_filename = clip["filename"]
    old_key = editor_key("task-1", "clip-1", old_filename)
    (directory / "clean.mp4").write_bytes(b"clean")

    # Source export completed under old_key.
    await store.create_job(
        old_key,
        "src-exp-1",
        "export",
        {"preset": "tiktok", "document": doc, "apply_to_clip": False, "draft_revision": 0},
    )
    started = await store.start_job("src-exp-1")
    assert started is not None
    (directory / "export-src-exp-1.mp4").write_bytes(b"exported-video")
    await store.finish_job("src-exp-1", started["claim"], "completed", result={"draft_revision": 0})

    # Two apply jobs queued before either runs (double-click / race).
    assert await store.create_job(old_key, "apply-job-1", "apply", {"source_job_id": "src-exp-1"})
    assert await store.create_job(old_key, "apply-job-2", "apply", {"source_job_id": "src-exp-1"})

    updated_calls: list[dict] = []
    published_files: list = []
    copied_media: list = []
    _install_fake_apply_runtime(tmp_path, monkeypatch, clip, updated_calls, published_files, copied_media)

    await editor_service.apply_editor_export({}, "task-1", "clip-1", old_filename, "src-exp-1", "apply-job-1")
    first_filename = clip["filename"]
    assert first_filename != old_filename
    assert len(updated_calls) == 1

    # Second apply job runs after src-exp-1 was already migrated and marked applied.
    await editor_service.apply_editor_export({}, "task-1", "clip-1", old_filename, "src-exp-1", "apply-job-2")
    assert len(updated_calls) == 1  # Did not re-apply!

    new_key = editor_key("task-1", "clip-1", first_filename)
    job2 = await store.job(new_key, "apply-job-2")
    assert job2 is not None
    assert job2["status"] == "completed"
    assert job2["applied"] is True
    assert job2["filename"] == first_filename

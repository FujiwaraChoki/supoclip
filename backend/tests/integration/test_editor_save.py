"""End-to-end save checks with local media, an isolated DB and inline queue delivery."""

import asyncio
from pathlib import Path
import subprocess
from unittest.mock import AsyncMock, Mock

import pytest

from src.clip_source_map import load_clip_source_ranges, save_clip_source_ranges
from src.config import get_config
from src.editor_document import EditDocument, editor_dir
from src.editor_state import get_store
from src.repositories.clip_repository import ClipRepository
from src.services.editor_service import export_editor
from tests.fixtures.factories import create_source, create_task, create_user


@pytest.fixture
async def prepared_video(client, db_session, auth_headers, tmp_path, monkeypatch):
    get_config().temp_dir = str(tmp_path)
    user = await create_user(db_session, user_id="user-1")
    source = await create_source(db_session, source_type="youtube", url="https://example.com/video")
    task = await create_task(db_session, user_id=user["id"], source_id=source["id"])
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"previous video")
    save_clip_source_ranges(path, [(10, 11), (20, 22)], [0, 1])
    clip_id = await ClipRepository.create_clip(
        db_session, task["id"], path.name, str(path), "00:10", "00:22", 3,
        "one two three", 1, "test", 1,
    )
    await db_session.commit()
    directory = editor_dir(str(tmp_path), task["id"], clip_id, path.name)
    directory.mkdir(parents=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
        "testsrc2=size=320x180:rate=25:duration=3", "-c:v", "libx264", str(directory / "clean.mp4"),
    ], check=True)
    document = EditDocument.model_validate({
        "segments": [{"id": "original", "start": 0, "end": 3}],
        "captions": {"enabled": False}, "framing": {"aspect": "original"},
        "words": [
            {"id": word, "text": word, "start": index, "end": index + 0.8}
            for index, word in enumerate(["one", "two", "three"])
        ],
    }).model_dump()
    await get_store().finish_prepare(directory.name, task["id"], clip_id, path.name, {
        "duration": 3, "width": 320, "height": 180, "hasAudio": False, "status": "ready",
    }, document)
    queue = AsyncMock(return_value="job")
    monkeypatch.setattr("src.api.routes.editor.JobQueue.enqueue_job", queue)
    monkeypatch.setattr("src.services.editor_service._editor_source", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr("src.services.task_service.TaskService._load_task_source_settings", AsyncMock(return_value={}))
    endpoint = f"/tasks/{task['id']}/clips/{clip_id}/editor"
    document.update(segments=[{"id": "second", "start": 1, "end": 2}], hookTitle="New title")
    response = await client.patch(endpoint, headers=auth_headers, json={
        "basis": path.name, "revision": 0, "document": document,
    })
    assert response.status_code == 200, response.text
    return endpoint, task["id"], clip_id, queue


async def test_save_replaces_every_download_and_keeps_editable_source(
    prepared_video, client, auth_headers, db_session, monkeypatch,
):
    capture = Mock()
    monkeypatch.setattr("src.services.editor_save.capture_event", capture)
    endpoint, task, clip_id, queue = prepared_video
    payload = {"basis": "clip.mp4", "revision": 1}
    video = endpoint.removesuffix("/editor") + "/file"
    before = (await client.get(f"/tasks/{task}/clips", headers=auth_headers)).json()["clips"][0]
    assert before["editor_status"] == "draft"
    responses = await asyncio.gather(*[
        client.post(endpoint + "/save", headers=auth_headers, json=payload) for _ in range(3)
    ])
    assert all(r.status_code == 202 for r in responses)
    job = responses[0].json()
    assert all(r.json()["id"] == job["id"] for r in responses)
    queue.assert_awaited_once()
    saving = (await client.get(f"/tasks/{task}/clips", headers=auth_headers)).json()["clips"][0]
    assert saving["editor_status"] == "saving" and saving["media_version"] == before["media_version"]
    assert (await client.get(video, headers=auth_headers)).content == b"previous video"
    assert (await client.get(endpoint, headers=auth_headers)).json()["videoSave"]["status"] == "queued"
    await export_editor({}, task, clip_id, "clip.mp4", job["id"], save_video=True)
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["videoSave"]["status"] == "completed", state
    assert state["appliedRevision"] == 1 and not state["jobs"]
    assert state["original"]["segments"][0]["end"] == 3
    assert state["draft"]["document"]["segments"][0]["start"] == 1
    assert "sourceTimeline" not in state
    result = (await client.get(f"/tasks/{task}/clips", headers=auth_headers)).json()["clips"][0]
    assert result["id"] == clip_id and result["filename"] == "clip.mp4"
    assert result["media_version"] != before["media_version"]
    assert result["editor_status"] == "edited"
    assert result["text"] == "two" and result["hook_title"] == "New title"
    assert result["duration"] == pytest.approx(1, abs=0.06)
    saved = await ClipRepository.get_clip_by_id(db_session, clip_id)
    path = Path(saved["file_path"])
    from src.clip_source_map import load_clip_caption_settings
    from src.services.editor_service import initial_caption_style
    settings = load_clip_caption_settings(path)
    size = state["draft"]["document"]["captions"]["size"]
    assert settings["font_size"] == round(size * 560 / 1080)
    assert initial_caption_style({}, settings, True, 1080, 1920)["size"] == size
    assert load_clip_source_ranges(path) == [(20, 21)]
    assert (await client.get(video + "?download=true", headers=auth_headers)).content == path.read_bytes()
    assert (await client.get(video, headers=auth_headers)).content == path.read_bytes()
    assert (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()["status"] == "completed"
    queue.assert_awaited_once()
    capture.assert_called_once_with("editor_save_succeeded", "user-1")
    await db_session.rollback()

    # Restore the original from the same editing session. The sidecar on
    # the one-second saved video cannot supply the missing two seconds.
    response = await client.patch(endpoint, headers=auth_headers, json={**payload, "document": state["original"]})
    assert response.json()["revision"] == 2
    assert (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).status_code == 409
    job = (await client.post(endpoint + "/save", headers=auth_headers, json={**payload, "revision": 2})).json()
    await export_editor({}, task, clip_id, "clip.mp4", job["id"], save_video=True)
    restored = await ClipRepository.get_clip_by_id(db_session, clip_id)
    assert restored["duration"] == pytest.approx(3, abs=0.06)
    assert restored["text"] == "one two three"
    assert load_clip_source_ranges(Path(restored["file_path"])) == [(10, 11), (20, 22)]
    assert queue.await_count == 2
    listing = (await client.get(endpoint + "/versions", headers=auth_headers)).json()
    assert [(v["revision"], v["current"]) for v in listing["versions"]] == [(2, True), (1, False)]
    assert "document" not in listing["versions"][0]
    assert listing["versions"][0]["summary"]["opening"] == "one two three"
    assert listing["versions"][1]["summary"] == {
        "duration": pytest.approx(1, abs=0.06), "opening": "two", "aspect": "original", "wordsPerLine": 0,
    }
    version = (await client.get(endpoint + "/versions/1", headers=auth_headers)).json()
    assert version["basis"] == payload["basis"]
    assert version["document"]["hookTitle"] == "New title"
    assert (await client.get(endpoint + "/versions/999", headers=auth_headers)).status_code == 404
    # Trying an old edit is private until another explicit save.
    draft = await client.patch(endpoint, headers=auth_headers, json={
        **payload, "revision": 2, "document": version["document"],
    })
    assert draft.json()["revision"] == 3
    assert (await client.get(video, headers=auth_headers)).content == Path(restored["file_path"]).read_bytes()
    assert queue.await_count == 2


@pytest.mark.parametrize("failure", ["cancel", "cancel_after_render", "storage", "changed", "enqueue"])
async def test_failed_or_stale_save_keeps_previous_video(
    prepared_video, client, db_session, auth_headers, monkeypatch, failure,
):
    endpoint, task, clip_id, queue = prepared_video
    capture = Mock()
    monkeypatch.setattr("src.services.editor_save.capture_event", capture)
    if failure == "enqueue":
        queue.side_effect = RuntimeError("unavailable")
    response = await client.post(endpoint + "/save", headers=auth_headers, json={"basis": "clip.mp4", "revision": 1})
    if failure == "enqueue":
        assert response.status_code == 503
    else:
        job_id = response.json()["id"]
        if failure == "storage":
            def unavailable(*args):
                raise OSError("storage unavailable")
            monkeypatch.setattr("src.media_storage.MediaStorage.persist_clip", unavailable)
        if failure == "cancel":
            await client.delete(endpoint + "/exports/" + job_id, headers=auth_headers)
        if failure == "cancel_after_render":
            from src.services import editor_save
            commit = editor_save._commit

            async def cancel_before_commit(db, job, *args):
                await get_store().cancel_job(job["session_id"], job["id"])
                await commit(db, job, *args)

            monkeypatch.setattr(editor_save, "_commit", cancel_before_commit)
        if failure == "changed":
            from sqlalchemy import text
            await db_session.execute(text("UPDATE generated_clips SET filename = 'new.mp4' WHERE id = :id"), {"id": clip_id})
            await db_session.commit()
        await export_editor({}, task, clip_id, "clip.mp4", job_id, save_video=True)
    capture.assert_not_called()
    current = await ClipRepository.get_clip_by_id(db_session, clip_id)
    assert Path(current["file_path"]).read_bytes() == b"previous video"
    assert current["duration"] == 3
    if failure != "changed":
        state = (await client.get(endpoint, headers=auth_headers)).json()
        assert state["videoSave"]["status"] == ("cancelled" if failure.startswith("cancel") else "failed")
        assert state["draft"]["revision"] == 1
        assert not state.get("appliedRevision")
        result = (await client.get(f"/tasks/{task}/clips", headers=auth_headers)).json()["clips"][0]
        assert result["editor_status"] == ("draft" if failure.startswith("cancel") else "failed")


async def test_newer_autosave_remains_a_draft_when_earlier_save_finishes(
    prepared_video, client, auth_headers, db_session,
):
    endpoint, task, clip_id, queue = prepared_video
    payload = {"basis": "clip.mp4", "revision": 1}
    job = (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()
    draft = (await client.get(endpoint, headers=auth_headers)).json()["draft"]["document"]
    draft["words"][1]["text"] = "later"
    response = await client.patch(endpoint, headers=auth_headers, json={**payload, "document": draft})
    assert response.json()["revision"] == 2
    conflict = await client.post(endpoint + "/save", headers=auth_headers, json={**payload, "revision": 2})
    assert conflict.status_code == 429 and conflict.json()["detail"]["code"] == "EDITOR_RENDER_BUSY"
    await export_editor({}, task, clip_id, "clip.mp4", job["id"], save_video=True)
    current = await ClipRepository.get_clip_by_id(db_session, clip_id)
    assert current["text"] == "two"
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["appliedRevision"] == 1 and not state.get("matchesVideo")
    assert state["draft"]["revision"] == 2
    assert state["draft"]["document"]["words"][1]["text"] == "later"
    result = (await client.get(f"/tasks/{task}/clips", headers=auth_headers)).json()["clips"][0]
    assert result["editor_status"] == "draft"
    queue.assert_awaited_once()


async def test_prepare_includes_cached_neighbors_without_changing_the_requested_download(
    client, auth_headers, db_session, tmp_path, monkeypatch,
):
    from src.editor_document import mapped_words
    from src.services.editor_service import prepare_editor
    from src.youtube_source import build_time_map, save_time_map

    get_config().temp_dir = str(tmp_path)
    user = await create_user(db_session, user_id="user-1")
    source = await create_source(db_session, source_type="youtube", url="https://example.com/sections")
    task = await create_task(db_session, user_id=user["id"], source_id=source["id"])
    path = tmp_path / "short.mp4"
    path.write_bytes(b"generated clip")
    save_clip_source_ranges(path, [(20, 22)])
    clip_id = await ClipRepository.create_clip(
        db_session, task["id"], path.name, str(path), "00:20", "00:22", 2,
        "hello", 1, "test", 1,
    )
    await db_session.commit()
    media = tmp_path / "sections.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=5",
        "-c:v", "libx264", str(media),
    ], check=True)
    save_time_map(media, build_time_map([(19, 23), (90, 91)]))
    download = AsyncMock(return_value=media)
    monkeypatch.setattr("src.api.routes.editor.JobQueue.enqueue_job", AsyncMock(return_value="job"))
    monkeypatch.setattr("src.services.video_service.VideoService.download_video", download)
    monkeypatch.setattr("src.services.task_service.TaskService._load_task_source_settings", AsyncMock(return_value={"output_format": "original"}))
    monkeypatch.setattr("src.video_utils.load_cached_transcript_data", lambda _: {
        "words": [{"text": text, "start": start, "end": start + 400} for text, start in [
            ("before", 200), ("hello", 1400), ("after", 3200), ("unrelated", 4200),
        ]],
    })
    await prepare_editor({}, task["id"], clip_id, path.name)
    endpoint = f"/tasks/{task['id']}/clips/{clip_id}/editor"
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["status"] == "ready", state
    download.assert_awaited_once()
    assert download.await_args.kwargs["ranges"] == [(20, 22)]
    assert state["duration"] == pytest.approx(4, abs=.1)
    doc = EditDocument.model_validate(state["draft"]["document"])
    assert [(s.start, s.end) for s in doc.segments] == [(1, 3)]
    assert [w["text"] for w in mapped_words(doc)] == ["hello"]
    doc.segments[0].start = 0
    doc.segments[0].end = 4
    assert [w["text"] for w in mapped_words(doc)] == ["before", "hello", "after"]
    payload = {"basis": path.name, "revision": 0, "document": doc.model_dump()}
    assert (await client.patch(endpoint, headers=auth_headers, json=payload)).status_code == 200
    job = (await client.post(endpoint + "/save", headers=auth_headers, json={"basis": path.name, "revision": 1})).json()
    await export_editor({}, task["id"], clip_id, path.name, job["id"], save_video=True)
    saved = await ClipRepository.get_clip_by_id(db_session, clip_id)
    assert saved["text"] == "before hello after"
    assert load_clip_source_ranges(Path(saved["file_path"])) == [(19, 23)]
    download.assert_awaited_once()


async def test_undo_to_the_published_revision_needs_no_new_render(
    prepared_video, client, auth_headers,
):
    endpoint, task, clip_id, queue = prepared_video
    payload = {"basis": "clip.mp4", "revision": 1}
    job = (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()
    await export_editor({}, task, clip_id, "clip.mp4", job["id"], save_video=True)
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["matchesVideo"] is True
    document = state["draft"]["document"]
    for revision, change in [(1, {"muted": True}), (2, {})]:
        response = await client.patch(endpoint, headers=auth_headers, json={
            **payload, "revision": revision, "document": {**document, **change},
        })
        assert response.status_code == 200
        assert bool(response.json().get("matchesVideo")) == (revision == 2)
        clip = (await client.get(f"/tasks/{task}/clips", headers=auth_headers)).json()["clips"][0]
        assert clip["editor_status"] == ("draft" if revision == 1 else "edited")
    saved = await client.post(endpoint + "/save", headers=auth_headers, json={**payload, "revision": 3})
    assert saved.json()["status"] == "completed"
    queue.assert_awaited_once()


async def test_remote_worker_publishes_the_mp4_and_its_timing_without_a_source_download(
    prepared_video, client, db_session, auth_headers, tmp_path, monkeypatch,
):
    from src.media_storage import MediaStorage
    from tests.unit.test_media_storage import MemoryS3

    endpoint, task, clip_id, _ = prepared_video
    config = get_config()
    monkeypatch.setattr(config, "media_storage", "s3")
    monkeypatch.setattr(config, "media_s3_bucket", "private-media")
    bucket = MemoryS3()
    monkeypatch.setattr(MediaStorage, "client", property(lambda self: bucket))
    directory = editor_dir(str(tmp_path), task, clip_id, "clip.mp4")
    MediaStorage().publish_editor_media(directory)
    (directory / "clean.mp4").unlink()
    job = await client.post(endpoint + "/save", headers=auth_headers, json={"basis": "clip.mp4", "revision": 1})
    assert job.status_code == 202
    # The rendering worker and the API have separate scratch disks.
    monkeypatch.setattr(config, "temp_dir", str(tmp_path / "worker"))
    await export_editor({}, task, clip_id, "clip.mp4", job.json()["id"], save_video=True)
    result = await ClipRepository.get_clip_by_id(db_session, clip_id)
    assert result["file_path"].startswith("s3://private-media/media/clips/")
    monkeypatch.setattr(config, "temp_dir", str(tmp_path / "reader"))
    stored = MediaStorage().local_path(result["file_path"])
    assert stored.stat().st_size > 1000
    assert load_clip_source_ranges(stored) == [(20, 21)]
    assert MediaStorage().exists(MediaStorage().editor_reference(directory, "clean.mp4"))


async def test_lost_background_save_shows_failed_without_reopening(prepared_video, client, auth_headers, db_session, monkeypatch):
    from sqlalchemy import text
    from src.editor_state import reap_background_saves

    endpoint, task, _, _ = prepared_video
    payload = {"basis": "clip.mp4", "revision": 1}
    job = (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()
    monkeypatch.setattr("src.editor_state._jobs_in_queue", AsyncMock(side_effect=lambda ids: dict.fromkeys(ids, False)))
    await reap_background_saves({})
    results = f"/tasks/{task}/clips"
    assert (await client.get(results, headers=auth_headers)).json()["clips"][0]["editor_status"] == "saving"
    await db_session.execute(text("UPDATE editor_jobs SET updated_at = NOW() - interval '5 minutes' WHERE id=:id"), {"id": job["id"]})
    await db_session.commit()
    await reap_background_saves({})
    assert (await client.get(results, headers=auth_headers)).json()["clips"][0]["editor_status"] == "failed"


async def test_duplicate_edit_undo_and_rebuild_keep_save_available(prepared_video, client, auth_headers):
    from src.editor_state import document_hash, editor_key

    endpoint, task, clip_id, _ = prepared_video
    payload = {"basis": "clip.mp4", "revision": 1}
    original = (await client.get(endpoint, headers=auth_headers)).json()["original"]
    draft = {**original, "muted": True, "segments": original["segments"] + [dict(original["segments"][0], id="again")]}
    for doc in [original, draft]:
        result = await client.patch(endpoint, headers=auth_headers, json={**payload, "document": doc})
        payload["revision"] = result.json()["revision"]
        if doc == original:
            clip = (await client.get(f"/tasks/{task}/clips", headers=auth_headers)).json()["clips"][0]
            assert clip.get("editor_status") is None
    job = (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()
    for doc in [original, draft]:
        result = await client.patch(endpoint, headers=auth_headers, json={**payload, "document": doc})
        payload["revision"] = result.json()["revision"]
    await export_editor({}, task, clip_id, "clip.mp4", job["id"], save_video=True)
    status = (await client.get(endpoint + "/exports/" + job["id"], headers=auth_headers)).json()
    assert status["matchingDraftRevision"] == 5
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["matchesVideo"] and "sourceIncomplete" not in state
    assert (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()["saveRevision"] == 3
    key = editor_key(task, clip_id, "clip.mp4")
    assert await get_store().rebuild(key, 5, "rebuild") == "claimed"
    digest = document_hash(original)
    await get_store().finish_prepare(key, task, clip_id, "clip.mp4", {
        "status": "ready", "duration": 6, "appliedHash": digest, "draftHash": digest,
    }, original)
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["appliedRevision"] == 3 and not state.get("matchesVideo")
    payload["revision"] = state["draft"]["revision"]
    assert (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()["status"] == "queued"


@pytest.mark.parametrize("outcome", [{"level": "safe"}, {"level": "none"}, {"level": "full", "broll_dropped": True}])
async def test_degraded_save_preserves_video_and_can_retry(prepared_video, client, auth_headers, monkeypatch, outcome):
    endpoint, task, clip_id, _ = prepared_video
    payload = {"basis": "clip.mp4", "revision": 1}
    job = (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()
    monkeypatch.setenv("FX_RUNTIME", "deno")
    monkeypatch.setattr("src.editor_document.document_needs_fx", lambda doc: True)
    monkeypatch.setattr("src.services.editor_service.render_document", lambda *args, **kwargs: outcome)
    await export_editor({}, task, clip_id, "clip.mp4", job["id"], save_video=True)
    assert (await client.get(endpoint.removesuffix("/editor") + "/file", headers=auth_headers)).content == b"previous video"
    assert (await client.post(endpoint + "/save", headers=auth_headers, json=payload)).json()["status"] == "queued"

"""Selective styles reuse only retained footage and never replace an editor draft."""
from pathlib import Path
import subprocess
from unittest.mock import AsyncMock

import pytest

from src import youtube_source
from src.clip_source_map import save_clip_source_ranges, load_clip_source_ranges
from src.config import get_config
from src.editor_document import editor_dir
from src.editor_state import get_store
from src.repositories.clip_repository import ClipRepository
from src.services.editor_service import export_editor
from tests.fixtures.factories import create_source, create_task, create_user


@pytest.fixture
async def project(client, db_session, auth_headers, monkeypatch, tmp_path):
    get_config().temp_dir = str(tmp_path)
    user = await create_user(db_session, user_id="user-1")
    source = await create_source(db_session, source_type="youtube", url="https://www.youtube.com/watch?v=abcdefghijk")
    task = await create_task(db_session, user_id=user["id"], source_id=source["id"], source_duration_seconds=60)
    ids = []
    for i in range(3):
        path = tmp_path / f"sample-{i}.mp4"
        path.write_bytes(b"previous video")
        start = 40 if i == 2 else 10
        save_clip_source_ranges(path, [(start, start + 2)])
        clip = await ClipRepository.create_clip(
            db_session, task["id"], path.name, str(path), f"00:{start}", f"00:{start + 2}", 2,
            "one two", 1, "test", i + 1,
        )
        ids.append(clip)
    await db_session.commit()
    await ClipRepository.review_clip(db_session, task["id"], ids[0], "kept")
    queue = AsyncMock(return_value="job")
    blocked = AsyncMock(side_effect=AssertionError("Must stay in the retained media cache"))
    monkeypatch.setattr("src.api.routes.editor.JobQueue.enqueue_job", queue)
    monkeypatch.setattr("src.services.editor_service._editor_source", blocked)
    monkeypatch.setattr("src.services.video_service.VideoService.download_video", blocked)
    monkeypatch.setattr("src.services.video_service.VideoService.generate_transcript", blocked)
    monkeypatch.setattr("src.services.task_service.TaskService._load_task_source_settings", AsyncMock(
        return_value={"output_format": "original", "add_subtitles": True},
    ))
    directory = youtube_source.cache_dir_for("abcdefghijk")
    directory.mkdir(parents=True, exist_ok=True)
    section = directory / "part.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
        "testsrc2=size=320x180:rate=25:duration=6", "-c:v", "libx264", str(section),
    ], check=True)
    youtube_source._save_manifest(directory, {
        **youtube_source._empty_manifest("abcdefghijk"),
        "ranges": [{"start": 8, "end": 14, "file": section.name}],
    })
    yield task["id"], ids, queue
    blocked.assert_not_called()


async def run(queue):
    args = queue.await_args.args
    assert args[0] == "restyle_editor"
    await export_editor({}, *args[1:], save_video=True)


async def test_only_selected_files_change_and_missing_footage_is_safe(project, client, auth_headers, db_session):
    task, ids, queue = project
    base = f"/tasks/{task}"
    payload = {"clip_ids": [ids[0]], "font_family": "Inter", "font_color": "#aabbcc", "remove_motion": True}
    result = await client.post(base + "/restyle", headers=auth_headers, json=payload)
    assert result.status_code == 202 and result.json() == {"queued": [ids[0]], "skipped": []}, result.text
    assert (await ClipRepository.get_clips_by_task(db_session, task))[0]["editor_status"] == "saving"
    await run(queue)
    clips = await ClipRepository.get_clips_by_task(db_session, task)
    assert [c["id"] for c in clips] == ids
    assert clips[0]["review_status"] == "kept"
    assert clips[0]["editor_status"] == "restyled"
    assert load_clip_source_ranges(Path(clips[0]["file_path"])) == [(10, 12)]
    assert all(Path(c["file_path"]).read_bytes() == b"previous video" for c in clips[1:])
    endpoint = base + f"/clips/{ids[0]}/editor"
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["matchesVideo"] and state["draft"]["revision"] == 1
    assert state["draft"]["document"]["captions"]["font"] == "Inter"
    assert state["draft"]["document"]["captions"]["color"] == "#aabbcc"
    assert state["original"]["captions"]["color"] != "#aabbcc"
    second = await client.post(base + "/restyle", headers=auth_headers, json={
        "clip_ids": [ids[0]], "captions": {"wordsPerLine": 2}, "placement": {"y": -.1},
    })
    assert second.json()["queued"] == [ids[0]]
    await run(queue)
    current = (await client.get(endpoint, headers=auth_headers)).json()
    assert current["draft"]["revision"] == 2
    assert current["draft"]["document"]["captions"]["wordsPerLine"] == 2
    assert current["draft"]["document"]["textTransforms"]["captions"]["y"] == -.1
    versions = (await client.get(endpoint + "/versions", headers=auth_headers)).json()["versions"]
    assert versions[0]["summary"]["wordsPerLine"] == 2
    assert (await client.get(endpoint + "/versions/1", headers=auth_headers)).json()["document"]["captions"]["font"] == "Inter"

    result = await client.post(base + "/restyle", headers=auth_headers, json={"clip_ids": [ids[2]]})
    assert result.status_code == 202
    assert result.json() == {"queued": [], "skipped": [ids[2]]}
    assert queue.await_count == 2
    missing = (await ClipRepository.get_clips_by_task(db_session, task))[2]
    assert missing["editor_status"] is None
    assert Path(missing["file_path"]).read_bytes() == b"previous video"


async def test_undo_to_previous_restyle_is_eligible_again(project, client, auth_headers, db_session, tmp_path):
    task, ids, queue = project
    path = f"/tasks/{task}/restyle"
    body = {"clip_ids": [ids[0]], "caption_position": .7}
    assert (await client.post(path, headers=auth_headers, json=body)).json()["queued"] == [ids[0]]
    await run(queue)
    key = editor_dir(str(tmp_path), task, ids[0], "sample-0.mp4").name
    store = get_store()
    original = (await store.load(key))["draft"]["document"]
    assert await store.save_draft(key, {**original, "hookTitle": "An experiment"}, 1) == 2
    assert (await client.post(path, headers=auth_headers, json=body)).json()["skipped"] == [ids[0]]
    assert await store.save_draft(key, original, 2) == 3
    assert (await ClipRepository.get_clips_by_task(db_session, task))[0]["editor_status"] == "restyled"
    result = await client.post(path, headers=auth_headers, json={**body, "caption_position": .5})
    assert result.json()["queued"] == [ids[0]]
    await run(queue)
    saved = await store.load(key)
    assert saved["draft"]["revision"] == 4
    assert saved["draft"]["document"]["captions"]["y"] == pytest.approx(.5)


async def test_concurrent_draft_and_edited_clips_are_protected(project, client, auth_headers, db_session, tmp_path, monkeypatch):
    from src.services import editor_save

    task, ids, queue = project
    endpoint = f"/tasks/{task}/restyle"
    key = editor_dir(str(tmp_path), task, ids[0], "sample-0.mp4").name
    payload = {"clip_ids": [ids[0]], "font_color": "#aabbcc"}
    assert (await client.post(endpoint, headers=auth_headers, json=payload)).status_code == 202
    original_apply = editor_save.apply_render

    async def edit_before_publish(*args, **kwargs):
        draft = (await get_store().load(key))["draft"]
        doc = {**draft["document"], "hookTitle": "Newer edit"}
        assert await get_store().save_draft(key, doc, 0) == 1
        return await original_apply(*args, **kwargs)

    monkeypatch.setattr(editor_save, "apply_render", edit_before_publish)
    await run(queue)
    saved = await get_store().load(key)
    assert saved["draft"]["document"]["hookTitle"] == "Newer edit"
    previous = (await ClipRepository.get_clips_by_task(db_session, task))[0]
    assert previous["editor_status"] == "draft"
    assert Path(previous["file_path"]).read_bytes() == b"previous video"
    result = await client.post(endpoint, headers=auth_headers, json=payload)
    assert result.json() == {"queued": [], "skipped": [ids[0]]}
    queue.assert_awaited_once()
    monkeypatch.setattr(editor_save, "apply_render", original_apply)
    saved = await client.post(f"/tasks/{task}/clips/{ids[0]}/editor/save", headers=auth_headers, json={
        "basis": "sample-0.mp4", "revision": 1,
    })
    assert saved.status_code == 202
    assert queue.await_args.args[0] == "export_editor"
    await export_editor({}, *queue.await_args.args[1:], save_video=True)
    assert (await ClipRepository.get_clips_by_task(db_session, task))[0]["editor_status"] == "edited"
    assert (await client.post(endpoint, headers=auth_headers, json=payload)).json()["skipped"] == [ids[0]]


async def test_invalid_selections_and_unavailable_fonts_schedule_nothing(project, client, auth_headers):
    task, ids, queue = project
    endpoint = f"/tasks/{task}/restyle"
    for data in [
        {"clip_ids": []}, {"clip_ids": [ids[0], ids[0]]}, {"clip_ids": [ids[0], "unrelated"]},
        {"clip_ids": [ids[0]], "font_family": "not-a-real-font"},
        {"clip_ids": [ids[0]], "captions": {"font": "../../font"}},
    ]:
        assert (await client.post(endpoint, headers=auth_headers, json=data)).status_code in {400, 404, 422}
    queue.assert_not_called()


async def test_legacy_bulk_settings_cannot_delete_selected_or_reviewed_clips(project, client, auth_headers, db_session):
    task, ids, queue = project
    result = await client.post(f"/tasks/{task}/settings", headers=auth_headers, json={"apply_to_existing": True})
    assert result.status_code == 400
    assert "Restyle" in result.json()["detail"]
    assert [c["id"] for c in await ClipRepository.get_clips_by_task(db_session, task)] == ids
    queue.assert_not_called()


async def test_no_retained_footage_or_failed_restyle_keeps_rebuild(project, db_session, client, auth_headers, tmp_path):
    task, ids, queue = project
    await ClipRepository.review_clip(db_session, task, ids[0], None)
    base = f"/tasks/{task}"
    response = await client.post(base + "/restyle", headers=auth_headers, json={"clip_ids": [ids[2]]})
    assert response.json() == {"queued": [], "skipped": [ids[2]]}
    queue.assert_not_called()
    assert not (await client.get(base, headers=auth_headers)).json()["rebuild_protected"]
    # The retained section can also disappear after admission.
    response = await client.post(base + "/restyle", headers=auth_headers, json={"clip_ids": [ids[1]]})
    assert response.json()["queued"] == [ids[1]]
    assert (await client.get(base, headers=auth_headers)).json()["rebuild_protected"]
    (youtube_source.cache_dir_for("abcdefghijk") / "part.mp4").unlink()
    await run(queue)
    assert (await ClipRepository.get_clips_by_task(db_session, task))[1]["editor_status"] == "restyle_failed"
    await ClipRepository.guard_full_regeneration(db_session, task)
    assert not (await client.get(base, headers=auth_headers)).json()["rebuild_protected"]


@pytest.mark.parametrize("template", ["highlighter_swipe", "emoji_drop", "behind_head"])
async def test_animated_restyle_validates_flag_and_resolves_effects(project, client, auth_headers, monkeypatch, template):
    from src.services.editor_service import restyled_document
    from src.editor_document import EditDocument

    task, ids, queue = project
    base = f"/tasks/{task}/restyle"
    body = {"clip_ids": [ids[0]], "caption_template": template}
    monkeypatch.setattr("src.api.routes.editor._fx_flag", AsyncMock(return_value=False))
    assert (await client.post(base, headers=auth_headers, json=body)).status_code == 403
    queue.assert_not_called()
    monkeypatch.setattr("src.api.routes.editor._fx_flag", AsyncMock(return_value=True))
    assert (await client.post(base, headers=auth_headers, json=body)).json()["queued"] == [ids[0]]
    value = EditDocument.model_validate({
        "segments": [{"id": "shot", "start": 0, "end": 2}], "captions": {"y": .544},
        "words": [{"id": "word", "text": "Ready", "start": .2, "end": 1.4}],
    }).model_dump()
    session = {"asset": {"width": 1080, "height": 1920, "duration": 2, "hasLayout": True},
               "draft": {"revision": 0, "document": value}, "original": value}
    def restyle(style):
        return restyled_document(session, {"saveRevision": 1, "restyle": style}, {"id": task, "user_id": "user-1"}, {"id": ids[0]})
    animated = restyle({"caption_template": template})
    assert animated["captions"]["template"] == template
    assert animated["captions"]["y"] == pytest.approx(.544)
    assert animated["fx"] is not None
    saved = {"clip_ids": [ids[1]], "captions": animated["captions"]}
    assert (await client.post(base, headers=auth_headers, json=saved)).json()["queued"] == [ids[1]]
    assert restyle(saved)["fx"] is not None
    session["draft"]["document"] = animated
    plain = restyle({"caption_template": "default"})
    assert not plain["fx"]["cues"]


async def test_worker_restores_selected_font_before_preparing_the_style(project, client, auth_headers, monkeypatch):
    from src import font_registry

    task, ids, queue = project
    font = "usr-user-1-demo"
    # The API has the upload. The separate worker starts with an empty font directory.
    available = {font}
    accessible = font_registry.is_font_accessible
    monkeypatch.setattr(font_registry, "is_font_accessible",
                        lambda name, user: name in available or accessible(name, user))
    def fetch(name, owner):
        assert (name, owner) == (font, "user-1")
        available.add(name)
    monkeypatch.setattr(font_registry, "fetch_user_font", fetch)
    path = f"/tasks/{task}"
    result = await client.post(path + "/restyle", headers=auth_headers, json={"clip_ids": [ids[0]], "font_family": font})
    assert result.json()["queued"] == [ids[0]]
    available.clear()
    await run(queue)
    state = (await client.get(path + f"/clips/{ids[0]}/editor", headers=auth_headers)).json()
    assert state["draft"]["document"]["captions"]["font"] == font
    assert state["matchesVideo"]


async def test_lost_restyle_clears_only_its_own_preparation(project, db_session, client, auth_headers):
    task, ids, queue = project
    await ClipRepository.review_clip(db_session, task, ids[0], None)
    path = f"/tasks/{task}/restyle"
    response = await client.post(path, headers=auth_headers, json={"clip_ids": [ids[1]]})
    assert response.json()["queued"] == [ids[1]]
    job = queue.await_args.args[-1]
    assert await get_store().fail_job(job, "Interrupted", expected="queued")
    await ClipRepository.guard_full_regeneration(db_session, task)

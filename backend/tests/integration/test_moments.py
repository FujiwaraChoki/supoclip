"""A custom clip never invokes the source acquisition or transcription pipelines."""

import subprocess
from unittest.mock import AsyncMock

import pytest

from src import youtube_source
from src.clip_source_map import load_clip_source_ranges
from src.config import get_config
from src.media.timeline import parse_timestamp_to_seconds, source_timestamp
from src.repositories.clip_repository import ClipRepository
from src.repositories.task_checkpoint_repository import TaskCheckpointRepository
from src.repositories.task_repository import TaskRepository
from src.services.moment_service import render_moment
from src.services.moment_source import Footage, MissingFootage, Source
from tests.fixtures.factories import create_source, create_task, create_user


@pytest.mark.parametrize(("value", "expected"), [
    (0, "00:00"), (5.5, "00:05.5"), (59.9999, "01:00"),
    (62.005, "01:02.005"), (6000.21, "100:00.21"),
])
def test_selection_clock_roundtrip(value, expected):
    assert source_timestamp(value) == expected
    assert parse_timestamp_to_seconds(expected) == round(value, 3)


def make_video(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
        "testsrc2=size=320x180:rate=25:duration=8", "-f", "lavfi", "-i",
        "sine=frequency=420:duration=8", "-c:v", "libx264", "-c:a", "aac", str(path),
    ], check=True)


@pytest.fixture
async def moment_task(client, db_session, tmp_path, monkeypatch):
    get_config().temp_dir = str(tmp_path)
    owner = await create_user(db_session, user_id="user-1")
    queue = AsyncMock(return_value="job")
    monkeypatch.setattr("src.api.routes.editor.JobQueue.enqueue_job", queue)
    denied = AsyncMock(side_effect=AssertionError("External media calls are forbidden"))
    monkeypatch.setattr("src.services.editor_service._editor_source", denied)
    monkeypatch.setattr("src.services.video_service.VideoService.download_video", denied)
    monkeypatch.setattr("src.services.video_service.VideoService.generate_transcript", denied)
    monkeypatch.setattr("src.services.task_service.TaskService._load_task_source_settings", AsyncMock(
        return_value={"output_format": "original", "add_subtitles": True},
    ))

    async def create(kind="video_url", url="upload://demo.mp4", seconds=8):
        source = await create_source(db_session, source_type=kind, url=url)
        task = await create_task(db_session, user_id=owner["id"], source_id=source["id"],
                                 source_duration_seconds=seconds)
        words = [{"text": word, "start": index * 1000, "end": index * 1000 + 750}
                 for index, word in enumerate(["The", "first", "sentence.", "Another", "one.", "The", "end."])]
        await TaskCheckpointRepository.save(db_session, task["id"], "source", {
            "transcript_data": {"words": words, "private": "omitted"},
        })
        return task["id"]

    yield create, queue
    denied.assert_not_called()


async def test_selected_part_uses_original_times_and_limits_handles_to_the_part(
    moment_task, tmp_path, client, auth_headers, db_session,
):
    create, _ = moment_task
    video_id = "abcdefghijk"
    task = await create("youtube", f"https://www.youtube.com/watch?v={video_id}", 5)
    await TaskRepository.save_source_metadata(db_session, task, {
        "source_range": {"start_seconds": 3600, "end_seconds": 3605, "source_duration_seconds": 7200},
    })
    directory = youtube_source.cache_dir_for(video_id)
    make_video(directory / "part.mp4")
    youtube_source._save_manifest(directory, {
        **youtube_source._empty_manifest(video_id),
        "ranges": [{"start": 3599, "end": 3607, "file": "part.mp4"}],
    })
    base = f"/tasks/{task}/moments"
    catalog = (await client.get(base, headers=auth_headers)).json()
    assert catalog["duration"] == 7200
    assert catalog["available"] == [[3600, 3605]]
    assert catalog["words"][3] == {"text": "Another", "start": 3603, "end": 3603.75}
    assert catalog["words"][-1]["text"] == "one."
    body = {"start": 3603, "end": 3604.75, "request_id": "selected-part"}
    assert (await client.post(base, headers=auth_headers, json={**body, "end": 3606})).status_code == 409
    job = (await client.post(base, headers=auth_headers, json=body)).json()
    await render_moment({}, job["id"])
    done = (await client.get(base + "/" + job["id"], headers=auth_headers)).json()
    assert done["status"] == "completed", done
    clip, = await ClipRepository.get_clips_by_task(db_session, task)
    assert (clip["text"], clip["start_time"], clip["end_time"]) == ("Another one.", "60:03", "60:04.75")
    state = (await client.get(f"/tasks/{task}/clips/{clip['id']}/editor", headers=auth_headers)).json()
    assert state["trimRoom"]["before"] == 3
    assert state["trimRoom"]["after"] == pytest.approx(.25, abs=.08)


async def test_creates_one_editable_clip_from_original_times(moment_task, tmp_path, client, auth_headers, db_session, monkeypatch):
    create, queue = moment_task
    task = await create()
    make_video(tmp_path / "uploads/demo.mp4")
    base = f"/tasks/{task}/moments"
    result = await client.get(base, headers=auth_headers)
    assert result.status_code == 200
    info = result.json()
    assert info["available"] == [[0, 8]]
    assert info["words"][3] == {"text": "Another", "start": 3, "end": 3.75}
    assert "omitted" not in result.text and "upload://" not in result.text
    body = {"start": 3, "end": 4.75, "request_id": "demo-selection"}
    job = (await client.post(base, headers=auth_headers, json=body)).json()
    assert job["status"] == "queued"
    # Returning to results recovers progress without reopening the transcript.
    detail = await client.get(f"/tasks/{task}", headers=auth_headers)
    assert detail.json()["active_moment"] == job
    assert (await client.get(base, headers=auth_headers)).json()["active"]["id"] == job["id"]
    assert (await client.post(base, headers=auth_headers, json=body)).json()["id"] == job["id"]
    assert (await client.post(base, headers=auth_headers, json={**body, "end": 6})).status_code == 409
    assert (await client.post(base, headers=auth_headers, json={**body, "request_id": "other-key"})).status_code == 429
    queue.assert_awaited_once()
    await render_moment({}, job["id"])
    await render_moment({}, job["id"])
    done = (await client.get(base + "/" + job["id"], headers=auth_headers)).json()
    assert done["status"] == "completed", done
    clips = await ClipRepository.get_clips_by_task(db_session, task)
    assert len(clips) == 1 and clips[0]["id"] == done["clip_id"]
    assert clips[0]["text"] == "Another one."
    assert (clips[0]["start_time"], clips[0]["end_time"]) == ("00:03", "00:04.75")
    assert abs(clips[0]["duration"] - 1.75) < .1
    assert load_clip_source_ranges(tmp_path / "clips" / clips[0]["filename"]) == [(3, 4.75)]
    state = (await client.get(f"/tasks/{task}/clips/{done['clip_id']}/editor", headers=auth_headers)).json()
    assert state["status"] == "ready" and state["hasAudio"]
    assert state["trimRoom"]["before"] == 3
    assert state["draft"]["document"]["words"][0]["text"] == "The"
    assert (await client.get(base, headers=auth_headers)).json()["active"] is None
    assert (await client.get(f"/tasks/{task}", headers=auth_headers)).json()["active_moment"] is None
    unavailable = AsyncMock(side_effect=AssertionError("A retried request must not read the source again"))
    monkeypatch.setattr("src.api.routes.editor.source_for", unavailable)
    retry = await client.post(base, headers=auth_headers, json=body)
    assert retry.json()["clip_id"] == done["clip_id"]
    unavailable.assert_not_called()
    queue.assert_awaited_once()


async def test_new_passage_keeps_the_project_fit_and_clean_source(
    moment_task, tmp_path, monkeypatch, client, auth_headers,
):
    create, _ = moment_task
    task = await create()
    make_video(tmp_path / "uploads/demo.mp4")
    monkeypatch.setattr("src.services.task_service.TaskService._load_task_source_settings", AsyncMock(
        return_value={"output_format": "vertical_fit", "add_subtitles": False},
    ))
    path = f"/tasks/{task}/moments"
    body = {"start": 2.5, "end": 3.75, "request_id": "demo-fit"}
    job = (await client.post(path, headers=auth_headers, json=body)).json()
    await render_moment({}, job["id"])
    done = (await client.get(path + "/" + job["id"], headers=auth_headers)).json()
    assert done["status"] == "completed", done
    state = (await client.get(f"/tasks/{task}/clips/{done['clip_id']}/editor", headers=auth_headers)).json()
    assert state["hasLayout"] and (state["width"], state["height"]) == (320, 180)
    assert state["draft"]["document"]["framing"]["fit"] == "auto"
    assert not state["draft"]["document"]["captions"]["enabled"]


async def test_missing_or_expired_section_never_fetches_video(moment_task, client, auth_headers, db_session):
    create, queue = moment_task
    video_id = "abcdefghijk"
    task = await create("youtube", f"https://www.youtube.com/watch?v={video_id}", 120)
    base = f"/tasks/{task}/moments"
    assert (await client.get(base, headers=auth_headers)).json()["available"] == []
    directory = youtube_source.cache_dir_for(video_id)
    source = directory / "part.mp4"
    make_video(source)
    youtube_source._save_manifest(directory, {
        **youtube_source._empty_manifest(video_id),
        "ranges": [{"start": 10, "end": 18, "file": source.name}],
    })
    assert (await client.get(base, headers=auth_headers)).json()["available"] == [[10, 18]]
    body = {"start": 11, "end": 14, "request_id": "cached-range"}
    for change, status in [({"start": 9}, 409), ({"end": 20}, 409), ({"end": 10}, 422)]:
        assert (await client.post(base, headers=auth_headers, json={**body, **change})).status_code == status
    queue.assert_not_called()
    job = (await client.post(base, headers=auth_headers, json=body)).json()
    source.unlink()
    await render_moment({}, job["id"])
    failed = (await client.get(base + "/" + job["id"], headers=auth_headers)).json()
    assert (failed["status"], failed["error"]) == ("failed", "footage_unavailable")
    assert not await ClipRepository.get_clips_by_task(db_session, task)


def test_available_passages_are_usable_and_independent_of_session_order():
    copies = [
        Footage(1.1, 12, "short", prepared=True),
        Footage(0, 20, "first", prepared=True),
        Footage(16, 42, "second", prepared=True),
        Footage(44, 44.9, "fragment", prepared=True),
        Footage(48.0001, 56.5008, "partial", prepared=True),
        Footage(58, 65, "end", prepared=True),
    ]
    for prepared in (copies, list(reversed(copies))):
        source = Source(60, [], "", [Footage(0, 10, "cached")], prepared)
        assert source.available() == [[0, 20], [16, 42], [48.001, 56.5], [58, 60]]
        for start, end in source.available():
            assert source.window(start, end) == (start, end)
        with pytest.raises(MissingFootage):
            source.window(2, 38)


def test_ranges_do_not_bridge_gaps_or_mixed_prepared_media():
    source = Source(120, [], "", [Footage(0, 6, ""), Footage(6.02, 10, ""), Footage(10, 16, "")],
                    [Footage(15, 22, "", prepared=True)])
    assert source.available() == [[0, 6], [6.02, 16], [15, 22]]
    assert source.window(10, 12) == (6.02, 16)
    with pytest.raises(MissingFootage):
        source.window(5, 7)
    with pytest.raises(MissingFootage):
        source.window(14, 17)


async def test_only_account_spellings_change_and_search_remains_original(moment_task, tmp_path, client, auth_headers, db_session):
    from sqlalchemy import text
    import json

    create, _ = moment_task
    task = await create()
    make_video(tmp_path / "uploads/demo.mp4")
    prefs = {"corrections": [{"find": "another one", "replace": "AnotherOne"}]}
    await db_session.execute(text("UPDATE users SET studio_settings = CAST(:prefs AS jsonb) WHERE id = 'user-1'"),
                             {"prefs": json.dumps(prefs)})
    await db_session.commit()
    base = f"/tasks/{task}/moments"
    body = {"start": 3, "end": 4.75, "request_id": "corrected"}
    job = (await client.post(base, headers=auth_headers, json=body)).json()
    await render_moment({}, job["id"])
    clips = await ClipRepository.get_clips_by_task(db_session, task)
    assert clips[0]["text"] == clips[0]["hook_title"] == "AnotherOne."
    # The first word of a saved correction is kept in the extra trim room.
    # It cannot leak into the title or captions of a shorter selection.
    partial = {"start": 4, "end": 5, "request_id": "partial-name"}
    job = (await client.post(base, headers=auth_headers, json=partial)).json()
    await render_moment({}, job["id"])
    clips = await ClipRepository.get_clips_by_task(db_session, task)
    assert clips[1]["text"] == clips[1]["hook_title"] == "one."
    info = (await client.get(base, headers=auth_headers)).json()
    assert [w["text"] for w in info["words"][3:5]] == ["Another", "one."]


async def test_two_cached_sections_then_only_prepared_footage(moment_task, client, auth_headers, monkeypatch):
    """A clip created from two sections can itself supply the next cut."""
    from unittest.mock import Mock

    create, queue = moment_task
    denied = Mock(side_effect=AssertionError("Do not fill gaps in the source cache"))
    for method in ("_cache_section_gap", "download_section_file", "resolve_full_youtube_download", "download_analysis_source"):
        monkeypatch.setattr(youtube_source, method, denied)
    monkeypatch.setattr(youtube_source, "_restore_remote_cache", denied)
    source_id = "abcdefghijk"
    task = await create("youtube", f"https://www.youtube.com/watch?v={source_id}", 16)
    base = f"/tasks/{task}/moments"
    directory = youtube_source.cache_dir_for(source_id)
    files = [directory / "early.mp4", directory / "late.mp4"]
    for path in files:
        make_video(path)
    youtube_source._save_manifest(directory, {
        **youtube_source._empty_manifest(source_id),
        "ranges": [{"start": index * 8, "end": index * 8 + 8, "file": path.name}
                   for index, path in enumerate(files)],
    })
    assert (await client.get(base, headers=auth_headers)).json()["available"] == [[0, 16]]

    async def custom_clip(key, start, end):
        body = {"start": start, "end": end, "request_id": key}
        response = await client.post(base, headers=auth_headers, json=body)
        assert response.status_code == 202
        job = response.json()
        await render_moment({}, job["id"])
        current = (await client.get(base + "/" + job["id"], headers=auth_headers)).json()
        assert current["status"] == "completed", current
        editor = f"/tasks/{task}/clips/{current['clip_id']}/editor"
        state = (await client.get(editor, headers=auth_headers)).json()
        assert state["status"] == "ready" and state["hasAudio"]
        return state

    first = await custom_clip("two-sections", 6, 10)
    assert first["trimRoom"] == {"before": 5, "after": 5}
    for path in files:
        path.unlink()
    assert (await client.get(base, headers=auth_headers)).json()["available"] == [[1, 15]]
    second = await custom_clip("from-prepared", 3, 6)
    assert second["trimRoom"]["before"] == 2
    assert second["draft"]["document"]["words"][0]["text"] == "first"
    assert queue.await_count == 2
    denied.assert_not_called()


def test_remote_catalog_reads_only_metadata_and_cut_fetches_only_the_selected_object(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock

    from src.media.ffmpeg import ffprobe_duration
    from src.media_storage import MediaStorage
    from src.services.moment_source import _lookup

    video_id = "abcdefghijk"
    task = {"id": "task", "source_duration_seconds": 16, "source_type": "youtube",
            "source_url": f"https://www.youtube.com/watch?v={video_id}"}
    storage = MediaStorage(SimpleNamespace(
        media_storage="s3", media_s3_prefix="media", media_s3_bucket="demo",
        temp_dir=str(tmp_path), media_cache_ttl_seconds=1800,
    ))
    manifest = {
        **youtube_source._empty_manifest(video_id),
        "full": "full.mp4",
        "ranges": [{"start": 0, "end": 8, "file": "early.mp4"},
                   {"start": 8, "end": 16, "file": "late.mp4"}],
    }
    video_reads = []

    def download(key, path, *, optional=False):
        if key.endswith(youtube_source.MANIFEST_NAME):
            path.write_text(json.dumps(manifest))
        elif key.endswith(f"{video_id}.transcript_cache.json"):
            path.write_text(json.dumps({"words": [{"text": "demo", "start": 8000, "end": 8100}]}))
        elif key.endswith(".mp4"):
            video_reads.append(key.split("/")[-1])
            assert key.endswith("late.mp4")
            make_video(path)
        else:
            assert optional
            return False
        return True

    monkeypatch.setattr(storage, "_download", download)
    denied = Mock(side_effect=AssertionError("A retained section must not contact the provider"))
    monkeypatch.setattr(youtube_source, "_restore_remote_cache", denied)
    source = _lookup(task, storage, None, {}, "", [])
    assert source.words == [{"text": "demo", "start": 8, "end": 8.1}]
    assert source.available() == [[0, 16]]
    assert not video_reads
    output = tmp_path / "cut.mp4"
    assert source.cut(storage, 8, 10, output) == (8, 15)
    assert ffprobe_duration(output) == pytest.approx(7, abs=.1)
    assert video_reads == ["late.mp4"]
    denied.assert_not_called()


def test_stale_object_is_not_retried_or_backfilled(tmp_path):
    from unittest.mock import Mock
    source = Source(20, [], "", [Footage(0, 20, "s3://demo/expired.mp4")], [])
    storage = Mock()
    storage.local_path.side_effect = FileNotFoundError()
    with pytest.raises(MissingFootage):
        source.cut(storage, 4, 9, tmp_path / "out.mp4")
    storage.local_path.assert_called_once()


def test_prepared_passages_exclude_crossfades(tmp_path):
    from types import SimpleNamespace
    from src.services.moment_source import _prepared_spans
    storage = SimpleNamespace(config=SimpleNamespace(temp_dir=str(tmp_path)))
    row = SimpleNamespace(
        clip_id="clip", filename="demo.mp4", duration=7.8, version="first",
        timeline={"ranges": [[2, 6], [20, 24]], "offsets": [0, 3.8]},
    )
    spans = _prepared_spans(storage, "task", [row])
    assert [(item.start, item.end, item.offset) for item in spans] == [(2, 5.8, 0), (20.2, 24, 4)]


async def test_split_moment_places_auto_captions_at_the_seam(moment_task, tmp_path, monkeypatch, client, auth_headers):
    import shutil

    create, _ = moment_task
    task = await create()
    make_video(tmp_path / "uploads/demo.mp4")
    monkeypatch.setattr("src.services.task_service.TaskService._load_task_source_settings", AsyncMock(
        return_value={"output_format": "vertical", "add_subtitles": True},
    ))
    monkeypatch.setattr("src.services.editor_service.editor_preserved_layout",
                        lambda *args, **kwargs: {"kind": "stacked", "caption_y": .544})
    def bake(clean, layout, destination):
        shutil.copyfile(clean, destination)
        return True
    monkeypatch.setattr("src.services.editor_service.apply_editor_layout", bake)
    path = f"/tasks/{task}/moments"
    body = {"start": 2.5, "end": 3.75, "request_id": "split-demo"}
    job = (await client.post(path, headers=auth_headers, json=body)).json()
    await render_moment({}, job["id"])
    done = (await client.get(path + "/" + job["id"], headers=auth_headers)).json()
    assert done["status"] == "completed", done
    state = (await client.get(f"/tasks/{task}/clips/{done['clip_id']}/editor", headers=auth_headers)).json()
    assert state["draft"]["document"]["captions"]["y"] == pytest.approx(.544, abs=.001)

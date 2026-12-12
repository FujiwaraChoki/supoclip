"""Editor downloads are temporary even when rendering fails."""

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.config import Config
from src.editor_document import editor_dir
from src.services import clip_service, editor_service
from src.services.task_service import TaskService
from tests.fixtures.editor_store import stored_state


VIDEO_ID = "abcdefghijk"
SOURCE_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"


def downloaded_source(tmp_path: Path) -> Path:
    directory = tmp_path / f"apify-{VIDEO_ID}-test"
    directory.mkdir()
    source = directory / f"{VIDEO_ID}.mp4"
    source.write_bytes(b"temporary source")
    return source


@pytest.mark.parametrize("render_succeeds", [True, False])
async def test_editor_preparation_removes_its_download(tmp_path, monkeypatch, render_succeeds):
    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    monkeypatch.setattr("src.youtube_utils.get_config", lambda: config)
    source = downloaded_source(tmp_path)
    clip = {"id": "clip", "task_id": "task", "filename": "clip.mp4", "file_path": str(tmp_path / "clip.mp4"), "text": ""}
    task = {"source_url": SOURCE_URL, "source_type": "youtube", "processing_mode": "fast"}
    service = SimpleNamespace(
        clip_repo=SimpleNamespace(get_clip_by_id=AsyncMock(return_value=clip)),
        task_repo=SimpleNamespace(get_task_by_id=AsyncMock(return_value=task)),
        cache_repo=SimpleNamespace(get_cache=AsyncMock(return_value=None)),
        video_service=SimpleNamespace(
            download_video=AsyncMock(return_value=source),
            prepare_source=AsyncMock(side_effect=lambda path: path),
        ),
        config=SimpleNamespace(default_processing_mode="fast"),
        _build_cache_key=lambda *_: "cache-key",
        _media_limits=AsyncMock(return_value=(None, None)),
        _get_clip_source_ranges=lambda _: [(0.0, 1.0)],
        _load_task_source_settings=AsyncMock(return_value={}),
        _cleanup_source_video=TaskService._cleanup_source_video,
    )

    @asynccontextmanager
    async def sessions():
        yield SimpleNamespace(
            close=AsyncMock(), execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None)),
        )

    def render(*args, **kwargs):
        if render_succeeds:
            args[3].write_bytes(b"clean clip")
        return render_succeeds

    monkeypatch.setattr("src.database.AsyncSessionLocal", sessions)
    monkeypatch.setattr("src.services.task_service.TaskService", lambda _: service)
    monkeypatch.setattr("src.video_utils.create_optimized_clip", render)
    monkeypatch.setattr(editor_service, "make_assets", lambda _: {
        "status": "ready", "width": 320, "height": 180, "fps": 30,
        "duration": 1.0, "hasAudio": False, "waveform": [],
    })
    monkeypatch.setattr("src.video_utils.load_cached_transcript_data", lambda _: None)

    await editor_service.prepare_editor({}, "task", "clip", "clip.mp4")

    assert not source.exists()
    assert not source.parent.exists()
    state = await stored_state("task", "clip", "clip.mp4")
    assert state["status"] == ("ready" if render_succeeds else "failed")


@pytest.mark.parametrize("render_succeeds,partial", [(True, False), (False, False), (True, True)])
async def test_regeneration_removes_its_download(
    isolated_clip_edits, tmp_path, monkeypatch, render_succeeds, partial
):
    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    monkeypatch.setattr("src.youtube_utils.get_config", lambda: config)
    source = downloaded_source(tmp_path)
    clip = {"id": "clip", "task_id": "task", "file_path": str(tmp_path / "clip.mp4"),
            "start_time": "00:00", "end_time": "00:01", "text": "hello"}
    service = TaskService(db=None, config=config)
    service.task_repo.get_task_by_id = AsyncMock(return_value={"source_url": SOURCE_URL, "source_type": "youtube"})
    service.task_repo.update_task_clips = AsyncMock()
    service.clip_repo.get_clips_by_task = AsyncMock(return_value=[clip])
    service.clip_repo.delete_clips_by_task = AsyncMock()
    service.clip_repo.create_clip = AsyncMock(return_value="clip")
    service._load_task_source_settings = AsyncMock(return_value={"output_format": "vertical", "add_subtitles": True})
    service.video_service.download_video = AsyncMock(return_value=source)
    service.video_service.create_video_clips = AsyncMock(
        return_value=[{"clip_id": 1, "filename": "new.mp4", "path": "new.mp4", "start_time": "00:10", "end_time": "00:15", "duration": 3.0}] if render_succeeds else None,
        side_effect=None if render_succeeds else RuntimeError("render failed"),
    )

    if partial:
        from src.youtube_source import SourceCoverageError, build_time_map, save_time_map

        save_time_map(source, build_time_map([(8, 12)]))
        with pytest.raises(SourceCoverageError, match="unchanged"):
            await service.regenerate_all_clips_for_task("task", None, None, None, "default")
        service.video_service.create_video_clips.assert_not_awaited()
        service.clip_repo.create_clip.assert_not_awaited()
    elif render_succeeds:
        await service.regenerate_all_clips_for_task("task", None, None, None, "default")
    else:
        with pytest.raises(RuntimeError, match="render failed"):
            await service.regenerate_all_clips_for_task("task", None, None, None, "default")

    assert not source.exists()
    assert not source.parent.exists()


@pytest.mark.parametrize("render_succeeds", [True, False])
async def test_caption_edit_removes_only_its_download(
    isolated_clip_edits, tmp_path, monkeypatch, render_succeeds
):
    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    monkeypatch.setattr("src.youtube_utils.get_config", lambda: config)
    source = downloaded_source(tmp_path)
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"saved clip")
    clip = {"id": "clip", "task_id": "task", "file_path": str(clip_path),
            "start_time": "00:00", "end_time": "00:01", "duration": 1.0}
    service = TaskService(db=None, config=config)
    service.clip_repo.get_clip_by_id = AsyncMock(return_value=clip)
    service.clip_repo.update_clip = AsyncMock()
    service.task_repo.get_task_by_id = AsyncMock(return_value={
        "source_url": SOURCE_URL, "source_type": "youtube",
    })
    service.cache_repo.get_cache = AsyncMock(return_value=None)
    service.video_service.download_video = AsyncMock(return_value=source)
    service._load_task_source_settings = AsyncMock(return_value={"output_format": "vertical"})

    def render(*args, **kwargs):
        if render_succeeds:
            args[3].write_bytes(b"clean clip")
        return render_succeeds

    def overlay(*args, **kwargs):
        output = tmp_path / "clips" / "edited.mp4"
        output.write_bytes(b"edited clip")
        return output

    monkeypatch.setattr(clip_service, "create_optimized_clip", render)
    monkeypatch.setattr(clip_service, "overlay_custom_captions", overlay)

    if render_succeeds:
        await service.update_clip_captions("task", "clip", "hello", "bottom", [])
    else:
        with pytest.raises(ValueError, match="Could not prepare the clip"):
            await service.update_clip_captions("task", "clip", "hello", "bottom", [])

    assert not source.exists()
    assert not source.parent.exists()
    assert clip_path.exists()


@pytest.mark.parametrize("geo_restricted", [False, True])
async def test_editor_preparation_reports_why_the_youtube_download_failed(tmp_path, monkeypatch, geo_restricted):
    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    clip = {"id": "clip", "task_id": "task", "filename": "clip.mp4", "file_path": str(tmp_path / "clip.mp4"), "text": ""}
    task = {"source_url": SOURCE_URL, "source_type": "youtube", "processing_mode": "fast"}

    async def download_video(*_args, errors=None, **_kwargs):
        if geo_restricted:
            from src.youtube_proxy import YouTubeGeoRestrictedError

            raise YouTubeGeoRestrictedError()
        errors.append("ERROR: [youtube] abcdefghijk: Sign in to confirm you’re not a bot. Use --cookies-from-browser")
        return None

    service = SimpleNamespace(
        clip_repo=SimpleNamespace(get_clip_by_id=AsyncMock(return_value=clip)),
        task_repo=SimpleNamespace(get_task_by_id=AsyncMock(return_value=task)),
        cache_repo=SimpleNamespace(get_cache=AsyncMock(return_value=None)),
        video_service=SimpleNamespace(download_video=download_video),
        config=SimpleNamespace(default_processing_mode="fast"),
        _build_cache_key=lambda *_: "cache-key",
        _media_limits=AsyncMock(return_value=(None, None)),
        _get_clip_source_ranges=lambda _: [(0.0, 1.0)],
        _load_task_source_settings=AsyncMock(return_value={}),
    )

    @asynccontextmanager
    async def sessions():
        yield SimpleNamespace(
            close=AsyncMock(), execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None)),
        )

    monkeypatch.setattr("src.database.AsyncSessionLocal", sessions)
    monkeypatch.setattr("src.services.task_service.TaskService", lambda _: service)

    await editor_service.prepare_editor({}, "task", "clip", "clip.mp4")

    state = await stored_state("task", "clip", "clip.mp4")
    assert state["status"] == "failed"
    if geo_restricted:
        assert "regional restrictions" in state["error"]
        assert "Upload the video file" in state["error"]
    else:
        assert "not a bot" in state["error"]
    assert "--cookies" not in state["error"]


def test_youtube_download_failure_messages():
    message = editor_service.youtube_download_failure
    assert "age-restricted" in message(["Sign in to confirm your age"])
    assert "private or no longer available" in message(["ERROR: Private video"])
    assert "rate limiting" in message(["HTTP Error 429: Too Many Requests"])
    assert message([]).endswith("Retry later.")


async def test_caption_edit_replaces_partial_cache_and_rejects_incomplete_download(
    isolated_clip_edits, tmp_path
):
    from src.youtube_source import SourceCoverageError, build_time_map, save_time_map

    config = Config()
    config.temp_dir = str(tmp_path)
    service = TaskService(db=None, config=config)
    cached, fresh, clip = (tmp_path / name for name in ("cached.mp4", "fresh.mp4", "clip.mp4"))
    for path in (cached, fresh, clip):
        path.touch()
    for path in (cached, fresh):
        save_time_map(path, build_time_map([(7, 19)]))
    service.clip_repo.get_clip_by_id = AsyncMock(return_value={
        "id": "clip", "task_id": "task", "file_path": str(clip),
        "start_time": "00:00", "end_time": "00:10", "duration": 10,
    })
    service.clip_repo.update_clip = AsyncMock()
    service.task_repo.get_task_by_id = AsyncMock(return_value={"source_url": SOURCE_URL, "source_type": "youtube"})
    service.cache_repo.get_cache = AsyncMock(return_value={"video_path": str(cached)})
    service.video_service.download_video = AsyncMock(return_value=fresh)
    service.video_service.prepare_source = AsyncMock(return_value=fresh)
    service._load_task_source_settings = AsyncMock(return_value={})
    with pytest.raises(SourceCoverageError, match="unchanged"):
        await service.update_clip_captions("task", "clip", "hello", "bottom", [])
    service.video_service.download_video.assert_awaited_once()
    service.clip_repo.update_clip.assert_not_awaited()

"""Audio that can't be extracted fails the task clearly and refunds it; the source is never sent instead."""

import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from src.config import Config, set_config_override
from src.errors import (
    MissingAudioError,
    NO_USABLE_AUDIO_MESSAGE,
    UnusableAudioError,
)
from src.media import transcription
from src.repositories.task_repository import TaskRepository
from src.services.video_service import VideoService
from tests.unit.test_billing_allowance import (  # noqa: F401 - fixture
    _SqlSession,
    _charge,
    _insert_task,
    allowance_db,
)
from tests.unit.test_task_service import build_task_service


def _failed_ffmpeg(command, timeout=900):
    return subprocess.CompletedProcess(command, 1, "", "Invalid data found when processing input")


@pytest.fixture
def provider_calls(monkeypatch):
    """Records anything handed to a transcription provider."""
    sent = []

    def record(provider):
        def submit(*args, **_kwargs):
            sent.append((provider, Path(args[1])))
            raise AssertionError(f"{provider} must not receive the source video")
        return submit

    monkeypatch.setattr(transcription, "_submit_and_wait_for_assemblyai_transcript", record("assemblyai"))
    monkeypatch.setattr(transcription, "_submit_and_wait_for_soniox_transcript", record("soniox"))
    return sent


@pytest.fixture
def runtime(tmp_path):
    config = Config()
    config.temp_dir = str(tmp_path)
    config.assembly_ai_api_key = "test-key"
    config.soniox_api_key = "test-key"
    set_config_override(config)
    yield config
    set_config_override(None)


@pytest.mark.parametrize("provider", ["assemblyai", "soniox"])
def test_failed_audio_extraction_never_sends_the_source_to_the_provider(
    tmp_path, monkeypatch, runtime, provider_calls, provider,
):
    runtime.transcription_provider = provider
    source = tmp_path / "talk.mp4"
    source.write_bytes(b"undecodable audio")
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: 0)
    monkeypatch.setattr(transcription, "run_ffmpeg_command", _failed_ffmpeg)
    # The container still lists an audio stream; it just can't be decoded.
    monkeypatch.setattr(transcription, "audio_stream_present", lambda _path: True)

    with pytest.raises(UnusableAudioError) as error:
        transcription.get_video_transcript(source)

    assert str(error.value) == NO_USABLE_AUDIO_MESSAGE
    assert provider_calls == []
    assert not (tmp_path / "talk.transcription.mp3").exists()


def test_failed_extraction_of_a_file_without_audio_says_there_is_no_audio_track(
    tmp_path, monkeypatch, runtime, provider_calls,
):
    source = tmp_path / "screen.mp4"
    source.write_bytes(b"video only")
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: None)
    monkeypatch.setattr(transcription, "run_ffmpeg_command", _failed_ffmpeg)
    monkeypatch.setattr(transcription, "audio_stream_present", lambda _path: False)

    with pytest.raises(MissingAudioError):
        transcription.get_video_transcript(source)
    assert provider_calls == []


def test_missing_ffmpeg_is_an_outage_not_a_reason_to_upload_the_source(
    tmp_path, monkeypatch, runtime, provider_calls,
):
    source = tmp_path / "talk.mp4"
    source.write_bytes(b"video")
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: 0)

    def no_ffmpeg(*_args, **_kwargs):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(transcription, "run_ffmpeg_command", no_ffmpeg)
    with pytest.raises(RuntimeError, match="ffmpeg is not available"):
        transcription.get_video_transcript(source)
    assert provider_calls == []


@pytest.mark.asyncio
async def test_unusable_audio_fails_the_task_with_its_message_and_refunds_the_minutes(
    tmp_path, monkeypatch, runtime, provider_calls, allowance_db,
):
    """The whole path: transcription fails, the task errors, the ledger refunds."""
    _insert_task(allowance_db, status="processing", duration=600)
    allowance_db.execute(text("ALTER TABLE tasks ADD COLUMN progress INTEGER"))
    allowance_db.execute(text("ALTER TABLE tasks ADD COLUMN progress_message TEXT"))
    await _charge(allowance_db, duration=600)
    ledger = _SqlSession(allowance_db)

    source = tmp_path / "talk.mp4"
    source.write_bytes(b"undecodable audio")
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: 0)
    monkeypatch.setattr(transcription, "run_ffmpeg_command", _failed_ffmpeg)
    monkeypatch.setattr(transcription, "audio_stream_present", lambda _path: True)

    service = build_task_service()

    async def pipeline(**_kwargs):
        await VideoService.generate_transcript(source)
        raise AssertionError("transcription should have failed")

    service.video_service.process_video_complete = AsyncMock(side_effect=pipeline)

    async def update_status(_db, task_id, status, **kwargs):
        if status != "error":
            return True
        # The production terminal write, which is where a failed task is refunded.
        # (SQLite has no ANY(), so the expected-status guard is left out.)
        kwargs.pop("expected_statuses", None)
        return await TaskRepository.update_task_status(ledger, task_id, status, **kwargs)

    service.task_repo.update_task_status = AsyncMock(side_effect=update_status)
    service.task_repo.update_task_runtime_metadata = AsyncMock()

    with pytest.raises(UnusableAudioError):
        await service.process_task(task_id="task-1", url="upload://talk.mp4", source_type="video_url")

    assert provider_calls == []
    task = allowance_db.execute(text("SELECT status, progress_message FROM tasks WHERE id = 'task-1'")).one()
    assert task.status == "error"
    assert task.progress_message == NO_USABLE_AUDIO_MESSAGE
    refunded_at = allowance_db.execute(text("SELECT refunded_at FROM minute_usage_events")).scalar()
    assert refunded_at is not None
    final_status = service.task_repo.update_task_status.await_args
    assert final_status.args[2] == "error"
    assert final_status.kwargs["progress_message"] == NO_USABLE_AUDIO_MESSAGE
    metadata = service.task_repo.update_task_runtime_metadata.await_args.kwargs
    assert metadata["error_code"] == "no_usable_audio"


def test_unusable_audio_is_user_input_that_the_worker_does_not_retry():
    from src.errors import UserInputError
    from src.services.task_service import classify_task_error, user_facing_error

    error = UnusableAudioError()
    assert isinstance(error, UserInputError)
    assert classify_task_error(error) == "no_usable_audio"
    assert user_facing_error(error) == NO_USABLE_AUDIO_MESSAGE


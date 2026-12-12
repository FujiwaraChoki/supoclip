import asyncio
import subprocess
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from fastapi import HTTPException

from src.api.routes import tasks
from src.config import set_config_override
from src.repositories import task_repository
from src.services.video_service import VideoService


@pytest.fixture
def creation(monkeypatch):
    billing = {"max_youtube_duration_seconds": 5400, "max_upload_duration_seconds": 5400}
    monkeypatch.setattr(tasks.BillingService, "assert_can_create_task", AsyncMock(return_value=billing))
    monkeypatch.setattr(tasks, "_get_user_id_from_headers", AsyncMock(return_value="user-1"))
    monkeypatch.setattr(tasks, "_save_task_source_metadata", AsyncMock())
    # Uploads have sound unless a test says otherwise.
    monkeypatch.setattr(tasks.VideoService, "probe_upload_has_audio", MagicMock(return_value=True))
    service = SimpleNamespace(
        video_service=VideoService(),
        create_task_with_source=AsyncMock(return_value="task-1"),
    )
    monkeypatch.setattr(tasks, "TaskService", lambda _db: service)
    queue = SimpleNamespace(enqueue_processing_job=AsyncMock(return_value="job-1"))
    request = SimpleNamespace(
        json=AsyncMock(return_value={"source": {"url": "https://youtu.be/abcdefghijk"}}),
        app=SimpleNamespace(state=SimpleNamespace(queue_adapter=queue)),
    )
    return request, service, queue, billing


@pytest.mark.asyncio
async def test_long_video_rejected_before_task_or_queue_creation(monkeypatch, creation):
    request, service, queue, _billing = creation
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 94 * 60}))
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "VIDEO_TOO_LONG"
    assert "90 minutes" in error.value.detail["message"]
    assert "No minutes were used" in error.value.detail["message"]
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_accepted_task_sends_task_created_without_the_url(monkeypatch, creation):
    request, _service, _queue, billing = creation
    billing["plan"] = "pro"
    request.headers = {"x-supoclip-client": "ios"}
    events = []
    monkeypatch.setattr(tasks, "capture_event", lambda *args: events.append(args))
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 600.4, "title": "T"}))

    await tasks.create_task(request, db=None)

    assert events == [(
        "task_created",
        "user-1",
        {
            "task_id": "task-1",
            "workflow": "highlights",
            "source_kind": "youtube",
            "source_duration_seconds": 601,
            "has_instructions": False,
            "plan": "pro",
            "client": "ios",
            "processing_mode": "fast",
            "output_format": "vertical",
            "clip_length": "auto",
        },
    )]


@pytest.mark.parametrize("change,expected_format", [
    ({}, "vertical"),
    ({"output_format": "vertical_split"}, "vertical_split"),
    ({"output_format": "original"}, "original"),
])
async def test_create_task_checks_output_format_before_and_during_admission(monkeypatch, creation, change, expected_format):
    request, service, queue, _billing = creation
    request.headers = {}
    request.json.return_value = {**request.json.return_value, **change}
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 600}))
    monkeypatch.setattr(tasks, "generation_allowance_guard", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(tasks, "source_admission_lock", lambda *args: nullcontext())

    async def lookup(_db, _user_id, _source_key, *, output_format, **_kwargs):
        if output_format == "vertical":
            return SimpleNamespace(id="existing", job_id="existing-job")
        return None

    find = AsyncMock(side_effect=lookup)
    monkeypatch.setattr(tasks.TaskRepository, "find_active_source_task", find)
    result = await tasks.create_task(request, db=object())

    assert all(call.kwargs["output_format"] == expected_format for call in find.await_args_list)
    if not change:
        assert result["task_id"] == "existing" and result["duplicate"] is True
        assert find.await_count == 1
        service.create_task_with_source.assert_not_awaited()
        queue.enqueue_processing_job.assert_not_awaited()
    else:
        assert result["task_id"] == "task-1"
        assert find.await_count == 2
        kwargs = service.create_task_with_source.await_args.kwargs
        assert kwargs["source_metadata"] == {
            "source_key": "youtube:abcdefghijk", "output_format": expected_format, "clip_length": "auto",
        }
        queue.enqueue_processing_job.assert_awaited_once()


@pytest.mark.parametrize("status", ["queued", "processing"])
async def test_cancel_task_commits_the_guarded_status_update_before_returning(monkeypatch, status):
    monkeypatch.setattr(tasks, "_require_task_owner", AsyncMock(return_value={"status": status}))
    redis = SimpleNamespace(setex=AsyncMock(), aclose=AsyncMock())
    monkeypatch.setattr(tasks.redis, "Redis", lambda **_kwargs: redis)
    refund = AsyncMock()
    monkeypatch.setattr(task_repository, "refund_failed_minute_usage", refund)
    db = SimpleNamespace(info={}, execute=AsyncMock(return_value=SimpleNamespace(rowcount=1)), commit=AsyncMock())

    result = await tasks.cancel_task("task-1", request=object(), db=db)

    assert result == {"message": "Task cancellation requested"}
    statement, params = db.execute.await_args.args
    assert "UPDATE tasks SET status = :status" in str(statement)
    assert "status = ANY(:expected_statuses)" in str(statement)
    assert params["status"] == "cancelled"
    assert params["expected_statuses"] == ["queued", "processing"]
    redis.setex.assert_awaited_once_with("task_cancel:task-1", 3600, "1")
    refund.assert_awaited_once_with(db, "task-1")
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rejected_task_sends_no_task_created(monkeypatch, creation):
    request, _service, _queue, _billing = creation
    events = []
    monkeypatch.setattr(tasks, "capture_event", lambda *args: events.append(args))
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 94 * 60}))
    with pytest.raises(HTTPException):
        await tasks.create_task(request, db=None)
    assert events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("limit,duration", [(5400, 5400), (10800, 94 * 60)])
async def test_plan_boundary_and_longer_entitlement_are_accepted(monkeypatch, creation, limit, duration):
    request, service, queue, billing = creation
    billing["max_youtube_duration_seconds"] = limit
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": duration, "title": "Verified title"}))
    result = await tasks.create_task(request, db=None)
    assert result["task_id"] == "task-1"
    assert service.create_task_with_source.await_args.kwargs["title"] == "Verified title"
    assert service.create_task_with_source.await_args.kwargs["source_duration_seconds"] == duration
    # The allowance check inside the guard is sized to the whole video.
    assert tasks.BillingService.assert_can_create_task.await_args.args[-1] == duration
    queue.enqueue_processing_job.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metadata,status,code",
    [
        # No provider answered: a fetch failure.
        (None, 503, "VIDEO_METADATA_UNAVAILABLE"),
        # A provider answered without a usable length.
        ({}, 422, "VIDEO_DURATION_UNAVAILABLE"),
        ({"duration": None}, 422, "VIDEO_DURATION_UNAVAILABLE"),
        ({"duration": 0}, 422, "VIDEO_DURATION_UNAVAILABLE"),
        ({"duration": -1}, 422, "VIDEO_DURATION_UNAVAILABLE"),
        ({"duration": float("nan")}, 422, "VIDEO_DURATION_UNAVAILABLE"),
        ({"duration": True}, 422, "VIDEO_DURATION_UNAVAILABLE"),
    ],
)
async def test_unverifiable_duration_does_not_consume_generation(monkeypatch, creation, metadata, status, code):
    request, service, queue, _billing = creation
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value=metadata))
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == status
    assert error.value.detail["code"] == code
    assert "No minutes were used" in error.value.detail["message"]
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_metadata_error_does_not_leak_provider_details(monkeypatch, creation):
    request, service, queue, _billing = creation
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(side_effect=RuntimeError("secret provider details")))
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "VIDEO_METADATA_UNAVAILABLE"
    assert "timed out" not in error.value.detail["message"]
    assert "secret provider details" not in str(error.value.detail)
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [None, "60"])
async def test_youtube_preflight_timeout_default_and_override(monkeypatch, configured):
    if configured is None:
        monkeypatch.delenv("YOUTUBE_PREFLIGHT_TIMEOUT_SECONDS", raising=False)
        expected = 30.0
    else:
        monkeypatch.setenv("YOUTUBE_PREFLIGHT_TIMEOUT_SECONDS", configured)
        expected = float(configured)
    set_config_override(None)
    captured = {}

    async def fake_wait_for(awaitable, timeout):
        captured["timeout"] = timeout
        return await awaitable

    monkeypatch.setattr(tasks.asyncio, "wait_for", fake_wait_for)
    monkeypatch.setattr(
        tasks,
        "async_get_youtube_video_info",
        AsyncMock(return_value={"duration": 20, "title": "Ok"}),
    )
    result = await tasks._preflight_youtube_source("https://youtu.be/abcdefghijk", 5400)
    assert captured["timeout"] == expected
    assert result["duration"] == 20


@pytest.mark.asyncio
async def test_youtube_preflight_timeout_returns_a_clear_error(monkeypatch):
    monkeypatch.setenv("YOUTUBE_PREFLIGHT_TIMEOUT_SECONDS", "0.05")
    set_config_override(None)

    async def slow(_url, **_kwargs):
        await asyncio.sleep(2)
        return {"duration": 10, "secret": "secret provider details"}

    monkeypatch.setattr(tasks, "async_get_youtube_video_info", slow)
    with pytest.raises(HTTPException) as error:
        await tasks._preflight_youtube_source("https://youtu.be/abcdefghijk", 5400)
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "VIDEO_METADATA_TIMEOUT"
    message = error.value.detail["message"]
    assert "timed out" in message
    assert "No minutes were used" in message
    assert "secret provider details" not in message


@pytest.mark.asyncio
async def test_upload_is_probed_instead_of_requesting_youtube_metadata(monkeypatch, creation):
    request, service, _queue, _billing = creation
    request.json.return_value = {"source": {"url": "upload://video.mp4"}}
    metadata = AsyncMock()
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", metadata)
    probe = MagicMock(return_value=600.4)
    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", probe)
    result = await tasks.create_task(request, db=None)
    assert result["task_id"] == "task-1"
    metadata.assert_not_awaited()
    probe.assert_called_once_with("upload://video.mp4", "user-1")
    assert service.create_task_with_source.await_args.kwargs["source_duration_seconds"] == 601


@pytest.mark.asyncio
@pytest.mark.parametrize("probe,code", [
    (MagicMock(side_effect=RuntimeError("unreadable")), "VIDEO_METADATA_UNAVAILABLE"),
    (MagicMock(return_value=0.0), "VIDEO_METADATA_UNAVAILABLE"),
    (MagicMock(return_value=5401.0), "VIDEO_TOO_LONG"),
])
async def test_unreadable_or_long_upload_uses_no_minutes(monkeypatch, creation, probe, code):
    request, service, queue, _billing = creation
    request.json.return_value = {"source": {"url": "upload://video.mp4"}}
    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", probe)
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == code
    assert "No minutes were used" in error.value.detail["message"]
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_upload_without_audio_is_rejected_before_charge_or_queue(monkeypatch, creation):
    request, service, queue, _billing = creation
    request.json.return_value = {"source": {"url": "upload://video.mp4"}}
    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", MagicMock(return_value=120.0))
    monkeypatch.setattr(tasks.VideoService, "probe_upload_has_audio", MagicMock(return_value=False))
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "VIDEO_NO_AUDIO"
    assert "no audio track" in error.value.detail["message"]
    assert "No minutes were used" in error.value.detail["message"]
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()
    # The plan check runs first. The duration-sized charge check must not.
    assert tasks.BillingService.assert_can_create_task.await_args_list == [call("user-1")]


@pytest.mark.asyncio
@pytest.mark.parametrize("probe_results", [[True], [None, True]])
async def test_upload_with_audio_queues_even_after_one_failed_audio_probe(monkeypatch, creation, probe_results):
    request, service, queue, _billing = creation
    request.json.return_value = {"source": {"url": "upload://video.mp4"}}
    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", MagicMock(return_value=90.0))
    probe = MagicMock(side_effect=probe_results)
    monkeypatch.setattr(tasks.VideoService, "probe_upload_has_audio", probe)
    sleep = AsyncMock()
    monkeypatch.setattr(tasks.asyncio, "sleep", sleep)
    result = await tasks.create_task(request, db=None)
    assert result["task_id"] == "task-1"
    assert probe.call_count == len(probe_results)
    # A second attempt waits a moment first; a first answer doesn't wait at all.
    assert sleep.await_args_list == [call(tasks.UPLOAD_AUDIO_PROBE_BACKOFF_SECONDS)] * (len(probe_results) - 1)
    service.create_task_with_source.assert_awaited()
    queue.enqueue_processing_job.assert_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, OSError("signed URL refused")])
async def test_upload_whose_audio_probe_keeps_erroring_is_accepted_for_the_worker_to_check(
    monkeypatch, creation, failure,
):
    # A probe that errors says nothing about the file. Refusing would reject a
    # valid upload over our own blip; the worker probes it again, and a file
    # without usable audio fails there with its minutes refunded.
    request, service, queue, _billing = creation
    request.json.return_value = {"source": {"url": "upload://video.mp4"}}
    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", MagicMock(return_value=90.0))
    probe = MagicMock(side_effect=failure) if isinstance(failure, Exception) else MagicMock(return_value=None)
    monkeypatch.setattr(tasks.VideoService, "probe_upload_has_audio", probe)
    sleep = AsyncMock()
    monkeypatch.setattr(tasks.asyncio, "sleep", sleep)
    result = await tasks.create_task(request, db=None)
    assert result["task_id"] == "task-1"
    assert probe.call_count == tasks.UPLOAD_AUDIO_PROBE_ATTEMPTS == 2
    sleep.assert_awaited_once_with(tasks.UPLOAD_AUDIO_PROBE_BACKOFF_SECONDS)
    service.create_task_with_source.assert_awaited()
    queue.enqueue_processing_job.assert_awaited()


@pytest.mark.asyncio
async def test_a_definite_no_audio_answer_after_a_blip_is_still_refused(monkeypatch, creation):
    request, service, queue, _billing = creation
    request.json.return_value = {"source": {"url": "upload://video.mp4"}}
    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", MagicMock(return_value=90.0))
    monkeypatch.setattr(tasks.VideoService, "probe_upload_has_audio", MagicMock(side_effect=[None, False]))
    monkeypatch.setattr(tasks.asyncio, "sleep", AsyncMock())
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "VIDEO_NO_AUDIO"
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_upload_that_is_too_slow_to_read_is_not_called_unplayable(monkeypatch, creation):
    request, service, queue, _billing = creation
    request.json.return_value = {"source": {"url": "upload://video.mp4"}}

    def probe(*_args):
        raise subprocess.TimeoutExpired(["ffprobe"], 40)

    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", staticmethod(probe))
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "VIDEO_PROBE_TIMEOUT"
    message = error.value.detail["message"]
    assert "took too long" in message
    assert "playable" not in message
    assert "No minutes were used" in message
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("preset", ["auto", "short", "medium", "long"])
async def test_clip_length_is_persisted_and_queued(monkeypatch, creation, preset):
    request, _, queue, _ = creation
    request.json.return_value["clip_length"] = preset
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 300}))
    await tasks.create_task(request, db=None)
    assert tasks._save_task_source_metadata.await_args.args[1]["clip_length"] == preset
    assert queue.enqueue_processing_job.await_args.args[-1] == preset


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [None, True, 30, "custom", {}])
async def test_invalid_clip_length_rejected_before_billing_or_download(monkeypatch, creation, value):
    request, service, queue, _ = creation
    request.json.return_value["clip_length"] = value
    preflight = AsyncMock()
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", preflight)
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.status_code == 422
    tasks.BillingService.assert_can_create_task.assert_not_awaited()
    service.create_task_with_source.assert_not_awaited()
    queue.enqueue_processing_job.assert_not_awaited()
    preflight.assert_not_awaited()


@pytest.mark.asyncio
async def test_self_host_accepts_long_youtube_stream_and_upload_videos(monkeypatch, creation):
    request, service, queue, billing = creation
    billing["max_youtube_duration_seconds"] = None
    billing["max_upload_duration_seconds"] = None
    six_hours = 6 * 3600

    monkeypatch.setattr(
        tasks,
        "async_get_youtube_video_info",
        AsyncMock(return_value={"duration": six_hours, "title": "Long YouTube"}),
    )
    yt_result = await tasks.create_task(request, db=None)
    assert yt_result["task_id"] == "task-1"
    assert service.create_task_with_source.await_args.kwargs["source_duration_seconds"] == six_hours

    request.json.return_value = {"source": {"url": "https://www.twitch.tv/videos/123456"}}
    monkeypatch.setattr(
        tasks,
        "fetch_stream_info",
        lambda *_args, **_kwargs: {"duration": six_hours, "title": "Long VOD"},
    )
    stream_result = await tasks.create_task(request, db=None)
    assert stream_result["task_id"] == "task-1"
    assert service.create_task_with_source.await_args.kwargs["source_duration_seconds"] == six_hours

    request.json.return_value = {"source": {"url": "upload://long-recording.mp4"}}
    monkeypatch.setattr(tasks.VideoService, "probe_upload_duration", MagicMock(return_value=float(six_hours)))
    upload_result = await tasks.create_task(request, db=None)
    assert upload_result["task_id"] == "task-1"
    assert service.create_task_with_source.await_args.kwargs["source_duration_seconds"] == six_hours
    assert queue.enqueue_processing_job.await_count == 3

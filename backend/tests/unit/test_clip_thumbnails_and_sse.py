"""Unit tests for WebP clip thumbnails, sidecar upload, and compact deduplicated SSE."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import clip_thumbnails
from src.api.routes import tasks as tasks_route
from src.auth_headers import AuthContext
from src.media_storage import SIDECARS


def _generate_test_mp4(target: Path, *, duration: float = 1.5) -> Path:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=540x960:rate=30:duration={duration}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-y",
        str(target),
    ]
    subprocess.run(cmd, check=True)
    return target


def test_normalize_width_and_urls():
    assert clip_thumbnails.normalize_thumbnail_width(None) == 360
    assert clip_thumbnails.normalize_thumbnail_width(350) == 360
    assert clip_thumbnails.normalize_thumbnail_width(200) == 180
    assert clip_thumbnails.normalize_thumbnail_width(720) == 720

    url = clip_thumbnails.clip_thumbnail_url("task-1", "clip-1", "clip_1.mp4")
    assert url.startswith("/tasks/task-1/clips/clip-1/thumbnail?v=")
    shared_url = clip_thumbnails.clip_thumbnail_url(
        "task-1", "clip-1", "clip_1.mp4", share_token="tok-1"
    )
    assert shared_url.startswith("/tasks/shared/tok-1/clips/clip-1/thumbnail?v=")


def test_sidecars_preserve_legacy_indices_and_include_thumb_webp():
    assert SIDECARS[0] == ".source_map.json"
    assert SIDECARS[1] == ".transcript_cache.json"
    assert ".thumb.webp" in SIDECARS


def test_clip_thumbnail_lazy_extraction_sidecar_and_304(tmp_path, monkeypatch):
    mp4 = _generate_test_mp4(tmp_path / "clip_1.mp4")
    monkeypatch.setattr(
        clip_thumbnails,
        "get_config",
        lambda: SimpleNamespace(temp_dir=str(tmp_path)),
    )

    app = FastAPI()
    app.include_router(tasks_route.router)

    fake_db = MagicMock()
    fake_db.close = AsyncMock()
    app.dependency_overrides[tasks_route.get_db] = lambda: fake_db

    clip = {
        "id": "clip-1",
        "task_id": "task-1",
        "filename": "clip_1.mp4",
        "file_path": str(mp4),
    }
    monkeypatch.setattr(
        tasks_route,
        "_get_auth_context",
        AsyncMock(return_value=AuthContext(user_id="user-1", team_id=None)),
    )
    monkeypatch.setattr(
        "src.repositories.task_repository.TaskRepository.get_task_by_id",
        AsyncMock(return_value={"id": "task-1", "user_id": "user-1", "status": "completed"}),
    )
    monkeypatch.setattr(
        "src.repositories.task_repository.TaskRepository.get_shared_access",
        AsyncMock(return_value=("task-1", None)),
    )
    monkeypatch.setattr(
        "src.repositories.clip_repository.ClipRepository.get_clip_by_id",
        AsyncMock(return_value=clip),
    )

    client = TestClient(app)

    # 1. Lazy WebP extraction on authenticated endpoint
    resp = client.get("/tasks/task-1/clips/clip-1/thumbnail?v=abc12345")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/webp"
    assert resp.headers["cache-control"] == "private, max-age=86400, immutable"
    assert resp.content[:4] == b"RIFF" and resp.content[8:12] == b"WEBP"
    assert len(resp.content) < mp4.stat().st_size / 5
    assert fake_db.close.await_count >= 1
    etag = resp.headers["etag"]

    # 2. Conditional 304 short-circuits BEFORE reading or generating bytes
    called = False

    def _should_not_run(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("Thumbnail generator should not run on 304")

    monkeypatch.setattr(tasks_route, "resolve_or_generate_clip_thumbnail", _should_not_run)
    resp_304 = client.get(
        "/tasks/task-1/clips/clip-1/thumbnail?v=abc12345",
        headers={"If-None-Match": etag},
    )
    assert resp_304.status_code == 304
    assert resp_304.content == b""
    assert not called

    # 3. Restore generator and verify shared endpoint returns public Cache-Control
    monkeypatch.setattr(
        tasks_route,
        "resolve_or_generate_clip_thumbnail",
        clip_thumbnails.resolve_or_generate_clip_thumbnail,
    )
    shared_resp = client.get("/tasks/shared/tok-1/clips/clip-1/thumbnail?v=abc12345")
    assert shared_resp.status_code == 200
    assert shared_resp.headers["content-type"] == "image/webp"
    assert shared_resp.headers["cache-control"] == "public, max-age=86400, immutable"

    # Studio replaces the file without changing the clip's public name.
    replacement = tmp_path / "edited.mp4"
    replacement.write_bytes(mp4.read_bytes())
    clip["file_path"] = str(replacement)
    changed = client.get(
        "/tasks/task-1/clips/clip-1/thumbnail",
        headers={"If-None-Match": etag},
    )
    assert changed.status_code == 200
    assert changed.headers["etag"] != etag
    clip["file_path"] = str(mp4)

    # 4. Pre-generated .thumb.webp sidecar bypasses ffmpeg completely
    sidecar = mp4.with_suffix(".thumb.webp")
    sidecar_payload = b"RIFF\x10\x00\x00\x00WEBPVP8 fake-sidecar"
    sidecar.write_bytes(sidecar_payload)

    def _no_ffmpeg(*_args, **_kwargs):
        raise AssertionError("ffmpeg should not run when .thumb.webp sidecar exists")

    monkeypatch.setattr(clip_thumbnails, "_run_ffmpeg_thumbnail", _no_ffmpeg)
    sidecar_bytes, media_type = clip_thumbnails.resolve_or_generate_clip_thumbnail(
        clip, width=360, temp_dir=tmp_path
    )
    assert media_type == "image/webp"
    assert sidecar_bytes == sidecar_payload


def test_build_public_task_includes_shared_thumbnail_url():
    public_task = tasks_route._build_public_task(
        {
            "id": "task-1",
            "source_title": "Demo",
            "source_type": "youtube",
            "status": "completed",
            "clips_count": 1,
            "created_at": "2026-12-09T00:00:00Z",
            "updated_at": "2026-12-09T00:01:00Z",
            "clips": [
                {
                    "id": "clip-1",
                    "filename": "clip_1.mp4",
                    "file_path": "/private/clip_1.mp4",
                    "clip_order": 1,
                    "text": "Clip text",
                }
            ],
        },
        "share-tok",
    )
    assert public_task["clips"][0]["thumbnail_url"].startswith(
        "/tasks/shared/share-tok/clips/clip-1/thumbnail?v="
    )


@pytest.mark.asyncio
async def test_sse_progress_deduplicates_and_compacts_clip_ready(monkeypatch):
    class FakeSessionCtx:
        async def __aenter__(self):
            return MagicMock()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(tasks_route, "AsyncSessionLocal", lambda: FakeSessionCtx())
    monkeypatch.setattr(
        tasks_route,
        "_require_task_reader",
        AsyncMock(
            return_value={
                "id": "task-1",
                "status": "processing",
                "progress": 10,
                "progress_message": "Starting...",
            }
        ),
    )

    fake_redis = MagicMock()
    fake_redis.aclose = AsyncMock()
    monkeypatch.setattr(tasks_route.redis, "Redis", lambda **_kwargs: fake_redis)

    async def fake_subscribe(_client, _task_id):
        # Exact duplicate of initial status -> should be skipped!
        yield {"task_id": "task-1", "status": "processing", "progress": 10, "message": "Starting..."}
        # Real progress advance -> emitted
        yield {"task_id": "task-1", "status": "processing", "progress": 50, "message": "Rendering..."}
        # Duplicate 50% tick -> skipped!
        yield {"task_id": "task-1", "status": "processing", "progress": 50, "message": "Rendering..."}
        # clip_ready with internal & verbose fields -> stripped + thumbnail_url added
        yield {
            "task_id": "task-1",
            "event_type": "clip_ready",
            "clip_index": 1,
            "total_clips": 2,
            "clip": {
                "id": "clip-1",
                "filename": "clip_1.mp4",
                "file_path": "/secret/path/clip_1.mp4",
                "clip_order": 1,
                "duration": 25.0,
                "reasoning": "Long internal reasoning " * 10,
                "caption_settings": {"font_size": 24},
                "part_number": None,
                "video_url": "/tasks/task-1/clips/clip-1/file",
            },
        }
        # Terminal event -> emitted + close
        yield {"task_id": "task-1", "status": "completed", "progress": 100, "message": "Done!"}

    monkeypatch.setattr(tasks_route.ProgressTracker, "subscribe_to_progress", staticmethod(fake_subscribe))

    response = await tasks_route.get_task_progress_sse("task-1", object())
    assert response.headers["cache-control"] == "no-cache, no-transform"
    assert response.headers["x-accel-buffering"] == "no"

    events = []
    async for ev in response.body_iterator:
        events.append(ev)

    assert [e["event"] for e in events] == ["status", "progress", "clip_ready", "progress", "close"]
    # Compact JSON (no spaces after ':' or ',')
    assert ": " not in events[0]["data"]
    clip_event = json.loads(events[2]["data"])
    assert "file_path" not in clip_event["clip"]
    assert "reasoning" not in clip_event["clip"]
    assert "caption_settings" not in clip_event["clip"]
    assert "part_number" not in clip_event["clip"]
    assert clip_event["clip"]["thumbnail_url"].startswith("/tasks/task-1/clips/clip-1/thumbnail?v=")

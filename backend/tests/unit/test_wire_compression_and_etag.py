"""Unit tests for HTTP response compression, conditional ETag/304, and lean task queries."""

from __future__ import annotations

import asyncio
import gzip
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import brotli
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.testclient import TestClient

from src.api.compression import CompressionMiddleware, select_encoding
from src.api.http_cache import compute_etag, etag_matches, json_response_with_etag
from src.api.routes import tasks as tasks_route
from src.repositories.task_repository import TaskRepository
from src.services.task_service import TaskService


def _make_sample_task(clip_count: int = 8) -> dict:
    now = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
    clips = [
        {
            "id": f"clip-{i}",
            "filename": f"clip_{i}.mp4",
            "file_path": f"/tmp/clips/clip_{i}.mp4",
            "start_time": f"00:{i:02d}:00",
            "end_time": f"00:{i:02d}:45",
            "duration": 45.0,
            "text": ("This is a synthetic clip transcript segment for benchmarking wire bytes. " * 6).strip(),
            "relevance_score": 0.92,
            "reasoning": "Strong opening hook with concise payoff and clear pacing across the segment. " * 3,
            "clip_order": i,
            "created_at": now.isoformat(),
            "video_url": f"/tasks/task-1/clips/clip-{i}/file",
            "virality_score": 90 - i,
            "hook_score": 88,
            "engagement_score": 85,
            "value_score": 82,
            "shareability_score": 84,
            "hook_type": "curiosity",
            "hook_title": f"Clip Hook #{i}",
            "workflow_role": "highlight",
            "part_number": None,
            "workflow_meta": {"title": f"Clip Hook #{i}", "points": [{"label": "Intro", "output_start": 0.0}]},
        }
        for i in range(1, clip_count + 1)
    ]
    return {
        "id": "task-1",
        "user_id": "user-1",
        "team_id": None,
        "source_id": "source-1",
        "source_title": "Synthetic Benchmark Video",
        "source_type": "youtube",
        "status": "completed",
        "progress": 100,
        "progress_message": "Complete!",
        "generated_clips_ids": [c["id"] for c in clips],
        "font_family": "TikTokSans-Regular",
        "font_size": 24,
        "font_color": "#FFFFFF",
        "caption_template": "default",
        "include_broll": False,
        "processing_mode": "fast",
        "cache_hit": False,
        "error_code": None,
        "stage_timings_json": json.dumps({"download": 1.2, "transcribe": 3.4, "analyze": 2.1, "render": 8.5}),
        "started_at": now,
        "completed_at": now,
        "completion_notification_sent_at": None,
        "source_url": "https://example.com/watch?v=demo12345",
        "source_duration_seconds": 600,
        "share_enabled": False,
        "workflow": "highlights",
        "workflow_options": {},
        "workflow_plan": None,
        "edit_style": None,
        "preview": None,
        "created_at": now,
        "updated_at": now,
        "_clips": clips,
    }


def test_select_encoding_respects_preference_and_weights():
    assert select_encoding("gzip, deflate, br") == "br"
    assert select_encoding("gzip, deflate") == "gzip"
    assert select_encoding("br;q=0.5, gzip;q=1.0") == "gzip"
    assert select_encoding("br;q=0, gzip;q=0.8") == "gzip"
    assert select_encoding("br;q=0, gzip;q=0") is None
    assert select_encoding("identity") is None
    assert select_encoding("*") == "br"
    assert select_encoding("*", brotli_available=False) == "gzip"
    assert select_encoding("x-gzip") == "gzip"


def test_etag_matching_rfc9110():
    tag = compute_etag(b'{"ok":true}')
    assert tag.startswith('W/"')
    assert etag_matches(tag, tag)
    assert etag_matches(tag[2:], tag)  # strong vs weak comparison
    assert etag_matches(f'"other", {tag}', tag)
    assert etag_matches("*", tag)
    assert not etag_matches('"different"', tag)
    assert not etag_matches(None, tag)


def test_compression_middleware_brotli_gzip_and_streaming_safety():
    app = FastAPI()
    app.add_middleware(CompressionMiddleware, minimum_size=512)

    large_payload = {"items": [{"id": i, "text": "repeated content " * 8} for i in range(40)]}

    @app.get("/large")
    async def large(request: Request):
        return json_response_with_etag(request, large_payload, weak=False)

    @app.get("/small")
    async def small():
        return {"ok": True}

    @app.get("/sse")
    async def sse():
        async def gen():
            yield b"event: status\ndata: {\"progress\":10}\n\n"
            yield b"event: progress\ndata: {\"progress\":100}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/video")
    async def video():
        return Response(content=b"\x00" * 4096, media_type="video/mp4")

    @app.get("/stream-json")
    async def stream_json():
        async def gen():
            for i in range(30):
                yield f'{{"idx":{i},"pad":"{"x" * 60}"}}\n'.encode()

        return StreamingResponse(gen(), media_type="application/json")

    client = TestClient(app)

    # Brotli compression + ETag weakening + Vary header
    br_resp = client.get("/large", headers={"Accept-Encoding": "gzip, br"})
    assert br_resp.status_code == 200
    assert br_resp.headers["content-encoding"] == "br"
    assert "Accept-Encoding" in br_resp.headers["vary"]
    assert br_resp.headers["etag"].startswith('W/"')
    assert br_resp.json() == large_payload
    raw_len = len(json.dumps(large_payload, separators=(",", ":")).encode())
    wire_br_len = int(br_resp.headers["content-length"])
    assert wire_br_len < raw_len / 5

    # Conditional 304 Not Modified using the returned ETag
    not_mod = client.get(
        "/large",
        headers={"Accept-Encoding": "gzip, br", "If-None-Match": br_resp.headers["etag"]},
    )
    assert not_mod.status_code == 304
    assert not_mod.content == b""
    assert "content-encoding" not in not_mod.headers

    # GZip compression when client does not advertise br
    gz_resp = client.get("/large", headers={"Accept-Encoding": "gzip"})
    assert gz_resp.status_code == 200
    assert gz_resp.headers["content-encoding"] == "gzip"
    assert gz_resp.json() == large_payload
    assert int(gz_resp.headers["content-length"]) < raw_len / 4

    # Small responses stay uncompressed
    small_resp = client.get("/small", headers={"Accept-Encoding": "br, gzip"})
    assert small_resp.status_code == 200
    assert "content-encoding" not in small_resp.headers
    assert "Accept-Encoding" in small_resp.headers["vary"]

    # SSE streams are NEVER compressed or buffered
    sse_resp = client.get("/sse", headers={"Accept-Encoding": "br, gzip"})
    assert sse_resp.status_code == 200
    assert "content-encoding" not in sse_resp.headers
    assert "event: status" in sse_resp.text

    # Binary media is NEVER compressed
    vid_resp = client.get("/video", headers={"Accept-Encoding": "br, gzip"})
    assert vid_resp.status_code == 200
    assert "content-encoding" not in vid_resp.headers
    assert len(vid_resp.content) == 4096

    # Multi-chunk streaming JSON compresses incrementally
    stream_resp = client.get("/stream-json", headers={"Accept-Encoding": "br"})
    assert stream_resp.status_code == 200
    assert stream_resp.headers["content-encoding"] == "br"
    assert '"idx":29' in stream_resp.text
    assert brotli.decompress(brotli.compress(b"ok")) == b"ok"
    assert gzip.decompress(gzip.compress(b"ok")) == b"ok"


@pytest.mark.asyncio
async def test_get_task_reuses_authorized_row_and_supports_summary_and_etag(monkeypatch):
    sample = _make_sample_task(clip_count=6)
    clips = sample.pop("_clips")

    app = FastAPI()
    app.add_middleware(CompressionMiddleware, minimum_size=512)
    app.include_router(tasks_route.router)

    fake_db = MagicMock()
    fake_db.close = AsyncMock()
    app.dependency_overrides[tasks_route.get_db] = lambda: fake_db

    get_task_by_id = AsyncMock(return_value=dict(sample))
    get_clips_by_task = AsyncMock(return_value=[dict(c) for c in clips])
    get_clips_count = AsyncMock(return_value=len(clips))
    load_source_metadata = AsyncMock(return_value={"output_format": "vertical", "add_subtitles": True})

    from src.auth_headers import AuthContext

    monkeypatch.setattr(tasks_route, "_get_auth_context", AsyncMock(return_value=AuthContext(user_id="user-1", team_id=None)))
    monkeypatch.setattr(TaskService, "_load_task_source_settings", AsyncMock(return_value={"output_format": "vertical", "add_subtitles": True, "clip_length": "auto"}))
    monkeypatch.setattr("src.repositories.task_repository.TaskRepository.get_task_by_id", get_task_by_id)
    monkeypatch.setattr("src.repositories.task_repository.TaskRepository.load_source_metadata", load_source_metadata)
    monkeypatch.setattr("src.repositories.clip_repository.ClipRepository.get_clips_by_task", get_clips_by_task)
    monkeypatch.setattr("src.repositories.clip_repository.ClipRepository.get_clips_count", get_clips_count)
    monkeypatch.setattr("src.media_storage.MediaStorage.caption_settings", lambda self, ref: {"position_y": 0.72})

    fake_store = SimpleNamespace(unapplied_clip_ids=AsyncMock(return_value={"clip-2"}))
    monkeypatch.setattr("src.editor_state.get_store", lambda: fake_store)

    client = TestClient(app)

    # Full request with include_unapplied_edits=1: only 1 get_task_by_id call!
    resp = client.get("/tasks/task-1?include_unapplied_edits=1", headers={"Accept-Encoding": "br"})
    assert resp.status_code == 200
    assert resp.headers["content-encoding"] == "br"
    assert resp.headers["cache-control"] == "private, no-cache"
    assert get_task_by_id.await_count == 1
    body = resp.json()
    assert len(body["clips"]) == 6
    assert body["clips"][1]["has_unapplied_edits"] is True
    assert "has_unapplied_edits" not in body["clips"][0]

    # Second poll with If-None-Match -> 304 Not Modified (0 bytes!)
    resp_304 = client.get(
        "/tasks/task-1?include_unapplied_edits=1",
        headers={"Accept-Encoding": "br", "If-None-Match": resp.headers["etag"]},
    )
    assert resp_304.status_code == 304
    assert resp_304.content == b""

    # include_clips=0 omits clips array and avoids get_clips_by_task
    get_clips_by_task.reset_mock()
    no_clips = client.get("/tasks/task-1?include_clips=0")
    assert no_clips.status_code == 200
    assert "clips" not in no_clips.json()
    assert no_clips.json()["clips_count"] == 6
    assert get_clips_by_task.await_count == 0

    # view=summary omits heavy diagnostic & per-clip reasoning/caption_settings fields
    summary = client.get("/tasks/task-1?view=summary")
    assert summary.status_code == 200
    summary_body = summary.json()
    assert "stage_timings_json" not in summary_body
    assert "generated_clips_ids" not in summary_body
    assert "reasoning" not in summary_body["clips"][0]
    assert "caption_settings" not in summary_body["clips"][0]

    # GET /tasks/{id}/clips uses get_task_clips directly (no load_source_metadata!)
    load_source_metadata.reset_mock()
    get_task_by_id.reset_mock()
    clips_resp = client.get("/tasks/task-1/clips", headers={"Accept-Encoding": "br"})
    assert clips_resp.status_code == 200
    assert clips_resp.headers["content-encoding"] == "br"
    assert get_task_by_id.await_count == 1  # only from _require_task_reader
    assert load_source_metadata.await_count == 0
    assert clips_resp.json()["total_clips"] == 6
    assert clips_resp.json()["clips"][1]["has_unapplied_edits"] is True


@pytest.mark.asyncio
async def test_hydrate_clips_runs_caption_settings_concurrently(monkeypatch):
    service = TaskService(MagicMock())
    clips = [{"id": f"c{i}", "file_path": f"/tmp/c{i}.mp4"} for i in range(5)]

    active = 0
    max_active = 0

    async def fake_run_in_thread(fn, *args):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        active -= 1
        return {"ref": args[0]}

    monkeypatch.setattr("src.services.task_service.run_in_thread", fake_run_in_thread)

    hydrated = await service._hydrate_clips(clips)
    assert len(hydrated) == 5
    assert max_active == 5
    assert all("file_path" not in c for c in hydrated)
    assert hydrated[0]["caption_settings"] == {"ref": "/tmp/c0.mp4"}


@pytest.mark.asyncio
async def test_get_user_tasks_uses_lean_projection_and_single_lateral_join():
    captured_sql: list[str] = []

    class FakeResult:
        def fetchall(self):
            return [
                SimpleNamespace(
                    id="task-1",
                    user_id="user-1",
                    team_id=None,
                    created_by_name="Demo User",
                    source_id="src-1",
                    source_title="Demo Title",
                    source_type="youtube",
                    status="completed",
                    processing_mode="fast",
                    completion_notification_sent_at=None,
                    clips_count=4,
                    source_url="https://example.com/v",
                    top_virality_score=91,
                    cover_clip_id="clip-1",
                    workflow="series",
                    workflow_title="Episode Guide",
                    part_count=3,
                    created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                )
            ]

    class FakeNested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class FakeDB:
        def begin_nested(self):
            return FakeNested()

        async def execute(self, statement, params):
            captured_sql.append(str(statement))
            return FakeResult()

    rows = await TaskRepository.get_user_tasks(FakeDB(), "user-1", limit=20, offset=0)
    assert len(rows) == 1
    assert rows[0]["workflow_title"] == "Episode Guide"
    assert rows[0]["part_count"] == 3
    assert rows[0]["cover_clip_id"] == "clip-1"
    sql = captured_sql[0]
    assert "SELECT t.*" not in sql
    assert "LEFT JOIN LATERAL" in sql
    assert sql.count("FROM generated_clips") == 1

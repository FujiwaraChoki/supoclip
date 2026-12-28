"""Tests for PR #3 ingest, transcript cache, replication, B-roll, and caption probe optimizations."""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from src import broll, media_replication, youtube_source
from src.media import captions, transcription


def _make_mp4(path: Path, *, duration: float = 2.0, size: str = "320x180", freq: int = 440) -> None:
    cmd = [
        "ffmpeg", "-y", "-nostdin",
        "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration={duration}",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_load_cached_transcript_data_caches_and_invalidates_on_word_fixes(monkeypatch, tmp_path):
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"v")
    cache_path = video.with_suffix(".transcript_cache.json")
    cache_path.write_text(
        json.dumps({
            "version": 1,
            "words": [
                {"text": "Hello", "start": 0, "end": 400, "confidence": 0.99},
                {"text": "world", "start": 450, "end": 900, "confidence": 0.99},
            ],
            "utterances": [],
            "text": "Hello world",
            "language_code": "en",
        }),
        encoding="utf-8",
    )

    real_load = json.load
    reads = 0

    def counting_load(*args, **kwargs):
        nonlocal reads
        reads += 1
        return real_load(*args, **kwargs)

    monkeypatch.setattr(transcription.json, "load", counting_load)

    first = transcription.load_cached_transcript_data(video)
    second = transcription.load_cached_transcript_data(video)
    third = transcription.load_cached_transcript_data(video)

    assert reads == 1
    assert first == second == third
    assert first is not second

    # Mutating a top-level key on the returned copy must not corrupt the cache.
    first["extra"] = "mutated"
    assert "extra" not in transcription.load_cached_transcript_data(video)

    # Recording a word fix bumps generation and refreshes the cached payload.
    assert transcription.register_word_fixes(video, {(0, 400, "Hello"): {"end": 0.35}}) is True
    updated = transcription.load_cached_transcript_data(video)
    assert reads == 2
    assert updated["words"][0]["end"] == 350

    # Subsequent reads reuse the fixed payload.
    again = transcription.load_cached_transcript_data(video)
    assert reads == 2
    assert again["words"][0]["end"] == 350


def test_copy_transcript_sidecar_fast_copies_without_json_roundtrip(monkeypatch, tmp_path):
    src = tmp_path / "src.mp4"
    dst = tmp_path / "dst.mp4"
    src.write_bytes(b"src")
    dst.write_bytes(b"dst")
    raw = '{"version": 1, "words": [{"text": "hi", "start": 0, "end": 200}], "utterances": []}'
    src.with_suffix(".transcript_cache.json").write_text(raw, encoding="utf-8")

    def fail_json(*_args, **_kwargs):
        raise AssertionError("json.loads should be bypassed when no time_map shift is needed")

    monkeypatch.setattr(youtube_source.json, "loads", fail_json)
    youtube_source.copy_transcript_sidecar(src, dst)

    assert dst.with_suffix(".transcript_cache.json").read_text(encoding="utf-8") == raw


def test_assemble_timeline_stream_copies_whole_cached_pieces_without_reencoding(monkeypatch, tmp_path):
    p1 = tmp_path / "piece-1.mp4"
    p2 = tmp_path / "piece-2.mp4"
    _make_mp4(p1, duration=2.0, freq=440)
    _make_mp4(p2, duration=2.0, freq=660)

    commands = []
    real_run = subprocess.run

    def spy_run(cmd, *args, **kwargs):
        commands.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(youtube_source.subprocess, "run", spy_run)

    dest = tmp_path / "stitched.mp4"
    pieces = [
        (youtube_source.CachedPiece(10.0, 12.0, p1), 10.0, 12.0),
        (youtube_source.CachedPiece(50.0, 52.0, p2), 50.0, 52.0),
    ]
    time_map = youtube_source.assemble_timeline(pieces, dest)

    assert dest.exists() and dest.stat().st_size > 0
    assert len(time_map.spans) == 2
    # Zero libx264 invocations: all slice commands used -c:v copy!
    assert all("libx264" not in cmd for cmd in commands)
    assert any("-c:v" in cmd and "copy" in cmd for cmd in commands)


def test_assemble_timeline_falls_back_to_trim_local_when_remux_fails(monkeypatch, tmp_path):
    p1 = tmp_path / "piece-1.mp4"
    p2 = tmp_path / "piece-2.mp4"
    _make_mp4(p1, duration=1.5, freq=440)
    _make_mp4(p2, duration=1.5, freq=660)

    remux_calls = 0

    def failing_remux(*_args, **_kwargs):
        nonlocal remux_calls
        remux_calls += 1
        raise youtube_source.YouTubeDownloadError("codec mismatch")

    monkeypatch.setattr(youtube_source, "_remux_whole_piece", failing_remux)

    dest = tmp_path / "fallback.mp4"
    pieces = [
        (youtube_source.CachedPiece(0.0, 1.5, p1), 0.0, 1.5),
        (youtube_source.CachedPiece(10.0, 11.5, p2), 10.0, 11.5),
    ]
    time_map = youtube_source.assemble_timeline(pieces, dest)

    assert remux_calls >= 1
    assert dest.exists() and dest.stat().st_size > 0
    assert len(time_map.spans) == 2


def test_restore_remote_cache_downloads_missing_files_in_parallel(monkeypatch, tmp_path):
    lock = threading.Lock()
    active = 0
    peak = 0

    class FakeStorage:
        def key(self, *parts):
            return "/".join(parts)

        def _download(self, _key, dest: Path, optional: bool = True):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.05)
            dest.write_bytes(b"data")
            with lock:
                active -= 1

    remote_manifest = {
        "video_id": "vid123",
        "audio_policy": youtube_source.AUDIO_POLICY,
        "full": "full-1080.mp4",
        "audio": "audio.m4a",
        "ranges": [],
    }
    monkeypatch.setattr(youtube_source, "_storage", lambda: FakeStorage())
    monkeypatch.setattr(youtube_source, "_remote_manifest", lambda *_a: remote_manifest)

    youtube_source._restore_remote_cache("vid123", tmp_path)

    assert peak >= 2
    assert (tmp_path / "full-1080.mp4").read_bytes() == b"data"
    assert (tmp_path / "audio.m4a").read_bytes() == b"data"


def test_adopt_full_download_uploads_media_and_transcript_concurrently(monkeypatch, tmp_path):
    cache_root = tmp_path / "cache"
    staging = tmp_path / "staging"
    staging.mkdir()
    src = staging / "video.mp4"
    src.write_bytes(b"video-bytes")
    src.with_suffix(".transcript_cache.json").write_text('{"words": []}', encoding="utf-8")

    barrier = threading.Barrier(2, timeout=2.0)
    persisted = []

    def fake_persist_named(_video_id, path: Path):
        persisted.append(path.name)
        barrier.wait()

    monkeypatch.setattr(youtube_source, "get_config", lambda: SimpleNamespace(youtube_source_cache=True, temp_dir=str(cache_root)))
    monkeypatch.setattr(youtube_source, "_restore_remote_cache", lambda *_a: None)
    monkeypatch.setattr(youtube_source, "_persist_named", fake_persist_named)
    monkeypatch.setattr(youtube_source, "_persist_manifest", lambda *_a: None)
    monkeypatch.setattr(youtube_source, "log_youtube_attempt", lambda **_k: None)

    dest = youtube_source.adopt_full_download("vid999", src, quality="1080")

    assert dest.exists()
    assert len(persisted) == 2


def test_replication_fingerprint_matches_sha256_and_size(tmp_path):
    payload = b"supoclip-replication-payload-" * 50000
    f = tmp_path / "clip.mp4"
    f.write_bytes(payload)

    digest, size = media_replication.fingerprint(f)

    assert digest == hashlib.sha256(payload).hexdigest()
    assert size == len(payload)


def test_replication_remove_paginator_and_health_check_run_concurrently(monkeypatch, tmp_path):
    del_barrier = threading.Barrier(2, timeout=2.0)
    list_barrier = threading.Barrier(2, timeout=2.0)
    health_barrier = threading.Barrier(2, timeout=2.0)

    def make_store(name: str):
        client = MagicMock()

        def delete_object(**_kwargs):
            del_barrier.wait()

        client.delete_object.side_effect = delete_object

        def get_paginator(_op):
            pag = MagicMock()

            def paginate(**_kwargs):
                list_barrier.wait()
                yield {"Contents": [{"Key": f"k-{name}", "LastModified": datetime(2026, 12, 9, tzinfo=timezone.utc)}]}

            pag.paginate.side_effect = paginate
            return pag

        client.get_paginator.side_effect = get_paginator

        def put_object(**kwargs):
            health_barrier.wait()
            client._last_body = kwargs["Body"]

        class _Body:
            def __init__(self, payload: bytes):
                self._payload = payload

            def read(self):
                return self._payload

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        client.put_object.side_effect = put_object
        client.get_object.side_effect = lambda **_k: {"Body": _Body(client._last_body)}
        client.generate_presigned_url.return_value = f"https://example.com/{name}"
        return client

    primary = make_store("primary")
    fallback = make_store("fallback")
    ledger = MagicMock()
    ledger.pending_status.return_value = {"pending": 0}

    replicated = media_replication.ReplicatedMediaClient(
        primary, fallback, "bucket-a", "bucket-b", tmp_path, failover=True, ledger=ledger
    )
    replicated.pending_status = lambda: {"pending": 0}

    # Concurrent delete across both stores passes barrier.
    remaining, err = replicated._remove({"object_key": "clips/1.mp4", "op_id": "op1", "operation": "delete"}, ["primary", "fallback"])
    assert remaining == [] and err is None

    # Concurrent pagination merges keys from both stores.
    pages = list(replicated.get_paginator("list_objects_v2").paginate(Bucket="bucket-a", Prefix="clips/"))
    keys = {obj["Key"] for page in pages for obj in page["Contents"]}
    assert keys == {"k-primary", "k-fallback"}

    # Concurrent health check probes both stores in parallel.
    class FakeResp:
        def __init__(self, body):
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(
        media_replication,
        "urlopen",
        lambda req, timeout=10: FakeResp(primary._last_body if "primary" in req.full_url else fallback._last_body),
    )
    # Reset delete_object to non-barrier for health_check cleanup.
    primary.delete_object.side_effect = None
    fallback.delete_object.side_effect = None

    report = replicated.health_check("health")
    assert report["status"] == "healthy"
    assert report["providers"]["primary"]["status"] == "healthy"
    assert report["providers"]["fallback"]["status"] == "healthy"


@pytest.mark.asyncio
async def test_broll_http_client_reuses_pooled_client_per_loop():
    async with broll._http_client(follow_redirects=False) as c1:
        async with broll._http_client(follow_redirects=False) as c2:
            assert c1 is c2
    async with broll._http_client(follow_redirects=True) as c3:
        assert c3 is not c1
        assert c3.follow_redirects is True
    await c1.aclose()
    await c3.aclose()


def test_emoji_rendering_probe_uses_compact_fast_command(monkeypatch):
    captured = []
    real_run = captions.run_ffmpeg_command

    def spy_run(cmd, *args, **kwargs):
        captured.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(captions, "_EMOJI_SUPPORT_CACHE", None)
    monkeypatch.setattr(captions, "run_ffmpeg_command", spy_run)

    supported = captions.emoji_rendering_supported()
    assert isinstance(supported, bool)
    assert len(captured) == 1
    cmd = captured[0]
    assert "-threads" in cmd and "1" in cmd
    assert "color=c=black:s=64x64:d=0.1:r=10" in cmd

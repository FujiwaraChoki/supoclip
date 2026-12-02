"""A failed local ffmpeg trim, concat or remux logs why, without leaking URLs or tokens."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import pytest

from src import stream_source, youtube_source
from src.youtube_proxy import YouTubeDownloadError
from src.youtube_source import CachedPiece, ffmpeg_failure_reason

SECRET = "sig=SECRET123&token=abcTOKEN"
STDERR = "\n".join([
    "ffmpeg version 7.1 Copyright (c) 2000-2024 the FFmpeg developers",
    "  configuration: --enable-gpl --enable-libx264",
    "  libavcodec     61. 19.100 / 61. 19.100",
    f"[hls @ 0x55d0] Opening 'https://media.example.test/vod/seg-3.ts?{SECRET}' for reading",
    f"[mov,mp4 @ 0x55d0] moov atom not found while reading https://user:pass@cdn.example.test/v.mp4?{SECRET}",
    "/tmp/youtube-work/abc-123/piece.mkv: Invalid data found when processing input",
    "Conversion failed!",
])


def _failed(stderr: str = STDERR):
    def run(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, stdout="", stderr=stderr)
    return run


def _assert_safe(text: str) -> None:
    for leaked in ("SECRET123", "abcTOKEN", "sig=", "token=", "example.test", "user:pass", "/tmp/", "abc-123"):
        assert leaked not in text


def test_reason_keeps_first_error_and_last_line_without_urls_or_paths():
    reason = ffmpeg_failure_reason(STDERR)

    assert "moov atom not found" in reason
    assert "Conversion failed!" in reason
    assert "ffmpeg version" not in reason
    _assert_safe(reason)


def test_reason_is_bounded_and_handles_empty_output():
    assert ffmpeg_failure_reason("") == "no error output"
    assert ffmpeg_failure_reason(None) == "no error output"
    assert len(ffmpeg_failure_reason("Error: " + "x" * 5000)) <= 501


def test_local_trim_failure_logs_ffmpeg_reason(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(youtube_source.subprocess, "run", _failed())
    source = tmp_path / "source.mkv"
    source.write_bytes(b"x")

    with caplog.at_level(logging.WARNING, logger="src.youtube_source"):
        with pytest.raises(YouTubeDownloadError, match="^Could not trim a cached section locally$"):
            youtube_source.assemble_timeline([(CachedPiece(0.0, 100.0, source), 10.0, 20.0)], tmp_path / "out.mkv")

    logged = caplog.text
    assert "trim" in logged and "moov atom not found" in logged and "Conversion failed!" in logged
    _assert_safe(logged)


def test_local_trim_with_no_output_file_still_logs(monkeypatch, tmp_path, caplog):
    def run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="Output file is empty, nothing was encoded")
    monkeypatch.setattr(youtube_source.subprocess, "run", run)

    with caplog.at_level(logging.WARNING, logger="src.youtube_source"):
        with pytest.raises(YouTubeDownloadError):
            youtube_source._trim_local(tmp_path / "in.mkv", tmp_path / "out.mkv", 0.0, 5.0)

    assert "Output file is empty" in caplog.text


def test_local_concat_failure_logs_ffmpeg_reason(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(youtube_source.subprocess, "run", _failed())

    with caplog.at_level(logging.WARNING, logger="src.youtube_source"):
        with pytest.raises(YouTubeDownloadError, match="^Could not concatenate cached sections locally$"):
            youtube_source._concat_local([tmp_path / "a.mkv"], tmp_path / "out.mkv")

    assert "concat" in caplog.text and "moov atom not found" in caplog.text
    _assert_safe(caplog.text)


def test_stream_local_audio_extraction_failure_logs_reason(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(stream_source.subprocess, "run", _failed())

    with caplog.at_level(logging.WARNING, logger="src.youtube_source"):
        with pytest.raises(RuntimeError, match="^could not extract audio from the downloaded video$"):
            stream_source._from_local(Path(tmp_path / "source.mp4"), tmp_path, audio=True, ranges=None)

    assert "audio extraction" in caplog.text and "Conversion failed!" in caplog.text
    _assert_safe(caplog.text)


def test_stream_section_remux_failure_logs_reason(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(stream_source.subprocess, "run", _failed())

    with caplog.at_level(logging.WARNING, logger="src.youtube_source"):
        with pytest.raises(RuntimeError, match="^could not remux a downloaded section$"):
            stream_source._normalize_span(tmp_path / "in.ts", tmp_path / "out.mkv")

    assert "section remux" in caplog.text and "moov atom not found" in caplog.text
    _assert_safe(caplog.text)

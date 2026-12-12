"""Every way to extract audio is tried before a task fails, and the source never reaches the provider."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.media import transcription
from src.services.task_service import user_facing_error


def _fake_ffmpeg(bad_tracks, commands):
    """ffmpeg stub: writes audio unless the mapped track is in ``bad_tracks``."""

    def run(command, timeout=900):
        commands.append(command)
        track = command[command.index("-map") + 1] if "-map" in command else None
        if track in bad_tracks:
            return SimpleNamespace(returncode=1, stdout="", stderr="decode error")
        Path(command[-1]).write_bytes(b"audio")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    return run


def _source(tmp_path):
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"video")
    return video


def _patch(monkeypatch, *, selected, count, bad_tracks):
    commands = []
    monkeypatch.setattr(transcription, "run_ffmpeg_command", _fake_ffmpeg(bad_tracks, commands))
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: selected)
    monkeypatch.setattr(transcription, "audio_stream_count", lambda _path: count)
    return commands


def test_undecodable_selected_track_falls_back_to_another_track(monkeypatch, tmp_path):
    video = _source(tmp_path)
    commands = _patch(monkeypatch, selected=0, count=2, bad_tracks={"0:a:0"})

    audio = transcription._prepare_audio_for_transcription(video)

    assert audio == video.with_name("vod.transcription.mp3")
    assert audio.read_bytes() == b"audio"
    maps = [command[command.index("-map") + 1] for command in commands]
    # Plain decode, tolerant decode of the same track, then the next track.
    assert maps == ["0:a:0", "0:a:0", "0:a:1"]
    assert "-err_detect" not in commands[0]
    assert "-err_detect" in commands[1] and "-err_detect" in commands[2]


def test_tolerant_decode_keeps_the_selected_track(monkeypatch, tmp_path):
    video = _source(tmp_path)
    commands = []

    def run(command, timeout=900):
        commands.append(command)
        if "-err_detect" not in command:
            return SimpleNamespace(returncode=1, stdout="", stderr="corrupt packet")
        Path(command[-1]).write_bytes(b"audio")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcription, "run_ffmpeg_command", run)
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: 1)
    monkeypatch.setattr(transcription, "audio_stream_count", lambda _path: 3)

    audio = transcription._prepare_audio_for_transcription(video)

    assert audio.name == "vod.transcription.mp3"
    assert [command[command.index("-map") + 1] for command in commands] == ["0:a:1", "0:a:1"]


def test_no_extractable_track_fails_clearly_and_never_returns_the_source(monkeypatch, tmp_path):
    video = _source(tmp_path)
    _patch(monkeypatch, selected=0, count=2, bad_tracks={"0:a:0", "0:a:1"})

    with pytest.raises(transcription.TranscriptionAudioError) as raised:
        transcription._prepare_audio_for_transcription(video)

    assert "several audio tracks" in user_facing_error(raised.value)
    assert not video.with_name("vod.transcription.mp3").exists()


def test_soniox_is_never_called_with_a_multi_track_source(monkeypatch, tmp_path):
    video = _source(tmp_path)
    _patch(monkeypatch, selected=0, count=2, bad_tracks={"0:a:0", "0:a:1"})
    runtime = SimpleNamespace(
        transcription_provider="soniox",
        soniox_api_key="test-key",
        soniox_model="stt-async-v6",
        soniox_base_url="https://api.soniox.com",
        soniox_http_timeout_seconds=120,
        soniox_request_timeout_seconds=30,
        transcription_language="",
    )
    monkeypatch.setattr(transcription, "get_config", lambda: runtime)
    submit = Mock()
    monkeypatch.setattr(transcription, "_submit_and_wait_for_soniox_transcript", submit)

    with pytest.raises(transcription.TranscriptionAudioError):
        transcription.get_video_transcript(video)

    submit.assert_not_called()


def test_single_track_gets_a_tolerant_decode_before_the_task_fails(monkeypatch, tmp_path):
    video = _source(tmp_path)
    commands = []

    def run(command, timeout=900):
        commands.append(command)
        if "-err_detect" not in command:
            return SimpleNamespace(returncode=1, stdout="", stderr="corrupt packet")
        Path(command[-1]).write_bytes(b"audio")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcription, "run_ffmpeg_command", run)
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: 0)
    monkeypatch.setattr(transcription, "audio_stream_count", lambda _path: 1)

    audio = transcription._prepare_audio_for_transcription(video)

    assert audio == video.with_name("vod.transcription.mp3")
    assert [command[command.index("-map") + 1] for command in commands] == ["0:a:0", "0:a:0"]


def test_single_track_that_never_decodes_fails_as_unusable_audio_not_the_source(monkeypatch, tmp_path):
    from src.errors import UnusableAudioError

    video = _source(tmp_path)
    commands = _patch(monkeypatch, selected=0, count=1, bad_tracks={"0:a:0"})
    monkeypatch.setattr(transcription, "audio_stream_present", lambda _path: True)

    with pytest.raises(UnusableAudioError) as raised:
        transcription._prepare_audio_for_transcription(video)

    assert raised.value.error_code == "no_usable_audio"
    # The plain decode, then the tolerant one, and only then the terminal error.
    assert [command[command.index("-map") + 1] for command in commands] == ["0:a:0", "0:a:0"]
    assert "-err_detect" in commands[1]


def test_every_track_is_tried_before_a_multi_track_source_fails_with_a_refund(monkeypatch, tmp_path):
    from src.errors import UnusableAudioError, UserInputError
    from src.services.task_service import classify_task_error

    video = _source(tmp_path)
    commands = _patch(monkeypatch, selected=1, count=3, bad_tracks={"0:a:0", "0:a:1", "0:a:2"})
    monkeypatch.setattr(transcription, "audio_stream_present", lambda _path: True)

    with pytest.raises(UnusableAudioError) as raised:
        transcription._prepare_audio_for_transcription(video)

    maps = [command[command.index("-map") + 1] for command in commands]
    assert maps == ["0:a:1", "0:a:1", "0:a:0", "0:a:2"]
    # A user-input failure: not retried, and the task's minutes are refunded.
    assert isinstance(raised.value, UserInputError)
    assert classify_task_error(raised.value) == "no_usable_audio"
    assert "several audio tracks" in str(raised.value)


def test_a_source_without_audio_tracks_says_so_without_retrying(monkeypatch, tmp_path):
    from src.errors import MissingAudioError

    video = _source(tmp_path)
    commands = []
    monkeypatch.setattr(transcription, "run_ffmpeg_command", _fake_ffmpeg({None}, commands))
    monkeypatch.setattr(transcription, "select_audio_stream_index", lambda _path: None)
    monkeypatch.setattr(transcription, "audio_stream_count", lambda _path: 0)

    with pytest.raises(MissingAudioError):
        transcription._prepare_audio_for_transcription(video)
    assert len(commands) == 1

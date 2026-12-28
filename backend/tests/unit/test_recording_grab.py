"""Single pictures of the recording: read once, and forgotten when the file is another one."""

from __future__ import annotations

import os

import pytest

from src.media import recording


@pytest.fixture
def reads(monkeypatch):
    asked: list[float] = []
    monkeypatch.setattr(recording, "_grabbed", type(recording._grabbed)())
    monkeypatch.setattr(recording, "_read", lambda path, at: asked.append(at) or (None if at > 90 else b"x" * 1000))
    return asked


def test_a_moment_is_read_once(tmp_path, reads):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"one")
    assert recording._grab(path, 3.0) == recording._grab(path, 3.0001) == b"x" * 1000
    recording._grab(path, 3.5)
    assert reads == [3.0, 3.5]


def test_another_file_of_the_same_name_is_read_anew(tmp_path, reads):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"one")
    recording._grab(path, 3.0)
    path.write_bytes(b"two!")
    os.utime(path, (1, 1))
    recording._grab(path, 3.0)
    assert reads == [3.0, 3.0]


def test_a_failed_read_is_tried_again(tmp_path, reads):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"one")
    assert recording._grab(path, 95.0) is None is recording._grab(path, 95.0)
    assert reads == [95.0, 95.0]
    assert recording._grab(tmp_path / "none.mp4", 1.0) is None


def test_it_keeps_no_more_than_its_share_of_memory(tmp_path, reads, monkeypatch):
    monkeypatch.setattr(recording, "GRABBED_BYTES", 2500)
    path = tmp_path / "v.mp4"
    path.write_bytes(b"one")
    for at in (1.0, 2.0, 3.0, 1.0):
        recording._grab(path, at)
    assert reads == [1.0, 2.0, 3.0, 1.0]
    assert len(recording._grabbed) == 2

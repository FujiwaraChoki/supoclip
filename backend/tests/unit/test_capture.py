"""Reading frames of a video OpenCV cannot decode (``media/capture.py``)."""

import subprocess

import cv2
import numpy as np
import pytest

from src.media import capture


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    path = tmp_path_factory.mktemp("film") / "a.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def test_a_file_opencv_reads_is_read_by_opencv(film):
    assert isinstance(capture.open_video(film), cv2.VideoCapture)
    assert not capture.open_video(film.with_name("none.mp4")).isOpened()


def test_one_it_does_not_read_goes_through_ffmpeg(film, monkeypatch):
    monkeypatch.setattr(capture, "_opencv_reads", lambda path: False)
    ours, theirs = capture.open_video(film), cv2.VideoCapture(str(film))
    assert isinstance(ours, capture.FfmpegCapture) and ours.isOpened()
    assert [ours.get(name) for name in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT, cv2.CAP_PROP_FPS)] == [320, 180, 25]
    for second in (0.0, 1.0, 1.4, 5.0, 2.0):
        for one in (ours, theirs):
            one.set(cv2.CAP_PROP_POS_MSEC, second * 1000)
        for _ in range(2):          # the frame there, and the one after it
            (ok, a), (_, b) = ours.read(), theirs.read()
            assert ok and np.abs(a.astype(int) - b).mean() < 3
    ours.set(cv2.CAP_PROP_POS_MSEC, 60_000)
    assert ours.read() == (False, None)
    ours.release()


def test_what_no_program_reads_does_not_open(tmp_path):
    broken = tmp_path / "a.mp4"
    broken.write_bytes(b"no video")
    assert not capture.open_video(broken).isOpened()
    assert capture.FfmpegCapture(str(broken)).read() == (False, None)


@pytest.mark.parametrize("name", ["film.mp4", "film.mkv", "film.ts"])
def test_a_key_picture_says_when_it_is(tmp_path, name):
    film, plain = tmp_path / name, ["-vf", "scale=160:90", "-pix_fmt", "gray", "-f", "rawvideo"]
    # A key frame every two seconds.
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=9", "-c:v", "libx264", "-preset", "ultrafast", "-g", "50",
                    "-sc_threshold", "0", str(film)], check=True)
    found = capture.key_picture(film, 5.0, 1.5, plain)
    if name == "film.ts":
        assert found is None, "a seek in such a file ends behind the place, and what is there belongs to the next stretch"
        return
    at, picture = found
    assert at == pytest.approx(6.0, abs=0.02)
    there = subprocess.run(["ffmpeg", "-v", "error", "-i", str(film), "-vf", "select='gte(n,150)',scale=160:90", "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, check=True).stdout
    assert np.abs(np.frombuffer(picture, np.uint8).astype(int) - np.frombuffer(there, np.uint8)).mean() < 1
    assert capture.key_picture(film, 5.0, 0.5, plain) is None, "the nearest is a second away"
    assert capture.key_picture(tmp_path / "missing.mp4", 5.0, 1.5, plain) is None

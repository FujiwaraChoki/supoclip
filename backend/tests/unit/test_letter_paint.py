"""Burned-in words go letter by letter, and what is between them stays."""

import subprocess

import cv2
import numpy as np
import pytest

from src.media import letter_paint
from src.media.caption_paint import PaintBox

W, H = 640, 360


def _ground() -> np.ndarray:
    across, down = np.meshgrid(np.linspace(60, 170, W), np.linspace(40, 120, H))
    return np.dstack([across, down, 200 - across]).astype(np.uint8)


def _write(path, frames, rate="25"):
    raw = b"".join(frame.tobytes() for frame in frames)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", rate, "-i", "-", "-c:v", "libx264", "-crf", "8",
                    "-pix_fmt", "yuv420p", str(path)], input=raw, check=True)


def _read(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3).astype(int)


def _worded(frame, plate=False):
    out = frame.copy()
    if plate:
        cv2.rectangle(out, (180, 262), (450, 306), (20, 20, 20), -1)
    for colour, thick in (((0, 0, 0), 9), ((255, 255, 255), 3)):
        cv2.putText(out, "hello there", (200, 294), cv2.FONT_HERSHEY_DUPLEX, 1.1, colour, thick, cv2.LINE_AA)
    return out


BOX = PaintBox(0.2, 0.8, 175 / W, 258 / H, 455 / W, 310 / H, 30 / H)


def test_the_letters_go_and_the_picture_between_and_around_them_stays(tmp_path):
    ground = _ground()
    ground[:, 320:324] = 235            # a bright line through the middle of the words
    source, target = tmp_path / "in.mp4", tmp_path / "out.mp4"
    _write(source, [_worded(ground)] * 25)
    assert letter_paint.paint_letters(source, [BOX], W, H, target)
    before, after = _read(source), _read(target)
    assert len(after) == len(before)
    assert np.abs(after[12][258:310, 175:310] - ground[258:310, 175:310]).max() < 45 < np.abs(before[12][258:310, 175:310] - ground[258:310, 175:310]).max()
    assert np.abs(after[12][:240] - before[12][:240]).mean() < 2, "no colour shifts"
    assert np.abs(after[1] - before[1]).mean() < 2, "before the words are up nothing is touched"


def test_words_on_a_plate_go_with_the_plate(tmp_path):
    ground = _ground()
    source, target = tmp_path / "in.mp4", tmp_path / "out.mp4"
    _write(source, [_worded(ground, plate=True)] * 25)
    assert letter_paint.paint_letters(source, [BOX], W, H, target)
    assert np.abs(_read(target)[12][266:302, 185:445] - ground[266:302, 185:445]).max() < 60


def test_a_busy_picture_is_painted_as_a_whole_and_hair_beside_the_words_is_left():
    noise = np.random.default_rng(1).integers(0, 255, (60, 200, 3), np.uint8)
    assert letter_paint.letters(noise, 30.0).all()
    plain = np.full((60, 240, 3), 128, np.uint8)
    cv2.putText(plain, "hi", (90, 44), cv2.FONT_HERSHEY_DUPLEX, 1.1, (235, 128, 128), 3)
    plain[:, 4:7] = 250
    found = letter_paint.letters(plain, 30.0)
    assert found[:, 85:130].any() and not found[:, :12].any()


def test_a_video_whose_frames_cannot_be_counted_is_left_to_the_soft_boxes(tmp_path, monkeypatch):
    monkeypatch.setattr(letter_paint, "_steady", lambda path: None)
    assert not letter_paint.paint_letters(tmp_path / "x.mp4", [BOX], W, H, tmp_path / "y.mp4")
    monkeypatch.undo()
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"no video")
    with pytest.raises(subprocess.CalledProcessError):
        letter_paint.paint_letters(broken, [BOX], W, H, tmp_path / "y.mp4")

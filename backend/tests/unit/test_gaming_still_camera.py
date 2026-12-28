"""A streamer's camera beside a game picture that stands still: found in the average, over a game that fills its panel."""

import pytest
import cv2
import numpy as np

from src.media import gaming_layout as gl
from src.media.gaming_layout import Rect

W, H, COUNT = 640, 360, 48
CAM = Rect(0, 40, 160, 100)
FACE = (50.0, 70.0, 40.0, 50.0)


def scene(shade: int = 0) -> np.ndarray:
    """A dark room: light falls off across it and everything has a grain, as in a game or a film."""
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:H, 0:W]
    light = 52 + shade + 26 * np.sin(x / 90) + 20 * np.cos(y / 60) + cv2.GaussianBlur(rng.normal(0, 14, (H, W)), (0, 0), 1.2)
    return np.repeat(np.clip(light, 0, 255).astype(np.uint8)[..., None], 3, axis=2)


def page() -> np.ndarray:
    frame = np.full((H, W, 3), 245, np.uint8)
    for row in range(30, H - 20, 24):
        cv2.putText(frame, "The quick brown fox jumps over the dog", (20, row), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (30, 30, 30), 1)
    return frame


def stream(picture: np.ndarray, *, camera: bool = True, subtitle: bool = False, head: int = 55, seed: int = 9):
    """Frames whose camera has no drawn border: a room about as dark as the game, met at a straight edge."""
    rng = np.random.default_rng(seed)
    frames = []
    for i in range(COUNT):
        frame = picture.copy()
        if camera:
            x, y = CAM.x, CAM.y
            # A little darker than what is behind it, on every side.
            room = cv2.GaussianBlur(picture[y:y + CAM.h, x:x + CAM.w], (0, 0), 9).astype(np.int16) - 12
            sway = (i * 7) % 15 - 7
            cv2.circle(room, (70 + sway, head), 24, (110, 130, 170), -1)
            for eye in (-9, 9):
                cv2.circle(room, (70 + sway + eye, head - 5), 4, (30, 30, 30), -1)
            frame[y:y + CAM.h, x:x + CAM.w] = np.clip(room, 0, 255).astype(np.uint8)
        if subtitle and i >= COUNT // 2:
            cv2.putText(frame, "THE FIGURE LOOKS LIKE HER SISTER", (60, 320), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        noise = rng.integers(-2, 3, frame.shape[:2])[..., None]
        frames.append(np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8))
    return np.stack(frames), [i / 3 for i in range(COUNT)]


def classify(frames, times, face=FACE):
    return gl.classify_gaming(gl.measure_frames(frames, times), [[face] for _ in frames], W * 3, H * 3, COUNT / 3)


def near(rect: Rect, wanted: Rect, scale: int = 3) -> bool:
    return all(abs(a - b * scale) <= 6 * scale for a, b in zip((rect.x, rect.y, rect.x2, rect.y2), (wanted.x, wanted.y, wanted.x2, wanted.y2)))


@pytest.mark.usefixtures("fleece_clip")
def test_a_camera_without_a_visible_border_is_found_beside_a_still_game():
    frames, times = stream(scene())
    evidence = gl.measure_frames(frames, times)
    assert gl.find_facecam_rect(evidence, FACE) is None, "no single sample shows the border"
    profile = classify(frames, times)
    assert profile.is_gaming and profile.reason == "facecam_still" and not profile.virtual_camera
    assert near(profile.facecam, CAM), profile.facecam


@pytest.mark.usefixtures("fleece_clip")
def test_the_camera_is_found_while_the_streamer_leans_out_of_it():
    frames, times = stream(scene(), head=88)
    # The detector guesses a chin below the camera's picture.
    profile = classify(frames, times, (45.0, 102.0, 50.0, 55.0))
    assert profile.is_gaming and near(profile.facecam, CAM), profile.facecam


def test_the_camera_is_found_over_a_dark_game_in_motion_too():
    still, times = stream(scene())
    rng = np.random.default_rng(4)
    frames = []
    for frame in still:
        # A dark place seen from somewhere else each time, still lighter on average than the streamer's room.
        shift = tuple(int(v) for v in rng.integers(-150, 150, 2))
        game = np.clip(np.roll(scene(30), shift, axis=(0, 1)).astype(np.int16) + int(rng.integers(-14, 14)), 0, 255).astype(np.uint8)
        game[CAM.y:CAM.y2, CAM.x:CAM.x2] = frame[CAM.y:CAM.y2, CAM.x:CAM.x2]
        frames.append(game)
    evidence = gl.measure_frames(np.stack(frames), times)
    found = gl.find_quiet_facecam(evidence, FACE)
    assert found is not None and near(found, CAM, 1), found


def test_somebody_filmed_in_a_still_room_is_not_a_camera():
    frames, times = stream(scene(), camera=False)
    for i, frame in enumerate(frames):
        cv2.circle(frame, (320 + (i * 7) % 15, 150), 22, (110, 130, 170), -1)
    assert not classify(frames, times, (300.0, 125.0, 40.0, 50.0)).is_gaming


@pytest.mark.usefixtures("fleece_clip")
def test_a_scene_fills_its_panel_and_a_page_is_shown_whole():
    for picture, whole in ((scene(), False), (page(), True)):
        profile = classify(*stream(picture))
        assert profile.reason == "facecam_still"
        graph = gl.build_gaming_layout(profile, 16.0)["video_filter"]
        assert ("boxblur" in graph) is whole


@pytest.mark.usefixtures("fleece_clip")
def test_the_crop_of_a_scene_ends_above_subtitles():
    plain = classify(*stream(scene())).focus
    above = classify(*stream(scene(), subtitle=True)).focus
    assert plain.h >= H * 3 - 6
    assert gl.STILL_TEXT_ZONE * H * 3 - 6 <= above.h <= 300 * 3
    assert abs(above.w / above.h - plain.w / plain.h) < 0.02

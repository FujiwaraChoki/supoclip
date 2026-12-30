"""Gaming mode: a vertical stream inside a landscape file is shown whole, not composed a second time.

A phone stream re-uploaded as 16:9 is a portrait picture (camera on top, game below) between two black bars.
Composed again it showed the camera twice and the game as a small strip between the bars. Everything here is
synthetic: drawn frames, no footage.
"""

import shutil
import subprocess

import cv2
import numpy as np
import pytest

from src.media import gaming_layout as gl
from src.media.gaming_layout import GamingProfile, Rect

W, H = 960, 540                    # the analysis frame of a 1920x1080 source
SRC_W, SRC_H = 1920, 1080
PICTURE = (328, 0, 304, 496)       # x, y, w, h on the analysis frame: 608x992 source pixels, bars left and right
CAM = (332, 4, 296, 132)           # the stream's own camera across the top of the picture
CAM_FACE = (460.0, 30.0, 40.0, 50.0)
SEAM = CAM[1] + CAM[3]


def game_world(rng: np.random.Generator, w: int, h: int) -> np.ndarray:
    """Moving footage: shapes in new places every sample."""
    frame = np.full((h, w, 3), rng.integers(40, 255, 3), dtype=np.uint8)
    for _ in range(40):
        x, y = int(rng.integers(-40, w)), int(rng.integers(-40, h))
        bw, bh = int(rng.integers(20, 140)), int(rng.integers(20, 120))
        cv2.rectangle(frame, (x, y), (x + bw, y + bh), [int(v) for v in rng.integers(40, 255, 3)], -1)
    return frame


def stream_frame(rng: np.random.Generator, i: int, picture=PICTURE, camera: bool = True, ringing: bool = True) -> np.ndarray:
    """One sample of a vertical stream in a landscape file: black bars, camera on top, game and a goal bar below."""
    px, py, pw, ph = picture
    frame = np.zeros((H, W, 3), np.uint8)
    frame[py:py + ph, px:px + pw] = game_world(rng, pw, ph)
    cv2.rectangle(frame, (px + 40, py + ph - 50), (px + pw - 40, py + ph - 30), (15, 15, 15), -1)     # game HUD
    cv2.putText(frame, "8  8  0  90", (px + 50, py + ph - 34), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
    cv2.rectangle(frame, (px, py + ph - 24), (px + pw - 1, py + ph - 1), (250, 250, 250), -1)        # goal bar
    cv2.rectangle(frame, (px, py + ph - 24), (px + pw // 2, py + ph - 1), (230, 220, 40), -1)
    if camera:
        x, y, w, h = CAM
        frame[y:y + h, x:x + w] = (90, 70, 60)
        sway = (i * 7) % 23 - 11
        cv2.circle(frame, (int(CAM_FACE[0] + 20) + sway, 55), 24, (150, 170, 210), -1)
        cv2.rectangle(frame, (450 + sway, 82), (510 + sway, y + h - 2), (235, 235, 235), -1)
        fx, fy, fw, fh = (int(v) for v in CAM_FACE)                 # a live camera: grain, a blink, a nod
        head = frame[fy:fy + fh, fx:fx + fw].astype(np.int16) + rng.integers(-14, 15, (fh, fw, 3))
        frame[fy:fy + fh, fx:fx + fw] = np.clip(head, 0, 255).astype(np.uint8)
        cv2.rectangle(frame, (x, y), (x + w, y + h), (255, 255, 255), 2)
    if ringing:
        # Scaling rings a faint line into the bar on either side of the picture.
        frame[py:py + ph, px - 2:px] = 14
        frame[py:py + ph, px + pw:px + pw + 1] = 14
    return frame


def stream_clip(count=48, seed=3, **kwargs):
    rng = np.random.default_rng(seed)
    return np.stack([stream_frame(rng, i, **kwargs) for i in range(count)]), [i / 3 for i in range(count)]


def faces_at_the_camera(frames):
    return [[(CAM_FACE[0] + (i % 3), CAM_FACE[1], CAM_FACE[2], CAM_FACE[3])] for i in range(len(frames))]


def analysed(monkeypatch, frames, times, faces=faces_at_the_camera):
    monkeypatch.setenv("GAMING_LAYOUT", "auto")
    monkeypatch.setattr(gl, "sample_clip_frames", lambda *_args, **_kwargs: (times, frames))
    monkeypatch.setattr(gl, "detect_faces", faces)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def test_the_portrait_picture_between_black_bars_is_measured_without_the_ringing_beside_it():
    frames, _ = stream_clip()
    picture = gl.portrait_picture(frames, SRC_W, SRC_H)
    assert picture is not None
    x, y, w, h = (v * 2 for v in PICTURE)
    # One sample pixel inside each cut edge, never outside it: no black line down the side of the clip.
    assert x <= picture.x <= x + 4 and x + w - 4 <= picture.x2 <= x + w
    assert picture.y == 0 and y + h - 4 <= picture.y2 <= y + h
    assert picture.w % 2 == 0 and picture.h % 2 == 0


def test_a_dark_picture_still_ends_on_straight_edges():
    # A lobby screen: only the camera strip across the top is lit, the rest of the picture is nearly black.
    rng = np.random.default_rng(5)
    frames = []
    for i in range(48):
        frame = stream_frame(rng, i, camera=False, ringing=False)
        px, py, pw, ph = PICTURE
        frame[py + 150:py + ph - 24, px:px + pw] = 6                 # the goal bar under it stays lit
        frames.append(frame)
    picture = gl.portrait_picture(np.stack(frames), SRC_W, SRC_H)
    assert picture is not None and abs(picture.x - 2 * PICTURE[0]) <= 4 and abs(picture.x2 - 2 * (PICTURE[0] + PICTURE[2])) <= 4


def test_fades_to_black_say_nothing_about_the_bars():
    frames, _ = stream_clip()
    frames[10:16] = 0
    assert gl.portrait_picture(frames, SRC_W, SRC_H) is not None


def test_a_single_flash_does_not_depend_on_the_sample_position():
    frames, _ = stream_clip()
    frames[0] = 255
    assert gl.portrait_picture(frames, SRC_W, SRC_H) is not None


@pytest.mark.parametrize("picture", [
    (120, 0, 720, 540),     # a 4:3 picture between bars is landscape: the regular gaming layout composes it
    (60, 0, 840, 540),      # thin bars beside a wide picture
    (0, 0, 960, 540),       # no bars at all
])
def test_a_landscape_picture_is_not_a_vertical_stream(picture):
    frames, _ = stream_clip(picture=picture, camera=False, ringing=False)
    assert gl.portrait_picture(frames, SRC_W, SRC_H) is None


def test_bars_that_are_there_for_part_of_the_clip_do_not_count():
    # The editor cuts from the vertical stream to the full landscape picture halfway through.
    rng = np.random.default_rng(9)
    frames = np.stack([stream_frame(rng, i) if i < 24 else game_world(rng, W, H) for i in range(48)])
    assert gl.portrait_picture(frames, SRC_W, SRC_H) is None


def test_a_speaker_on_a_black_stage_is_not_between_bars():
    # The dark around a lit person is the scene: it has no straight edge from top to bottom.
    rng = np.random.default_rng(4)
    frames = []
    for i in range(48):
        frame = np.zeros((H, W, 3), np.uint8)
        sway = int(rng.integers(-6, 7))
        cv2.ellipse(frame, (480 + sway, 330), (110, 200), 0, 0, 360, (150, 150, 170), -1)   # body, widest at the middle
        cv2.circle(frame, (480 + sway, 110), 60, (170, 180, 215), -1)                         # head
        frames.append(cv2.GaussianBlur(frame, (0, 0), 6))
    assert gl.portrait_picture(np.stack(frames), SRC_W, SRC_H) is None


def test_a_portrait_file_and_a_short_look_are_left_alone():
    frames, _ = stream_clip()
    assert gl.portrait_picture(frames, 1080, 1920) is None                     # nothing to cut off a vertical file
    assert gl.portrait_picture(frames[:gl.MIN_SAMPLES - 1], SRC_W, SRC_H) is None


# ---------------------------------------------------------------------------
# The clip that was complained about: camera twice, game small between the bars
# ---------------------------------------------------------------------------

def test_a_vertical_stream_is_shown_whole_once(monkeypatch, tmp_path):
    frames, times = stream_clip()
    analysed(monkeypatch, frames, times)
    layout = gl.choose_gaming_layout(tmp_path / "clip.mp4", SRC_W, SRC_H, 16.0)
    assert layout is not None and layout["kind"] == "gaming" and layout["mode"] == "complex"
    report = layout["gaming"]
    picture = Rect(*report["picture"])
    x, y, w, h = report["gameplay"]
    # What is shown is the picture: never a column of a bar.
    assert picture.x <= x and x + w <= picture.x2 and 2 * PICTURE[0] <= x and x + w <= 2 * (PICTURE[0] + PICTURE[2])
    # One crop of the source, scaled to the canvas width: no second copy of the camera above it.
    graph = layout["video_filter"]
    assert graph.count("crop=") == 1 and "vstack" not in graph and "split" not in graph
    assert graph.startswith(f"[0:v]crop={w}:{h}:{x}:{y},scale=1080:") and graph.endswith("[vout]")
    assert report["facecam"] is None and report["facecam_panel"] is None
    panel = report["gameplay_panel"]
    assert panel[0] == 0 and panel[2] == 1080 and panel[3] >= 1700                 # the stream takes the frame
    assert panel[1] * 2 + panel[3] == pytest.approx(gl.CANVAS_H, abs=2)            # centred on black
    shot = layout["foregrounds"][0]
    assert shot["kind"] == "gaming" and shot["foreground_share"] >= 0.88 and shot["crop"] == [x, y, w, h]


def test_without_the_picture_rule_the_same_clip_is_composed_across_the_bars(monkeypatch, tmp_path):
    # What the complaint showed, kept as the proof that the clip above is the failing one.
    frames, times = stream_clip()
    analysed(monkeypatch, frames, times)
    monkeypatch.setattr(gl, "portrait_picture", lambda *_args: None)
    monkeypatch.setattr(gl, "crop_clear_of_camera", lambda crop, *_args: crop)       # came later, and hides part of it
    layout = gl.choose_gaming_layout(tmp_path / "clip.mp4", SRC_W, SRC_H, 16.0)
    assert layout is not None and "vstack" in layout["video_filter"]
    x, _, w, _ = layout["gaming"]["gameplay"]
    assert x < 2 * PICTURE[0] - 200                                                 # a wide strip of bar in the game panel
    assert x + w < 2 * (PICTURE[0] + PICTURE[2])                                     # ... and the picture's other side cut off
    assert layout["gaming"]["facecam_panel"] is not None                             # ... under a second camera


def test_the_hook_title_ends_on_the_seam_under_the_streams_camera(monkeypatch, tmp_path):
    frames, times = stream_clip()
    analysed(monkeypatch, frames, times)
    layout = gl.choose_gaming_layout(tmp_path / "clip.mp4", SRC_W, SRC_H, 16.0)
    report = layout["gaming"]
    _, y, _, h = report["gameplay"]
    scale = report["gameplay_panel"][3] / h
    seam = (report["gameplay_panel"][1] + (2 * SEAM - y) * scale) / gl.CANVAS_H
    chin = (report["gameplay_panel"][1] + (2 * (CAM_FACE[1] + CAM_FACE[3]) - y) * scale) / gl.CANVAS_H
    assert layout["hook_center_y"] == pytest.approx(seam - gl.PICTURE_HOOK_ABOVE_SEAM, abs=0.012)
    assert chin < layout["hook_center_y"] < seam
    assert layout["caption_y"] > seam + 0.3                                          # captions stay on the game
    # The camera is where it was in the source: source-caption masking leaves it alone.
    (x0, y0, x1, y1), = layout["camera_boxes"]
    assert x0 == pytest.approx(2 * CAM[0] / SRC_W, abs=0.01) and x1 == pytest.approx(2 * (CAM[0] + CAM[2]) / SRC_W, abs=0.01)
    assert y0 < 0.03 and y1 == pytest.approx(2 * SEAM / SRC_H, abs=0.02)


def test_a_vertical_stream_nobody_is_in_keeps_the_hook_title_where_it_is(monkeypatch, tmp_path):
    # The streamer has left: no camera is found, and the clip is no game by the usual rules. It is still shown whole.
    frames, times = stream_clip(camera=False)
    analysed(monkeypatch, frames, times, faces=lambda sampled: [[] for _ in sampled])
    layout = gl.choose_gaming_layout(tmp_path / "clip.mp4", SRC_W, SRC_H, 16.0)
    assert layout is not None and layout["hook_center_y"] is None and "camera_boxes" in layout
    assert layout["camera_boxes"] == [] and layout["gaming"]["picture"][2] <= 2 * PICTURE[2]


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

def picture_profile(picture: Rect, camera: Rect = None, face=None, hud=()) -> GamingProfile:
    return GamingProfile(width=SRC_W, height=SRC_H, is_gaming=True, reason="portrait_picture", picture=picture,
                         facecam=camera, face=face, hud=list(hud))


def test_a_picture_wider_than_the_canvas_shape_is_fitted_across_it_on_black():
    layout = gl.build_picture_layout(picture_profile(Rect(658, 0, 604, 992)), 20.0)
    assert layout["video_filter"] == (
        f"[0:v]crop=604:992:658:0,scale=1080:1774:flags=lanczos,{gl.UPSCALE_SHARPEN_FILTER},setsar=1,"
        "pad=1080:1920:0:72:black[vout]"
    )
    assert layout["gaming"]["gameplay_panel"] == [0, 72, 1080, 1774]
    assert layout["gaming"]["foreground_height"] == 1774 and layout["foregrounds"][0]["foreground_share"] > 0.9


@pytest.mark.parametrize("picture,crop", [
    (Rect(656, 0, 608, 1080), [656, 0, 608, 1080]),     # 9:16 exactly
    (Rect(650, 0, 620, 1080), [656, 0, 608, 1080]),     # a little wide: a few columns come off both sides
    (Rect(660, 0, 600, 1080), [660, 6, 600, 1066]),     # a little tall: a few rows come off top and bottom
])
def test_a_picture_close_to_nine_by_sixteen_fills_the_canvas(picture, crop):
    layout = gl.build_picture_layout(picture_profile(picture), 20.0)
    assert layout["gaming"]["gameplay"] == crop and layout["gaming"]["gameplay_panel"] == [0, 0, 1080, 1920]
    assert "pad=" not in layout["video_filter"] and ",scale=1080:1920:" in layout["video_filter"]


def test_a_picture_taller_than_the_canvas_keeps_its_height():
    layout = gl.build_picture_layout(picture_profile(Rect(712, 0, 496, 1080)), 20.0)      # a phone screen, 9:19.5
    x, y, w, h = layout["gaming"]["gameplay_panel"]
    assert (y, h) == (0, 1920) and w == pytest.approx(1920 * 496 / 1080, abs=2) and abs(x - (1080 - w) / 2) <= 1
    assert layout["gaming"]["gameplay"] == [712, 0, 496, 1080]                               # nothing is cut off


def test_a_camera_whose_lower_edge_was_not_found_has_the_title_under_the_chin():
    picture = Rect(658, 0, 604, 992)
    face = (900.0, 70.0, 90.0, 110.0)
    # The rectangle found around the head reaches far into the game: its lower edge is not the camera's.
    layout = gl.build_picture_layout(picture_profile(picture, Rect(666, 8, 588, 600), face), 20.0)
    chin = (72 + 180 * 1774 / 992) / 1920
    assert layout["hook_center_y"] == pytest.approx(chin + gl.PICTURE_HOOK_BELOW_FACE, abs=0.005)
    assert layout["camera_boxes"]                                                             # still reported
    # No camera at all: the title keeps its usual place.
    assert gl.build_picture_layout(picture_profile(picture), 20.0)["hook_center_y"] is None


def test_captions_avoid_what_the_stream_draws_inside_the_picture():
    picture = Rect(658, 0, 604, 992)
    free = gl.build_picture_layout(picture_profile(picture, Rect(666, 8, 588, 264)), 20.0)
    assert free["caption_y"] == gl.CAPTION_CANDIDATES[0]
    # A bar the stream draws across the first caption row: the captions take another row.
    across = Rect(680, 730, 560, 60)
    moved = gl.build_picture_layout(picture_profile(picture, Rect(666, 8, 588, 264), hud=[across]), 20.0)
    assert moved["caption_y"] != free["caption_y"]


def test_only_what_lies_in_the_picture_is_taken_from_the_whole_frame_analysis():
    picture = Rect(658, 0, 604, 992)
    seen = GamingProfile(
        width=SRC_W, height=SRC_H, is_gaming=True, reason="facecam_hud",
        facecam=Rect(640, 8, 640, 264), face=(900.0, 70.0, 90.0, 110.0),
        hud=[Rect(642, 520, 28, 406), Rect(810, 650, 250, 276)],        # the first is the picture's own edge
    )
    profile = gl.picture_profile(picture, seen, SRC_W, SRC_H)
    assert profile.is_gaming and profile.reason == "portrait_picture" and profile.picture == picture
    assert profile.facecam.as_list() == [658, 8, 604, 264] and profile.face == seen.face
    assert [r.as_list() for r in profile.hud] == [[810, 650, 250, 276]]
    assert profile.summary()["picture"] == [658, 0, 604, 992]
    # A camera drawn around a keyed-out head is not a rectangle of the stream.
    seen.virtual_camera = True
    assert gl.picture_profile(picture, seen, SRC_W, SRC_H).facecam is None


# ---------------------------------------------------------------------------
# End to end on an encoded clip
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_an_encoded_vertical_stream_renders_without_bars_or_a_second_camera(monkeypatch, tmp_path):
    monkeypatch.setenv("GAMING_LAYOUT", "auto")
    rng = np.random.default_rng(13)
    small = [stream_frame(rng, i, ringing=False) for i in range(64)]                # 8 s at 8 fps
    source = tmp_path / "stream.mp4"
    encode = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "8", "-i", "-",
         "-vf", f"scale={SRC_W}:{SRC_H}:flags=neighbor", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12",
         "-pix_fmt", "yuv420p", str(source)],
        input=np.stack(small).tobytes(), capture_output=True,
    )
    assert encode.returncode == 0, encode.stderr
    monkeypatch.setattr(gl, "detect_faces", lambda sampled: faces_at_the_camera(sampled))

    layout = gl.choose_gaming_layout(source, SRC_W, SRC_H, 8.0)
    assert layout is not None and "picture" in layout["gaming"]
    x, _, w, _ = layout["gaming"]["gameplay"]
    assert 2 * PICTURE[0] <= x <= 2 * PICTURE[0] + 6 and 2 * (PICTURE[0] + PICTURE[2]) - 6 <= x + w <= 2 * (PICTURE[0] + PICTURE[2])

    render = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", "2", "-i", str(source), "-filter_complex", layout["video_filter"],
         "-map", "[vout]", "-frames:v", "1", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
        capture_output=True,
    )
    assert render.returncode == 0, render.stderr
    frame = np.frombuffer(render.stdout, np.uint8).reshape(gl.CANVAS_H, gl.CANVAS_W, 3)
    px, py, pw, ph = layout["gaming"]["gameplay_panel"]
    inside = frame[py + 20:py + ph - 20].max(axis=2)
    # The picture reaches both sides of the frame: no bar is left beside it.
    assert inside[:, :6].mean() > 40 and inside[:, -6:].mean() > 40
    # One camera: the room behind the streamer is on screen once, at the top, and not again below it.
    room = (np.abs(frame.astype(np.int16) - np.array([90, 70, 60])).max(axis=2) < 24).mean(axis=1) > 0.3
    rows = np.flatnonzero(room)
    assert len(rows) and rows[-1] - rows[0] < 0.3 * gl.CANVAS_H and rows[-1] < 0.35 * gl.CANVAS_H

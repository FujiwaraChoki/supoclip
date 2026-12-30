"""``vertical_split`` of a stream: the streamer's camera above the game, on ordinary requests (no Fleece, no switches).

The clips are drawn (``tests/fixtures/drawn_streams.py``) and go through the real decoder and face detector."""

import json
import shutil
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import pytest

from src import video_utils
from src.edit_fx import env as fx_env
from src.media import gaming_layout as gl
from src.media import reframing, split_camera
from src.media.gaming_layout import Rect
from tests.fixtures import drawn_streams as drawn

W, H = drawn.W, drawn.H
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def scenes(t):
    return "menu" if 3 <= t < 6 else "cutscene" if 8 <= t < 10.5 else "play"


CLIPS = {
    "corner": drawn.stream(),
    "off_centre": drawn.stream(drawn.OFF_CENTRE, with_chat=True),
    "chat": drawn.stream(drawn.BESIDE_CHAT, with_chat=True),
    "scenes": drawn.stream(scene=scenes),
    "no_frame": drawn.stream(framed=False),
    "moving_face": drawn.stream(sway=3.0),
    "character": drawn.stream(character=lambda t: 2 < t < 9),
    "no_camera": drawn.stream(None),
    "no_hud": drawn.stream(None, with_hud=False),
    "only_a_character": drawn.stream(None, character=lambda t: t % 5 < 2),
    "interview": drawn.interview,
}
CAMERAS = {
    "corner": drawn.CORNER, "off_centre": drawn.OFF_CENTRE, "chat": drawn.BESIDE_CHAT, "scenes": drawn.CORNER,
    "no_frame": drawn.CORNER, "moving_face": drawn.CORNER, "character": drawn.CORNER,
}


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("streams")
    with ThreadPoolExecutor(4) as pool:
        paths = {name: pool.submit(drawn.write, folder / f"{name}.mp4", draw) for name, draw in CLIPS.items()}
        return {name: path.result() for name, path in paths.items()}


@pytest.fixture(autouse=True)
def ordinary_request(monkeypatch):
    for name in ("GAMING_LAYOUT", "AIM_FRAMING", "FLEECE_DEFAULT"):
        monkeypatch.delenv(name, raising=False)
    fx_env.start_job(False)
    yield
    fx_env.start_job(False)


@needs_ffmpeg
@pytest.mark.parametrize("name", list(CAMERAS))
def test_the_streamers_camera_goes_above_the_game(clips, name):
    verdict, layout = split_camera.plan_split(clips[name], W, H)
    assert verdict == "camera"
    report = layout["gaming"]
    x, y, w, h = CAMERAS[name]
    cx, cy, cw, ch = report["facecam"]
    # All of the camera and nothing but the camera, whatever sits around it.
    assert x <= cx <= x + 8 and y <= cy <= y + 10 and x + w - 10 <= cx + cw <= x + w and y + h - 14 <= cy + ch <= y + h
    assert report["facecam_panel"][3] + report["gameplay_panel"][3] == 1920
    # It stays through menus, cutscenes and characters, and the game panel does not show it again.
    assert report["fallback_ranges"] == [] and "segments" not in report
    gx, gy, gw, gh = report["gameplay"]
    assert gx >= x + w or gx + gw <= x or gy >= y + h or gy + gh <= y
    assert gx < W / 2 < gx + gw and gy < H / 2 < gy + gh and gh >= gl.CROP_MIN_ROWS * H


@needs_ffmpeg
def test_the_huds_cut_outs_wait_while_a_menu_or_a_cutscene_is_on(clips):
    _, layout = split_camera.plan_split(clips["scenes"], W, H)
    hud = layout["gaming"]["hud"]
    # The whole elements, though they are on screen for little more than half of the clip.
    assert hud and all(item["source"][3] >= 60 for item in hud)
    for item in hud:
        assert np.allclose(item["hidden"], [[3, 6], [8, 10.5]], atol=0.1)


@needs_ffmpeg
@pytest.mark.parametrize("name,verdict", [
    ("no_camera", "game"), ("no_hud", "game"), ("only_a_character", "game"), ("interview", "people")])
def test_without_a_camera_there_is_no_camera_panel(clips, name, verdict):
    assert split_camera.plan_split(clips[name], W, H) == (verdict, None)


@needs_ffmpeg
def test_two_people_keep_their_split(clips):
    plan = reframing.detect_speaker_reframe_plan(clips["interview"], "vertical_split")
    assert plan["mode"] == "split" and plan["regions"]["left"]["center_x"] < W / 2 < plan["regions"]["right"]["center_x"]


def rendered(clip, tmp_path, output_format="vertical_split"):
    output, report = tmp_path / "out.mp4", {}
    assert video_utils.create_optimized_clip(
        clip, 1.0, 9.0, output, False, output_format=output_format, extend_to_sentence=False, layout_report=report)
    capture = cv2.VideoCapture(str(output))
    frames = []
    for t in (1.0, 3.5, 6.0):               # play, the menu, play
        capture.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = capture.read()
        assert ok and frame.shape[:2] == (1920, 1080)
        frames.append(frame)
    capture.release()
    return report, frames


@needs_ffmpeg
def test_an_ordinary_clip_is_rendered_with_the_camera_on_top(clips, tmp_path):
    report, frames = rendered(clips["scenes"], tmp_path)
    layout = report["vertical_layout"]
    assert layout["kind"] == "gaming" and layout["framing"]["output_format"] == "vertical_split"
    assert layout["framing"]["gaming_mode"] == "off"
    panel = layout["framing"]["gaming"]["facecam_panel"][3]
    detector, haar = reframing._open_face_detectors()
    for frame in frames:
        x, y, w, h = reframing._detect_face_boxes(frame[:panel], detector, haar)[0]
        assert 0 < x and x + w < 1080 and 0 < y and y + h < panel and h > 0.2 * panel


@needs_ffmpeg
def test_gameplay_without_a_camera_is_one_picture(clips, tmp_path):
    report, _ = rendered(clips["no_camera"], tmp_path)
    assert report["vertical_layout"]["kind"] != "gaming"
    assert "vstack" not in report["vertical_layout"]["video_filter"]


@needs_ffmpeg
def test_fleeces_clips_never_come_here(clips, monkeypatch):
    monkeypatch.setenv("FLEECE_RUNTIME", "on")
    fx_env.start_job(True)
    monkeypatch.setattr(gl, "analyze_gaming_clip", lambda *_a, **_k: pytest.fail("a Fleece clip was measured for a split"))
    assert split_camera.plan_split(clips["corner"], W, H) == ("people", None)


@needs_ffmpeg
def test_fleece_measures_a_stream_as_before(clips, monkeypatch):
    monkeypatch.setenv("FLEECE_RUNTIME", "on")
    fx_env.start_job(True)
    (profile,) = gl.analyze_gaming_clip(clips["scenes"], W, H, 12.0)
    assert profile.fallback_ranges and not profile.hud_gone and profile.face_reach is None


def test_a_failed_look_splits_as_before(monkeypatch, tmp_path):
    monkeypatch.setattr(split_camera, "ffprobe_duration", lambda _path: 12.0)
    monkeypatch.setattr(gl, "analyze_gaming_clip", lambda *_a, **_k: 1 / 0)
    assert split_camera.plan_split(tmp_path / "clip.mp4", W, H) == ("people", None)
    assert split_camera.plan_split(tmp_path / "clip.mp4", 720, 1280) == ("people", None)


# --- who sits beside the camera ------------------------------------------------

def measured(frames, boxes):
    times = [i / 3 for i in range(len(frames))]
    small = np.stack([cv2.resize(frame, (640, 360), interpolation=cv2.INTER_AREA) for frame in frames])
    faces = [[tuple(v / 2 for v in box) for box in at] for at in boxes]
    evidence = gl.measure_frames(small, times)
    return [gl.classify_gaming(evidence, faces, W, H, len(frames) / 3)], {"evidence": evidence, "faces": faces, "frames": small}


def two_cameras(moving, count=40):
    land = drawn.world()
    frames, boxes = [], []
    for i in range(count):
        frame = land(i / 3) if moving else np.full((H, W, 3), (60, 50, 45), np.uint8)
        for at in ((20, 20, 400, 260), (860, 20, 400, 260)):
            drawn.camera(frame, at, i / 3 + at[0], sway=0.5)
        frames.append(frame)
        boxes.append([(178.0, 85.0, 84.0, 109.0), (1018.0, 85.0, 84.0, 109.0)])
    return frames, boxes


@pytest.mark.parametrize("moving", [True, False])
def test_two_people_with_a_camera_each_are_two_people(moving):
    profiles, seen = measured(*two_cameras(moving))
    assert split_camera._decide(profiles, seen) == ("people", [])


def test_faces_on_two_sides_have_to_keep_turning_up():
    left, right = (100.0, 100.0, 60.0, 70.0), (480.0, 100.0, 60.0, 70.0)
    assert split_camera._two_sides([[left, right]] * 10, 640, 360)
    assert split_camera._two_sides([[left]] * 5 + [[right]] * 5, 640, 360)               # one after the other
    assert not split_camera._two_sides([[left]] * 9 + [[left, right]], 640, 360)          # a stray detection
    assert not split_camera._two_sides([[left]] * 10, 640, 360) and not split_camera._two_sides([[]] * 10, 640, 360)


def test_a_borderless_head_has_to_be_there_for_most_of_the_clip():
    head = dict(width=W, height=H, is_gaming=True, reason="facecam_hud", facecam=Rect(0, 0, 300, 200), crosshair=True)
    assert split_camera._sure(gl.GamingProfile(**head, valid_fraction=0.4))
    assert split_camera._sure(gl.GamingProfile(**head, valid_fraction=0.9, virtual_camera=True))
    assert not split_camera._sure(gl.GamingProfile(**head, valid_fraction=0.5, virtual_camera=True))


# --- the crops -------------------------------------------------------------------

def test_the_game_crop_moves_off_a_camera_and_keeps_the_middle():
    crop = gl.gameplay_crop(1920, 1080, 1240, None)
    corner = Rect(0, 0, 400, 260)
    assert gl.crop_clear_of_camera(crop, corner, 1920, 1080, 1240) == crop
    above = gl.crop_clear_of_camera(crop, Rect(700, 20, 420, 260), 1920, 1080, 1240)
    assert above.y >= 280 and above.y2 == 1080 and above.x < 960 < above.x2
    assert above.w / above.h == pytest.approx(1080 / 1240, abs=0.01)
    beside = gl.crop_clear_of_camera(crop, Rect(300, 400, 300, 300), 1920, 1080, 1240)
    assert beside.x >= 600 and beside.h == 1080 and beside.x < 960 < beside.x2
    middle = Rect(760, 390, 400, 300)                                                    # nowhere to go: as it was
    assert gl.crop_clear_of_camera(crop, middle, 1920, 1080, 1240) == crop


def test_the_camera_panel_holds_the_head_wherever_it_goes():
    camera, face = Rect(0, 0, 400, 400), (150.0, 140.0, 90.0, 120.0)
    _, usual = gl.facecam_crop(camera, face)
    reach = (90.0, 60.0, 220.0, 260.0)
    crop, panel = gl.facecam_crop(camera, face, reach=reach)
    assert usual < panel <= gl.BOARD_CAMERA_MAX
    assert crop.x <= 90 and crop.x2 >= 310 and crop.y <= 60 and crop.y2 >= 320
    # A calm head changes nothing.
    assert gl.facecam_crop(Rect(0, 0, 640, 360), (280.0, 110.0, 80.0, 100.0)) == gl.facecam_crop(
        Rect(0, 0, 640, 360), (280.0, 110.0, 80.0, 100.0), reach=(270.0, 105.0, 100.0, 110.0))


# --- the studio --------------------------------------------------------------------

def test_the_studio_replays_the_camera_layout_of_a_split_clip(monkeypatch, tmp_path):
    from src.clip_source_map import load_clip_vertical_layout, save_clip_vertical_layout
    from src.services import editor_service

    clean = tmp_path / "clean.mp4"
    clean.write_bytes(b"clip")
    save_clip_vertical_layout(clean, {
        "kind": "gaming", "video_filter": "[0:v]null[vout]", "mode": "complex", "width": W, "height": H, "duration": 8.0})
    monkeypatch.setattr(reframing, "ffprobe_video_size", lambda _path: (W, H))
    monkeypatch.setattr("src.media.ffmpeg.ffprobe_duration", lambda _path: 8.0)
    monkeypatch.setattr(reframing, "detect_speaker_reframe_plan", lambda *_a: pytest.fail("split again"))
    baked = []
    monkeypatch.setattr(editor_service, "apply_editor_layout", lambda _source, layout, *_a: baked.append(layout) or True)
    stored = json.loads(json.dumps(load_clip_vertical_layout(clean)))
    assert editor_service.bake_editor_layout(clean, "vertical_split", clean, [(0.0, 8.0)], True, stored)
    assert baked[0]["kind"] == "gaming" and baked[0]["vertical_plan"] == ("[0:v]null[vout]", "complex")


def test_an_original_window_is_measured_before_a_second_encode(tmp_path, monkeypatch):
    source, cut = tmp_path / "whole.mp4", tmp_path / "cut.mp4"
    calls = []
    monkeypatch.setattr(split_camera, "ffprobe_duration", lambda _: 6.0)
    monkeypatch.setattr("src.media.ffmpeg.ffprobe_video_size", lambda _: (W, H))

    def analyze(path, *args, seen, **kwargs):
        calls.append((path, kwargs))
        return []

    monkeypatch.setattr(gl, "analyze_gaming_clip", analyze)
    split_camera.plan_split(cut, W, H, source=source, ranges=[(90, 96)])
    split_camera.plan_split(cut, W, H, source=source, ranges=[(10, 13), (90, 93)])
    assert calls == [(source, {"clip_start": 90, "clip_duration": 6}), (cut, {})]


def test_a_small_live_inset_survives_a_stationary_game_character(monkeypatch):
    from types import SimpleNamespace

    camera = Rect(4, 130, 120, 68)
    profile = gl.GamingProfile(640, 360, False, "people_on_screen", facecam=camera,
                               face=(44, 148, 21, 32), valid_fraction=1.0, hud=[Rect(10, 280, 70, 60)])
    seen = {"evidence": SimpleNamespace(shape=(360, 640)), "faces": [[profile.face]] * 20}
    monkeypatch.setattr(gl, "find_facecam_rect", lambda *_: camera)
    monkeypatch.setattr(gl, "is_alive", lambda *_: True)
    assert split_camera._decide([profile], seen)[0] == "camera"
    profile.hud.clear()
    assert split_camera._decide([profile], seen)[0] == "people"


def test_round_camera_can_leave_while_hud_stays(monkeypatch):
    monkeypatch.setattr(gl, "layout_valid_samples", lambda *_: np.ones(18, dtype=bool))
    face = [(18, 28, 24, 32)]
    seen = [face] * 6 + [[]] * 7 + [face] * 5
    camera, hud = gl.camera_samples(None, np.zeros((2, 2)), Rect(0, 0, 70, 70), seen, framed=False)
    assert hud.all()
    assert camera.tolist() == [True] * 6 + [False] * 7 + [True] * 5


def test_an_inner_line_at_the_side_of_a_face_yields_to_the_enclosing_camera(monkeypatch):
    evidence = gl.measure_frames(np.zeros((3, 360, 640, 3), dtype=np.uint8), [0.0, 1.0, 2.0])
    profile = gl.GamingProfile(1280, 720, True, "facecam_hud", facecam=Rect(8, 252, 188, 104),
                               face=(148, 266, 48, 62))
    monkeypatch.setattr(gl, "find_facecam_rect", lambda *a, **kw: Rect(0, 82, 180, 100))
    corrected = split_camera._check_camera_edges(profile, evidence)
    assert corrected.facecam.x2 > 340 and corrected.facecam.y < 180
    assert split_camera._check_camera_edges(corrected, evidence) is corrected
    # A neighbouring panel that does not contain the first measurement never replaces it.
    monkeypatch.setattr(gl, "find_facecam_rect", lambda *a, **kw: Rect(26, 82, 180, 100))
    assert split_camera._check_camera_edges(profile, evidence) is profile

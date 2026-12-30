"""The look at finished clips of the standard engine (media.render_check), on videos drawn and rendered here."""

import json
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from src import video_utils
from src.clip_source_map import clip_source_map_path
from src.edit_fx import env as fx_env
from src.media import gaming_layout as gl
from src.media import render_check as rc
from src.media.face_detection import YuNetFaceDetector
from src.media.ffmpeg import ffprobe_video_size
from src.media.reframing import build_full_frame_filter
from src.services import video_service
from src.services.video_service import VideoService

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

W, H, FPS, SECONDS = 1280, 720, 6, 8
SKIN = (255, 0, 255)
CAMERA = (960, 40, 300, 180)
SCORES = {"virality_score": 91, "hook_score": 24, "engagement_score": 23, "value_score": 22, "shareability_score": 22}


@pytest.fixture(autouse=True)
def heads_are_magenta(monkeypatch):
    """Faces are drawn discs, and the detector finds discs: like YuNet it returns boxes clipped to the picture and
    features held at its edge."""
    def detect(self, frame, landmarks=False):
        blue, green, red = (frame[..., i].astype(int) for i in range(3))
        mask = ((blue > 170) & (red > 170) & (green < 100)).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        height, width = mask.shape
        out = []
        for x, y, w, h, area in cv2.connectedComponentsWithStats(mask)[2][1:]:
            if min(w, h) < 6 or area < 0.5 * w * h:
                continue
            left = x + w - h if x <= 1 and w < 0.9 * h else x         # half a head at the edge is half a head
            size = max(w, h)
            row = [float(x), float(y), float(w), float(h), 0.9]
            for px, py in ((.3, .4), (.7, .4), (.5, .55), (.35, .75), (.65, .75)):
                row += [min(width, max(0.0, left + px * size)), min(height, max(0.0, y + py * h))]
            out.append(tuple(row) if landmarks else tuple(row[:5]))
        return out

    monkeypatch.setattr(YuNetFaceDetector, "detect", detect)
    monkeypatch.setenv("GAMING_LAYOUT", "auto")
    monkeypatch.setattr(video_utils, "load_cached_transcript_data", lambda _path: None)
    fx_env.start_job(False)


def game(rng):
    frame = np.full((H, W, 3), rng.integers(20, 160, 3), np.uint8)
    for _ in range(50):
        x, y = int(rng.integers(-100, W)), int(rng.integers(-100, H))
        cv2.rectangle(frame, (x, y), (x + int(rng.integers(60, 400)), y + int(rng.integers(60, 300))),
                      [int(v) for v in rng.integers(20, 160, 3)], -1)
    return frame


def person(frame, x, y, size):
    cv2.rectangle(frame, (x - size, y + size), (x + size, H), (90, 60, 40), -1)
    cv2.circle(frame, (x, y), size, SKIN, -1)


def stream(rng, i):
    frame = game(rng)
    x, y, w, h = CAMERA
    camera = np.full((h, w, 3), (70, 80, 60), np.uint8)
    cv2.circle(camera, (w // 2 + i % 5, 80), 38, SKIN, -1)
    frame[y:y + h, x:x + w] = camera
    cv2.rectangle(frame, (x, y), (x + w, y + h), (255, 255, 255), 4)
    return frame


def talk(rng, i):
    frame = np.full((H, W, 3), (120, 130, 110), np.uint8)
    person(frame, W // 2 + i % 7, 300, 130)
    return frame


def two_people(rng, i):
    frame = np.full((H, W, 3), (120, 130, 110), np.uint8)
    person(frame, 300 + i % 7, 320, 90)
    person(frame, 980 - i % 7, 320, 90)
    return frame


def night(rng, i):
    return (game(rng) * 0.08).astype(np.uint8)


def upright_between_bars(rng, i):
    frame = np.zeros((H, W, 3), np.uint8)
    frame[:, 438:842] = np.maximum(game(rng)[:, 438:842], 60)
    return frame


@pytest.fixture
def film(tmp_path):
    def make(draw, name="source"):
        rng = np.random.default_rng(3)
        path = tmp_path / f"{name}.mp4"
        frames = b"".join(draw(rng, i).tobytes() for i in range(FPS * SECONDS))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                        "-f", "lavfi", "-t", str(SECONDS), "-i", "sine=frequency=300", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], input=frames, check=True)
        return path
    return make


def crop_at(x):
    look = rc.Look([], np.zeros((1, 2, 2, 3)), np.zeros((1, 2, 2, 3)), (W, H), float(SECONDS))
    return rc._cover(look, x)


def panels(crops, reason="wide_pair"):
    chains = [f"[p{i}]crop={w}:{h}:{x}:{y},scale=1080:960,setsar=1[o{i}]" for i, (x, y, w, h) in enumerate(crops)]
    row = dict(rc.foreground(0, SECONDS, "pair", reason, 1920), panels=[list(crop) for crop in crops])
    return {"kind": "interview", "mode": "complex", "caption_y": 0.5, "foregrounds": [row],
            "video_filter": ";".join(["[0:v]split=2[p0][p1]", *chains, "[o0][o1]vstack[vout]"])}


def fitted(reason="text_block"):
    return {"kind": "fit", "mode": "complex", "caption_y": 0.8, "video_filter": build_full_frame_filter(),
            "foregrounds": [rc.foreground(0, SECONDS, "fit", reason, 1080 * H / W, [0, 0, W, H])]}


def with_camera(camera, face=None):
    profile = gl.GamingProfile(W, H, True, "gameplay", facecam=gl.Rect(*camera), face=face)
    return gl.build_gaming_layout(profile, float(SECONDS))


@pytest.fixture
def deliver(monkeypatch, tmp_path, caplog):
    """The clip the standard route delivers when the planner chooses ``layout``, its sidecar and how often it was drawn."""
    async def run(source, layout=None, **kwargs):
        drawn = []
        real = video_utils.create_optimized_clip

        def counted(*args, **changes):
            drawn.append(changes)
            return real(*args, **changes)

        monkeypatch.setattr(video_service, "create_optimized_clip", counted)
        if layout is not None:
            monkeypatch.setattr(video_utils, "build_vertical_filter_plan", rc.replayed(layout))
        out = tmp_path / "clips"
        out.mkdir(exist_ok=True)
        segment = {"start_time": "00:00", "end_time": f"00:0{SECONDS}", "keep_ranges": [(0.0, float(SECONDS))], "text": "words",
                   "relevance_score": 0.9, "reasoning": "r", **SCORES}
        info = await VideoService.create_single_clip(source, segment, 0, out, **{"add_subtitles": False, **kwargs})
        assert info is not None and ffprobe_video_size(Path(info["path"])) == (1080, 1920)
        assert sorted(p.name for p in out.glob("*.mp4")) == [info["filename"]]
        assert "could not run" not in caplog.text       # every check had its say
        stored = json.loads(clip_source_map_path(Path(info["path"])).read_text())["vertical_layout"]
        return info, stored["framing"].get("render_check"), drawn
    return run


def scores(info):
    return {key: info[key] for key in SCORES}


async def test_a_crop_that_lost_the_streamer_is_drawn_again_with_the_camera_on_top(film, deliver):
    info, checked, drawn = await deliver(film(stream), crop_at(400))
    assert checked == {"found": ["webcam_missing"], "left": [], "repaired": True}
    assert len(drawn) == 2 and scores(info) == SCORES
    layout = json.loads(clip_source_map_path(Path(info["path"])).read_text())["vertical_layout"]
    assert layout["kind"] == "gaming" and layout["framing"]["gaming"]["facecam"]        # the studio opens on this framing


async def test_a_camera_panel_that_cuts_the_face_is_drawn_again(film, deliver):
    x, y, w, h = CAMERA
    info, checked, drawn = await deliver(film(stream), with_camera((x + w // 2, y, w // 2, h), (x + w // 2, y + 42, 76, 76)))
    assert checked == {"found": ["webcam_cut"], "left": [], "repaired": True}
    assert len(drawn) == 2 and scores(info) == SCORES


async def test_a_second_piece_of_the_game_in_place_of_the_camera_goes(film, deliver):
    info, checked, drawn = await deliver(film(lambda rng, i: game(rng)), with_camera((60, 60, 400, 230)))
    assert checked == {"found": ["duplicate_panels"], "left": [], "repaired": True}


async def test_two_panels_of_the_same_person_become_one_picture(film, deliver):
    info, checked, drawn = await deliver(film(talk), panels([(300, 0, 680, 604), (340, 20, 680, 604)]))
    assert checked == {"found": ["duplicate_panels"], "left": [], "repaired": True}


async def test_an_upright_picture_between_bars_is_enlarged(film, deliver):
    info, checked, drawn = await deliver(film(upright_between_bars), fitted())
    assert checked == {"found": ["tiny_picture"], "left": [], "repaired": True}


@pytest.mark.parametrize("draw,layout", [
    (stream, None), (stream, with_camera(CAMERA)), (talk, None), (two_people, None), (night, None), (night, fitted()),
    (lambda rng, i: game(rng), None), (talk, crop_at(640)), (two_people, panels([(0, 60, 680, 604), (600, 60, 680, 604)])),
    (lambda rng, i: np.maximum(game(rng), 60), fitted()), (upright_between_bars, fitted("explicit_fit")),
    (lambda rng, i: game(rng), panels([(0, 60, 640, 568), (640, 60, 640, 568)], "game_comparison")),
    (talk, crop_at(100)),
], ids=["stream", "stream_layout", "talk", "two_people", "night", "night_fitted", "game_without_camera", "one_person", "pair", "wide_page",
        "asked_for", "comparison", "nobody_in_view_without_a_camera"])
async def test_what_is_meant_that_way_is_delivered_as_drawn(film, deliver, draw, layout):
    info, checked, drawn = await deliver(film(draw), layout)
    assert checked == {"found": [], "left": [], "repaired": False}
    assert len(drawn) == 1 and scores(info) == SCORES


def captions_at(monkeypatch, row):
    """Burns two lines at ``row``, or where the render is told to put them."""
    def build(*args, position_y_override=None, **_kwargs):
        width, height, path = args[3], args[4], args[5]
        y = int((position_y_override if position_y_override is not None else row) * height)
        path.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,110,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,8,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:01:00.00,Default,,0,0,0,,{{\\an5\\pos({width // 2},{y})}}WHAT THEY SAID\\NMMMMMMMMMM
""", encoding="utf-8")
        return True
    monkeypatch.setattr(video_utils, "build_assemblyai_ass_subtitles", build)
    monkeypatch.setattr(video_utils, "_resolve_source_captions", lambda *_a, **_k: (None, "none"))


async def test_captions_across_the_face_move_to_a_free_row(film, deliver, monkeypatch):
    captions_at(monkeypatch, 0.42)
    info, checked, drawn = await deliver(film(talk), {**crop_at(640), "caption_y": 0.42}, add_subtitles=True)
    assert checked == {"found": ["text_over_face"], "left": [], "repaired": True}
    assert drawn[1]["caption_override"] == {"position_y": 0.80}


async def test_captions_below_the_face_stay(film, deliver, monkeypatch):
    captions_at(monkeypatch, 0.8)
    _, checked, drawn = await deliver(film(talk), {**crop_at(640), "caption_y": 0.8}, add_subtitles=True)
    assert checked["found"] == [] and len(drawn) == 1


async def test_a_fault_that_stays_costs_the_score_and_not_the_clip(film, deliver, monkeypatch):
    monkeypatch.setenv("GAMING_LAYOUT", "off")      # the operator has no camera layouts, so there is nothing to repair it with
    info, checked, drawn = await deliver(film(stream), crop_at(400))
    assert checked["left"] == ["webcam_missing"] and not checked["repaired"] and len(drawn) == 1
    assert checked["scores_before"] == SCORES
    assert info["virality_score"] == rc.ONE_FAULT == sum(info[key] for key in rc.SCORES)


async def test_a_repair_that_fails_keeps_the_first_take(film, deliver, monkeypatch):
    monkeypatch.setattr(rc, "_with_camera", lambda *_a: {**crop_at(400), "video_filter": "[0:v]nosuchfilter[vout]"})
    info, checked, drawn = await deliver(film(stream), crop_at(400))
    assert len(drawn) == 2 and checked["left"] == ["webcam_missing"] and info["virality_score"] == rc.ONE_FAULT


async def test_replacement_check_timeout_preserves_first_take_and_penalty(film, deliver, monkeypatch):
    original = rc.faults

    def check(path, *args):
        if path.stem.endswith("_again"):
            raise subprocess.TimeoutExpired("ffmpeg", 1)
        return original(path, *args)

    monkeypatch.setattr(rc, "faults", check)
    info, checked, drawn = await deliver(film(stream), crop_at(400))
    assert len(drawn) == 2 and checked["left"] == ["webcam_missing"] and not checked["repaired"]
    assert checked["scores_before"] == SCORES and info["virality_score"] == rc.ONE_FAULT


async def test_a_look_that_fails_changes_nothing(film, deliver, monkeypatch):
    def broken(*_a):
        raise subprocess.TimeoutExpired("ffmpeg", 1)
    monkeypatch.setattr(rc, "take_look", broken)
    info, checked, drawn = await deliver(film(talk), crop_at(640))
    assert checked is None and len(drawn) == 1 and scores(info) == SCORES


@pytest.mark.parametrize("fleece,setting", [(True, "on"), (False, "off")])
async def test_fleece_and_the_brake_never_look(film, deliver, monkeypatch, fleece, setting):
    monkeypatch.setenv("RENDER_CHECK", setting)
    monkeypatch.setattr(rc, "take_look", lambda *_a: pytest.fail("this clip is not for the standard look"))
    fx_env.start_job(fleece)
    try:
        info, checked, drawn = await deliver(film(stream), crop_at(400))
    finally:
        fx_env.start_job(False)
    assert checked is None and len(drawn) == 1 and scores(info) == SCORES


def test_clips_rendered_again_with_new_settings_are_looked_at_too(film, monkeypatch, tmp_path):
    monkeypatch.setenv("GAMING_LAYOUT", "off")
    monkeypatch.setattr(video_utils, "build_vertical_filter_plan", rc.replayed(crop_at(400)))
    segment = {"start_time": "00:00", "end_time": "00:08", "keep_ranges": [(0.0, 8.0)], "text": "t", "relevance_score": 1, "reasoning": "", **SCORES}
    info, = video_utils.create_clips_from_segments(film(stream), [segment], tmp_path / "again", add_subtitles=False)
    assert info["virality_score"] == rc.ONE_FAULT and segment["virality_score"] == 91
    path = Path(info["path"])
    # The next render is judged on its own: it starts from what the analysis gave, unless the row was changed since.
    assert rc.scores_before(info, path) == SCORES
    assert rc.scores_before({**info, "virality_score": 30}, path) == {}


@pytest.mark.parametrize("left,most", [(1, rc.ONE_FAULT), (2, rc.MORE_FAULTS)])
@pytest.mark.parametrize("given", [SCORES, {**SCORES, "virality_score": 80, "hook_score": 0},
                                   {"virality_score": 100, **{key: 25 for key in rc.SCORES}}])
def test_lowered_parts_add_up_and_lowering_twice_changes_nothing(given, left, most):
    lower = rc.capped(given, left)
    assert lower["virality_score"] == most == sum(lower[key] for key in rc.SCORES)
    assert all(0 <= lower[key] <= given[key] for key in rc.SCORES)
    assert rc.capped(lower, left) == {}


def test_a_low_score_and_a_clean_clip_keep_their_scores():
    assert rc.capped({**SCORES, "virality_score": 50}, 1) == {} and rc.capped(SCORES, 0) == {}


def test_borderless_camera_requires_a_persistent_live_head_and_screen_detail(monkeypatch):
    from types import SimpleNamespace

    evidence = SimpleNamespace(shape=(540, 960), persist=np.ones((540, 960)))
    box = (800, 390, 48, 56)
    shifted = (830, 400, 46, 52)
    boxes = [[box]] * 12 + [[shifted]] * 12
    monkeypatch.setattr(gl, "is_alive", lambda *_: True)
    assert rc._corner_camera(evidence, box, boxes)
    assert not rc._corner_camera(evidence, box, boxes[:12] + [[]] * 8)
    assert not rc._corner_camera(evidence, (430, 280, 48, 56), boxes)
    monkeypatch.setattr(gl, "is_alive", lambda *_: False)
    assert not rc._corner_camera(evidence, box, boxes)
    monkeypatch.setattr(gl, "is_alive", lambda *_: True)
    evidence.persist.fill(0)
    assert not rc._corner_camera(evidence, box, boxes)


def test_most_samples_missing_or_cut_is_a_bad_camera():
    assert rc._camera_fault(["missing"] * 14 + ["cut"] * 3 + ["whole"] * 7) == "webcam_cut"
    assert rc._camera_fault(["missing"] * 3 + ["whole"] * 21) is None


def test_analyzed_split_is_checked_but_an_ordinary_two_person_split_has_no_plan():
    layout = {"video_filter": "null", "framing": {"output_format": "vertical_split"}}
    assert rc.wanted({"vertical_layout": layout})
    assert not rc.wanted({})

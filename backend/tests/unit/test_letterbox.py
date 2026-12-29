"""Black bars baked into a source are measured once and the layout is planned on the picture between them."""

import shutil
import subprocess

import cv2
import numpy as np
import pytest

from src.media import caption_paint, letterbox, reframing
from src.media.letterbox import bars_from_frames, bars_that_keep_faces_whole, detect_letterbox, plan_on_picture

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")


def _frames(count, height=180, width=320, top=0, bottom=0, level=120):
    frames = np.full((count, height, width), level, dtype=np.uint8)
    if top:
        frames[:, :top] = 0
    if bottom:
        frames[:, height - bottom:] = 0
    return frames


def test_bars_are_measured_as_a_share_of_the_height():
    top, bottom = bars_from_frames(_frames(12, top=23, bottom=23))
    assert top == pytest.approx(23 / 180) and bottom == pytest.approx(23 / 180)
    # One bar only (a shot placed at the top of the frame).
    assert bars_from_frames(_frames(12, top=40)) == (pytest.approx(40 / 180), 0.0)


def test_a_frame_without_bars_and_thin_strips_are_left_alone():
    assert bars_from_frames(_frames(12)) is None
    assert bars_from_frames(_frames(12, top=4, bottom=4)) is None       # encoder padding
    assert bars_from_frames(_frames(12, top=60, bottom=60)) is None     # less than half the frame is picture


def test_a_dark_background_is_picture_not_a_bar():
    """A code editor or a dark-mode page: dark margins around the content, but not black."""
    frames = np.full((12, 180, 320), 22, dtype=np.uint8)
    frames[:, 40:140, 96:224] = 60
    assert bars_from_frames(frames) is None


def test_dark_frames_do_not_decide_and_a_subtitle_in_a_bar_goes_with_it():
    frames = _frames(12, top=23, bottom=23)
    frames[:3] = 0                                   # a fade from black: says nothing about bars
    assert bars_from_frames(frames)[0] == pytest.approx(23 / 180)
    # The source writes its own subtitles into the bottom bar for a sixth of the clip: the bar goes,
    # subtitles included (the clip gets its own captions).
    frames = _frames(12, top=23, bottom=23)
    frames[4:6, 165:172, 90:230] = 235
    top, bottom = bars_from_frames(frames)
    assert top == pytest.approx(23 / 180) and bottom == pytest.approx(23 / 180)
    # A compilation where a sixth of the frames have no bars: those rows are picture there, so they stay.
    mixed = _frames(12, top=23, bottom=23)
    mixed[4:6] = 120
    assert bars_from_frames(mixed) is None
    # Half the clip without bars: nothing to remove either.
    mixed = _frames(12, top=23, bottom=23)
    mixed[6:] = 120
    assert bars_from_frames(mixed) is None


def test_a_bar_with_a_channel_logo_in_it_is_still_a_bar():
    frames = _frames(12, top=23, bottom=23)
    frames[:, 4:18, 8:30] = 200                      # a small badge in the top bar, in every frame
    top, bottom = bars_from_frames(frames)
    assert top == pytest.approx(23 / 180) and bottom == pytest.approx(23 / 180)
    # A wide strip of picture there (a third of the width, always) is not a logo.
    frames = _frames(12, top=23, bottom=23)
    frames[:, 4:18, 100:220] = 200
    assert bars_from_frames(frames) == (0.0, pytest.approx(23 / 180))


def test_close_ups_keep_as_much_bar_as_keeps_their_faces_whole():
    # 1080 rows with 150-row bars: the picture is 780 rows.
    # Wide shots (faces a tenth of the frame): all of both bars go.
    assert bars_that_keep_faces_whole(150, 150, 1080, 0.10) == (150, 150)
    assert bars_that_keep_faces_whole(150, 150, 1080, 0.0) == (150, 150)
    # A face of 39% of the frame needs 936 rows to stay at 45%: 156 rows of bar stay, 72 go on each side.
    assert bars_that_keep_faces_whole(150, 150, 1080, 0.39) == (72, 72)
    # A face of 48% of the frame needs the whole frame: nothing is removed.
    assert bars_that_keep_faces_whole(150, 150, 1080, 0.48) is None
    # Uneven bars are trimmed in proportion.
    assert bars_that_keep_faces_whole(200, 100, 1080, 0.39) == (96, 48)


def test_plan_on_picture_puts_the_crop_in_front_of_every_read():
    assert plan_on_picture("crop=452:804:x=700:y=0,scale=1080:1920", "vf", 1920, 804, 138) == (
        "crop=1920:804:0:138,crop=452:804:x=700:y=0,scale=1080:1920")
    graph = "[0:v]split=2[bgsrc][ftsrc];[bgsrc]gblur[bg];[ftsrc]scale=1080:-2[fit];[bg][fit]overlay[vout]"
    assert plan_on_picture(graph, "complex", 1920, 804, 138) == (
        "[0:v]crop=1920:804:0:138[lbx0];"
        "[lbx0]split=2[bgsrc][ftsrc];[bgsrc]gblur[bg];[ftsrc]scale=1080:-2[fit];[bg][fit]overlay[vout]")
    twice = "[0:v]scale=540:960[a];[0:v]crop=10:10[b];[a][b]overlay[vout]"
    assert plan_on_picture(twice, "complex", 1920, 804, 138) == (
        "[0:v]crop=1920:804:0:138,split=2[lbx0][lbx1];"
        "[lbx0]scale=540:960[a];[lbx1]crop=10:10[b];[a][b]overlay[vout]")


def _letterboxed(path, bar=140, seconds=4):
    """A 1280x720 clip whose picture sits between two black bars of ``bar`` rows."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=1280x{720 - 2 * bar}:r=30:d={seconds}",
         "-vf", f"pad=1280:720:0:{bar}:black", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )


@needs_ffmpeg
def test_bars_are_found_in_a_clip_and_not_in_a_plain_one(tmp_path):
    boxed = tmp_path / "boxed.mp4"
    _letterboxed(boxed)
    top, bottom = detect_letterbox(boxed, 1280, 720)
    assert 140 <= top <= 146 and 140 <= bottom <= 146 and top % 2 == 0 and bottom % 2 == 0
    plain = tmp_path / "plain.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(plain)], check=True)
    assert detect_letterbox(plain, 1280, 720) is None


@needs_ffmpeg
def test_a_dark_scene_has_the_bars_of_its_recording(tmp_path):
    recording, dark, plain = (tmp_path / f"{name}.mp4" for name in ("recording", "dark", "plain"))
    _letterboxed(recording)
    for path, light in ((dark, "drawbox=x=500:y=300:w=300:h=200:c=white:t=fill"), (plain, "drawbox=x=300:y=0:w=300:h=720:c=white:t=fill")):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s=1280x720:r=30:d=4,{light}", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    assert detect_letterbox(dark, 1280, 720) is None, "by itself nobody knows where the picture ends"
    top, bottom = detect_letterbox(dark, 1280, 720, recording=recording)
    assert 140 <= top <= 146 and 140 <= bottom <= 146
    assert detect_letterbox(plain, 1280, 720, recording=recording) is None, "a shot that fills the frame keeps its picture"


@needs_ffmpeg
def test_the_plan_of_a_letterboxed_clip_renders_without_black_bands(tmp_path, monkeypatch):
    """The layout is planned on the picture; applied to the whole frame it leaves no bar in the output."""
    boxed = tmp_path / "boxed.mp4"
    _letterboxed(boxed)
    seen = {}

    def inner(path, width, height, *_args, **_kwargs):
        seen["size"] = (width, height)
        seen["bars_gone"] = detect_letterbox(path, width, height) is None
        # What the planner returns for a clip without a close subject: a centred full-height crop.
        crop_w = int(height * 9 / 16) // 2 * 2
        return {"kind": "crop", "mode": "vf", "caption_y": None,
                "video_filter": f"crop={crop_w}:{height}:{(width - crop_w) // 2}:0,scale=1080:1920"}

    monkeypatch.setattr(reframing, "_describe_vertical_layout", inner)
    described = reframing.describe_vertical_layout(boxed, 1280, 720)
    top, bottom = described["letterbox"]
    assert seen == {"size": (1280, 720 - top - bottom), "bars_gone": True}
    assert described["video_filter"].startswith(f"crop=1280:{720 - top - bottom}:0:{top},")
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(boxed), "-vf", described["video_filter"] + ",scale=108:192",
         "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(192, 108)
    assert (frame.max(axis=1) > 24).all()            # no black row left anywhere in the 9:16 frame


@needs_ffmpeg
def test_a_clip_without_bars_is_planned_as_before(tmp_path, monkeypatch):
    plain = tmp_path / "plain.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(plain)], check=True)
    calls = []
    monkeypatch.setattr(reframing, "_describe_vertical_layout", lambda path, w, h, *a, **k: calls.append((path, w, h)) or {
        "kind": "crop", "mode": "vf", "caption_y": None, "video_filter": "crop=404:720:438:0,scale=1080:1920"})
    described = reframing.describe_vertical_layout(plain, 1280, 720)
    assert calls == [(plain, 1280, 720)]
    assert "letterbox" not in described and described["video_filter"] == "crop=404:720:438:0,scale=1080:1920"
    monkeypatch.setattr(letterbox, "detect_letterbox", lambda *_a: (_ for _ in ()).throw(RuntimeError("probe failed")))
    assert reframing.describe_vertical_layout(plain, 1280, 720)["video_filter"].startswith("crop=404")


def _stage(count=10, height=180, width=320):
    """A talk on a black stage: close-ups with the head in the top quarter, and two full-frame cutaways."""
    frames = np.zeros((count, height, width), dtype=np.uint8)
    rng = np.random.default_rng(7)
    for index in range(count):
        if index in (3, 7):
            frames[index] = 90                       # footage that fills the frame
            frames[index, :46] = 8                   # ... under a dark sky
            continue
        head_x = 60 + 22 * (index % 5)               # the camera, and where he stands, change between shots
        frames[index, 6:46, head_x:head_x + 52] = rng.integers(120, 200, (40, 52))       # the head: 16% of a row
        frames[index, 46:, head_x - 30:head_x + 110] = rng.integers(90, 170, (height - 46, 140))
    frames[:, 8:16, 6:22] = 200                      # the channel's watermark, on every frame
    return frames


def test_a_speaker_on_a_black_stage_is_not_standing_in_a_bar():
    """His head lights a sixth of each row above his shoulders, as little as a logo in a bar would.
    Taken for a bar, the top quarter of the frame went, and the clip showed a torso without a head."""
    assert bars_from_frames(_stage()) is None


def test_a_head_that_keeps_its_place_is_still_not_a_logo():
    # A locked-off camera: the head stays where it is, but a face is never the same picture twice.
    frames = np.zeros((10, 180, 320), dtype=np.uint8)
    rng = np.random.default_rng(3)
    for index in range(10):
        frames[index, 6:46, 134:186] = rng.integers(90, 220, (40, 52))
        frames[index, 46:, 100:240] = rng.integers(90, 170, (134, 140))
    assert bars_from_frames(frames) is None


def test_a_logo_with_a_soft_noisy_edge_in_a_bar_is_still_a_logo():
    frames = _frames(12, top=23, bottom=23)
    rng = np.random.default_rng(5)
    frames[:, 4:18, 8:30] = 200 + rng.integers(-6, 7, (12, 14, 22))
    frames[:, 3, 8:30] = rng.integers(4, 18, (12, 22))               # an edge that flickers around black
    top, bottom = bars_from_frames(frames)
    assert top == pytest.approx(23 / 180) and bottom == pytest.approx(23 / 180)


def test_black_that_fades_into_the_scene_is_not_a_bar():
    """Nothing is ever lit above the performer, but the picture does not start on an edge there."""
    frames = np.zeros((12, 180, 320), dtype=np.uint8)
    frames[:, 40:, 100:210] = 140                    # one lit figure, black all round and above
    assert bars_from_frames(frames) is None
    # The same black above a picture that starts across the whole width is a bar.
    frames[:, 40:, :] = 140
    assert bars_from_frames(frames) == (pytest.approx(40 / 180), 0.0)


@pytest.mark.usefixtures("fleece_clip")
def test_one_edge_is_enough_for_a_pair_of_equal_bars():
    # A film look whose picture is dark at the top (a night sky with a few lights) and lit at the bottom.
    frames = _frames(12, top=23, bottom=23)
    frames[:, 23:60] = 6
    frames[:, 23:60, 40:130] = 60
    top, bottom = bars_from_frames(frames)
    assert top == pytest.approx(23 / 180) and bottom == pytest.approx(23 / 180)
    # The dark of a hall begins right under the upper bar: that is as tall as the lower one, which ends on an edge.
    frames = _frames(12, top=40, bottom=20)
    frames[:, 40:80] = 6
    frames[:, 40:80, 40:130] = 60
    assert bars_from_frames(frames) == (pytest.approx(20 / 180), pytest.approx(20 / 180))


def test_rows_with_a_face_in_them_are_not_removed():
    # A face from row 86 to 302 of 1080 (8% to 28%) reaches into a "bar" of 288 rows: those rows stay.
    assert letterbox.bars_without_faces(288, 0, 1080, [[(0.08, 0.28)]]) == (0, 0)
    assert letterbox.bars_without_faces(150, 150, 1080, [[], [(0.08, 0.28)]]) == (0, 150)
    assert letterbox.bars_without_faces(150, 150, 1080, [[(0.70, 0.95)]]) == (150, 0)
    # Faces in the picture, and a box that only just crosses the bar's edge, change nothing.
    assert letterbox.bars_without_faces(150, 150, 1080, [[(0.30, 0.60)], []]) == (150, 150)
    assert letterbox.bars_without_faces(150, 150, 1080, [[(0.13, 0.43)]]) == (150, 150)
    assert letterbox.bars_without_faces(150, 150, 1080, []) == (150, 150)


@needs_ffmpeg
def test_a_face_found_in_a_measured_bar_keeps_that_bar(tmp_path, monkeypatch):
    boxed = tmp_path / "boxed.mp4"
    _letterboxed(boxed)
    monkeypatch.setattr(letterbox, "face_rows", lambda frames: [[(0.05, 0.17)] for _ in frames])
    top, bottom = detect_letterbox(boxed, 1280, 720)
    assert top == 0 and 140 <= bottom <= 146


def _broadcast(bar=True, shots=8, picture_still=False):
    """Grey frames of a news report: other pictures all the time, one bar under them."""
    rng = np.random.default_rng(5)
    looks = [cv2.resize(rng.integers(0, 255, (12, 20), np.uint8), (160, 90)) for _ in range(1 if picture_still else shots)]
    frames = np.stack([looks[i * len(looks) // 32] for i in range(32)])
    if bar:
        frames[:, 74:86] = 60
        frames[:16, 77:82, 20:90] = 240       # its text changes once
        frames[16:, 77:82, 20:70] = 240
    return frames


def test_a_news_bar_is_found_where_it_begins():
    share = letterbox.ticker_from_frames(_broadcast())
    assert share == pytest.approx(16 / 90, abs=0.012)


@pytest.mark.parametrize("frames", [_broadcast(bar=False), _broadcast(picture_still=True), _broadcast()[:6]])
def test_no_news_bar_without_a_picture_that_changes_above_it(frames):
    assert letterbox.ticker_from_frames(frames) is None


def test_the_black_beside_the_last_tile_of_a_call_and_a_hotbar_are_not_news_bars():
    call, game = _broadcast(), _broadcast(bar=False)
    call[:, 72:] = 0
    call[:, 72:, 54:106] = _broadcast(bar=False)[:, :18, 54:106]
    assert letterbox.ticker_from_frames(call) is None
    game[:, 74:86, 39:121] = 140
    assert letterbox.ticker_from_frames(game) is None


def test_a_face_seen_in_a_drawing_now_and_then_does_not_keep_the_subtitles():
    mistaken, clear, close = [(0.2, 0.8)], [(0.2, 0.4)], [(0.3, 0.95)]
    assert not letterbox.faces_need_rows([mistaken] * 2 + [[]] * 14 + [clear] * 8, 0.16)
    assert letterbox.faces_need_rows([close] * 8 + [clear] * 8, 0.16)
    assert not letterbox.faces_need_rows([], 0.16)


def test_a_thin_black_edge_is_found_and_a_dark_scene_is_not():
    rng = np.random.default_rng(3)
    frames = rng.integers(60, 200, (8, 270, 480), dtype=np.uint8)
    edged = frames.copy()
    edged[:, :8] = 0
    assert letterbox.thin_border(edged) == (8 / 270, 0.0)
    assert letterbox.thin_border(frames) is None
    assert letterbox.thin_border(np.concatenate([edged[:, ::-1][:3], frames[:5]])) == (0.0, 8 / 270)      # one camera of two
    fading = frames.copy()
    fading[:, :60] = np.clip(np.arange(60) - 8, 0, 50)[None, :, None]     # a night sky above the scene
    assert letterbox.thin_border(fading) is None


def test_a_subtitle_that_stays_for_half_the_clip_is_still_a_subtitle():
    first, second, long = (0.15, 0.80, 0.84, 0.85), (0.08, 0.85, 0.92, 0.91), (0.01, 0.85, 0.98, 0.90)
    assert letterbox.subtitles_from_lines([[first]] * 8 + [[second]] * 7 + [[long]] * 16) == pytest.approx(0.212, abs=0.02)
    # The channel's web address, there from the first frame to the last.
    assert letterbox.subtitles_from_lines([[second]] * 31) is None


def test_a_second_line_that_begins_where_the_first_does_is_part_of_the_subtitle():
    def lines(first, second):
        return [(0.04, 0.84, first, 0.88), (0.04, 0.90, second, 0.95)]
    assert letterbox.subtitles_from_lines([lines(0.94, 0.25)] * 6 + [lines(0.96, 0.5)] * 6 + [[(0.14, 0.9, 0.89, 0.95)]] * 6) == pytest.approx(0.172, abs=0.01)
    # A table's rows begin at the left and end anywhere.
    assert letterbox.subtitles_from_lines([[(0.04, 0.72 + i / 10, 0.3 + i / 10, 0.76 + i / 10) for i in range(2)]] * 9 + [[(0.04, 0.9, 0.4, 0.94)]] * 9) is None


def test_dark_grey_bars_of_one_letterbox_are_bars_and_an_editor_is_not():
    frames = _frames(6, top=20, bottom=24)
    frames[frames == 0] = 11
    assert bars_from_frames(frames) is None
    top, bottom = letterbox.flat_bars(frames)
    assert top == pytest.approx(20 / 180) and bottom == pytest.approx(24 / 180)
    editor = np.full((6, 180, 320), 20, np.uint8)
    editor[:, 30:150, 40:140] = 180
    assert letterbox.flat_bars(editor) is None
    assert letterbox.flat_bars(_frames(6)) is None


def test_no_face_stands_in_the_bars_of_a_letterbox():
    assert letterbox._letterboxed(_frames(6, top=20, bottom=20), 20 / 180, 20 / 180)
    stage = _frames(6, top=20, bottom=20)
    stage[:, 20:60, 80:] = 0                    # somebody in front of black: the picture does not reach across
    assert not letterbox._letterboxed(stage, 20 / 180, 20 / 180)
    assert not letterbox._letterboxed(_frames(6, top=20, bottom=40), 20 / 180, 40 / 180)


@pytest.mark.parametrize("headline,misses", [(True, 7), (False, 13)])
def test_stop_reading_when_not_enough_frames_can_still_show_a_bar(monkeypatch, headline, misses):
    seen = []
    above = [(0.2, 0.2, 0.8, 0.25)]
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: seen.append(1) or above)
    assert letterbox._text_lines(np.zeros((32, 9, 16, 3), np.uint8), headline=headline) == []
    assert len(seen) == misses


def test_a_shorter_line_can_support_a_headline_that_appears_last(monkeypatch):
    # The first six frames miss, and only the last frame meets the full width and height tests.
    narrow = [(0.211, 0.669, 0.64, 0.739)]
    wide = [(0.2, 0.68, 0.651, 0.75)]
    frames = [[]] * 6 + [narrow] * 25 + [wide]
    source = iter(frames)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: next(source))
    assert letterbox._text_lines(np.zeros((32, 9, 16, 3), np.uint8), headline=True) == frames


def test_late_subtitles_and_known_bottom_rows_survive_the_early_exit(monkeypatch):
    from types import SimpleNamespace

    colour = np.zeros((32, 9, 16, 3), np.uint8)
    pack = SimpleNamespace(sample_uniform_bgr=lambda _: colour)
    monkeypatch.setattr(letterbox, "face_rows", lambda frames: [[] for _ in frames])
    late = [[(0.1, 0.8, 0.9, 0.85)], [(0.3, 0.8, 0.7, 0.85)]] * 10
    source = iter([[]] * 12 + late)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: next(source, []))
    assert letterbox._subtitles(pack, 1080) > 0
    assert letterbox._subtitles(pack, 1080, known=0.15) == 162


def test_a_headline_that_never_moves_gives_away_the_bar_under_a_still_studio():
    rng = np.random.default_rng(7)
    frames = np.repeat(rng.integers(60, 200, (1, 90, 160), np.uint8), 32, axis=0)
    frames[:, 10:63, 50:100] = rng.integers(0, 255, (32, 53, 50), np.uint8)          # who speaks
    moving = frames.copy()
    moving[:, 60:, 50:80] = rng.integers(0, 255, (32, 30, 30), np.uint8)             # and moves their hands at the bottom
    headline = [[0.04, 0.73, 0.94, 0.8]]
    frames[:, 63:] = 230
    assert letterbox.headline_bar(frames, [headline] * 32) == pytest.approx(27 / 90, abs=0.03)
    assert letterbox.headline_bar(frames, [[[0.04, 0.73, 0.3, 0.8]]] * 32) is None, "a name is no headline"
    assert letterbox.headline_bar(frames, [headline] * 12 + [[]] * 20) is None, "a title that goes away"
    assert letterbox.headline_bar(moving, [headline] * 32) is None, "it stands on the picture itself"
    slide = np.repeat(frames[:1], 32, axis=0)
    assert letterbox.headline_bar(slide, [headline] * 32) is None, "a slide"


def test_clips_that_begin_together_look_at_their_recording_once(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    import time

    recording, looked = tmp_path / "recording.mp4", []
    recording.write_bytes(b"film")

    def look(*args, **kwargs):
        looked.append(threading.get_ident())
        time.sleep(0.05)
        return np.zeros((0, 4, 4, 3), np.uint8)

    monkeypatch.setattr(letterbox, "ffprobe_duration", lambda path: 60.0)
    monkeypatch.setattr(letterbox, "_recording_frames", look)
    grey = np.zeros((3, 90, 160), np.uint8)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _: letterbox._bars_as_everywhere(grey, recording, 1920, 1080), range(4))) == [None] * 4
    assert len(looked) == 1


def test_ticker_bounds_headline_scan_by_steady_rows_and_keeps_bottom_edge_lines(monkeypatch):
    import warnings
    from types import SimpleNamespace

    rng = np.random.default_rng(11)
    # Static slide (upper picture exceeds THIRD_PICTURE): skips text detection completely.
    slide = np.repeat(rng.integers(60, 200, (1, 90, 160, 3), np.uint8), 32, axis=0)
    monkeypatch.setattr(letterbox.fx_env, "aim_enabled", lambda: True)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda _f: pytest.fail("unexpected text read"))
    assert letterbox._ticker(SimpleNamespace(sample_uniform_bgr=lambda _: slide), 1080) == 0

    # Moving footage with captions at y=0.76: no steady rows exist below 0.68, so min_y tightens to
    # int(0.97 * h) / h and the headline scan stops after 7 frames instead of reading all 32.
    moving = rng.integers(30, 220, (32, 90, 160, 3), np.uint8)
    seen = []
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda _f: seen.append(1) or [(0.2, 0.76, 0.8, 0.79)])
    assert letterbox._ticker(SimpleNamespace(sample_uniform_bgr=lambda _: moving), 1080) == 0
    assert len(seen) == 7

    # A stable wide line at y=0.975-0.995 (at or below int(0.97 * h)) still passes without a NumPy warning.
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda _f: [(0.1, 0.975, 0.9, 0.995)])
    monkeypatch.setattr(letterbox, "face_rows", lambda frames: [[] for _ in frames])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert letterbox._ticker(SimpleNamespace(sample_uniform_bgr=lambda _: moving), 1080) > 0

    # A real steady studio headline bar still runs detection and is found identically.
    studio = np.repeat(rng.integers(60, 200, (1, 90, 160, 3), np.uint8), 32, axis=0)
    studio[:, 10:63, 50:100] = rng.integers(0, 255, (32, 53, 50, 3), np.uint8)
    studio[:, 63:] = 230
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda _f: [(0.04, 0.73, 0.94, 0.80)])
    assert letterbox._ticker(SimpleNamespace(sample_uniform_bgr=lambda _: studio), 1080) == int((27 / 90 + 0.008) * 1080 // 2 * 2)


def test_headline_text_scan_stops_early_on_changing_caption_widths(monkeypatch):
    # Every frame has a wide line below TICKER_FROM, but each line has a different width so no single
    # fixed headline box can reach TICKER_SUPPORT.
    seen = []
    varying = [[(0.05 + 0.03 * (i % 8), 0.75, 0.95 - 0.03 * (i % 8), 0.80)] for i in range(32)]
    source = iter(varying)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda _f: seen.append(1) or next(source))
    assert letterbox._text_lines(np.zeros((32, 9, 16, 3), np.uint8), headline=True) == []
    assert len(seen) < 12


def test_subtitle_text_scan_keeps_off_centre_member_matching_a_centred_block(monkeypatch):
    # 19 frames with a centred two-line block (10 using second_a, 9 using second_b so neither is
    # filtered as still), 1 frame with only second_a standing alone off-centre, and 12 blank frames:
    # subtitles_from_lines counts all 20 frames via value membership in centred.
    second_a = (0.04, 0.90, 0.30, 0.95)
    second_b = (0.04, 0.90, 0.42, 0.95)
    frames = [[]] * 12 + [[second_a]] + [
        [(0.04, 0.84, 0.84 + 0.015 * (i % 8), 0.88), second_a if i < 10 else second_b]
        for i in range(19)
    ]
    source = iter(frames)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda _f: next(source))
    read = letterbox._text_lines(np.zeros((32, 9, 16, 3), np.uint8), headline=False)
    assert len(read) == 32
    assert letterbox.subtitles_from_lines(read) is not None


def test_lit_clip_edges_skip_probing_the_recording_for_letterbox_bars(tmp_path, monkeypatch):
    recording = tmp_path / "recording.mp4"
    recording.write_bytes(b"film")
    monkeypatch.setattr(letterbox, "_bars_of_recording", lambda *_a: pytest.fail("unexpected recording probe"))
    lit = np.full((10, 180, 320), 120, np.uint8)
    assert letterbox._bars_as_everywhere(lit, recording, 1920, 1080) is None


def test_bgr_to_grey_matches_float_channel_mean_for_all_sums():
    # Every possible BGR sum 0..765 matches colour.mean(axis=3).astype(np.uint8) identically.
    triples = np.array([[(min(255, s), max(0, min(255, s - 255)), max(0, s - 510)) for s in range(766)]], dtype=np.uint8)
    frames = triples[None, ...]
    np.testing.assert_array_equal(letterbox._bgr_to_grey(frames), frames.mean(axis=3).astype(np.uint8))

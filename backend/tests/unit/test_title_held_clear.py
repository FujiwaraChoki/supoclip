"""The hook title of a standard clip (no dynamic edits, no Fleece) is off every face for all of its time: it takes a
place that stays clear, leaves before the face comes, or is not shown (``media.caption_placement.keep_clear``)."""

import json
import re
import subprocess

import cv2
import numpy as np
import pytest

from src import video_utils
from src.caption_templates import get_template
from src.edit_fx import env as fx_env
from src.media import caption_placement as cp
from src.media import captions, clip_checks, reframing
from src.media.caption_placement import TitleClearance, TitlePlacement, keep_clear, with_camera_panels
from src.media.captions import build_assemblyai_ass_subtitles, build_hook_title_ass

HOME = TitlePlacement(0.12, "top", 4.0)
BLOCK = dict(block_width=0.80, block_height=0.08, start=0.12, smaller=(cp.SMALLER,))
LOW = (0.30, 0.50, 0.40, 0.20)             # a face the title at the top does not reach
HIGH = (0.30, 0.05, 0.40, 0.20)            # its eyes are at 10-15 %, under the title


def _samples(head_at):
    """Eight looks a second at one head; ``head_at(t)`` is its box, or None."""
    return [(i / 8, [head] if (head := head_at(i / 8)) else []) for i in range(32)]


def _hidden(placed, samples):
    w = BLOCK["block_width"] * placed.scale
    card = ((1 - w) / 2, placed.top, w, BLOCK["block_height"] * placed.scale)
    return [t for t, heads in samples if BLOCK["start"] <= t < placed.end and any(cp.covers(card, head) for head in heads)]


def test_a_title_that_hides_nobody_stays_as_it_is():
    assert keep_clear(_samples(lambda t: LOW), HOME, **BLOCK) is HOME
    assert keep_clear([], HOME, **BLOCK) is HOME
    # A single look is as likely a slip of the detector.
    assert keep_clear(_samples(lambda t: HIGH if t == 2.0 else LOW), HOME, **BLOCK) is HOME


def test_a_head_that_comes_up_for_half_a_second_moves_the_title():
    samples = _samples(lambda t: HIGH if 2.0 <= t < 2.5 else LOW)
    # Under a quarter of the time: the rule before let the title sit on the eyes meanwhile.
    before = cp.place_title(samples, home_top=0.12, end=4.0, **BLOCK)
    assert before == HOME and _hidden(before, samples)
    placed = keep_clear(samples, before, **BLOCK)
    assert placed.end == 4.0 and not _hidden(placed, samples)


def test_without_a_place_for_all_of_its_time_the_title_leaves_before_the_face_comes():
    rising = _samples(lambda t: (0.25, 0.55 - 0.55 * min(1.0, max(0.0, t - 1.5) / 2), 0.50, 0.30))
    placed = keep_clear(rising, HOME, taken=[(0.62, 1.0)], **BLOCK)
    assert cp.MIN_READ_SECONDS <= placed.end - 0.12 < 3.8 and not _hidden(placed, rising)


def test_a_title_with_no_clear_place_long_enough_to_read_is_not_shown():
    def everywhere(t):
        return (0.0, 0.02 + 0.13 * (int(t * 8) % 6), 1.0, 0.25)

    assert keep_clear(_samples(everywhere), HOME, taken=[(0.78, 1.0)], **BLOCK) is None


def test_a_short_title_on_the_mouth_of_a_wide_face_counts():
    face = (0.0, 0.10, 1.0, 0.60)
    on_mouth = TitlePlacement(0.50, "top", 4.0)
    short = {**BLOCK, "block_width": 0.28}
    card = (0.36, 0.50, 0.28, 0.08)
    assert not cp.covers(card, face)                             # a third of the face's width
    placed = keep_clear(_samples(lambda t: face), on_mouth, **short)
    assert placed.top >= 0.60 or placed.top + 0.08 <= 0.28


def test_the_title_never_covers_captions_or_text_of_the_source():
    # Nobody in the picture; the source writes at the title's place.
    placed = keep_clear([], HOME, text=[(0.14, 0.20)], **BLOCK)
    assert placed.top >= 0.20 + cp.GAP - 1e-6
    assert keep_clear([], HOME, text=[(0.10, 0.50)], taken=[(0.50, 0.90)], **BLOCK) is None


def test_a_title_that_has_to_move_steps_past_the_display_of_a_game():
    samples = _samples(lambda t: HIGH)
    meter = (0.10, 0.27, 0.80, 0.08)
    free = keep_clear(samples, HOME, **BLOCK)
    assert free.top < 0.35                                      # beneath the chin, where the meter is
    placed = keep_clear(samples, HOME, hud=[meter], **BLOCK)
    assert placed.top >= 0.35 - 1e-6 and not _hidden(placed, samples)


def test_a_camera_panel_holds_a_face_also_when_none_was_seen_there():
    panel = (0.0, 4.0, (0.0, 0.0, 1.0, 0.32))
    # Never seen: a head in the middle of the panel. The title at 12 % is on its eyes, one on the seam is not.
    unseen = with_camera_panels(None, [panel], 4.0)
    assert keep_clear(unseen, HOME, **BLOCK).top > 0.25
    on_seam = TitlePlacement(0.32 - 0.04, "top", 4.0)
    assert keep_clear(unseen, on_seam, **BLOCK) is on_seam
    # Seen now and then: it was there in between as well.
    now_and_then = [(i / 8, [HIGH] if i == 10 else []) for i in range(32)]
    assert all(heads == [HIGH] for _t, heads in with_camera_panels(now_and_then, [panel], 4.0))
    # A panel that starts later says nothing about the seconds before it.
    later = with_camera_panels(now_and_then[:8], [(0.5, 4.0, panel[2])], 4.0)
    assert not later[0][1] and later[7][1]


def test_a_face_larger_than_the_frame_is_found_in_the_smaller_picture():
    looks = []

    def detect(picture):
        # Like the detector: blind to a face as wide as the picture.
        looks.append(picture.shape)
        ys, xs = np.nonzero(picture[:, :, 2] > 200)
        wide = xs.max() - xs.min() + 1
        return [] if wide > 0.9 * picture.shape[1] else [(xs.min(), ys.min(), wide, ys.max() - ys.min() + 1)]

    picture = np.zeros((640, 360, 3), np.uint8)
    picture[100:600] = 255
    (x, y, w, h), = cp._close_up(picture, detect)
    assert looks == [(640, 360, 3)] and (x, w) == (0, 360)
    assert y == pytest.approx(100, abs=2) and h == pytest.approx(500, abs=4)


# --- the ASS ---------------------------------------------------------------------------------------------------

def _ass(tmp_path, monkeypatch, **kwargs):
    words = [{"text": text, "start": 200 + 600 * index, "end": 700 + 600 * index, "confidence": 0.99}
             for index, text in enumerate("these drawn words are only here for a test of caption rows".split())]
    monkeypatch.setattr(captions, "load_cached_transcript_data", lambda _path: {"words": words})
    out, report = tmp_path / "captions.ass", {}
    assert build_assemblyai_ass_subtitles(
        tmp_path / "clip.mp4", 0.0, 10.0, 1080, 1920, out, caption_template="minimal",
        hook_title="Seven small habits that change a morning",
        caption_layout_report=report, **kwargs)
    return out.read_text(encoding="utf-8"), report


def test_two_line_title_stays_below_the_webcam_even_when_the_detector_misses_a_low_face(tmp_path, monkeypatch):
    panel = {"start": 0.0, "end": 10.0, "facecam_panel": [0, 0, 1080, 588]}
    later = {"start": 5.0, "end": 9.0, "facecam_panel": [0, 0, 1080, 900]}
    kwargs = video_utils._title_clearance_kwargs({"foregrounds": [panel, later]})
    _, report = _ass(tmp_path, monkeypatch, hook_center_y=588 / 1920, **kwargs)
    assert 588 <= report["hook_placement"]["clear"]["top_y"] * 1920 < 900


def test_a_clear_title_is_written_exactly_as_before(tmp_path, monkeypatch):
    samples = _samples(lambda t: LOW)
    before, _ = _ass(tmp_path, monkeypatch, hook_heads=samples)
    assert _ass(tmp_path, monkeypatch, hook_heads=samples, hook_clearance=TitleClearance())[0] == before


def test_a_title_that_is_left_out_leaves_the_captions_alone(tmp_path, monkeypatch):
    crowd = _samples(lambda t: (0.0, 0.02 + 0.13 * (int(t * 8) % 6), 1.0, 0.25))
    seam = dict(hook_center_y=0.5, caption_rows=[(0.0, 10.0, 960)], caption_rows_after_hook=True)
    text, report = _ass(tmp_path, monkeypatch, hook_heads=crowd, hook_clearance=TitleClearance(),
                        point_labels=[{"text": "First point", "start": 0.5}], **seam)
    assert report["hook_placement"] == {"suppressed": True}
    assert ",Hook," not in text
    # Nothing waits for a title that never comes.
    rows = {re.search(r"\\pos\(540,(\d+)\)", line).group(1) for line in text.splitlines() if ",Default," in line and "\\pos" in line}
    assert rows == {"960"} and re.search(r"Dialogue: 1,0:00:00\.50,.*,Point,", text)


def test_a_title_under_a_reaction_ends_above_the_platforms_controls():
    kwargs = dict(position_y=0.94, caption_bands=[(0.31, 0.35)], heads=_samples(lambda t: (0.35, 0.05, 0.3, 0.2)))
    args = ("A title", get_template("minimal"), 1080, 1920, 20.0, "TikTok Sans", 50)
    assert "\\pos(540,1805)" in build_hook_title_ass(*args, **kwargs)[1][0]
    event = build_hook_title_ass(*args, clearance=TitleClearance(), **kwargs)[1][0]
    top = int(re.search(r"\\an8\\pos\(540,(\d+)\)", event).group(1))
    assert 0.6 * 1920 < top < cp.BOTTOM_MAX * 1920 - 50


# --- a standard clip, rendered ---------------------------------------------------------------------------------

def _draw_face(frame, cx, cy, height):
    """A drawn face the bundled detector takes for one."""
    k = height / 200

    def oval(x, y, a, b, colour, start=0, end=360, line=-1):
        cv2.ellipse(frame, (round(cx + x * k), round(cy + y * k)), (max(1, round(a * k)), max(1, round(b * k))), 0,
                    start, end, colour, line if line < 0 else max(1, round(line * k)), cv2.LINE_AA)

    oval(0, -15, 98, 135, (30, 40, 60))
    oval(0, 10, 80, 112, (150, 180, 228))
    for side in (-1, 1):
        oval(side * 33, -10, 17, 9, (245, 245, 245))
        oval(side * 33, -10, 8, 8, (40, 50, 70))
        oval(side * 33, -30, 22, 6, (40, 50, 70), 180, 360, 5)
    oval(0, 36, 15, 7, (100, 120, 175), 0, 180, 4)
    oval(0, 68, 27, 9, (80, 80, 180))


FACE_X, FACE_HEIGHT = 320, 88


def _face_y(kind, t):
    if kind == "low":
        return 250
    if kind == "high":
        return 66
    return 66 if 2.0 <= t < 2.6 else 250       # "bob": up for 0.6 s


def _standard_clip(tmp_path, monkeypatch, kind):
    """A 4.6 s clip through the route every ordinary task takes: ``create_clips_from_segments`` with a segment that has
    no edit plan. Only the layout planner is stubbed, with the plain full-height crop."""
    source = tmp_path / f"{kind}.mp4"
    writer = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "640x360", "-r", "12", "-i", "-",
         "-f", "lavfi", "-i", "sine=200:d=5", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-shortest", str(source)],
        stdin=subprocess.PIPE)
    for index in range(60):
        frame = np.full((360, 640, 3), 90, np.uint8)
        _draw_face(frame, FACE_X, _face_y(kind, index / 12), FACE_HEIGHT)
        writer.stdin.write(frame.tobytes())
    writer.stdin.close()
    assert writer.wait() == 0
    words = [{"text": w, "start": 100 + 500 * i, "end": 550 + 500 * i, "confidence": 0.99}
             for i, w in enumerate("these words are only here for the captions".split())]
    source.with_suffix(".transcript_cache.json").write_text(json.dumps({"words": words}))
    monkeypatch.setattr(reframing, "describe_vertical_layout", lambda *_a, **_k: {
        "kind": "crop", "video_filter": "crop=202:360:219:0,scale=1080:1920,setsar=1", "mode": "vf", "caption_y": 0.86})
    seen = {}
    check = clip_checks.check_clip
    monkeypatch.setattr(clip_checks, "check_clip", lambda clip, report, **kwargs: (
        seen.update(ass=kwargs["ass_path"].read_text(encoding="utf-8"), report=report), check(clip, report, **kwargs))[1])
    clips = video_utils.create_clips_from_segments(source, [{
        "start_time": "00:00", "end_time": "00:05", "start_seconds": 0.0, "end_seconds": 4.6, "text": "",
        "hook_title": "Seven small habits that change a morning", "relevance_score": 0.9, "reasoning": "",
    }], tmp_path / "clips", caption_template="minimal")
    assert len(clips) == 1 and "fx_level" not in seen["report"]
    return clips[0]["path"], seen


def _title_rows(clip, t):
    """Top and bottom (frame fractions) of the title's black boxes in the finished clip, or None."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", clip, "-frames:v", "1", "-vf", "scale=270:480",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    # Captions are below 80 %; nothing else in the picture is black.
    black = (np.frombuffer(raw, np.uint8).reshape(480, 270)[:384] < 20).sum(axis=1) > 40
    rows = np.nonzero(black)[0]
    return (rows[0] / 480, rows[-1] / 480) if len(rows) else None


def _eyes(kind, t):
    y = _face_y(kind, t) - 10 * FACE_HEIGHT / 200
    return (y - 8) / 360, (y + 8) / 360


@pytest.mark.parametrize("kind", ["high", "bob"])
def test_the_rendered_title_of_a_standard_clip_is_never_on_the_eyes(tmp_path, monkeypatch, kind):
    fx_env.start_job(False)
    clip, seen = _standard_clip(tmp_path, monkeypatch, kind)
    for t in (0.6, 2.25, 3.4):
        top, bottom = _title_rows(clip, t)
        eyes = _eyes(kind, t)
        assert bottom < eyes[0] or top > eyes[1], (t, (top, bottom), eyes)
    assert seen["report"]["hook_placement"]


def test_the_rendered_title_stays_at_the_top_when_no_face_is_there(tmp_path, monkeypatch):
    fx_env.start_job(False)
    clip, seen = _standard_clip(tmp_path, monkeypatch, "low")
    assert "hook_placement" not in seen["report"] and "\\pos" not in seen["ass"].split(",Hook,")[1].splitlines()[0]
    assert _title_rows(clip, 2.25)[0] == pytest.approx(0.12, abs=0.01)


def test_a_fleece_job_asks_for_none_of_this(tmp_path, monkeypatch, fleece_clip):
    looks, asked = [], []
    build = video_utils.build_assemblyai_ass_subtitles
    look = video_utils._hook_title_heads
    monkeypatch.setattr(video_utils, "_hook_title_heads", lambda *a, **k: looks.append(k) or look(*a, **k))
    monkeypatch.setattr(video_utils, "build_assemblyai_ass_subtitles", lambda *a, **k: asked.append(k) or build(*a, **k))
    assert fx_env.fleece_job()
    _clip, seen = _standard_clip(tmp_path, monkeypatch, "bob")
    assert set(looks[0]) == {"size"} and not {"hook_clearance", "hook_avoid_band"} & set(asked[0])
    assert "hook_placement" not in seen["report"]                       # the rule as it was: a moment does not count


def test_the_layouts_camera_panels_and_display_reach_the_title():
    report = {
        "foregrounds": [
            {"start": 0.0, "end": 3.0, "kind": "gaming", "facecam_panel": [0, 0, 1080, 576]},
            {"start": 3.0, "end": 5.0, "kind": "reaction", "reactor_crop": [0, 0, 320, 180]},
            {"start": 5.0, "end": 9.0, "kind": "cover"},
        ],
        "gaming": {"hud": [{"at": [108, 960, 216, 96]}, {"at": [0, 600, 200, 90], "from": 4.2}]},
        "shown_caption_band": (0.6, 0.66),
    }
    assert video_utils._camera_panels(report) == [
        (0.0, 3.0, (0.0, 0.0, 1.0, 0.3)), (3.0, 5.0, (0.0, 0.0, 1.0, pytest.approx(1 / 3)))]
    asked = video_utils._title_clearance_kwargs(report)
    # An element that is pasted once the title has gone is not in its way.
    assert asked["hook_clearance"].hud == ((0.1, 0.5, 0.2, 0.05),) and asked["hook_avoid_band"] == (0.6, 0.66)
    assert asked["hook_clearance"].camera_rows == ((0.0, 0.3),)
    assert video_utils._title_clearance_kwargs({}) == {"hook_clearance": TitleClearance()}

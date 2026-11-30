from pathlib import Path
import shutil
import subprocess

import cv2
import numpy as np
import pytest

from src.media import gaming_layout, mixed_layout, reframing
from src.media.call_split import chrome_bounds
from src.media.framing_report import foreground, report
from src.media.scene_context import SceneEvidence, build_context_layout_plan
from src.media.screen_text import ScreenWord


def chat_words():
    return [ScreenWord(word, .03 + column * .075, .06 + row * .045,
                       .095 + column * .075, .09 + row * .045, 95)
            for row in range(4) for column, word in enumerate(("look", "at", "that", "turn"))]


def test_same_words_in_a_corner_on_live_gameplay_and_a_still_card():
    def plan(quadrants):
        evidence = [SceneEvidence(i / 3, text_block_lines=4, cut_text_lines=1, motion_quadrants=quadrants)
                    for i in range(18)]
        return build_context_layout_plan(evidence, [], 6, .316, lambda _: chat_words())
    assert plan((.04, .08, .17, .12))[0]["kind"] == "cover"
    card, = plan((0, 0, 0, 0))
    assert card["reason"] == "card"
    (a, b, cw, x), = reframing.plan_fit_windows([card], [], 1920, 1080)
    assert (a, b) == (0, 6) and cw < 0.6 * 1920
    assert all(x <= w.left * 1920 and w.right * 1920 <= x + cw for w in chat_words())


def test_fast_visible_face_stays_inside_sampled_crop():
    times = np.arange(21) / 3
    centers = np.interp(times, [0, 1, 2.5, 7], [450, 450, 1350, 1350])
    track = [(t, x, .03) for t, x in zip(times, centers)]
    keys = reframing.build_crop_trajectory(track, 1920, 606, face_widths=dict.fromkeys(times, 220))
    crop_left = np.interp(times, *zip(*keys))
    assert np.all(crop_left <= centers - 110)
    assert np.all(crop_left + 606 >= centers + 110)


def test_docked_chat_and_icon_bar_are_excluded_from_both_panes():
    rng = np.random.default_rng(17)
    frames = rng.integers(80, 210, (12, 180, 320), dtype=np.uint8)
    # Docked chat and an icon bar have sharp continuous boundaries. Icons and
    # scrolling letters keep these regions from being classified as dead pixels.
    frames[:, -16:] = 22
    frames[:, -12:-5, 4::9] = 238
    frames[:, :-16, :35] = 25
    for i, f in enumerate(frames):
        f[3 + i % 4:155:7, 3:31:3] = 230
    left, top, w, h = chrome_bounds(frames)
    assert left >= 35 and top + h <= 164
    profile = gaming_layout.GamingProfile(640, 180, True, "split_screen", split_ranges=[(0, 4)])
    both = np.concatenate([frames, frames], axis=2)
    bgr = np.repeat(both[:, :, :, None], 3, axis=3)
    profile.split_panes = gaming_layout._split_panes(bgr, profile)
    layout = gaming_layout.build_split_layout(profile, 4)["gaming"]["split"]
    for x_offset, side in [(0, "left"), (320, "right")]:
        x, y, cw, ch = layout[side]
        assert x >= x_offset + 35 and x + cw <= x_offset + 320 and y + ch <= 164


def test_a_short_source_cut_keeps_its_own_action_centre():
    from src.media.scene_context import fill_x
    assert fill_x([SceneEvidence(t, action_x=.76) for t in (0, .33, .67)]) == pytest.approx(.76)


@pytest.mark.skipif(not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe", "tesseract")),
                    reason="FFmpeg and local OCR required")
def test_vertical_render_with_corner_chat_fills_the_canvas(tmp_path, monkeypatch):
    monkeypatch.setenv("GAMING_LAYOUT", "off")
    source = tmp_path / "game.mp4"
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 12, (1280, 720))
    assert writer.isOpened()
    for i in range(72):
        frame = np.full((720, 1280, 3), (35, 38, 32), dtype=np.uint8)
        for x in range(0, 1280, 80):
            pos = (x + i * 5) % 1280
            cv2.line(frame, (pos, 250), (pos - 150, 690), (120, 90, 50), 6)
        cv2.circle(frame, (600 + (i * 4) % 250, 375), 65, (65, 210, 90), -1)
        cv2.rectangle(frame, (0, 0), (800, 245), (245, 245, 245), -1)
        for row, text in enumerate(["Look at that turn", "There goes the rider", "Take the next jump",
                                    "Now watch the finish"]):
            cv2.putText(frame, text, (48, 60 + row * 34), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (12, 12, 12), 2, cv2.LINE_AA)
        writer.write(frame)
    writer.release()
    from src.media.screen_text import FrameReader
    from src.media.scene_context import content_from_words
    words = FrameReader(source)(2)
    assert words and content_from_words([words], .34, .66) in {"card", "page"}
    result = reframing.describe_vertical_layout(source, 1280, 720)
    assert result["foregrounds"] and all(s["foreground_share"] >= .9 for s in result["foregrounds"])
    out = tmp_path / "clip.mp4"
    assert reframing.render_reframed_clip_ffmpeg(
        source, out, "vertical", vertical_plan=(result["video_filter"], result["mode"]), max_short_side=720)[0]
    cap = cv2.VideoCapture(str(out))
    ok, first = cap.read()
    cap.release()
    assert ok and first.shape[:2] == (1280, 720)
    # The original action marker is 130 source pixels tall. Fitting the source
    # at 720 wide gives only 73 px; a full-height crop gives roughly 230 px.
    mask = first[:, :, 1].astype(int) - first[:, :, 2] > 60
    assert np.count_nonzero(mask.sum(axis=1) > 20) > 180


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
def test_mixed_people_and_game_select_independently(monkeypatch):
    width, height, end = 640, 360, 6
    face = [(50, 100, 50, 65), (420, 105, 50, 65)]
    times = np.arange(18) / 3
    faces = [(t, face if t < 2 or t >= 4 else []) for t in times]
    scene = [{"start": 0, "end": 2, "kind": "cover", "reason": "interaction_exceeds_crop"},
             {"start": 2, "end": 4, "kind": "cover", "reason": "no_reliable_close_subject"},
             {"start": 4, "end": 6, "kind": "cover", "reason": "interaction_exceeds_crop"}]
    base = {"kind": "crop", "mode": "vf", "video_filter": "crop=202:360:218:0,scale=1080:1920,setsar=1",
            "foregrounds": [foreground(s["start"], s["end"], "cover", s["reason"], 1920) for s in scene]}
    monkeypatch.setenv("GAMING_LAYOUT", "off")
    planned = mixed_layout.compose_mixed_shots(base, Path("unused"), width, height, scene, [2, 4],
                                               end, faces, [], [])
    assert [s["kind"] for s in planned["foregrounds"]] == ["stack", "cover", "stack"]
    assert report(planned["foregrounds"], "vertical")["tiny_foreground_seconds"] == 0
    assert planned["video_filter"].endswith("[vout]")

    # Look at decoded pixels on both sides of the cuts. The green centre strip
    # only fills the canvas during the insert. Both speakers occupy the stack.
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        "color=green:s=640x360:r=5:d=6,drawbox=x=0:y=0:w=180:h=360:c=red:t=fill,"
        "drawbox=x=405:y=0:w=235:h=360:c=blue:t=fill", "-filter_complex",
        planned["video_filter"] + ";[vout]scale=54:96[preview]", "-map", "[preview]",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=45, check=True)
    frames = np.frombuffer(result.stdout, np.uint8).reshape(-1, 96, 54, 3)
    assert len(frames) == 30
    for i in (9, 20):
        assert frames[i, 30, 8, 0] > 170 and frames[i, 72, 45, 2] > 170
    for i in (10, 19):
        assert frames[i, 30, 27, 1] > 70 and frames[i, 30, 27, 0] < 20


def test_chat_with_score_labels_and_a_slide_with_a_chart():
    from src.media.scene_context import content_reason

    samples = [SceneEvidence(t, text_block_lines=5, motion_quadrants=(0, .12, .08, .11),
                             detail_left=.02, detail_right=.98) for t in range(6)]
    labels = [ScreenWord("score", .81, .76, .89, .8, 90)]
    assert content_reason(samples, "", 0, 6, .5, .316, lambda _: chat_words() + labels) is None
    slide = [ScreenWord(word, .06 + .15 * j, .1 + .08 * i, .14 + .15 * j, .15 + .08 * i, 95)
             for i in range(5) for j, word in enumerate(("sales", "rose", "every", "single", "quarter"))]
    protected = []
    assert content_reason(samples, "", 0, 6, .5, .316, lambda _: slide, protected=protected) == "page"
    assert protected == [.02, .98]


def test_mixed_gaming_auto_uses_only_the_action_interval(monkeypatch):
    scene = [{"start": 0, "end": 2, "kind": "face", "reason": "confident_subject"},
             {"start": 2, "end": 5, "kind": "cover", "reason": "no_face"},
             {"start": 5, "end": 8, "kind": "fit", "reason": "page"}]
    base = {"kind": "compositor", "mode": "vf", "video_filter": "scale=1080:1920",
            "foregrounds": [foreground(s["start"], s["end"], s["kind"], s["reason"],
                                       608 if s["kind"] == "fit" else 1920) for s in scene]}
    classified = []
    def game(path, width, height, start, end):
        classified.append((start, end))
        profile = gaming_layout.GamingProfile(width, height, True, "split_screen", split_ranges=[(0, end - start)])
        return gaming_layout.build_split_layout(profile, end - start)

    monkeypatch.setenv("GAMING_LAYOUT", "auto")
    monkeypatch.setattr(gaming_layout, "gaming_shot", game)
    layout = mixed_layout.compose_mixed_shots(base, Path("game.mp4"), 640, 360, scene, [2, 5], 8, [], [], [])
    assert classified == [(2, 5)]
    assert [(s["kind"], s["start"], s["end"]) for s in layout["foregrounds"]] == [
        ("face", 0, 2), ("pair", 2, 5), ("fit", 5, 8)]
    assert len(layout["foregrounds"][1]["panels"]) == 2
    metrics = report(layout["foregrounds"], "vertical")
    assert metrics["tiny_seconds_by_reason"] == {"page": 3}


def test_pair_of_different_sizes_shares_a_wider_window():
    boxes = [(160, 95, 90, 100), (370, 105, 32, 44)]
    samples = [(i / 3, boxes) for i in range(9)]
    layout = mixed_layout._pair_layout(640, 360, samples, 3)
    assert layout["kind"] == "shared"
    x, y, w, h = layout["crop"]
    assert all(x <= lx and lx + fw <= x + w and y <= top and top + fh <= y + h
               for lx, top, fw, fh in boxes)
    assert 1080 * h / w > 1920 * .65

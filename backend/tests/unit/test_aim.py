"""Placing crops on what a shot is about (``media/aim.py``)."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from src.media import aim as module
from src.media.gaming_layout import GamingProfile, Rect
from src.media import gaming_layout

WIDTH, CROP = 1280, 404
FRAMES = np.zeros((40, 72, 128, 3), np.uint8)
TIMES = [(i + 0.5) / 4 for i in range(40)]
COVER = {"start": 0.0, "end": 10.0, "kind": "cover", "reason": "no_subject", "x": 0.5, "fill_x": 0.5}


def aimed(monkeypatch, plan, *shots, cuts=(), faces=(), words=()):
    """``shots``: (crop, middle of the box, width of the box, sliced words) for every shot asked about."""
    def ask(system, parts, schema, key, model, **options):
        frames, shot, answer = [], 0, []
        for part in parts:
            if isinstance(part, str) and part.startswith("Shot"):
                shot += 1
                frames = []
                crop, middle, wide, sliced = shots[shot - 1]
                answer.append({"shot": shot, "subject": "a thing", "crop": crop, "sliced": sliced, "frames": frames})
            elif isinstance(part, str):
                number = int(part.split()[1].rstrip(","))
                at = middle(len(frames)) if callable(middle) else middle
                frames.append({"frame": number, "x0": int(at - wide / 2), "y0": 300, "x1": int(at + wide / 2), "y1": 700})
        return {"shots": answer, "cost": 0.0}

    monkeypatch.setattr(module, "ask", ask)
    return module.aim(plan, list(cuts), FRAMES, TIMES, WIDTH, CROP, faces=faces, words=words, key="k", model="m")


def test_a_still_subject_gets_a_still_crop_on_it(monkeypatch):
    [entry] = aimed(monkeypatch, [COVER], ("tall", 750, 100, ""))
    assert entry["kind"] == "cover" and entry["x"] == pytest.approx(0.75, abs=0.01) and "path" not in entry


def test_a_moving_subject_is_followed_and_a_misread_look_is_not(monkeypatch):
    [entry] = aimed(monkeypatch, [COVER], ("tall", lambda i: 300 + 40 * i, 60, ""))
    lefts = [left for _, left in entry["path"]]
    assert lefts == sorted(lefts) and lefts[-1] - lefts[0] > 0.3 * WIDTH
    [entry] = aimed(monkeypatch, [COVER], ("tall", lambda i: 800 if i == 5 else 400, 60, ""))
    assert "path" not in entry or max(left for _, left in entry["path"]) < 0.35 * WIDTH


def test_somebody_who_walks_out_of_the_picture_leaves_a_wide_view_behind(monkeypatch):
    def ask(system, parts, schema, key, model, **options):
        frames = [int(part.split()[1].rstrip(",")) for part in parts if isinstance(part, str) and part.startswith("Frame")]
        boxes = [{"frame": n, "x0": 970 if gone(i, len(frames)) else 750, "y0": 200, "x1": 1000 if gone(i, len(frames)) else 900, "y1": 900}
                 for i, n in enumerate(frames)]
        return {"shots": [{"shot": 1, "subject": "a player", "crop": "tall", "sliced": "", "filmed": True, "frames": boxes}], "cost": 0.0}

    monkeypatch.setattr(module, "ask", ask)
    run = lambda: module.aim([COVER], [], FRAMES, TIMES, WIDTH, CROP, key="k", model="m")  # noqa: E731
    gone = lambda i, count: i >= count / 2  # noqa: E731
    [entry] = run()
    assert entry["kind"] == "fit" and entry["window"] == (0.75, pytest.approx(0.25 * WIDTH))
    gone = lambda i, count: i == count - 1  # noqa: E731
    [entry] = run()
    assert entry["kind"] == "cover"


def test_every_camera_shot_is_placed_by_itself(monkeypatch):
    first, second = aimed(monkeypatch, [COVER], ("tall", 250, 80, ""), ("tall", 700, 80, ""), cuts=[4.0])
    assert (first["end"], second["start"]) == (4.0, 4.0)
    assert first["x"] < 0.3 and second["x"] > 0.65


def test_what_needs_more_than_the_crop_is_shown_smaller(monkeypatch):
    [entry] = aimed(monkeypatch, [COVER], ("wide", 500, 560, ""))
    level, left = entry["window"]
    assert entry["kind"] == "fit" and 0.56 <= level < 0.8 and left == pytest.approx((0.5 - level / 2) * WIDTH, abs=2)
    [entry] = aimed(monkeypatch, [COVER], ("wide", 500, 200, ""))
    assert entry["kind"] == "cover"       # it fits the crop as it is


def test_play_is_followed_with_a_part_of_the_picture(monkeypatch):
    [entry] = aimed(monkeypatch, [COVER], ("play", lambda i: 300 + 40 * i, 60, ""))
    level, path = entry["window"]
    assert level == module.PLAY_NEAR and path[-1][1] > path[0][1]


def test_a_label_in_a_filmed_picture_does_not_shrink_it(monkeypatch):
    shown = {**COVER, "kind": "fit", "reason": "text_card", "protected": [0.1, 0.9]}
    [entry] = aimed(monkeypatch, [shown], ("tall", 600, 100, ""))
    assert entry["kind"] == "cover" and "protected" not in entry
    [entry] = aimed(monkeypatch, [shown], ("wide", 500, 700, ""))
    assert entry["kind"] == "fit" and entry["reason"] == "text_card"      # still content for the other layouts


def test_a_face_keeps_its_crop_unless_a_title_would_be_sliced(monkeypatch):
    face = {"start": 0.0, "end": 10.0, "kind": "face", "reason": "confident_subject"}
    assert aimed(monkeypatch, [face], ("tall", 200, 100, "")) == [face]
    assert aimed(monkeypatch, [face], ("wide", 500, 600, "")) == [face]
    said = [{"text": text, "start": i, "end": i + 0.5} for i, text in enumerate("you can play songs today".split())]
    assert aimed(monkeypatch, [face], ("wide", 500, 600, "You can play songs"), words=said) == [face]       # subtitles
    [entry] = aimed(monkeypatch, [face], ("wide", 500, 600, "3 rules for scales"), words=said)
    assert entry["kind"] == "fit" and entry["reason"] == "titled_speaker"


def test_a_speaker_is_large_again_as_soon_as_the_title_is_gone():
    import cv2

    times = [i / 3 for i in range(30)]
    frames = [np.full((270, 480, 3), 30, np.uint8) for _ in times]
    for t, frame in zip(times, frames):
        if t < 4:
            cv2.putText(frame, "did that happen", (40, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (255, 255, 255), 4)
    face = {"start": 0.0, "end": 10.0, "kind": "face", "reason": "confident_subject"}
    titled = {**face, "kind": "fit", "reason": "titled_speaker", "window": (1.0, 0.0), "aimed": "did that happen"}
    first, second = module._while_titled([titled], [face], frames, times)
    assert first["kind"] == "fit" and 3.9 < first["end"] < 4.9
    assert second == {**face, "start": first["end"]}
    assert module._while_titled([{**titled, "end": 4.0}], [{**face, "end": 4.0}], frames, times) == [{**titled, "end": 4.0}]


def test_a_title_the_crop_of_a_speaker_cuts_makes_the_speaker_smaller():
    import cv2

    times = [i / 3 for i in range(30)]

    def shown(until, text=lambda t: "You can play songs"):
        frames = [np.full((270, 480, 3), 30, np.uint8) for _ in times]
        for t, frame in zip(times, frames):
            if t < until:
                size = cv2.getTextSize(text(t), cv2.FONT_HERSHEY_SIMPLEX, 0.8, 2)[0][0]
                cv2.putText(frame, text(t), (240 - size // 2, 130), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        return frames
    face = {"start": 0.0, "end": 10.0, "kind": "face", "reason": "confident_subject", "fill_x": 0.5}
    title = dict(face)
    module._cut_titles([title], shown(3.0), times, 1920, 606)
    assert title["reason"] == "titled_speaker" and title["window"][0] >= 0.5
    for frames in (shown(0.0), shown(9.0), shown(3.0, lambda t: "Hi")):       # nothing, subtitles all along, a word the crop holds
        same = dict(face)
        module._cut_titles([same], frames, times, 1920, 606)
        assert same == face


def test_giant_words_that_grow_over_a_speaker_are_a_title_too(monkeypatch):
    from src.media import caption_paint

    wide = {"now": 0.2}

    def growing(frame):
        wide["now"] = 0.4 if wide["now"] >= 0.8 else wide["now"] + 0.2
        return [(0.5 - wide["now"] / 2, 0.4, 0.5 + wide["now"] / 2, 0.4 + tall)]

    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", growing)
    for tall, kind in ((0.24, "fit"), (0.09, "face")):                 # an animated title, and a caption that runs along
        wide["now"] = 0.2
        first = {"start": 0.0, "end": 2.0, "kind": "face", "reason": "confident_subject", "fill_x": 0.5}
        rest = {**first, "start": 2.0, "end": 10.0, "kind": "cover"}
        module._cut_titles([first, rest], FRAMES, TIMES, WIDTH, CROP)
        assert first["kind"] == kind


def test_a_short_shot_stays_whole_where_its_words_would_be_sliced(monkeypatch):
    from src.media import caption_paint, scene_context

    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    after = {"start": 1.8, "end": 10.0, "kind": "face", "reason": "confident_subject", "fill_x": 0.6}
    for line, kind in (((0.05, 0.3, 0.95, 0.5), "fit"), ((0.4, 0.3, 0.6, 0.5), "cover")):      # across the picture, and within the crop
        monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [line])
        first = {"start": 0.0, "end": 1.8, "kind": "fit", "reason": "wide_subject", "aimed": "a speaker with words", "fill_x": 0.5, "window": (1.0, 0.0)}
        module._keep_text_whole([first], FRAMES, TIMES, WIDTH, CROP)
        assert scene_context.stabilize_layout_plan([first, after])[0]["kind"] == kind


def test_a_face_in_the_box_is_never_cut_in_half(monkeypatch):
    faces = [(t, [(700, 100, 200, 200)]) for t in TIMES]
    [entry] = aimed(monkeypatch, [COVER], ("tall", 500, 300, ""), faces=faces)
    left = entry["x"] * WIDTH - CROP / 2
    assert left <= 700 and left + CROP >= 900


def test_a_pair_is_left_to_the_layouts_for_pairs(monkeypatch):
    pair = {"start": 0.0, "end": 10.0, "kind": "fit", "reason": "interaction_exceeds_crop"}
    assert aimed(monkeypatch, [pair]) == [pair]


# ---- screens and calls ----

def screen(monkeypatch, tmp_path, answer, profiles=()):
    from src.edit_fx import env
    from src.media import fleece, frame_pack

    class Pack:
        frames, count, fps = FRAMES, len(FRAMES), 4.0

    looks = module.PANEL_LOOKS
    base = {"what": "a screen", "place": "fixed", "tiles": [], "cost": 0.0, "camera": box(0, 0, 0, 0), "content": box(0, 0, 1000, 1000),
            "frames": [{"frame": i + 1, "screen": False, "speaker": 0} for i in range(looks)]}
    monkeypatch.setattr(module, "ask", lambda *a, **k: {**base, **answer})
    monkeypatch.setattr(env, "aim_enabled", lambda: True)
    monkeypatch.setattr(fleece, "model_key", lambda: "k")
    monkeypatch.setattr(frame_pack, "get_clip_frame_pack", lambda *a, **k: Pack)
    monkeypatch.setattr(gaming_layout, "picture_cuts", lambda *a, **k: [])
    return gaming_layout._seen_screen(list(profiles), tmp_path / "v.mp4", 1280, 720, 10.0, {})


def box(x0, y0, x1, y1):
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}


def shown(value, speaker=0):
    return [{"frame": i + 1, "screen": value, "speaker": speaker} for i in range(module.PANEL_LOOKS)]


def test_a_board_beside_a_camera_gets_both_panels(monkeypatch, tmp_path):
    [profile] = screen(monkeypatch, tmp_path, {"frames": shown(True), "camera": box(562, 0, 1000, 489), "content": box(0, 0, 562, 1000)})
    assert profile.reason == "screen_with_camera" and profile.focus_fill
    assert profile.facecam.x >= 0.562 * 1280 - 2 and profile.focus.x2 <= 0.563 * 1280
    # No column of the board is cut off: the camera gets the height that is left.
    drawn = gaming_layout._compose(profile, "g", "[vout]")["report"]
    left, _, wide, _ = drawn["gameplay"]
    assert left <= 4 and left + wide >= 0.562 * 1280 - 6 and drawn["facecam_panel"][3] == pytest.approx(1920 - 1080 * 720 / 719, abs=4)
    assert screen(monkeypatch, tmp_path, {"camera": box(562, 0, 1000, 489)}) == []        # nobody beside a screen


def test_the_panel_turns_to_the_board_and_leaves_a_moving_game_alone(monkeypatch, tmp_path):
    def still():
        return GamingProfile(1280, 720, True, "facecam_still", facecam=Rect(0, 470, 400, 250), focus=Rect(0, 0, 1280, 720))

    answer = {"frames": shown(True), "camera": box(0, 650, 320, 1000), "content": box(305, 55, 680, 711)}
    [profile] = screen(monkeypatch, tmp_path, answer, [still()])
    assert profile.focus.x == int(0.305 * 1280) and profile.focus_fill
    [profile] = screen(monkeypatch, tmp_path, {**answer, "place": "moving"}, [still()])
    assert profile.focus == Rect(0, 0, 1280, 720)
    aiming = GamingProfile(1280, 720, True, "gameplay", crosshair=True)
    assert screen(monkeypatch, tmp_path, {**answer, "camera": box(0, 0, 0, 0)}, [aiming]) == [aiming] and aiming.focus is None


def test_the_player_seen_by_the_model_replaces_a_portrait_of_the_game(monkeypatch, tmp_path):
    answer = {"frames": shown(True), "camera": box(250, 730, 380, 870), "place": "moving", "game": True}
    portrait = GamingProfile(1280, 720, True, "facecam_hud", facecam=Rect(0, 560, 100, 90), virtual_camera=True, crosshair=True)
    [profile] = screen(monkeypatch, tmp_path, answer, [portrait])
    assert profile.reason == "game_with_camera" and profile.facecam.x >= 0.25 * 1280 and profile.crosshair
    # No camera was measured at all.
    [profile] = screen(monkeypatch, tmp_path, answer, [GamingProfile(1280, 720, True, "hud", crosshair=True)])
    assert profile.reason == "game_with_camera"
    # The measured one is the player: its exact edges stay.
    right = GamingProfile(1280, 720, True, "facecam_hud", facecam=Rect(316, 520, 180, 110))
    assert screen(monkeypatch, tmp_path, answer, [right]) == [right] and right.facecam == Rect(316, 520, 180, 110)
    # A race with one driver's camera is filmed; nothing is replaced there.
    assert screen(monkeypatch, tmp_path, {**answer, "game": False}, [portrait]) == [portrait]


def test_a_filmed_street_has_no_camera_panel(monkeypatch, tmp_path):
    corner = GamingProfile(1280, 720, True, "facecam_hud", facecam=Rect(6, 190, 72, 32))
    answer = {"picture": "camera", "game": False}
    assert screen(monkeypatch, tmp_path, answer, [corner]) == []
    # The small camera picture over a race is one; and nobody cancels a game that is only thought to be filmed.
    assert screen(monkeypatch, tmp_path, {**answer, "frames": shown(True)}, [corner]) == [corner]
    assert screen(monkeypatch, tmp_path, {**answer, "game": True}, [corner]) == [corner]


def test_a_film_with_its_commentator_in_a_corner_is_known(monkeypatch, tmp_path):
    corner = GamingProfile(1280, 720, True, "facecam_hud", facecam=Rect(844, 482, 398, 216))
    answer = {"picture": "camera", "game": False, "camera": box(660, 670, 970, 970), "frames": shown(True)}
    assert screen(monkeypatch, tmp_path, answer, [corner]) == [corner] and corner.commented and not corner.game
    # A player beside a game, or a camera that somebody else saw elsewhere, is none.
    assert screen(monkeypatch, tmp_path, {**answer, "game": True}, [corner]) == [corner] and not corner.commented


def test_a_camera_box_moves_to_the_lines_around_it():
    rng = np.random.default_rng(1)
    frames = []
    for _ in range(12):
        frame = rng.integers(0, 90, (180, 320, 3), dtype=np.uint8)
        frame[120:160, 80:140] = 200
        frames.append(frame)
    x0, y0, x1, y1 = gaming_layout._on_its_edges((0.255, 0.65, 0.43, 0.95), frames)
    assert (round(x0 * 320), round(y0 * 180), round(x1 * 320), round(y1 * 180)) == (80, 120, 140, 160)
    # The model read the health display below the camera as a part of it.
    for frame in frames:
        frame[166:178, 84:100] = 255
    box = gaming_layout._on_its_edges((0.25, 0.66, 0.44, 0.995), frames)
    assert (round(box[1] * 180), round(box[3] * 180)) == (120, 160)
    flat = [np.zeros((180, 320, 3), np.uint8)] * 12
    assert gaming_layout._on_its_edges((0.25, 0.65, 0.45, 0.95), flat) == pytest.approx((0.25, 0.65, 0.45, 0.95), abs=0.01)


def test_a_call_shows_whoever_talks_above_whoever_they_talk_to(monkeypatch, tmp_path):
    monkeypatch.setattr(gaming_layout, "_callers", lambda tiles, frames: True)
    tiles = [box(0, 0, 333, 500), box(333, 0, 666, 500), box(666, 0, 1000, 500)]
    frames = [{"frame": i + 1, "screen": False, "speaker": 1 if i < 8 else 3} for i in range(module.PANEL_LOOKS)]
    first, second = screen(monkeypatch, tmp_path, {"tiles": tiles, "frames": frames},
                           [GamingProfile(1280, 720, True, "facecam_still", facecam=Rect(0, 0, 400, 250))])
    assert first.reason == second.reason == "call"
    assert first.facecam.x < 20 and second.facecam.x > 0.66 * 1280
    assert first.active[0][0] == 0.0 and first.active[-1][1] == second.active[0][0] and second.active[-1][1] == 10.0
    assert first.focus == second.facecam and second.focus == first.facecam


def test_below_a_lone_speaker_is_the_listener_who_moves_most():
    seen = module.Screen(None, None, [], "", ((0.0, 0.0, 0.33, 1.0), (0.33, 0.0, 0.66, 1.0), (0.66, 0.0, 1.0, 1.0)), ())
    frames = np.zeros((9, 60, 120, 3), np.uint8)
    frames[::2, :, 50:70] = 40          # the second one nods
    frames[::2, :, 85:115] = 90         # the third one laughs
    times = [i / 2 for i in range(9)]
    assert module.listeners(seen, frames, times, [(0, 0.0, 4.5)]) == {0: 2}
    assert module.listeners(seen, frames, times, [(0, 0.0, 3.0), (1, 3.0, 4.5)]) == {0: 1, 1: 0}


def test_one_speaker_before_a_printed_wall_is_no_call(monkeypatch):
    tiles = [(0.0, 0.0, 0.33, 0.5), (0.33, 0.0, 0.66, 0.5), (0.66, 0.0, 1.0, 0.5)]
    frames = np.zeros((8, 90, 160, 3), np.uint8)
    faces = [(70.0, 10.0, 20.0, 24.0)]
    monkeypatch.setattr(gaming_layout, "detect_faces", lambda looks: [faces for _ in looks])
    assert not gaming_layout._callers(tiles, frames)
    faces.append((10.0, 10.0, 20.0, 24.0))
    assert gaming_layout._callers(tiles, frames)
    assert not gaming_layout._callers([*tiles, (0.1, 0.1, 0.5, 0.6)], frames)      # pictures lie beside each other


def test_a_camera_that_leaves_in_the_middle_of_a_shot_leaves_the_layout_too():
    rng = np.random.default_rng(2)
    frames = rng.integers(0, 20, (30, 180, 320, 3), dtype=np.uint8)
    frames[:18, 120:160, 80:140] = 200                                    # gone when the round is won ...
    frames[24, 120:160, 80:140] = 200                                     # ... and back for one moment
    times = [i / 3 + 1 / 6 for i in range(30)]
    camera = (0.25, 120 / 180, 140 / 320, 160 / 180)
    looks = [(1.0, True), (3.0, True), (5.0, True), (9.0, True)]          # the model said it is always there
    gone = gaming_layout._joined(gaming_layout._camera_gone(camera, frames, times, looks, 10.0))
    assert gone == [(pytest.approx(6.0, abs=0.01), 10.0)]
    assert gaming_layout._camera_gone(camera, np.zeros_like(frames), times, looks, 10.0) == []      # no border to measure


@pytest.mark.usefixtures("fleece_clip")
def test_a_measured_camera_counts_only_while_it_is_on_the_screen(monkeypatch, tmp_path):
    from src.media import frame_pack

    rng = np.random.default_rng(3)
    frames = rng.integers(0, 20, (30, 180, 320, 3), dtype=np.uint8)
    frames[9:, 120:160, 80:140] = 200                                     # the broadcast shows the player after three seconds
    Pack = type("Pack", (), {"frames": frames, "fps": 3.0, "count": 30})
    monkeypatch.setattr(frame_pack, "get_clip_frame_pack", lambda *a, **k: Pack)
    def camera(**more):
        return GamingProfile(1280, 720, True, "facecam_hud", facecam=Rect(322, 482, 236, 156), **more)
    seen = camera()
    gaming_layout._without_absent_cameras([seen], tmp_path / "v.mp4", 10.0, {})
    assert seen.fallback_ranges == [(0.0, pytest.approx(3.0, abs=0.01))]
    for left in (camera(virtual_camera=True), camera(game=False)):
        gaming_layout._without_absent_cameras([left], tmp_path / "v.mp4", 10.0, {})
        assert left.fallback_ranges == []


def test_only_a_game_gets_the_look_of_one(monkeypatch, tmp_path):
    from src.video_utils import _fleece_panels, _shows_a_game

    def layout(game):
        found = screen(monkeypatch, tmp_path, {"frames": shown(True), "camera": box(700, 0, 1000, 400), "game": game},
                       [GamingProfile(1280, 720, True, "facecam_still", facecam=Rect(900, 0, 380, 280), focus=Rect(0, 0, 800, 720))])
        return gaming_layout.build_gaming_layout(found[0], 10.0)

    lesson, stream = layout(False), layout(True)
    assert not _shows_a_game(lesson) and _shows_a_game(stream) and _shows_a_game({})
    assert _fleece_panels(lesson, 10.0)[0]["still"] and "still" not in _fleece_panels(stream, 10.0)[0]


def test_a_small_face_in_a_still_shot_needs_a_screen_beside_it(monkeypatch):
    from src.edit_fx import env
    from src.media import fleece

    answers = {"frames": shown(False), "tiles": [], "camera": box(0, 0, 0, 0), "content": box(0, 0, 1000, 1000), "what": "a stage", "place": "moving"}
    monkeypatch.setattr(module, "ask", lambda *a, **k: answers)
    monkeypatch.setattr(env, "aim_enabled", lambda: True)
    monkeypatch.setattr(fleece, "model_key", lambda: "k")
    times = [i / 4 for i in range(len(FRAMES))]

    def confirmed(**more):
        return gaming_layout._camera_confirmed(GamingProfile(1280, 720, True, "facecam_still", facecam=Rect(600, 200, 80, 80), **more), FRAMES, times)

    assert not confirmed() and confirmed(crosshair=True)
    answers["frames"] = shown(True)
    assert confirmed()


def test_one_look_alone_does_not_change_the_speaker():
    looks = [(float(i), who) for i, who in enumerate([0, 0, 1, 0, 0, 2, 2, 2])]
    assert module.turns(looks, 8.0) == [(0, 0.0, 4.5), (2, 4.5, 8.0)]


def test_seconds_without_the_camera_are_whole_shots():
    seen = [(1.0, True), (3.0, False), (5.0, False), (7.0, True)]
    assert module.away(seen, [2.0, 6.0], 8.0) == [(2.0, 6.0)]


def test_a_giant_title_without_spaces_is_a_title():
    from src.media.aim import _title

    assert _title("アトラクション界", "これは 本当 に すごい")
    assert not _title("すごい夢の", "これは すごい 夢 の よう")        # the subtitles of what is said
    assert not _title("すごい", "")
    assert not _title("圧倒的に ここのシーンが！", "圧倒的に ここ の シーン って いう の が あるん です")     # nearly what is said
    assert _title("世界一の 料理人", "圧倒的に ここ の シーン って いう の が あるん です")


def test_a_window_does_not_cut_a_line_of_text():
    from src.media.aim import _whole_text

    title = (0.2, 0.4, 0.8, 0.5)
    level, edge = _whole_text((0.5, 0.25 * 1920), 1920, [title])
    assert level == 0.75 and edge / 1920 < 0.2 and edge / 1920 + level > 0.8
    window = (0.5, 0.25 * 1920)
    assert _whole_text(window, 1920, [(0.3, 0.4, 0.7, 0.5)]) == window              # whole already
    assert _whole_text(window, 1920, [(0.2, 0.4, 0.8, 0.42)]) == window             # the small print of a screen
    assert _whole_text(window, 1920, [(0.0, 0.4, 0.3, 0.5)]) == window              # belongs to what is left out
    assert _whole_text((0.5, [(0.0, 100.0)]), 1920, [title])[1] == [(0.0, 100.0)]
    assert _whole_text((0.5, 0.0), 1920, [(0.01, 0.4, 0.99, 0.5)]) == (1.0, 0.0)


def test_a_game_too_dark_to_measure_keeps_the_players_camera(monkeypatch, tmp_path):
    answer = {"frames": shown(True), "camera": box(0, 0, 200, 285), "place": "moving", "game": True}
    [profile] = screen(monkeypatch, tmp_path, answer)
    assert profile.reason == "game_with_camera" and profile.focus is None and profile.facecam.x2 <= 0.2 * 1280
    assert screen(monkeypatch, tmp_path, {**answer, "game": False}) == []
    assert gaming_layout.dark_lift(np.full((4, 8, 8), 90.0)) == (1.0, (0.0, 1.0))
    gamma, (black, white) = gaming_layout.dark_lift(np.full((4, 8, 8), 14.0))
    assert 1.3 < gamma <= gaming_layout.DARK_MOST and 0.05 < black < 0.08 and white == gaming_layout.DARK_WHITE
    profile.lift, profile.ground = 1.5, (0.05, 0.6)
    assert "-0.05)/0.55,0,1),0.6667)" in gaming_layout.build_gaming_layout(profile, 10.0)["video_filter"]


def test_the_lit_camera_of_a_player_does_not_make_a_dark_game_count_as_light():
    frames = np.full((3, 270, 480, 3), 16, np.uint8)
    frames[:, :200, :300] = 180
    profile = GamingProfile(width=1920, height=1080, is_gaming=True, reason="", facecam=Rect(0, 0, 1200, 800))
    gaming_layout._lighten([profile], frames)
    assert profile.lift > 1.3 and profile.summary()["ground"][0] > 0.05
    profile.facecam = None
    gaming_layout._lighten([profile], frames)
    assert profile.lift == 1.0 and "lift" not in profile.summary()


def test_subtitles_low_in_the_picture_go_with_their_strip():
    from src.media.letterbox import subtitles_from_lines

    spoken = [[(0.5 - w / 2, 0.8, 0.5 + w / 2, 0.86)] for w in np.linspace(0.2, 0.7, 32)]
    assert 0.2 < subtitles_from_lines(spoken) < 0.23
    assert subtitles_from_lines([[(0.3, 0.8, 0.7, 0.86)]] * 32) is None                                # a label
    plate = [lines + [(0.05, 0.75, 0.2, 0.8)] for lines in spoken]                                       # on a desk
    assert 0.2 < subtitles_from_lines(plate) < 0.23
    table = [lines + [(0.05, 0.71 + i / 200, 0.2, 0.75 + i / 200)] for i, lines in enumerate(spoken)]
    assert subtitles_from_lines(table) is None
    assert subtitles_from_lines([lines if i % 3 == 0 else [] for i, lines in enumerate(spoken)]) is None
    assert subtitles_from_lines([[(a, 0.5, c, 0.56)] for [(a, _, c, _)] in spoken]) is None


def test_a_crop_with_nothing_in_it_is_shown_wider():
    rng = np.random.default_rng(1)
    times = [i / 3 for i in range(9)]
    busy = rng.integers(0, 255, (270, 480, 3), dtype=np.uint8)
    shirt = busy.copy()
    shirt[:, 150:330] = 6
    entry = {"start": 0.0, "end": 3.0, "kind": "cover", "reason": "no_reliable_close_subject", "x": 0.5, "aimed": "Hands"}
    black = [dict(entry)]
    module._never_empty(black, [busy] * 3 + [shirt] * 4 + [busy] * 2, times, 1920, 606)
    assert black[0]["kind"] == "fit" and black[0]["window"][0] > 0.4 and "x" not in black[0]
    for frames in ([busy] * 9, [busy] * 8 + [shirt], [np.full((270, 480, 3), 240, np.uint8)] * 9):      # a plain picture is plain everywhere
        kept = [dict(entry)]
        module._never_empty(kept, frames, times, 1920, 606)
        assert kept == [entry]


def test_a_note_under_a_silent_picture_is_shown_whole(monkeypatch):
    from src.media import aim as module
    from src.media import caption_paint

    lines = [(0.35, 0.82, 0.65, 0.9)]
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: list(lines))
    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    frames, times = [np.zeros((90, 160, 3), np.uint8)] * 12, [i / 3 for i in range(12)]

    def shown(**more):
        entry = {"start": 0.0, "end": 4.0, "kind": "cover", "aimed": "Pizza", "reason": "x", "x": 0.7, "fill_x": 0.7}
        module._keep_notes_whole([entry], frames, times, more.get("words", ()), 1920, 606)
        return entry

    wide = shown()
    assert wide["kind"] == "fit" and wide["window"][0] == 0.42 and wide["window"][1] <= 0.33 * 1920 + 1
    assert shown(words=[{"text": "Hello", "start": 1.0, "end": 2.0}])["x"] == 0.7
    lines[0] = (0.42, 0.82, 0.58, 0.9)
    moved = shown()
    assert moved["kind"] == "cover" and moved["x"] - 606 / 1920 / 2 <= 0.4 + 1e-6


def test_a_face_as_wide_as_the_crop_gets_a_wider_window():
    from src.media import aim as module

    def shown(face_width):
        entry = {"start": 0.0, "end": 4.0, "kind": "face", "reason": "confident_subject", "fill_x": 0.5}
        module._give_large_faces_room([entry], [(i / 3, [(960 - face_width / 2, 200, face_width, face_width * 1.3)]) for i in range(12)], 1920, 606)
        return entry

    assert shown(400)["kind"] == "face"
    assert shown(570)["kind"] == "face", "a close-up"
    assert shown(630)["kind"] == "face", "as wide as the phone, as in any film"
    large = shown(660)
    assert large["kind"] == "fit" and large["window"] == (0.42, pytest.approx(556.8))


def test_a_wide_shot_too_short_to_stay_wide_never_cuts_its_line(monkeypatch):
    from src.media import aim as module
    from src.media import caption_paint
    from src.media.scene_context import stabilize_layout_plan

    lines = [(0.3, 0.82, 0.7, 0.9)]
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: list(lines))
    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    frames, times = [np.zeros((90, 160, 3), np.uint8)] * 18, [i / 3 for i in range(18)]

    def opening():
        plan = [{"start": 0.0, "end": 2.0, "kind": "fit", "aimed": "Pizza", "reason": "wide_subject", "window": (0.8, 100.0), "fill_x": 0.7},
                {"start": 2.0, "end": 6.0, "kind": "cover", "aimed": "Hands", "reason": "x", "x": 0.5, "fill_x": 0.5}]
        module._keep_notes_whole(plan[:1], frames, times, (), 1920, 606)
        return stabilize_layout_plan(plan)[0]

    assert opening()["kind"] == "fit", "the words are wider than the crop"
    lines[0] = (0.42, 0.82, 0.58, 0.9)
    close = opening()
    assert close["kind"] == "cover" and close["x"] - 606 / 1920 / 2 <= 0.4 + 1e-6, "the crop moves over to them"
    lines.clear()
    assert opening()["x"] == 0.7


def test_a_label_in_a_corner_does_not_make_the_picture_small(monkeypatch):
    from src.media import aim as module
    from src.media import caption_paint

    lines = [(0.02, 0.92, 0.38, 0.96)]
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: list(lines))
    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    frames, times = [np.zeros((90, 160, 3), np.uint8)] * 18, [i / 3 for i in range(18)]
    boxes = [(0, 400, 640), (1, 410, 650), (2, 20, 650), (3, 400, 640)]
    answer = {"shots": [{"shot": 1, "subject": "Phone", "crop": "wide", "sliced": "Battery 5,391 mAh",
                         "frames": [{"frame": n, "x0": a, "y0": 100, "x1": b, "y1": 900} for n, a, b in boxes]}]}
    moments = {n: (0, 1.0 + n) for n in range(4)}

    def shown(kind="cover"):
        plan = [{"start": 0.0, "end": 6.0, "kind": kind, "reason": "x", "x": 0.5, "fill_x": 0.5}]
        shots = [(0, 0.0, 6.0)]
        return module._apply(plan, shots, moments, answer, 1920, 606, [], {}, module._only_labels(answer, plan, shots, frames, times))[0]

    close = shown()
    assert close["kind"] == "cover" and close["x"] == pytest.approx(0.52, abs=0.02)
    assert shown("fit")["kind"] == "fit", "a chart is there to be read"
    lines[0] = (0.02, 0.8, 0.38, 0.93)
    assert shown()["kind"] == "fit", "a title is shown whole"
    lines[:] = [(0.02, 0.8 + i * 0.05, 0.4, 0.84 + i * 0.05) for i in range(3)]
    assert shown()["kind"] == "fit", "a passage is there to be read"


def test_a_speaker_who_turns_away_is_looked_for_and_followed():
    from src.media import aim

    times = [i / 3 for i in range(30)]
    faces = [(t, [] if 4 <= t < 7 else [(300, 200, 150, 200)]) for t in times]
    plan = [{"start": 0.0, "end": 10.0, "kind": "face", "reason": "moving_subject"}]
    away = aim._away([(0, 0.0, 10.0)], plan, faces, times)
    looks = [times[look] for look in away[0]]
    assert 4 <= min(looks) < 4.5 and 6.4 < max(looks) <= 7.1 and len(looks) >= 5
    assert aim._away([(0, 0.0, 10.0)], [{**plan[0], "kind": "cover"}], faces, times) == {}
    short = [(t, [] if 4 <= t < 4.3 else [(300, 200, 150, 200)]) for t in times]
    assert aim._away([(0, 0.0, 10.0)], plan, short, times) == {}

    moments = {1: (0, 0.0), 2: (0, looks[2]), 3: (0, looks[3])}
    answer = {"shots": [{"shot": 1, "frames": [{"frame": 1, "x0": 100, "x1": 200}, {"frame": 2, "x0": 700, "x1": 800}, {"frame": 3, "x0": 100, "x1": 900}]}]}
    found = aim._where_away(answer, moments, away, times, 0.316)
    assert found == [(looks[2], 0.75)]          # the first has a face of its own, the third is no head

    track = [(t, 375.0 if there else None, 0.05 if there else 0.0) for t, there in faces]
    filled = aim.along(track, found, [], 1920)
    middle = {round(t, 2): x for t, x, _ in filled}
    assert middle[round(looks[2], 2)] == 1440 and 375 < middle[5.0] < 1440 and middle[1.0] == 375
    assert aim.along(track, found, [4.0, 7.0], 1920) == track     # another shot: nothing is known about it


def test_one_person_on_a_stage_fills_the_screen_however_small(monkeypatch):
    def ask(system, parts, schema, key, model, **options):
        frames = [int(p.split()[1]) for p in parts if isinstance(p, str) and p.startswith("Frame")]
        return {"cost": 0.0, "shots": [{"shot": 1, "subject": "A comedian", "crop": "play", "sliced": "", "alone": alone,
                                        "frames": [{"frame": n, "x0": 380, "y0": 300, "x1": 460, "y1": 700} for n in frames]}]}

    monkeypatch.setattr(module, "ask", ask)
    kinds = []
    for alone in (True, False):
        [entry] = module.aim([COVER], [], FRAMES, TIMES, WIDTH, CROP, faces=(), words=(), key="k", model="m")
        kinds.append(entry["kind"])
    assert kinds == ["cover", "fit"]


def test_a_page_is_not_cut_off_at_its_side(monkeypatch):
    from src.media import caption_paint

    lines = [(0.4, 0.3 + i / 20, 0.6 + i / 25, 0.33 + i / 20) for i in range(6)]
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: list(lines))
    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    frames, times = [np.zeros((90, 160, 3), np.uint8)] * 12, [i / 3 for i in range(12)]

    def shown(faces=()):
        entry = {"start": 0.0, "end": 4.0, "kind": "cover", "aimed": "Charges", "reason": "x", "x": 0.5, "fill_x": 0.5}
        module._keep_pages_whole([entry], frames, times, faces, 1920, 606)
        return entry

    page = shown()
    assert page["kind"] == "fit" and page["window"][0] == 0.5 and page["window"][1] / 1920 <= 0.38
    assert shown([(1.0, [(900, 200, 90, 110)])])["kind"] == "cover"
    lines[:] = [(0.4, 0.3 + i / 20, 0.6, 0.33 + i / 20) for i in range(6)]
    assert shown()["x"] == 0.5
    lines[:] = [(0.1 * i, 0.3 + i / 20, 0.1 * i + 0.3, 0.33 + i / 20) for i in range(6)]     # signs in a street
    assert shown()["x"] == 0.5


def test_a_walking_face_pulls_the_moving_crop_along():
    path = [(0.0, 600.0), (4.0, 600.0), (4.8, 900.0), (8.0, 900.0)]
    faces = [(i / 3, [(700 + 60 * i if i < 12 else 1300, 200, 120, 150)]) for i in range(24)]       # reaches the edge before the crop moves
    entry = {"start": 0.0, "end": 8.0, "kind": "cover", "aimed": "Speaker", "path": list(path), "x": 0.5, "fill_x": 0.5}
    module._keep_faces_along([entry], faces, 1920, 606)
    for t, [(x, _, w, _)] in faces:
        left = float(np.interp(t, [k[0] for k in entry["path"]], [k[1] for k in entry["path"]]))
        assert left <= x + 2 and x + w <= left + 606 + 2, t
    still = {"start": 0.0, "end": 8.0, "kind": "cover", "aimed": "Hands", "path": list(path), "x": 0.5, "fill_x": 0.5}
    module._keep_faces_along([still], [(t, [(30, 200, 120, 150)]) for t, _ in faces], 1920, 606)     # somebody at the edge, not the subject
    assert still["path"] == path


def test_a_phone_film_between_black_bars_fills_the_screen():
    times = [i / 3 for i in range(9)]

    def shown(film, bars=0, **more):
        frame = np.full((270, 480, 3), bars, np.uint8)
        edge = int(240 - film * 240)
        frame[:, edge:480 - edge] = 120
        frame[10:18, 10:90] = 255               # whose film it is
        entry = {"start": 0.0, "end": 3.0, "kind": "fit", "reason": "wide_subject", "fill_x": 0.5, "aimed": "Snow", "window": (1.0, 0.0), **more}
        module._inside_bars([entry], [frame] * 9, times, 1920, 606)
        return entry

    upright = shown(0.32)
    assert upright["kind"] == "cover" and abs(upright["x"] - 0.5) < 0.01 and "window" not in upright
    square = shown(0.6)
    assert square["kind"] == "fit" and square["window"][0] == 0.5 and abs(square["window"][1] / 1920 - 0.25) < 0.01
    assert shown(1.0)["window"] == (1.0, 0.0)
    assert shown(0.6, bars=48)["window"][0] == 0.5, "grey bars are bars"
    assert shown(0.6, bars=200)["window"] == (1.0, 0.0), "a white page is a page"


def test_a_drawing_on_a_dark_page_has_no_bars():
    page = np.full((270, 480, 3), 40, np.uint8)
    page[100:140, 120:360] = 220
    assert module._film_between([page]) is None


def test_the_crop_jumps_where_something_was_cut_out():
    looks = [(0.4, 0.3), (1.2, 0.3), (2.0, 0.55), (2.8, 0.55)]
    panned, cut = (module._path(looks, 0.0, 3.2, 1920, 606, joins) for joins in ((), (1.5,)))
    at = lambda keys, t: float(np.interp(t, [k[0] for k in keys], [k[1] for k in keys]))
    assert at(cut, 1.48) == at(cut, 0.0) and at(cut, 1.5) == at(cut, 3.0) != at(cut, 0.0)
    assert at(panned, 1.6) not in (at(panned, 0.0), at(panned, 3.0))


def test_a_label_in_the_corner_does_not_make_the_thing_small():
    from src.media.aim import _with_label

    label = (0.02, 0.92, 0.38, 0.96)
    assert _with_label((0.5, 0.25 * 1920), 1920, [label]) == (0.62, 0.0)
    assert _with_label((0.5, 0.45 * 1920), 1920, [label]) == (0.5, 0.45 * 1920)      # nothing of it is seen
    assert _with_label((0.5, 0.3 * 1920), 1920, [(0.02, 0.92, 0.6, 0.96)]) == (0.5, 0.3 * 1920)
    from src.media.aim import _mostly

    assert _mostly([(0.0, 300.0), (2.0, 500.0), (9.0, 500.0)], 12.0) == 500.0


def test_a_face_is_not_panned_after_over_a_join():
    from src.media.reframing import joins_that_move, range_joins

    assert range_joins([(10.0, 12.0), (20.0, 23.0), (30.0, 31.0)], [0.0, 1.97, 4.94]) == [1.97, 4.94]
    assert range_joins([(10.0, 12.0)]) == []
    track = [(i / 4, 500.0 if i < 8 else 900.0, 0.1) for i in range(24)]
    assert joins_that_move(track, [2.0, 5.0], [], 1920) == [2.0]
    assert joins_that_move([(t, None if t >= 2 else x, a) for t, x, a in track], [2.0], [], 1920) == []


def test_a_player_who_cheers_close_to_the_camera_fills_the_screen(monkeypatch):
    def framed(top, bottom, width=200, runs=0):
        def ask(system, parts, schema, key, model, **options):
            if schema is module.CHECK_SCHEMA:
                return {"shots": []}
            looks = [int(part.split()[1]) for part in parts if isinstance(part, str) and part.startswith("Frame")]
            return {"shots": [{"shot": 1, "subject": "a player", "crop": "play", "sliced": "", "filmed": True, "alone": False, "frames": [
                {"frame": n, "x0": 500 - width // 2 + runs * (n % 2), "x1": 500 + width // 2 + runs * (n % 2), "y0": top, "y1": bottom} for n in looks]}]}

        monkeypatch.setattr(module, "ask", ask)
        return module.aim([COVER], [], FRAMES, TIMES, WIDTH, CROP, key="k", model="m")[0]

    assert framed(100, 900)["kind"] == "cover"
    assert framed(500, 600)["kind"] == "cover", "the crop goes with somebody who is easy to follow"
    far = framed(500, 600, runs=200)
    assert far["kind"] == "fit" and far["action"] and far["window"][0] == module.PLAY_LEVEL, "a ball far away needs the field around it"
    assert framed(100, 900, 480)["kind"] == "fit", "two of them do not fit"


def test_boards_beside_the_field_do_not_make_an_action_small(monkeypatch):
    from src.media import caption_paint

    looks = []
    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: looks.append(1) or [(0.6 + step * len(looks), 0.2, 0.9 + step * len(looks), 0.28)])

    def size(**more):
        looks.clear()
        entry = {"start": 0.0, "end": 10.0, "kind": "fit", "aimed": "a catch", "window": (0.5, 0.25 * WIDTH), **more}
        module._keep_text_whole([entry], FRAMES, TIMES, WIDTH, 606)
        return entry["window"][0]

    step = -0.03
    assert size(action=True) == 0.5 and size() > 0.5
    step = 0.0
    assert size(action=True) > 0.5, "a title over the action stands still"


@pytest.mark.parametrize("bad, spoken, level", [(3, True, module.MISSED_TWICE), (2, True, module.MISSED_NEAR), (3, False, module.MISSED_NEAR)])
def test_what_two_tries_do_not_hold_gets_a_wider_window(monkeypatch, bad, spoken, level):
    checks = []

    def ask(system, parts, schema, key, model, **options):
        if schema is module.CHECK_SCHEMA:
            checks.append(1)
            return {"shots": [{"shot": 1, "bad": list(range(1, 9)) if len(checks) <= bad else []}]}
        looks = [int(part.split()[1].rstrip(",")) for part in parts if isinstance(part, str) and part.startswith("Frame")]
        return {"shots": [{"shot": 1, "subject": "legs", "crop": "tall", "sliced": "", "filmed": True, "frames": [{"frame": n, "x0": 200, "x1": 300, "y0": 0, "y1": 900} for n in looks]}]}

    monkeypatch.setattr(module, "ask", ask)
    words = [{"text": "legs", "start": 1.0, "end": 1.4}] if spoken else []
    [entry] = module.aim([COVER], [], FRAMES, TIMES, WIDTH, CROP, words=words, key="k", model="m")
    assert entry["kind"] == "fit" and entry["window"][0] == level and entry["window"][1] < 0.1 * WIDTH and "x" not in entry


def test_a_sentence_over_a_followed_action_is_shown_whole(monkeypatch):
    from src.media import caption_paint

    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [(0.1, 0.8, 0.9, 0.88)])
    path = [(0.0, 0.1 * WIDTH), (10.0, 0.4 * WIDTH)]
    entry = {"start": 0.0, "end": 10.0, "kind": "fit", "aimed": "a needle", "window": (0.5, path), "action": True}
    module._keep_text_whole([entry], FRAMES, TIMES, WIDTH, 606)
    assert entry["window"][0] >= 0.84 and not isinstance(entry["window"][1], list)


def test_hands_that_speak_stay_in_the_picture(monkeypatch):
    def ask(system, parts, schema, key, model, **options):
        looks = [int(part.split()[1]) for part in parts if isinstance(part, str) and part.startswith("Frame")]
        return {"shots": [{"shot": 1, "subject": "a storyteller", "signs": True, "crop": "tall", "sliced": "", "filmed": True, "frames": [
            {"frame": n, "x0": 300, "x1": 800, "y0": 0, "y1": 900} for n in looks]}]}

    monkeypatch.setattr(module, "ask", ask)
    face = {**COVER, "kind": "face", "path": [(0.0, 1.0), (10.0, 2.0)]}
    [entry] = module.aim([face], [], FRAMES, TIMES, WIDTH, CROP, key="k", model="m")
    level, left = entry["window"]
    assert entry["kind"] == "fit" and left / WIDTH <= 0.3 and left / WIDTH + level >= 0.8 and "path" not in entry


def _lecture(boards, entry=None, faces=(), length=20.0):
    found = [(b["from"] - 0.5, b["to"] + 0.5, b["x0"] / 1000, b["x1"] / 1000, b["what"]) for b in boards]
    entry = entry or {"kind": "cover", "reason": "wide_subject", "start": 0.0, "end": length, "x": 0.8, "fill_x": 0.8, "aimed": "Teacher"}
    return module._with_boards([entry], found, faces, 1920, 606)


def test_the_picture_opens_to_the_board_while_it_is_explained():
    parts = _lecture([{"what": "Parabola", "from": 6, "to": 9, "x0": 440, "x1": 620}, {"what": "Parabola", "from": 11, "to": 12, "x0": 440, "x1": 620}])
    assert [(p["start"], p["end"], p["kind"]) for p in parts] == [(0.0, 5.5, "cover"), (5.5, 12.5, "fit"), (12.5, 20.0, "cover")]
    level, left = parts[1]["window"]
    assert left / 1920 <= 0.42 and left / 1920 + level >= 0.88 and level <= module.BOARD_BOTH


def test_a_board_at_the_other_end_of_the_room_is_shown_by_itself():
    parts = _lecture([{"what": "Formula", "from": 1, "to": 19, "x0": 20, "x1": 200}], {"kind": "face", "reason": "", "start": 0.0, "end": 20.0, "fill_x": 0.85})
    assert [p["kind"] for p in parts] == ["cover"] and parts[0]["x"] < 0.2


def test_a_small_drawing_stands_large_above_whoever_explains_it():
    entry = {"kind": "face", "reason": "", "start": 0.0, "end": 12.0, "fill_x": 0.8}
    faces = [(i / 2, [(1450, 310, 190, 260)]) for i in range(24)]
    drawings = [(0.0, 6.0, 0.4, 0.56, "one circle", 0.05, 0.5), (6.0, 12.0, 0.05, 0.25, "the other", 0.3, 0.8)]
    parts = module._with_boards([entry], drawings, faces, 1920, 606, 1080)
    assert [(p["start"], p["end"], bool(p.get("stack"))) for p in parts] == [(0.0, 6.0, True), (6.0, 12.0, True)], "one after the other, not one picture with both"
    for part, (_, _, left, right, *_) in zip(parts, drawings):
        (x, _, w, _), (_, top, wide, tall), _ = part["stack"][0]
        assert x <= left * 1920 and x + w >= right * 1920 and (top, wide) == (0, 1080) and w < 0.5 * 1920
    in_front = [(t, [(800, 310, 190, 260)]) for t, _ in faces]
    assert not any(p.get("stack") for p in module._with_boards([entry], drawings[:1], in_front, 1920, 606, 1080)), "whoever stands in front of it would be there twice"


@pytest.mark.parametrize("there", [True, False, None])
def test_a_panel_without_the_drawing_gives_way_to_the_whole_picture(monkeypatch, there):
    def ask(system, parts, *a, **k):
        if there is None:
            raise ValueError
        assert len(parts) == 2 and "one circle" in parts[0]
        return {"pictures": [{"picture": 1, "seen": "", "there": there}]}

    monkeypatch.setattr(module, "ask", ask)
    entry = {"kind": "face", "reason": "", "start": 0.0, "end": 12.0, "fill_x": 0.8}
    frames, times = [np.zeros((270, 480, 3), np.uint8)] * 24, [i / 2 for i in range(24)]
    aimed = module._with_boards([entry], [(0.0, 12.0, 0.4, 0.56, "one circle", 0.05, 0.5)], [(t, [(1450, 310, 190, 260)]) for t in times], 1920, 606, 1080)
    module._boards_are_there(aimed, frames, times, 1920, "k", "m")
    [entry] = aimed
    assert bool(entry.get("stack")) is (there is True) and "instead" not in entry
    assert there or entry["window"][0] < 1


def test_a_board_the_crop_holds_anyway_changes_nothing():
    assert _lecture([{"what": "Formula", "from": 1, "to": 19, "x0": 700, "x1": 900}])[0]["x"] == 0.8
    assert len(_lecture([])) == 1


def test_a_crop_that_moves_goes_on_where_it_was_after_the_board():
    entry = {"kind": "cover", "reason": "wide_subject", "start": 0.0, "end": 20.0, "x": 0.8, "path": [(0.0, 1000.0), (20.0, 1200.0)], "aimed": "Teacher"}
    parts = _lecture([{"what": "Formula", "from": 8, "to": 11, "x0": 100, "x1": 300}], entry)
    assert [p["start"] for p in parts] == [0.0, 7.5, 11.5]
    assert parts[2]["path"] == [(11.5, pytest.approx(1115.0))]


def test_a_followed_lecturer_keeps_a_large_picture_beside_a_full_board(monkeypatch):
    entry = {"kind": "fit", "reason": "wide_subject", "start": 0.0, "end": 20.0, "action": True, "window": (0.5, [(0.0, 900.0), (20.0, 960.0)]), "aimed": "Teacher"}
    parts = _lecture([{"what": "Formula", "from": 8, "to": 11, "x0": 300, "x1": 400}], entry)
    assert [(p["start"], p["kind"], p.get("board")) for p in parts] == [(0.0, "fit", True), (7.5, "fit", True), (11.5, "fit", True)]
    assert parts[1]["window"][0] <= module.BOARD_BOTH and parts[2]["window"][1] == [(11.5, pytest.approx(934.5))]
    monkeypatch.setattr("src.media.caption_paint.detect_text_in_frame", lambda frame: [(0.02, 0.2, 0.98, 0.3)])
    monkeypatch.setattr("src.media.caption_paint.join_pieces", lambda lines, aspect: lines)
    module._keep_text_whole(parts, [np.zeros((72, 128, 3), np.uint8)] * 40, [i / 2 for i in range(40)], 1920, 606)
    assert all(p["window"][0] <= module.BOARD_BOTH for p in parts)


def test_boards_are_asked_for_only_where_there_is_one(monkeypatch):
    asked = []

    def ask(system, parts, schema, key, model, **options):
        asked.append([part for part in parts if isinstance(part, str)])
        return {"boards": [{"what": "Graph", "from": 2, "to": 8, "x0": 440, "x1": 620}, {"what": "none", "from": 4, "to": 90, "x0": 1, "x1": 2}], "cost": 0.0}

    monkeypatch.setattr(module, "ask", ask)
    shots = [(0, 0.0, 4.0), (0, 4.0, 10.0)]
    seen = {"filmed": True, "video_game": False}
    look = lambda *boards: module._boards(shots, {"shots": [{"shot": i + 1, "board": b, **seen} for i, b in enumerate(boards)]}, FRAMES, TIMES, [], "k", "m")
    assert look(False, False) == [] and not asked
    found = look(True, True)
    assert len(asked) == 1 and len(asked[0]) >= 9
    assert [(a < 4.0, b <= 4.0) for a, b, *_ in found] == [(True, True), (False, False)] and found[0][1] == 4.0 and found[1][0] == 4.0
    assert look(False, True) == [] and len(asked[1]) == 7      # there is no eighth frame


def test_a_short_look_at_two_people_ends_up_on_one_of_them():
    faces = [(1.0, [(200, 300, 90, 110), (1500, 300, 100, 120)])]
    assert module._on_somebody(0.5, faces, 0.0, 2.0, 1920, 0.316) == pytest.approx(1550 / 1920)
    assert module._on_somebody(0.5, faces, 3.0, 5.0, 1920, 0.316) == 0.5                       # nobody is seen in that shot
    assert module._on_somebody(0.8, faces, 0.0, 2.0, 1920, 0.316) == 0.8                       # somebody is in the crop


def test_a_clip_that_shows_no_game_gets_no_game_captions(monkeypatch, tmp_path):
    path = tmp_path / "v.mp4"
    screen(monkeypatch, tmp_path, {"game": False})
    assert gaming_layout.not_a_game(path, {}) and not gaming_layout.not_a_game(path, {"clip_start": 3.0, "clip_duration": 9.0})
    screen(monkeypatch, tmp_path, {"game": True})
    assert not gaming_layout.not_a_game(path, {})


def test_a_long_shot_is_told_frame_by_frame_what_is_said(monkeypatch):
    heard = []

    def ask(system, parts, *rest, **options):
        heard.extend(part for part in parts if isinstance(part, str) and part.startswith("Frame"))
        return {"shots": [], "cost": 0.0}

    monkeypatch.setattr(module, "ask", ask)
    end = TIMES[-1]
    words = [{"text": "Why?", "start": 0.4, "end": 0.8}, {"text": "Because.", "start": end - 0.6, "end": end - 0.2}]
    plan = [{"start": 0.0, "end": end, "kind": "cover", "reason": "no_reliable_close_subject", "x": 0.5, "fill_x": 0.5}]
    module.aim(plan, [], FRAMES, TIMES, WIDTH, CROP, faces=[], words=words, key="k", model="m")
    assert end >= module.TURNS_SECONDS
    assert "Why?" in heard[0] and "Because." not in heard[0] and "Because." in heard[-1] and "Why?" not in heard[-1]


def test_a_sticker_that_stays_through_the_cuts_makes_no_shot_small(monkeypatch):
    cuts = [2.0, 4.0, 6.0, 8.0]
    plan = [{"start": 0.0, "end": 10.0, "kind": "cover", "reason": "no_reliable_close_subject", "x": 0.5, "fill_x": 0.5}]
    shots = [("wide", 500, 300, text) for text in ("SUBSCRIBE", "Subscribe!", "SUBSCRIBE", "subscribe", "Step 3: oil")]
    kinds = [e["kind"] for e in aimed(monkeypatch, plan, cuts, *shots)] if "aimed" in globals() else None
    assert module._furniture([(2.0, s[3]) for s in shots]) == {"subscribe"}
    assert not module._furniture([(2.0, "HOW TO"), (2.0, "HOW TO"), (2.0, "")]), "a title over two shots is read"
    assert kinds is None or kinds


def test_two_at_either_end_of_a_shot_are_not_shown_as_the_gap_between_them(monkeypatch):
    def framed(second):
        def ask(system, parts, schema, key, model, **options):
            if schema is module.CHECK_SCHEMA:
                return {"shots": []}
            looks = [int(part.split()[1]) for part in parts if isinstance(part, str) and part.startswith("Frame")]
            x0, x1 = second if any(isinstance(part, str) and module.APART in part for part in parts) else (50, 950)
            return {"shots": [{"shot": 1, "subject": "a duet", "crop": "tall" if x1 - x0 < 300 else "play", "sliced": "", "filmed": True,
                               "frames": [{"frame": n, "x0": x0, "x1": x1, "y0": 0, "y1": 900} for n in looks]}]}

        monkeypatch.setattr(module, "ask", ask)
        [entry] = module.aim([COVER], [], FRAMES, TIMES, WIDTH, CROP, key="k", model="m")
        assert "spread" not in entry
        return entry

    one = framed((700, 900))
    assert one["kind"] == "cover" and abs(one["x"] - 0.8) < 0.05
    both = framed((50, 950))
    assert both["kind"] == "fit" and both["window"][0] >= 0.9, "nobody was chosen: all of it is shown"


def test_a_short_wide_shot_is_cut_to_a_whole_face():
    faces = [(1.0, [(0.30 * WIDTH, 10, 0.08 * WIDTH, 40), (0.62 * WIDTH, 10, 0.07 * WIDTH, 40)])]
    middle = module._on_somebody(0.5, faces, 0.0, 2.0, WIDTH, 0.316)
    assert abs(middle - 0.34) < 0.01
    assert module._on_somebody(0.36, faces, 0.0, 2.0, WIDTH, 0.316) == 0.36


def test_a_phone_film_between_painted_panels_is_framed_without_them():
    rng = np.random.default_rng(3)
    times = [i / 3 for i in range(9)]

    def frame(film, dark=0):
        panel = np.linspace(240, 60, 270)[:, None, None] * np.array([1.0, 0.65, 0.1])
        out = np.repeat(panel, 480, axis=1).astype(np.uint8)
        out[20:40, 440:470] = 255                # the logo of the channel
        edge = int(240 - film * 240)
        out[:, edge:480 - edge] = rng.integers(90, 140, (270, 480 - 2 * edge, 1), np.uint8) + 60
        if dark:
            out[-dark:] = 0
        return out

    def shown(*looks, **more):
        entries = [{"start": 3.0 * i, "end": 3.0 * (i + 1), "kind": "cover", "reason": "", "fill_x": 0.25, "x": 0.25, "aimed": "a dog", **more} for i in range(len(looks))]
        at = [3.0 * i + t for i in range(len(looks)) for t in times]
        module._inside_bars(entries, [look for look in looks for _ in times], at, 1920, 606)
        return entries

    [one] = shown(frame(0.56))
    assert abs(one["x"] - (0.22 + 606 / 1920 / 2)) < 0.01
    [followed] = shown(frame(0.56), path=[(0.0, 100.0), (3.0, 900.0)])
    assert followed["path"][0][1] >= 0.21 * 1920 and followed["path"][1][1] + 606 <= 0.79 * 1920
    assert shown(frame(0.66, dark=100))[0]["x"] > 0.32, "where it is black at the bottom nobody can see the line"
    faint = frame(0.66)
    faint[150:, 60:100] = faint[150:, 380:420] = 90      # something in the film looks like the panel beside it
    assert shown(faint)[0]["x"] == 0.25, "not sure enough by itself"
    assert shown(frame(0.56), faint)[1]["x"] > 0.32, "another shot of the clip has such panels"
    assert shown(rng.integers(0, 255, (270, 480, 3), np.uint8))[0]["x"] == 0.25


def test_a_page_written_by_hand_is_not_cut_through_its_equations():
    page = np.full((270, 480, 3), 250, np.uint8)
    page[:, ::16] = page[::16] = (150, 210, 150)     # squared paper
    page[20:22] = page[:, 100:102] = 0               # the lines it is divided by
    for x in range(130, 200, 6):
        page[60:120, x:x + 2] = 0                    # a drawing
    for x in range(290, 450, 6):
        page[60:120, x:x + 2] = (40, 120, 220)       # the equations beside it
    drawing, equations = module._written(page)
    assert abs(drawing[0] - 130 / 480) < 0.01 and abs(equations[1] - 446 / 480) < 0.01
    size, edge = module._whole_page((0.62, 0.034 * 1920), 1920, [drawing, equations])
    assert size == 0.75 and edge / 1920 <= 0.27 and edge / 1920 + size >= 0.93
    assert module._whole_page((0.42, 0.55 * 1920), 1920, [drawing, equations]) == (0.42, 0.55 * 1920)
    assert module._written(np.random.default_rng(1).integers(0, 255, (270, 480, 3), np.uint8)) == []


def test_a_map_from_side_to_side_is_not_shown_as_a_strip():
    faces = [(t / 2, [(0.78 * 1920, 100, 0.06 * 1920, 120)]) for t in range(40)]
    [part] = _lecture([{"what": "Weather map", "from": 1, "to": 19, "x0": 0, "x1": 1000}], faces=faces)
    level, left = part["window"]
    assert level == module.BOARD_BOTH and left / 1920 + level >= 0.9


def test_the_picture_goes_along_a_large_map():
    faces = [(t / 2, [(0.78 * 1920, 100, 0.06 * 1920, 120)]) for t in range(40)]
    parts = _lecture([{"what": "The storm", "from": 1, "to": 8, "x0": 180, "x1": 620}, {"what": "High pressure", "from": 8, "to": 19, "x0": 500, "x1": 790}], faces=faces)
    assert len(parts) == 2 and parts[0]["end"] == parts[1]["start"] and parts[1]["window"][0] < parts[0]["window"][0] <= module.BOARD_BOTH
    brief = _lecture([{"what": "The storm", "from": 1, "to": 17, "x0": 180, "x1": 620}, {"what": "High pressure", "from": 18, "to": 19, "x0": 500, "x1": 790}], faces=faces)
    assert len(brief) == 1


def test_a_number_alone_on_a_card_is_shown_whole_and_large():
    card = np.full((270, 480, 3), (84, 64, 86), np.uint8)
    card[90:180, 135:345] = 250
    card[100:170, 150:330] = (84, 64, 86)
    size, edge = module._card([card], 1920)
    assert size == 0.5 and edge / 1920 < 135 / 480 and edge / 1920 + size > 345 / 480
    assert module._card([np.random.default_rng(1).integers(0, 255, (270, 480, 3), np.uint8)], 1920) is None
    assert module._card([np.full((270, 480, 3), 30, np.uint8)], 1920) is None, "nothing on it"


def test_the_next_board_does_not_undo_the_width_of_this_one():
    """A forecast with a heading across the edge of the window, and at the very end the page that follows it."""
    heading, page = (0.28, 0.08, 0.72, 0.13), (0.08, 0.29, 0.88, 0.71)
    assert module._whole_board((0.5, 0.0), 1920, [[heading]] * 4 + [[heading, page]]) == (0.75, 0.0)
    assert module._whole_board((0.5, 0.0), 1920, [[page]] * 4 + [[heading]]) == (0.5, 0.0), "the rest of a board is not what they talk about"
    assert module._whole_board((0.5, 0.0), 1920, []) == (0.5, 0.0)


def test_a_picture_beside_a_speaker_gets_the_upper_half(monkeypatch):
    """A studio in which a photo is laid in beside somebody: shown whole, both were small."""
    frames, times = [np.zeros((270, 480, 3), np.uint8)] * 12, [i * 0.5 for i in range(12)]
    # The larger face is the one in the photo.
    faces = [(t, [(1180, 120, 380, 500), (330, 200, 390, 560)]) for t in times]
    entry = {"kind": "fit", "aimed": "his work", "reason": "titled_speaker", "start": 0.0, "end": 6.0, "window": (1.0, 0.0)}
    answer = {"shot": 1, "beside": True, "what": "a chart", "read": True, "x0": 92, "y0": 100, "x1": 421, "y1": 800}
    monkeypatch.setattr(module, "ask", lambda *a, **k: {"shots": [answer]})
    module._pictures_beside([entry], frames, times, faces, 1920, "k", "m")
    (photo, above, _), (speaker, below, _) = entry["stack"]
    assert above[1] == 0 and below[1] == above[3] and photo[0] <= 0.092 * 1920 and photo[0] + photo[2] >= 0.421 * 1920
    assert speaker[0] >= 0.421 * 1920 and speaker[0] < 1180 and speaker[0] + speaker[2] > 1560
    # A photo fills its panel, without the wall around it, and its face is no second speaker.
    answer["read"], pair = False, {"kind": "cover", "aimed": "speaker", "x": 0.7, "start": 0.0, "end": 6.0}
    module._pictures_beside([pair], frames, times, faces, 1920, "k", "m")
    (photo, above, _), (_, below, _) = pair["stack"]
    assert photo[0] >= 0.092 * 1920 and photo[0] + photo[2] <= 0.421 * 1920 and photo[1] >= 108 and photo[1] + photo[3] <= 864
    assert photo[3] >= 0.72 * 0.7 * 1080 and abs(photo[2] / photo[3] - above[2] / above[3]) < 0.02 and below[1] == above[3]
    assert pair["kind"] == "fit" and pair["reason"] == "titled_speaker" and "x" not in pair
    for other in ({"beside": False}, {"x1": 150, "y1": 160}):
        plain = {key: value for key, value in entry.items() if key != "stack"}
        monkeypatch.setattr(module, "ask", lambda *a, **k: {"shots": [{**answer, **other}]})
        module._pictures_beside([plain], frames, times, faces, 1920, "k", "m")
        assert "stack" not in plain
    monkeypatch.setattr(module, "ask", lambda *a, **k: pytest.fail("a window that is large enough is not asked about"))
    alone = [(t, there[:1]) for t, there in faces]
    module._pictures_beside([{**plain, "window": (0.5, 100.0)}, {**plain, "board": True}, {**plain, "kind": "cover", "x": 0.5}], frames, times, alone, 1920, "k", "m")


def test_a_crop_in_the_gap_between_two_people_is_aimed_again():
    """Three who comment on a fight: one box around two of them had its middle on a woman in the crowd."""
    table = [(t * 0.4, [(700, 220, 200, 260), (1620, 330, 220, 300), (1260, 340, 70, 90)]) for t in range(8)]
    gap = {"kind": "cover", "aimed": "commentator", "x": 0.65, "start": 0.0, "end": 3.0}
    assert module._between([gap], table, 1920, 606) == [gap]
    assert module._between([{**gap, "x": 0.42}], table, 1920, 606) == [], "one of them"
    assert module._between([{**gap, "path": [(0.0, 900.0), (3.0, 400.0)]}], table, 1920, 606) == [], "it goes from one to the other"
    crowd = [(t, [(x, y, w * 0.4, h * 0.4) for x, y, w, h in there]) for t, there in table]
    assert module._between([gap], crowd, 1920, 606) == [], "faces that nobody looks at"
    alone = [(t, there[:1]) for t, there in table]
    assert module._between([gap], alone, 1920, 606) == [], "what somebody points at"


def test_somebody_in_a_short_shot_stands_away_from_the_edge_of_the_crop():
    from src.media import aim as module

    one = [(0.5, [(300, 380, 100, 130)])]                                                    # a bidder on the phone, far left
    middle = module._on_somebody(0.296, one, 0.0, 2.0, 1920, 0.316)
    assert middle == pytest.approx(350 / 1920 + module.EDGE_LEAD * 0.316)
    both = [(0.5, [(300, 380, 100, 130), (700, 380, 90, 120)])]
    held = module._on_somebody(0.296, both, 0.0, 2.0, 1920, 0.316)
    assert held + 0.158 >= 790 / 1920 - 1e-6, "nobody else is cut for it"


def test_two_shots_that_were_looked_at_keep_their_own_crops():
    from src.media.scene_context import stabilize_layout_plan

    def shots(second, **more):
        base = {"kind": "cover", "reason": "no_face", **more}
        return [{**base, "start": 0.0, "end": 4.0, "x": 0.52, "fill_x": 0.52}, {**base, "start": 4.0, "end": 7.0, "x": second, "fill_x": second},
                {"start": 7.0, "end": 8.0, "kind": "fit", "reason": "wide_subject", "fill_x": 0.5}]

    assert [e["x"] for e in stabilize_layout_plan(shots(0.55, aimed="them"), [4.0, 7.0])] == [0.52, 0.55, 0.5]
    assert len(stabilize_layout_plan(shots(0.52, aimed="them"), [4.0, 7.0])) == 2, "the same crop"
    assert len(stabilize_layout_plan(shots(0.55, aimed="them"), [7.0])) == 2, "no cut between them: the picture would jump"
    assert len(stabilize_layout_plan(shots(0.55), [4.0, 7.0])) == 2, "nobody looked"


@pytest.mark.parametrize("entry", [
    {"kind": "cover", "x": 0.4, "fill_x": 0.4},
    {"kind": "cover", "x": 0.4, "path": [(0.0, 600.0), (1.0, 465.0)]},
    {"kind": "fit", "window": (1.0, 0.0)},
])
def test_what_is_written_beside_a_drawing_is_shown_with_it(entry):
    frames = []
    for t in range(12):
        page = np.full((270, 480, 3), 250, np.uint8)
        for x in range(130, 240, 6):
            page[60:150, x:x + 2] = 0
        for x in range(280, 280 + 14 * t, 6):
            page[60:120, x:x + 2] = (40, 120, 220)
        frames.append(page)
    entry = {"aimed": "a circle", "start": 0.0, "end": 12.0, **entry}
    module._keep_to_the_work([entry], frames, [t + 0.5 for t in range(12)], [], 1920, 606)
    size, edge = entry["window"]
    assert entry["kind"] == "fit" and size == 0.75 and "path" not in entry and "x" not in entry
    assert edge / 1920 <= 130 / 480 and edge / 1920 + size >= 434 / 480


def test_three_who_stand_together_are_all_shown():
    shot = {"kind": "cover", "aimed": "the interviewer", "start": 0.0, "end": 6.0, "x": 0.72, "fill_x": 0.72}
    faces = [(t / 2, [(x * 1920, 200, 100, size) for x, size in ((0.28, 150), (0.48, 150), (0.68, 200))]) for t in range(12)]
    module._keep_company([shot], faces, 1920, 606)
    level, left = shot["window"]
    assert shot["kind"] == "fit" and "x" not in shot and level == 0.62
    assert left < 0.28 * 1920 - 50 and left + level * 1920 > 0.68 * 1920 + 150


def test_who_talks_with_somebody_beside_them_is_shown_with_that_person():
    def shot(**more):
        return {"kind": "cover", "aimed": "the interviewer", "start": 0.0, "end": 6.0, "x": 0.72, "fill_x": 0.72, **more}

    def looks(*heads):
        return [(t / 2, [(x * 1920 + t % 3, 200, 100, size) for x, size in heads]) for t in range(12)]

    beside = shot()
    module._keep_company([beside], looks((0.15, 150), (0.48, 150), (0.68, 200)), 1920, 606)
    left = beside["x"] - 606 / 1920 / 2
    assert left < 0.48 and left + 606 / 1920 > 0.68 + 100 / 1920      # the two of them, not the third
    walked = shot(path=[(0.0, 1080.0), (6.0, 1080.0)])
    module._keep_company([walked], looks((0.48, 150), (0.68, 200)), 1920, 606)
    assert 0.55 < walked["x"] < 0.65
    for heads in (((0.2, 150), (0.68, 200)), ((0.48, 60), (0.68, 200)), ((0.68, 200),)):      # too far away, a passer-by, nobody
        alone = shot()
        module._keep_company([alone], looks(*heads), 1920, 606)
        assert alone == shot()
    thing = shot(x=0.55)
    module._keep_company([thing], looks((0.40, 150), (0.80, 200)), 1920, 606)
    assert thing == shot(x=0.55)


def test_two_people_an_upright_crop_did_not_hold_get_a_window_of_their_size():
    def entry():
        return {"kind": "cover", "start": 0.0, "end": 8.0, "x": 0.6, "aimed": "two people talking"}

    # Faces from 0.48 to 0.80 of the width: more than an upright crop, far less than MISSED_TWICE.
    pair = [(t, [(922, 200, 140, 180), (1390, 150, 146, 190)]) for t in range(8)]
    pair[3] = (3, [*pair[3][1], (30, 300, 120, 150)])      # somebody walks past once
    shot = entry()
    module._wider(shot, 1920, 608, pair)
    level, left = shot["window"]
    assert level == 0.42 and left < 922 and left + level * 1920 > 1536

    alone, far = entry(), entry()
    module._wider(alone, 1920, 608, [(t, boxes[:1]) for t, boxes in pair])
    module._wider(far, 1920, 608, [(t, [(100, 200, 140, 180), (1500, 150, 146, 190)]) for t in range(8)])
    assert alone["window"][0] == far["window"][0] == module.MISSED_TWICE


def test_a_lesson_on_squared_paper_is_framed_by_its_writing():
    page = np.full((360, 640, 3), 245, np.uint8)
    page[::18] = page[:, ::18] = (150, 215, 150)            # the squares
    page[40:43, 5:640] = 20                                  # a line across, one down, drawn by hand
    page[43:360, 100:103] = 20
    page[200:360, 103:105] = 20
    cv2.putText(page, "A = 28.26", (260, 160), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (20, 20, 20), 3)
    size, left = module._card([page], 1280)
    assert size < 0.75 and left > 0.3 * 1280 and left + size * 1280 > 480 * 2


def _shot(**more):
    return {"shot": 1, "subject": "the avatar", "crop": "play", "sliced": "", **more}


def test_something_live_is_never_a_strip(monkeypatch):
    """The subtitles of a stream made its avatar a third of the phone."""
    line = [(0.05, 0.7, 0.95, 0.8)]
    monkeypatch.setattr("src.media.caption_paint.detect_text_in_frame", lambda frame: list(line))
    monkeypatch.setattr("src.media.caption_paint.join_pieces", lambda lines, aspect: list(lines))

    def run(left=600, **more):
        def ask(system, parts, schema, key, model, **options):
            frames = [int(part.split()[1].rstrip(",")) for part in parts if isinstance(part, str) and part.startswith("Frame")]
            return {"shots": [_shot(frames=[{"frame": n, "x0": left, "y0": 300, "x1": 900, "y1": 700} for n in frames], **more)], "cost": 0.0}
        monkeypatch.setattr(module, "ask", ask)
        words = [{"text": text, "start": i / 2, "end": i / 2 + 0.4} for i, text in enumerate("my teeth are really good you know".split())]
        return module.aim([COVER], [], FRAMES, TIMES, WIDTH, CROP, words=words, key="k", model="m")[0]

    for entry in (run(video_game=True), run(video_game=True, crop="wide", sliced="my teeths are really good")):
        level, left = entry["window"]
        assert entry["kind"] == "fit" and level == module.GAME_MOST
        assert left == pytest.approx((0.75 - level / 2) * WIDTH, abs=2), "on what it is about"
        assert "live" not in entry and "about" not in entry
    assert run(400, filmed=True)["window"][0] <= module.LIVE_MOST
    assert run(200, crop="wide")["window"][0] > module.LIVE_MOST, "a page is read from edge to edge"


def test_a_screen_somebody_works_on_is_shown_as_large_as_its_letters_need(monkeypatch):
    frames = np.full((40, 144, 256, 3), 250, np.uint8)
    for i in range(40):
        frames[i, 60:70, 150:150 + i] = 0            # a selection that grows
    lines = [(0.1, 0.05 * i, 0.3, 0.05 * i + 0.035) for i in range(18)]
    monkeypatch.setattr("src.media.caption_paint.detect_text_in_frame", lambda frame: list(lines))
    monkeypatch.setattr("src.media.caption_paint.join_pieces", lambda found, aspect: list(found))
    shot = lambda **more: {**COVER, "kind": "fit", "reason": "wide_subject", "aimed": "cells", "window": (1.0, 0.0), **more}  # noqa: E731
    entry = shot()
    module._legible([entry], frames, TIMES, WIDTH, CROP)
    left = entry["path"][-1][1]
    assert entry["kind"] == "cover" and "window" not in entry
    assert left < 0.69 * WIDTH < left + CROP, "it fills the phone and follows the selection"
    far = frames.copy()
    far[np.arange(40) // 3 % 2 == 0, 80:90, 10:30] = 0      # and something at the other side, on and off
    entry = shot()
    module._legible([entry], far, TIMES, WIDTH, CROP)
    level, left = entry["window"]
    at = left if not isinstance(left, list) else left[-1][1]
    assert entry["kind"] == "fit" and level == 0.5, "both do not fit into an upright crop"
    for other in (shot(live=0.5), shot(board=True)):
        module._legible([other], frames, TIMES, WIDTH, CROP)
        assert other["window"][0] == 1.0
    slide = shot()
    module._legible([slide], frames[:1].repeat(40, 0), TIMES, WIDTH, CROP)
    assert slide["window"][0] == 1.0, "nobody works on a slide"
    del lines[6:]
    module._legible([entry := shot()], frames, TIMES, WIDTH, CROP)
    assert entry["window"][0] == 1.0, "a few words are read whole"


def _speaker_with(monkeypatch, *shown, laid_in=None):
    """Somebody on the left who talks for ten seconds, and what the model finds beside them."""
    frames, times = [np.zeros((270, 480, 3), np.uint8) for _ in range(40)], [(i + 0.5) / 4 for i in range(40)]
    for t, frame in zip(times, frames):
        if laid_in and laid_in[0] <= t < laid_in[1]:
            frame[40:120, 270:460] = np.random.default_rng(0).integers(0, 255, (80, 190, 3), np.uint8)
    faces = [(t, [(400, 200, 200, 260)]) for t in times]
    words = [{"text": "the", "start": t, "end": t + 0.2} for t in times]
    asked = []
    monkeypatch.setattr(module, "ask", lambda system, parts, *a, **k: asked.append(parts) or {"shown": [
        {"what": "a sword", "kind": "held", "from": 1, "to": 10, "read": False, "x0": 100, "y0": 500, "x1": 600, "y1": 700, **item} for item in shown]})
    entry = {"kind": "face", "reason": "confident_subject", "start": 0.0, "end": 10.0, "fill_x": 0.26}
    found = module._shown_by_speakers([entry], frames, times, faces, words, 1920, 606, "k", "m")
    assert found[0]["start"] == 0.0 and found[-1]["end"] == 10.0 and all(a["end"] == b["start"] for a, b in zip(found, found[1:]))
    return entry, found, asked


def test_what_a_speaker_holds_up_is_in_the_window_with_their_head(monkeypatch):
    _, [shown], _ = _speaker_with(monkeypatch, {})
    level, left = shown["window"]
    assert shown["kind"] == "fit" and shown["aimed"] == "a sword" and level <= module.LIVE_MOST
    assert left <= 0.1 * 1920 and left + level * 1920 >= 0.6 * 1920


def test_a_thing_with_which_nothing_happens_is_seen_once_and_then_the_speaker_again(monkeypatch):
    _, [shown, rest], _ = _speaker_with(monkeypatch, {"happens": False})
    assert shown["kind"] == "fit" and shown["end"] == pytest.approx(module.SHOWN_ENOUGH) and rest["kind"] == "face"
    _, [whole], _ = _speaker_with(monkeypatch, {"happens": True})
    assert whole["kind"] == "fit"


def test_a_picture_laid_in_beside_a_speaker_stands_above_them_while_it_is_there(monkeypatch):
    inset = {"what": "a photo", "kind": "inset", "from": 5, "to": 7, "x0": 563, "y0": 149, "x1": 958, "y1": 444}
    _, found, _ = _speaker_with(monkeypatch, inset, {}, laid_in=(4.0, 7.5))
    assert [piece.get("aimed") for piece in found] == ["a sword", "a photo", "a sword"]
    photo = found[1]
    assert photo["start"] == pytest.approx(4.0, abs=0.13) and photo["end"] == pytest.approx(7.5, abs=0.13), "to the frame in which it comes and goes"
    (picture, above, _), (speaker, below, _) = photo["stack"]
    assert picture[0] >= 0.56 * 1920 and above[1] == 0 and below[1] == above[3] and speaker[0] <= 400


def test_a_picture_that_lies_partly_over_a_speaker_is_shown_with_them(monkeypatch):
    _, [shown], _ = _speaker_with(monkeypatch, {"kind": "inset", "x0": 280, "y0": 100, "x1": 760, "y1": 400})
    level, left = shown["window"]
    assert "stack" not in shown and left <= 0.28 * 1920 and left + level * 1920 >= 0.76 * 1920


@pytest.mark.parametrize("shown", [(), ({"x0": 200, "x1": 330},), ({"from": 30, "to": 31},), ({"kind": "inset", "x0": 700, "x1": 760, "y1": 540},)])
def test_a_speaker_with_nothing_to_show_keeps_their_crop(monkeypatch, shown):
    entry, found, _ = _speaker_with(monkeypatch, *shown)
    assert found == [entry]


def test_a_bottle_that_stands_there_does_not_take_a_crop_that_follows_the_people():
    faces = [(t / 2, [(400, 200, 200, 260)]) for t in range(20)]
    followed = {"kind": "cover", "aimed": "a man who paints his leg", "start": 0.0, "end": 10.0, "x": 0.26, "fill_x": 0.26}
    bottle = {"what": "a bottle", "kind": "held", "read": False}

    def shown(entry, item, right=0.65):
        return module._with_the_shown(entry, 0.0, 10.0, item, (0.1, 0.5, right, 0.7), faces, 1920, 1080, 606, 0.316)

    assert shown(followed, bottle) is None
    assert shown(followed, {**bottle, "read": True})["kind"] == "fit", "what is read is read whole"
    assert shown({**followed, "kind": "face", "aimed": None}, bottle)["kind"] == "fit"
    assert shown({**followed, "kind": "face", "aimed": None}, bottle, 0.85) is None, "a field at night: any part of it shows it"


def test_nobody_asks_about_shots_without_a_speaker(monkeypatch):
    monkeypatch.setattr(module, "ask", lambda *a, **k: pytest.fail("asked"))
    frames, times = [np.zeros((270, 480, 3), np.uint8)] * 12, [i * 0.5 for i in range(12)]
    shots = [{"kind": "cover", "x": 0.5, "start": 0.0, "end": 3.0}, {"kind": "fit", "window": (0.5, 0.0), "start": 3.0, "end": 6.0}]
    assert module._shown_by_speakers(shots, frames, times, [(t, []) for t in times], [{"text": "a", "start": 1.0, "end": 1.2}], 1920, 606, "k", "m") == shots


def test_a_label_beside_a_drawing_on_a_plain_page_is_not_cut_through(monkeypatch):
    from src.media import caption_paint

    page = np.full((540, 960, 3), 192, np.uint8)
    page[100:440, 360:640] = 40                 # the drawing
    page[400:430, 500:920:6] = 20               # its label
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [(0.52, 0.74, 0.96, 0.8)])
    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    frames, times = [page] * 10, [float(t) for t in range(10)]
    shot = {"start": 0.0, "end": 9.0, "kind": "cover", "aimed": "a man who lifts", "x": 0.52, "fill_x": 0.52}
    module._keep_text_whole([shot], frames, times, 1920, 606)
    assert shot["kind"] == "fit" and shot["window"][0] == 0.62 and "x" not in shot
    filmed = {"start": 0.0, "end": 9.0, "kind": "cover", "aimed": "a man who lifts", "x": 0.52, "fill_x": 0.52}
    noise = np.random.default_rng(1).integers(0, 255, page.shape, np.uint8)
    module._keep_text_whole([filmed], [noise] * 10, times, 1920, 606)
    assert filmed["kind"] == "cover"


def test_a_sign_somebody_holds_up_in_a_cartoon_is_shown_whole(monkeypatch):
    from src.media import aim as module
    from src.media import caption_paint

    # On the left "I'm in charge" is cut off at 0.316, on the right "Sure" at 0.65. The first is there only later.
    signs = {0: [], 1: [(0.27, 0.5, 0.33, 0.54)], 2: [(0.64, 0.5, 0.70, 0.54)]}
    times = [i / 3 for i in range(18)]
    frames = [np.full((90, 160, 3), 0 if t < 1.5 else 1 if t < 3 else 2, np.uint8) for t in times]
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: list(signs[int(frame[0, 0, 0])]))
    monkeypatch.setattr(caption_paint, "join_pieces", lambda found, aspect: found)
    entry = {"start": 0.0, "end": 6.0, "kind": "cover", "aimed": "Two Romans", "x": 0.16, "fill_x": 0.16,
             "path": [(0.0, 0.0), (3.0, 0.0), (3.02, 1250.0), (6.0, 1250.0)]}
    moved = dict(entry)
    module._keep_signs_whole([moved], frames, times, 1920, 606)
    lefts = [left for _, left in moved["path"]]
    assert lefts[0] == lefts[1] == pytest.approx((0.33 + module.SIGN_ROOM) * 1920 - 606, abs=1)
    assert lefts[2] == lefts[3] == pytest.approx((0.64 - module.SIGN_ROOM) * 1920, abs=1)
    for other in ({"live": 0.7}, {"game": True}, {"aimed": None}):            # the name of a shop in a street is nobody's sign
        same = {**entry, **other}
        module._keep_signs_whole([same], frames, times, 1920, 606)
        assert same["path"] == entry["path"]
    signs[1] = signs[2] = [(0.27, 0.5, 0.47, 0.54), (0.5, 0.5, 0.75, 0.54)]     # too far for this crop
    same = dict(entry)
    module._keep_signs_whole([same], frames, times, 1920, 606)
    assert same["path"] == entry["path"]


def test_another_passage_of_a_race_is_another_shot_and_a_pause_cut_out_is_not():
    from src.media.reframing import new_passages

    ranges, offsets = [(10.0, 15.0), (15.6, 20.0), (40.0, 45.0), (60.0, 60.5)], [0.0, 5.0, 9.4, 14.4]
    race = [{"start": 0.0, "end": 14.9, "kind": "cover"}]
    assert new_passages(race, [], ranges, offsets) == [9.4]
    assert new_passages(race, [9.0], ranges, offsets) == []                                  # a cut is there already
    assert new_passages([{**race[0], "kind": "face"}], [], ranges, offsets) == []
    assert new_passages(race, [], None) == []


def test_a_race_far_away_is_looked_at_again_and_the_crop_goes_in_on_the_leader(monkeypatch):
    def framed(lead):
        asked = []

        def ask(system, parts, schema, key, model, **options):
            if schema is module.CHECK_SCHEMA:
                return {"shots": []}
            looks = [int(part.split()[1]) for part in parts if isinstance(part, str) and part.startswith("Frame")]
            again = any("so small that nobody" in part for part in parts if isinstance(part, str))
            asked.append(again)
            left, right = lead if again else (250, 750)
            return {"shots": [{"shot": 1, "subject": "the leader" if again else "the field", "crop": "play", "sliced": "", "filmed": True, "alone": False, "frames": [
                {"frame": n, "x0": left, "x1": right, "y0": 400, "y1": 600} for n in looks]}]}

        monkeypatch.setattr(module, "ask", ask)
        return module.aim([COVER], [], FRAMES, TIMES, WIDTH, CROP, key="k", model="m")[0], asked

    close, asked = framed((600, 680))
    assert close["kind"] == "cover" and close["aimed"] == "the leader" and close["acting"] and True in asked
    pair, _ = framed((300, 720))
    assert pair["kind"] == "fit" and pair["window"][0] == module.PLAY_LEVEL, "two small ones apart"
    wide, _ = framed((250, 750))
    assert wide["kind"] == "fit" and wide["aimed"] == "the field", "nobody leads: it stays as it was"


def test_lights_in_the_night_are_no_writing_on_a_black_page(monkeypatch):
    from src.media import caption_paint
    night = np.full((270, 480, 3), 6, np.uint8)
    night[120:140, 40:70] = night[150:160, 300:345] = 230
    assert module._written(night), "it looks like a page"
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: [])
    entry = {"start": 0.0, "end": 4.0, "kind": "fit", "aimed": "Combine at night", "window": (0.62, 100.0)}
    monkeypatch.setattr(module, "_drawn_whole", lambda *a: None)
    monkeypatch.setattr(module, "_card", lambda *a: None)
    module._keep_text_whole([entry], [night] * 8, [i / 2 for i in range(8)], 1920, 606)
    assert entry["window"][0] == 0.62
    page = 255 - night
    module._keep_text_whole([entry], [page] * 8, [i / 2 for i in range(8)], 1920, 606)
    assert entry["window"][0] > 0.62, "handwriting on a white one is"


def test_a_cook_who_sways_close_to_the_camera_stays_in_the_window():
    entry = {"start": 0.0, "end": 3.0, "kind": "cover", "x": 0.4, "aimed": "The cook"}
    centres = [0.55, 0.62, 0.7, 0.65, 0.58, 0.52, 0.48, 0.5, 0.56]
    faces = [(i / 3, [(1920 * c - 300, 200, 600, 700)]) for i, c in enumerate(centres)]
    module._wider(entry, 1920, 606, faces)
    level, lefts = entry["window"]
    assert level == module.MISSED_NEAR and entry["kind"] == "fit" and "x" not in entry
    assert all(left + 0.05 * 1920 < 1920 * c < left + (level - 0.05) * 1920 for (_, left), c in zip(lefts, centres))
    small = {"start": 0.0, "end": 3.0, "kind": "cover", "x": 0.4}
    module._wider(small, 1920, 606, [(t, [(f[0][0], 200, 90, 120)]) for t, f in faces])
    assert small["window"][0] == module.MISSED_TWICE


def test_a_spreadsheet_and_lamps_in_the_night_are_no_cards(monkeypatch):
    lines = [(0.3, 0.4, 0.6, 0.5)]
    monkeypatch.setattr("src.media.caption_paint.detect_text_in_frame", lambda frame: list(lines))
    monkeypatch.setattr("src.media.caption_paint.join_pieces", lambda found, aspect: found)
    white, black = np.full((90, 160, 3), 245, np.uint8), np.full((90, 160, 3), 8, np.uint8)
    assert module._few_words(white) and module._few_words(black)
    lines[:] = [(0.1, i / 40, 0.2, i / 40 + 0.02) for i in range(30)]
    assert not module._few_words(white), "a sheet"
    lines.clear()
    assert module._few_words(white), "handwriting is not found as text"
    assert not module._few_words(black)


def test_a_program_that_is_used_is_shown_large_where_the_work_is_done():
    shots = [(0, 0.0, 6.0), (1, 6.0, 12.0), (2, 12.0, 18.0)]
    plan = [{**COVER, "start": start, "end": end} for _, start, end in shots]
    moments = {n + 1: (n // 3, n * 2.0 + 0.5) for n in range(9)}
    boxes = lambda number, span: [{"frame": 3 * number + k + 1, "x0": span[0], "y0": 0, "x1": span[1], "y1": 900} for k in range(3)]  # noqa: E731
    says = lambda number, span, software: {"shot": number + 1, "subject": "cells", "signs": False, "filmed": False, "video_game": False, "alone": False,  # noqa: E731
                                           "crop": "wide", "sliced": "", "board": False, "software": software, "frames": boxes(number, span)}
    answer = {"shots": [says(0, (0, 1000), True), says(1, (400, 1000), False), says(2, (0, 1000), True)]}
    aimed = module._apply(plan, shots, moments, answer, WIDTH, CROP, (), {})
    assert [bool(entry.get("software")) for entry in aimed] == [True, True, True], "one shot taken for a slide among screens"
    module._large_enough(aimed, WIDTH, CROP)
    assert aimed[0]["window"][0] == module.SOFTWARE_MOST and aimed[1]["window"][0] <= module.SOFTWARE_READ
    assert not any("software" in entry or "about" in entry for entry in aimed)
    slides = module._apply(plan, shots, moments, {"shots": [says(n, (0, 1000), False) for n in range(3)]}, WIDTH, CROP, (), {})
    module._large_enough(slides, WIDTH, CROP)
    assert [entry["window"][0] for entry in slides] == [1.0, 1.0, 1.0], "a slide is read whole"

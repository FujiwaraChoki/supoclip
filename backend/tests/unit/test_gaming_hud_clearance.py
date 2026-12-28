"""Gaming mode: pasted HUD elements keep off the action and the captions, and stay readable.

A racing game draws its position, standings, map and boost bar in the corners of a 16:9 screen. The 9:16 crop
loses all four, so they are cut out and pasted back. Pasted at their own height and size they sat on the car (a
follow camera keeps it in the lower middle) and under the captions. Synthetic numbers and drawn frames only.
"""

import shutil
import subprocess

import cv2
import numpy as np
import pytest

from src.media import gaming_layout as gl
from src.media.gaming_layout import GamingProfile, Rect

SRC_W, SRC_H = 1920, 1080
W, H = 640, 360                                  # analysis frames for the detection tests

# A racing HUD on a 1920x1080 screen: nothing of it lies in the middle third the crop keeps.
POSITION = Rect(10, 60, 520, 240)                # place, lap time, best time: top left
STANDINGS = Rect(1520, 90, 270, 240)             # top right
TRACK_MAP = Rect(90, 600, 380, 400)              # lower left, beside the car
BOOST = Rect(1360, 780, 520, 290)                # lower right
RACE_HUD = [POSITION, STANDINGS, TRACK_MAP, BOOST]


def full_frame(regions):
    """Cut-outs for a clip without a camera: the gameplay crop fills the canvas."""
    crop = gl.gameplay_crop(SRC_W, SRC_H, gl.CANVAS_H, None)
    cutouts, occupied = gl.place_hud(regions, crop, SRC_W, 0, gl.CANVAS_H)
    return cutouts, occupied, gl.choose_caption_y(occupied, 0, gl.CANVAS_H)


def action_zone(panel_y=0, panel_h=gl.CANVAS_H):
    x0 = gl.CANVAS_W * (0.5 - gl.ACTION_HALF_WIDTH)
    y0 = panel_y + gl.ACTION_ROWS[0] * panel_h
    return (x0, y0, 2 * gl.ACTION_HALF_WIDTH * gl.CANVAS_W, (gl.ACTION_ROWS[1] - gl.ACTION_ROWS[0]) * panel_h)


def caption_band(caption_y):
    """The rows a caption block can take around its row: one line sits above it, a second grows both ways."""
    above, below = gl.CAPTION_CLEAR
    return (gl.CANVAS_W * 0.1, (caption_y - above) * gl.CANVAS_H, gl.CANVAS_W * 0.8, (above + below) * gl.CANVAS_H)


def rect(item):
    return (item["x"], item["y"], item["w"], item["h"])


def by_source(cutouts):
    return {tuple(item["source"].as_list()): item for item in cutouts}


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------

def test_no_cutout_covers_the_action_or_the_caption_row():
    cutouts, _, caption_y = full_frame(RACE_HUD)
    assert len(cutouts) == 4                                     # nothing had to be left out for it
    for item in cutouts:
        assert gl._overlap(rect(item), action_zone()) == 0
        assert gl._overlap(rect(item), caption_band(caption_y)) == 0
    assert caption_y == gl.CAPTION_CANDIDATES[0]                 # the captions keep their usual row


def test_elements_beside_the_action_are_pasted_at_the_sides():
    placed = by_source(full_frame(RACE_HUD)[0])
    track_map, boost = placed[tuple(TRACK_MAP.as_list())], placed[tuple(BOOST.as_list())]
    left_edge, _, zone_w, _ = action_zone()
    # Flush with their own side of the frame, and no wider than the strip beside the action.
    assert track_map["x"] == gl.GUTTER_MARGIN and track_map["x"] + track_map["w"] <= left_edge - gl.GUTTER_MARGIN
    assert boost["x"] + boost["w"] == gl.CANVAS_W - gl.GUTTER_MARGIN and boost["x"] >= left_edge + zone_w + gl.GUTTER_MARGIN
    # They stay in the lower half, where the game draws them.
    assert track_map["y"] > gl.CANVAS_H / 2 and boost["y"] > gl.CANVAS_H / 2
    # The shape of each is kept.
    for item in (track_map, boost):
        source = item["source"]
        assert item["w"] / item["h"] == pytest.approx(source.w / source.h, rel=0.02)


def test_pasted_elements_stay_readable():
    cutouts, _, _ = full_frame(RACE_HUD)
    whole_screen = gl.CANVAS_W / SRC_W                           # the size with the full 16:9 screen across the canvas
    for item in cutouts:
        assert item["w"] / item["source"].w >= whole_screen * 0.99
        assert item["w"] >= 200                                  # canvas pixels: a map or a bar, not a speck
    # Elements above the action are not shrunk for it.
    placed = by_source(cutouts)
    assert placed[tuple(POSITION.as_list())]["w"] >= POSITION.w
    assert placed[tuple(STANDINGS.as_list())]["w"] >= STANDINGS.w


def test_two_cutouts_in_a_row_do_not_close_into_a_band():
    placed = by_source(full_frame(RACE_HUD)[0])
    position, standings = placed[tuple(POSITION.as_list())], placed[tuple(STANDINGS.as_list())]
    assert standings["x"] - (position["x"] + position["w"]) >= gl.HUD_MIN_GAP * gl.CANVAS_W


def test_an_element_too_wide_for_the_side_moves_out_of_the_way_or_is_left_out():
    # A wide panel just under the top of the action rows: a short move up clears them.
    wide_high = Rect(20, 300, 900, 120)
    cutouts, _, _ = full_frame([wide_high])
    assert len(cutouts) == 1
    assert cutouts[0]["y"] + cutouts[0]["h"] <= action_zone()[1] and cutouts[0]["w"] >= wide_high.w * 0.99
    # Near their lower end it goes under them, below the caption row.
    wide_low = Rect(20, 740, 900, 120)
    cutouts, _, caption_y = full_frame([wide_low])
    assert len(cutouts) == 1 and cutouts[0]["y"] >= action_zone()[1] + action_zone()[3]
    assert gl._overlap(rect(cutouts[0]), caption_band(caption_y)) == 0
    # In the middle of them it cannot leave without a long jump: it is left out, not laid on the car.
    wide_middle = Rect(20, 690, 900, 120)
    assert full_frame([wide_middle])[0] == []


def test_a_cutout_never_sits_across_the_middle_of_the_action():
    # A banner the game centres under the crosshair: the crop keeps it, nothing is pasted.
    banner = Rect(700, 700, 520, 70)
    cutouts, occupied, _ = full_frame([banner])
    assert cutouts == [] and len(occupied) == 1
    # A wide one the crop loses half of sits across the action: left out.
    wide = Rect(440, 520, 1040, 90)
    assert full_frame([wide])[0] == []


def test_the_rules_hold_under_a_camera_panel_too():
    cam = Rect(1320, 60, 540, 304)
    profile = GamingProfile(width=SRC_W, height=SRC_H, is_gaming=True, reason="test", facecam=cam, hud=[TRACK_MAP, BOOST])
    layout = gl.build_gaming_layout(profile, 20.0)
    panel = layout["gaming"]["gameplay_panel"]
    zone = action_zone(panel[1], panel[3])
    assert layout["gaming"]["hud"]
    for item in layout["gaming"]["hud"]:
        assert gl._overlap(tuple(item["at"]), zone) == 0
        assert gl._overlap(tuple(item["at"]), caption_band(layout["caption_y"])) == 0
        assert item["at"][1] >= panel[1]                         # inside the gameplay panel


def test_the_layout_report_and_graph_use_the_cleared_places():
    profile = GamingProfile(width=SRC_W, height=SRC_H, is_gaming=True, reason="hud", hud=list(RACE_HUD))
    layout = gl.build_gaming_layout(profile, 30.0)
    assert [item["source"] for item in layout["gaming"]["hud"]] == [r.as_list() for r in
                                                                    (POSITION, STANDINGS, TRACK_MAP, BOOST)]
    for item in layout["gaming"]["hud"]:
        x, y, w, h = item["at"]
        assert gl._overlap((x, y, w, h), action_zone()) == 0
        assert f"overlay={x}:{y}" in layout["video_filter"] and f"scale={w}:{h}:" in layout["video_filter"]
    assert layout["caption_y"] == gl.CAPTION_CANDIDATES[0]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_the_rendered_action_is_the_picture_itself(tmp_path):
    """Pixel check: where the action is, and in the caption row, the frame with cut-outs is the frame without."""
    profile = GamingProfile(width=SRC_W, height=SRC_H, is_gaming=True, reason="hud", hud=list(RACE_HUD))
    layout = gl.build_gaming_layout(profile, 6.0)
    bare = gl.build_gaming_layout(GamingProfile(width=SRC_W, height=SRC_H, is_gaming=True, reason="hud"), 6.0)

    def frame(graph):
        # At 5 s: the cut-outs under the hook title have been pasted by then.
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={SRC_W}x{SRC_H}:rate=5:duration=6",
             "-filter_complex", graph, "-map", "[vout]", "-ss", "5", "-frames:v", "1", "-pix_fmt", "gray",
             "-f", "rawvideo", "-"],
            capture_output=True,
        )
        assert result.returncode == 0, result.stderr
        return np.frombuffer(result.stdout, np.uint8).reshape(gl.CANVAS_H, gl.CANVAS_W)

    with_cutouts, without = frame(layout["video_filter"]), frame(bare["video_filter"])
    for x, y, w, h in (action_zone(), caption_band(layout["caption_y"])):
        a = with_cutouts[int(y):int(y + h), int(x):int(x + w)]
        b = without[int(y):int(y + h), int(x):int(x + w)]
        assert np.array_equal(a, b)
    # ... and the cut-outs are in the frame: the picture differs where each was pasted.
    for item in layout["gaming"]["hud"]:
        x, y, w, h = item["at"]
        assert not np.array_equal(with_cutouts[y:y + h, x:x + w], without[y:y + h, x:x + w])


# ---------------------------------------------------------------------------
# A HUD that is on screen but faint is not a scene change
# ---------------------------------------------------------------------------

def test_faint_samples_take_the_state_of_the_clear_ones_around_them():
    clear, faint, gone = 0.8, 0.36, 0.1
    seen = gl.faint_samples_follow_clear_ones
    # Faint from the first frame (a dark road under a HUD without a backing), clear afterwards: on screen throughout.
    assert seen(np.array([faint] * 6 + [clear] * 10)).all()
    # Faint beside a real absence belongs to the absence.
    assert seen(np.array([gone] * 5 + [faint] * 3 + [gone] * 4)).tolist() == [False] * 12
    # Between an absence and a clear sample, each faint sample goes with the nearer one.
    assert seen(np.array([gone] * 5 + [faint] * 2 + [clear] * 9)).tolist() == [False] * 6 + [True] * 10
    # Halfway between a clear and a gone sample: the earlier one decides.
    assert seen(np.array([clear, faint, gone])).tolist() == [True, True, False]
    assert seen(np.array([gone, faint, clear])).tolist() == [False, False, True]
    # Never clear, never gone: nothing says the HUD is there.
    assert not seen(np.array([faint] * 8)).any()
    # Without faint samples nothing changes.
    plain = np.array([clear, gone, clear, clear, gone])
    assert seen(plain).tolist() == (plain >= gl.VALID_SAMPLE_SCORE).tolist()


def world(rng: np.random.Generator) -> np.ndarray:
    frame = np.full((H, W, 3), rng.integers(0, 160, 3), dtype=np.uint8)
    for _ in range(60):
        x, y = int(rng.integers(-60, W)), int(rng.integers(-60, H))
        w, h = int(rng.integers(30, 220)), int(rng.integers(30, 160))
        cv2.rectangle(frame, (x, y), (x + w, y + h), [int(v) for v in rng.integers(0, 160, 3)], -1)
    return frame


def draw_bare_hud(frame: np.ndarray, washed_out: bool = False) -> None:
    """A HUD without a backing: lines and digits drawn straight onto the game. ``washed_out``: over a dark road in
    motion blur most of its strokes are lost in the picture; a part of every element still shows."""
    if washed_out:
        drawn = frame.copy()
        draw_bare_hud(drawn)
        keep = (np.arange(frame.shape[0]) % 10 < 3)[:, None] & (np.arange(frame.shape[1]) % 10 < 6)[None, :]
        frame[keep] = drawn[keep]
        return
    colour = (255, 255, 255)
    for step in range(20, 111, 15):                                         # a track map, lower left
        cv2.line(frame, (16, 190 + step), (116, 190 + step), colour, 1)
        cv2.line(frame, (step, 200), (step, 320), colour, 1)
    cv2.putText(frame, "POS 2/4", (14, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.9, colour, 2)            # top left
    cv2.putText(frame, "1 2 3 4", (500, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.8, colour, 2)           # top right
    cv2.putText(frame, "BOOST 80", (480, 330), cv2.FONT_HERSHEY_SIMPLEX, 0.8, colour, 2)         # lower right


def race_clip(faint_until: int = 0, absent_until: int = 0, count: int = 60, seed: int = 21):
    rng = np.random.default_rng(seed)
    frames = []
    for i in range(count):
        frame = world(rng)
        if i >= absent_until:
            draw_bare_hud(frame, washed_out=i < faint_until)
        frames.append(frame)
    return np.stack(frames), [i / 3 for i in range(count)]


def hud_scores(frames, times):
    evidence = gl.measure_frames(frames, times)
    _, _, mask = gl.find_hud_regions(evidence, None)
    return evidence.edges[:, mask.astype(bool)].mean(axis=1)


def test_a_hud_that_is_faint_at_the_start_does_not_switch_the_layout():
    frames, times = race_clip(faint_until=7)
    scores = hud_scores(frames, times)
    # The fixture is the case: the first samples score between "gone" and "there", the rest clearly "there".
    assert ((scores[:7] >= gl.FAINT_SAMPLE_SCORE) & (scores[:7] < gl.VALID_SAMPLE_SCORE)).all()
    assert (scores[7:] >= gl.VALID_SAMPLE_SCORE).all()
    profile = gl.classify_gaming(gl.measure_frames(frames, times), [[] for _ in frames], SRC_W, SRC_H, len(frames) / 3)
    assert profile.is_gaming and profile.fallback_ranges == [] and profile.valid_fraction == 1.0
    layout = gl.build_gaming_layout(profile, len(frames) / 3)
    assert layout["gaming"]["fallback_ranges"] == [] and "enable='between" not in layout["video_filter"]


def test_a_hud_that_is_really_gone_still_gives_the_frame_back():
    frames, times = race_clip(absent_until=9)
    scores = hud_scores(frames, times)
    assert (scores[:9] < gl.FAINT_SAMPLE_SCORE).all()
    profile = gl.classify_gaming(gl.measure_frames(frames, times), [[] for _ in frames], SRC_W, SRC_H, len(frames) / 3)
    assert profile.is_gaming and len(profile.fallback_ranges) == 1
    start, end = profile.fallback_ranges[0]
    assert start == 0.0 and end == pytest.approx(9 / 3, abs=0.4)

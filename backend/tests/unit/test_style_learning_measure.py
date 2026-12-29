"""Measuring made-up clips whose cuts, pauses, borders, colours and letter sizes are known."""

import struct
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from src.style_learning import measure as measuring
from src.style_learning.measure import Frame, Measures, UnreadableClip, borders, find_pauses, measure, most_captioned
from src.style_learning.observe import observation
from tests.fixtures.style_learning import sighting

FONTS = Path(__file__).resolve().parents[2] / "fonts"


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def test_cuts_and_pauses_of_a_clip_that_moves(tmp_path):
    path = tmp_path / "clip.mp4"
    # Four shots of two seconds, the first of them a moving test picture; a tone that is quiet from 3 s to 4 s.
    shots = ["testsrc2=s=180x320:d=2", "mandelbrot=s=180x320:end_pts=60", "smptebars=s=180x320:d=2", "rgbtestsrc=s=180x320:d=2"]
    ffmpeg(*(part for shot in shots for part in ("-f", "lavfi", "-t", "2", "-i", shot)),
           "-f", "lavfi", "-i", "sine=f=300:d=8", "-filter_complex",
           "".join(f"[{n}:v]fps=24,format=yuv420p,setsar=1[v{n}];" for n in range(4)) + "[v0][v1][v2][v3]concat=n=4[v];"
           "[4:a]volume=0:enable='between(t,3,4)'[a]", "-map", "[v]", "-map", "[a]", path)
    seen = measure(path)
    assert (seen.width, seen.height) == (180, 320)
    assert seen.duration == pytest.approx(8, abs=0.2) and seen.cuts_per_minute == pytest.approx(22.5, abs=1)
    assert seen.longest_pause == pytest.approx(1.0, abs=0.1) and seen.pauses_per_minute == pytest.approx(7.5, abs=0.5)
    assert seen.frames[0].seconds == 0.8 and seen.frames[-1].seconds == 7.5


def test_a_silent_wide_clip_and_a_file_that_is_no_video(tmp_path):
    wide, broken = tmp_path / "wide.mp4", tmp_path / "broken.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:d=3", wide)
    seen = measure(wide)
    assert seen.pauses_per_minute is None and seen.cuts_per_minute == 0
    broken.write_bytes(b"not a video" * 100)
    with pytest.raises((UnreadableClip, RuntimeError)):
        measure(broken)


def test_a_file_that_is_longer_than_it_says_is_not_decoded_to_its_end(tmp_path, monkeypatch):
    path = tmp_path / "clip.mkv"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=32x32:r=1:d=400", "-f", "lavfi", "-i", "sine=r=8000:d=400", "-c:v", "mpeg4", "-c:a", "aac", path)
    data = path.read_bytes()
    at = data.index(b"\x44\x89\x88") + 3      # the duration in the header, in milliseconds
    path.write_bytes(data[:at] + struct.pack(">d", 10_000.0) + data[at + 8:])
    assert measuring.ffprobe_duration(path) == 10
    monkeypatch.setattr(measuring, "count_cuts", len)
    monkeypatch.setattr(measuring, "find_pauses", len)
    assert measuring._cuts(path) == 305 * measuring.CUT_FPS
    assert measuring._pauses(path) == 305 / measuring.SOUND_WINDOW


def test_music_that_never_stops_says_nothing_about_pauses():
    talk = [-20.0] * 40 + [-60.0] * 20 + [-20.0] * 40 + [-60.0] * 30     # the end is no pause between words
    assert find_pauses(talk) == [pytest.approx(1.0)]
    assert find_pauses([-20.0, -24.0] * 50) is None


def test_captions_on_a_blurred_border_do_not_make_it_picture():
    noise = np.random.default_rng(1).integers(0, 255, (640, 360, 3), np.uint8)
    frame = cv2.GaussianBlur(noise, (0, 0), 25)
    frame[200:440] = noise[200:440]
    frame[520:545, 60:300] = noise[520:545, 60:300]
    assert borders([frame] * 3) == (pytest.approx(200 / 640, abs=0.02), pytest.approx(200 / 640, abs=0.02))


def test_the_frames_shown_are_the_captioned_ones_from_all_over_the_clip():
    captions, sign = (0.2, 0.7, 0.8, 0.75), (0.1, 0.2, 0.3, 0.25)
    frames = [Frame(second, np.empty(0), text) for second, text in enumerate(
        [[captions], [sign], [captions], [captions], [], [captions], [captions], [captions]])]
    chosen = most_captioned(frames)
    assert all(captions in frame.text for frame in chosen) and [frame.seconds for frame in chosen] == [2, 5, 7]


def drawn(width, height):
    """A frame with capitals of 100 px (on 1080) in Anton, one word green, and a white card with a title."""
    unit = min(width, height) / 1080
    picture = Image.effect_noise((width, height), 40).convert("RGB")
    draw = ImageDraw.Draw(picture)
    font, title = (ImageFont.truetype(str(FONTS / name), round(size * unit))
                   for name, size in (("Anton-Regular.ttf", 100), ("Inter.ttf", 60)))
    x, base = width * 0.5 - font.getlength("WE TRIED IT") / 2, height * 0.72 + 43 * unit
    for word, colour in (("WE ", "#FFFFFF"), ("TRIED ", "#22E06B"), ("IT", "#FFFFFF")):
        draw.text((x, base), word, font=font, fill=colour, anchor="ls", stroke_width=round(8 * unit), stroke_fill="#000000")
        x += font.getlength(word)
    half = title.getlength("One clip is enough") / 2
    draw.rectangle([width / 2 - half - 30 * unit, height * 0.15 - 50 * unit, width / 2 + half + 30 * unit, height * 0.15 + 50 * unit],
                   fill="#FFFFFF")
    draw.text((width / 2, height * 0.15), "One clip is enough", font=title, fill="#101014", anchor="mm")
    return cv2.cvtColor(np.asarray(picture), cv2.COLOR_RGB2BGR)


@pytest.mark.parametrize("size", [(1080, 1920), (720, 1280), (1080, 1080), (1920, 1080)])
def test_the_pixels_correct_what_the_model_saw(size, tmp_path):
    width, height = size
    path = tmp_path / "frame.png"
    cv2.imwrite(str(path), drawn(width, height))
    frame = measuring.grab(path, 0, width, height)
    seen = Measures(20, width, height, 10, 5, 0.5, 0, 0, [frame])
    unit = min(width, height) / 1080

    def around(centre, wide, tall):     # a little too big, on a frame shown at half its size
        return {"shown": True, "left": round((width / 2 - wide * unit) / 2), "right": round((width / 2 + wide * unit) / 2),
                "top": round((height * centre - tall * unit) / 2), "bottom": round((height * centre + tall * unit) / 2)}

    found = observation(sighting(       # colours a shade off
        captions={**around(0.72, 260, 70), "text": "WE TRIED IT", "font": "Anton", "letters": "upper", "color": "#F0F4EE",
                  "highlight": "spoken", "highlight_color": "#30D070", "outline": "thick", "outline_color": "#000000"},
        title={**around(0.15, 300, 50), "text": "One clip is enough", "color": "#222222", "accent_color": "#222222",
               "look": "card", "card_color": "#F4F4F4"},
    ), seen, [(width // 2, height // 2)])
    captions, title = found["captions"], found["title"]
    assert captions["size"] == pytest.approx(100, rel=0.08) and title["size"] == pytest.approx(60, rel=0.12)
    assert captions["position"] == pytest.approx(0.72, abs=0.012) and title["position"] == pytest.approx(0.15, abs=0.012)
    assert captions["color"] == "#FFFFFF" and captions["highlight_color"] == "#22E06B"
    assert captions["outline"] == pytest.approx(8, abs=2)
    assert title["color"] == "#101014" and title["background"] == "#FFFFFF" and title["accent"] is None
    assert found["framing"] == ("original" if width > height else "fills")


def test_a_clip_without_captions_and_a_box_where_nothing_is(tmp_path):
    frame = Frame(0, np.zeros((1920, 1080, 3), np.uint8), [])
    seen = Measures(20, 1080, 1920, 10, None, None, 0, 0, [frame])
    assert observation(sighting(), seen, [(504, 896)])["captions"] is None
    lost = observation(sighting(captions={"shown": True, "frame": 40, "left": 400, "right": 100, "top": 9000, "bottom": 9100,
                                          "color": "white", "highlight": "key", "highlight_color": "#FFFFFF"}), seen, [(504, 896)])
    # Nonsense from the model still gives values, and a mark nobody can see is none.
    assert lost["captions"]["color"] == "#FFFFFF" and lost["captions"]["highlight"] == "none"

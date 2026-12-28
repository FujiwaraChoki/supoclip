"""Burned captions in Indic scripts, Arabic and Hebrew, checked in the pixels libass draws."""

import re
import shutil
import subprocess

import cv2
import numpy as np
import pytest

from src import font_registry
from src.font_registry import FONTS_DIR, FontAdvanceMetrics, get_system_glyph_metrics
from src.media import captions
from src.media.ffmpeg import ffmpeg_escape_filter_path, subtitles_filter_fragment

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is required")

TAMIL_KA, TAMIL_E, ARABIC_MEEM = "\u0b95", "\u0bc6", "\u0645"


def _needs_glyph(character):
    if get_system_glyph_metrics(ord(character)) is None:
        pytest.skip(f"no installed font has U+{ord(character):04X}")


def _burn(video_filter, tmp_path, size="1080x1920", at=0.0):
    png = tmp_path / "frame.png"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={size}:r=10:d={at + 0.2}",
         "-vf", video_filter, "-ss", str(at), "-frames:v", "1", str(png)],
        check=True,
    )
    return cv2.imread(str(png)).astype(int)


def _ass(tmp_path, text):
    path = tmp_path / "line.ass"
    path.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 400\nPlayResY: 200\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, "
        "BorderStyle, Outline, Shadow, Alignment, Encoding\n"
        "Style: D,TikTok Sans,90,&H00FFFFFF,&H00000000,&H00000000,1,1,0,0,5,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,0:00:01.00,D,,0,0,0,,{{\\pos(200,100)}}{text}\n",
        encoding="utf-8",
    )
    return path


@needs_ffmpeg
def test_burned_vowel_sign_moves_before_its_consonant(tmp_path):
    """Tamil writes the sign E after KA and draws it before: shaped text looks like the swapped letters unshaped."""
    _needs_glyph(TAMIL_KA)

    def unshaped(text):
        path = ffmpeg_escape_filter_path(_ass(tmp_path, text))
        return _burn(f"ass=filename={path}:shaping=simple", tmp_path, "400x200")

    swapped = unshaped(TAMIL_E + TAMIL_KA)
    misplaced = unshaped(TAMIL_KA + TAMIL_E)
    burned = _burn(subtitles_filter_fragment(_ass(tmp_path, TAMIL_KA + TAMIL_E)), tmp_path, "400x200")

    def difference(image):
        return np.abs(image - swapped).mean() / max(1e-9, swapped.mean())

    assert difference(misplaced) > 0.5
    assert difference(burned) < 0.1


def _build(tmp_path, monkeypatch, texts, **kwargs):
    monkeypatch.setattr(captions, "emoji_rendering_supported", lambda: False)
    words = [{"text": text, "start": i * 0.5, "end": i * 0.5 + 0.45} for i, text in enumerate(texts)]
    output = tmp_path / "captions.ass"
    assert captions.build_assemblyai_ass_subtitles(
        tmp_path / "missing.mp4", 0.0, 10.0, 1080, 1920, output,
        caption_template="default", caption_words=words, **kwargs,
    )
    return output


def _columns(mask):
    found = np.where(mask.any(axis=0))[0]
    return found[0], found[-1]


@needs_ffmpeg
def test_arabic_words_run_right_to_left_whichever_word_is_spoken(tmp_path, monkeypatch):
    _needs_glyph(ARABIC_MEEM)
    ass = _build(tmp_path, monkeypatch, ["مرحبا", "بكم", "جميعا."])

    boxes = []
    for index in range(3):
        image = _burn(subtitles_filter_fragment(ass, FONTS_DIR), tmp_path, at=index * 0.5 + 0.2)
        blue, _green, red = image[..., 0], image[..., 1], image[..., 2]
        spoken = _columns((red > 200) & (blue < 90))
        others = _columns((red > 200) & (blue > 200))
        boxes.append((spoken, others))

    first, second, third = boxes
    assert first[0][0] > first[1][1]                                 # the first word is on the right
    assert second[1][0] < second[0][0] and second[0][1] < second[1][1]   # the second between the others
    assert third[0][1] < third[1][0]                                 # the last, with its full stop, on the left


def test_direction_follows_most_letters_and_leaves_other_scripts_alone():
    assert captions.ass_text_direction("Hello, 50% हिन्दी தமிழ் 中文") == ""
    assert captions.ass_text_direction("مرحبا بكم") == "{\\fe-1}\u200f"
    assert captions.ass_text_direction("שלום עולם") == "{\\fe-1}\u200f"
    # A Latin name opens an Arabic line; an Arabic word sits in an English one.
    assert captions.ass_text_direction("Sam قال مرحبا بكم") == "{\\fe-1}\u200f"
    assert captions.ass_text_direction("the word مرحبا means hello") == "{\\fe-1}\u200e"


def test_titles_and_point_labels_carry_the_direction_on_every_line():
    template = captions.get_template("default")
    title = "مرحبا بكم جميعا في هذا البرنامج الجديد اليوم"
    for heavy in (False, True):
        _style, events = captions.build_hook_title_ass(title, template, 1080, 1920, 10.0, "X", 62, heavy=heavy)
        assert len(events) == 1 + heavy
        for event in events:
            text = event.split(",,", 2)[-1]
            assert all("{\\fe-1}\u200f" in line for line in text.split("\\N"))
    _style, labels = captions.build_point_label_ass(
        [{"text": title, "start": 0.0}], template, 1080, 1920, 10.0, "X", 62)
    assert "{\\fe-1}\u200f" in labels[0]


def test_letters_missing_from_the_caption_font_are_measured_in_the_font_that_draws_them(monkeypatch):
    asked = []

    def system_font(codepoint):
        asked.append(codepoint)
        return FontAdvanceMetrics(0.8, {0x0B95: 1.5, 0x0BC6: 1.0}, 0.5)

    monkeypatch.setattr(font_registry, "_match_system_font", system_font)
    monkeypatch.setattr(font_registry, "_system_fonts", {})
    measure = captions.caption_text_measurer("THEBOLDFONT", 100)

    assert measure(TAMIL_KA + TAMIL_E) == pytest.approx((1.5 + 1.0) * 0.8 * 100)
    assert measure("a" + TAMIL_KA) == pytest.approx(measure("a") + 1.5 * 0.8 * 100)
    assert asked == [0x0B95]   # one lookup finds the font for the rest of its script


def test_wide_title_letters_shrink_the_title_and_latin_titles_keep_their_size(monkeypatch):
    template = captions.get_template("default")

    def style(title):
        return captions.build_hook_title_ass(title, template, 1080, 1920, 10.0, "X", 62)[0]

    tamil, latin = " ".join([TAMIL_KA * 9] * 4), " ".join(["K" * 9] * 4)
    monkeypatch.setattr(captions, "get_system_glyph_metrics", lambda _code: None)
    plain = style(latin)
    assert style(tamil) == plain
    monkeypatch.setattr(captions, "get_system_glyph_metrics", lambda _code: FontAdvanceMetrics(0.8, {0x0B95: 1.0}, 0.5))
    assert style(latin) == plain
    assert int(style(tamil).split(",")[2]) < 0.75 * int(plain.split(",")[2])


@needs_ffmpeg
def test_wide_tamil_line_stays_inside_the_side_margins(tmp_path, monkeypatch):
    _needs_glyph(TAMIL_KA)
    ass = _build(tmp_path, monkeypatch, ["கணணணணைணண", "ணணைணணணண", "ணணணைணணண", "ணணணணணை"])
    events = [line for line in ass.read_text(encoding="utf-8").splitlines() if line.startswith("Dialogue")]
    assert not all(len(re.findall(r"\\c&", event)) == 4 for event in events)   # split over several lines

    for index in range(4):
        image = _burn(subtitles_filter_fragment(ass, FONTS_DIR), tmp_path, at=index * 0.5 + 0.2)
        left, right = _columns(image.max(axis=2) > 60)
        assert left >= 50 and right <= 1080 - 50

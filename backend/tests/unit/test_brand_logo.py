"""Logos: what an upload becomes, where it is placed and what the render draws."""

import io
import subprocess

import numpy as np
import pytest
from PIL import Image, PngImagePlugin

from src.api.routes.editor import _keep_logo
from src.brand_logo import LogoError, LogoOverlay, LogoPlacement, logo_box, normalize_logo, overlay_filters

ID = "00000000-0000-4000-8000-000000000001"
RED = (230, 60, 20)


def picture(size, color=(*RED, 255), fmt="PNG", **save) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA" if fmt != "JPEG" else "RGB", size, color[:4 if fmt != "JPEG" else 3]).save(buffer, fmt, **save)
    return buffer.getvalue()


# The same cases as frontend/src/lib/brand-logo.test.ts: the previews and the browser export must agree with the render.
@pytest.mark.parametrize("logo, placement, frame, box", [
    ((400, 200), dict(x=0.94, y=0.06, size=0.2), (1080, 1920), (812, 108, 216, 108)),
    ((200, 400), dict(x=0, y=1, size=0.5), (1920, 1080), (0, 540, 270, 540)),
    ((1024, 64), dict(x=1, y=0, size=1), (720, 1280), (0, 0, 720, 45)),
    ((300, 300), dict(x=0.5, y=0.5, size=0.05), (1080, 1080), (514, 514, 54, 54)),
])
def test_a_logo_is_placed_inside_the_frame(logo, placement, frame, box):
    assert logo_box(*logo, LogoPlacement(id=ID, **placement), *frame) == box


def test_an_upload_is_trimmed_shrunk_and_re_encoded_without_its_metadata():
    canvas = Image.new("RGBA", (3000, 3000))
    canvas.paste((*RED, 255), (500, 1000, 2500, 2000))
    info = PngImagePlugin.PngInfo()
    info.add_text("comment", "keep-me-out")
    buffer = io.BytesIO()
    canvas.save(buffer, "PNG", pnginfo=info)
    stored = normalize_logo(buffer.getvalue() + b"<script>appended</script>")
    assert (stored.width, stored.height) == (1024, 512)
    assert b"keep-me-out" not in stored.png and b"script" not in stored.png
    assert Image.open(io.BytesIO(stored.png)).getpixel((500, 250)) == (*RED, 255)


@pytest.mark.parametrize("data", [
    b"", b"not a picture", b"<svg xmlns='http://www.w3.org/2000/svg'/>", picture((10, 10), fmt="GIF"),
    picture((10, 10), (0, 0, 0, 0)), picture((7000, 6000)), b"\x89PNG" + b"0" * (5 * 1024 * 1024),
], ids=["empty", "text", "svg", "gif", "transparent", "too many pixels", "too large"])
def test_other_uploads_are_refused(data):
    with pytest.raises(LogoError):
        normalize_logo(data)


def test_the_logo_is_burned_with_its_own_colours_and_opacity(tmp_path):
    png = normalize_logo(picture((400, 200))).png
    source, output = tmp_path / "in.mp4", tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=360x640:r=10:d=0.5",
                    "-pix_fmt", "yuv420p", str(source)], check=True)
    placement = LogoPlacement(id=ID, x=1, y=0, size=0.5)
    left, top, width, height = logo_box(400, 200, placement, 360, 640)
    for opacity in (1.0, 0.5):
        logo = LogoOverlay.of(png, placement.model_copy(update={"opacity": opacity}))
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(source), "-vf",
                        overlay_filters(None, logo, 360, 640, tmp_path, source=source), "-crf", "10", str(output)], check=True)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(output), "-frames:v", "1", "-vf",
                              "scale=in_color_matrix=bt709", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             check=True, capture_output=True).stdout
        frame = np.frombuffer(raw, np.uint8).reshape(640, 360, 3).astype(int)
        inside = frame[top + 4:top + height - 4, left + 4:left + width - 4].mean(axis=(0, 1))
        assert np.abs(inside - np.array(RED) * opacity).max() < 6
        frame[top:top + height + 2, max(0, left - 2):left + width] = 0
        assert frame.max() < 12


def test_a_logo_is_drawn_over_a_finished_clip_in_place(tmp_path):
    from src.video_utils import _burn_logo

    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=360x640:r=30:d=0.5", "-f", "lavfi", "-i", "sine=d=0.5",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip)], check=True)
    logo = LogoOverlay.of(normalize_logo(picture((400, 200))).png, LogoPlacement(id=ID, x=1, y=0, size=0.5))
    assert _burn_logo(clip, logo)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    assert np.frombuffer(raw, np.uint8).reshape(640, 360, 3)[20:60, 200:340, 0].mean() > 150
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(clip)],
                             check=True, capture_output=True, text=True).stdout.split()
    assert streams == ["video", "audio"] and [path.name for path in tmp_path.iterdir()] == ["clip.mp4"]


def test_only_a_client_that_knows_logos_takes_one_out_of_a_draft():
    stored = {"logo": {"id": ID, "x": 0.5, "y": 0.5, "size": 0.2, "opacity": 1, "enabled": True}}
    assert _keep_logo({"volume": 1}, stored) == {"volume": 1, **stored}
    assert _keep_logo({"logo": None}, stored)["logo"] == {**stored["logo"], "enabled": False}
    assert _keep_logo({"volume": 1}, {}) == {"volume": 1}


@pytest.mark.parametrize("show,hide", [(0, 1), (1, -1), (1.5, 1), (1, 601), (True, 1)])
def test_logo_timing_requires_positive_whole_seconds(show, hide):
    from src.brand_logo import parse_placement

    with pytest.raises(LogoError, match="logo.timing"):
        parse_placement({"id": ID, "timing": {"show_seconds": show, "hide_seconds": hide}})


@pytest.mark.parametrize("dynamic", [False, True])
def test_logo_intervals_repeat_at_exact_frame_boundaries(tmp_path, dynamic):
    source = tmp_path / "black.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=100x100:r=10:d=7",
                    "-pix_fmt", "yuv420p", str(source)], check=True)
    placement = LogoPlacement(id=ID, x=0, y=0, size=0.5, timing={"show_seconds": 1, "hide_seconds": 2})
    logo = LogoOverlay.of(picture((50, 50)), placement)
    graph = overlay_filters(None, logo, 100, 100, tmp_path, source=None if dynamic else source)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-vf", graph,
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 100, 100, 3)
    assert (frames[:, 25, 25, 0] > 150).tolist() == [i % 30 < 10 for i in range(70)]

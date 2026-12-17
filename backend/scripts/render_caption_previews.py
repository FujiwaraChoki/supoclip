"""Rebuild the classic picker GIFs. Run from backend with python -m scripts.render_caption_previews."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from src.caption_templates import CAPTION_TEMPLATES
from src.media.captions import build_assemblyai_ass_subtitles

BACKEND = Path(__file__).resolve().parents[1]
OUTPUT = BACKEND.parent / "frontend" / "public" / "caption-previews"
SAMPLE = "The quick brown fox jumps over the lazy dog."
STEP = 0.44


def render(template_id: str, directory: Path) -> None:
    template = CAPTION_TEMPLATES[template_id]
    words = [
        {"text": word, "start": i * STEP, "end": (i + 1) * STEP}
        for i, word in enumerate(SAMPLE.split())
    ]
    duration = len(words) * STEP
    # Keep the small word legible on Hormozi's green outline, as in the picker.
    if template.get("word_box"):
        template = {**template, "highlight_color": "#FFFFFF"}
    # Every card uses the same three-word beats, enlarged for the small picker.
    build_assemblyai_ass_subtitles(
        directory / "sample.mp4", 0, duration, 1080, 810, directory / "sample.ass",
        caption_words=words, template_override={**template, "max_words_per_line": 3, "emoji": False},
        font_px_override=max(160, template["font_size"] * 5), center_y_override=405,
        wrap_lines=True, emphasis_indices=[],
    )
    # Downsample after libass renders. A single palette keeps the plain background
    # unchanged across frames, so GIF can store just the moving parts.
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
        f"color=c=0x18181B:s=1080x810:r=25:d={duration},format=rgb24",
        "-filter_complex",
        f"ass=sample.ass:fontsdir={BACKEND / 'fonts'},scale=288:216:flags=lanczos,split[a][b];"
        "[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=none",
        "-loop", "0", str(OUTPUT / f"{template_id}.gif"),
    ], cwd=directory, check=True)
    # Reduced motion uses only this frame, with "quick" highlighted.
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-i", str(OUTPUT / f"{template_id}.gif"),
        "-ss", "0.6", "-frames:v", "1", "-lossless", "1", str(OUTPUT / f"{template_id}.webp"),
    ], check=True)


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True)
    with TemporaryDirectory() as temp:
        for name in CAPTION_TEMPLATES:
            render(name, Path(temp))

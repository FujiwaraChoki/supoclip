"""16:9 renders with ffmpeg: one input per kept range, joined, optionally subtitled."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Literal, Optional, Sequence

from .timeline import Segment

logger = logging.getLogger(__name__)

Fit = Literal["blur", "pad", "crop"]
# A source within this of 16:9 is scaled as is.
ASPECT_TOLERANCE = 0.02
JOIN_FADE_SECONDS = 0.04


def output_size(source_width: int, source_height: int, resolution: int, fit: Fit = "blur") -> tuple[int, int]:
    """16:9 frame at the requested height, as tall as it can be without enlarging the picture.

    Fitting (blur/pad) scales the source by min(W/sw, H/sh), cropping by the max; either stays at
    or below 1 up to the height computed here.
    """
    if source_width and source_height:
        widest = source_width * 9 / 16
        limit = min(source_height, widest) if fit == "crop" else max(source_height, widest)
    else:
        limit = resolution
    height = min(resolution, max(int(limit), 360))
    height -= height % 2
    width = round(height * 16 / 9)
    width -= width % 2
    return width, height


def frame_filter(source_width: int, source_height: int, width: int, height: int, fit: Fit, tag: str = "0") -> str:
    """Filter chain from one input's video to a width x height 16:9 frame.

    ``tag`` keeps the blur fill's internal labels unique when several inputs share a graph.
    """
    aspect = source_width / source_height if source_height else 16 / 9
    base = "setsar=1"
    if abs(aspect - 16 / 9) <= ASPECT_TOLERANCE * 16 / 9:
        return f"scale={width}:{height}:flags=lanczos,{base}"
    if fit == "crop":
        return (
            f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height},{base}"
        )
    if fit == "pad":
        return (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,{base}"
        )
    # Blur: the same picture, enlarged and blurred, fills the bars.
    return (
        f"split=2[bgsrc{tag}][fgsrc{tag}];"
        f"[bgsrc{tag}]scale={width // 4}:{height // 4}:force_original_aspect_ratio=increase,"
        f"crop={width // 4}:{height // 4},boxblur=10:2,scale={width}:{height},setsar=1[bg{tag}];"
        f"[fgsrc{tag}]scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[fg{tag}];"
        f"[bg{tag}][fg{tag}]overlay=(W-w)/2:(H-h)/2,{base}"
    )


CARD_FADE_SECONDS = 0.3
CARD_WRAP_CHARS = 32
INTRO_WRAP_CHARS = 42


def wrap_card_text(text: str, limit: int = CARD_WRAP_CHARS) -> str:
    """At most two balanced lines; titles are short, so a third is never needed in practice."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    words = text.split()
    best, best_score = 1, None
    for split in range(1, len(words)):
        top, bottom = " ".join(words[:split]), " ".join(words[split:])
        score = max(len(top), len(bottom))
        if best_score is None or score < best_score:
            best, best_score = split, score
    return " ".join(words[:best]) + "\n" + " ".join(words[best:])


def card_filter(
    duration: float, height: int, text_files: Optional[Sequence[Path]], font: Optional[Path], intro: bool = False
) -> str:
    """The footage behind a card: blurred and darkened, the title centred, fading in and out. The opening card
    carries a sentence, so its type is a little smaller."""
    fade_out = max(0.0, duration - CARD_FADE_SECONDS)
    parts = [
        f"gblur=sigma={max(8, height // 40)}",
        "eq=brightness=-0.12:saturation=0.6",
        "drawbox=x=0:y=0:w=iw:h=ih:color=black@0.45:t=fill",
    ]
    lines = list(text_files or [])
    if lines:
        size = max(24, round(height / (17 if intro else 13)))
        step = round(size * 1.3)
        top = f"(h-{step * len(lines)})/2"
        for index, line in enumerate(lines):
            # One drawtext per line, each centred on its own.
            option = (
                f"drawtext=textfile={_escape_filter_path(line)}:expansion=none:fontcolor=white:fontsize={size}"
                f":borderw={max(2, size // 28)}:bordercolor=black@0.35"
                f":x=(w-text_w)/2:y={top}+{index * step}+({step}-text_h)/2"
            )
            if font is not None:
                option += f":fontfile={_escape_filter_path(font)}"
            parts.append(option)
    parts += [f"fade=t=in:st=0:d={CARD_FADE_SECONDS}", f"fade=t=out:st={fade_out:.3f}:d={CARD_FADE_SECONDS}"]
    return ",".join(parts)


def write_card_files(segments: Sequence[Segment], folder: Path, stem: str) -> dict[int, list[Path]]:
    """One small text file per line of each card (drawtext reads text from files: no escaping to get wrong)."""
    files: dict[int, list[Path]] = {}
    for index, segment in enumerate(segments):
        if segment.card is not None:
            limit = INTRO_WRAP_CHARS if segment.chapter_unit is None else CARD_WRAP_CHARS
            paths = []
            for number, line in enumerate(wrap_card_text(segment.card, limit).split("\n")):
                path = folder / f".{stem}_card{index}_{number}.txt"
                path.write_text(line, encoding="utf-8")
                paths.append(path)
            files[index] = paths
    return files


def _escape_filter_path(path: Path) -> str:
    from src.media.ffmpeg import ffmpeg_escape_filter_path

    return ffmpeg_escape_filter_path(path)


def build_command(
    source: Path,
    segments: Sequence[Segment],
    output: Path,
    *,
    source_size: tuple[int, int],
    size: tuple[int, int],
    fit: Fit,
    has_audio: bool,
    subtitles: Optional[Path] = None,
    fonts_dir: Optional[Path] = None,
    crf: int = 20,
    preset: str = "medium",
    card_files: Optional[dict[int, list[Path]]] = None,
    card_font: Optional[Path] = None,
) -> list[str]:
    """``card_files`` maps the index of each title-card segment to a text file with its title."""
    width, height = size
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    inputs = 0
    chains: list[str] = []
    joined: list[str] = []
    stitched = len(segments) > 1
    for index, segment in enumerate(segments):
        command += ["-ss", f"{segment.start:.3f}", "-t", f"{segment.duration:.3f}", "-i", str(source)]
        video_in = inputs
        inputs += 1
        frame = frame_filter(source_size[0], source_size[1], width, height, fit, tag=str(index))
        if segment.card is not None:
            frame += "," + card_filter(
                segment.duration, height, (card_files or {}).get(index), card_font, intro=segment.chapter_unit is None
            )
        chains.append(f"[{video_in}:v:0]{frame},format=yuv420p[v{index}]")
        joined.append(f"[v{index}]")
        if has_audio:
            audio = "aresample=48000:async=1,aformat=sample_rates=48000:channel_layouts=stereo"
            if segment.card is not None:
                # Silence under the card.
                command += ["-f", "lavfi", "-t", f"{segment.duration:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
                audio_in = inputs
                inputs += 1
            else:
                audio_in = video_in
            if stitched:
                fade_out = max(0.0, segment.duration - JOIN_FADE_SECONDS)
                audio += f",afade=t=in:d={JOIN_FADE_SECONDS},afade=t=out:st={fade_out:.3f}:d={JOIN_FADE_SECONDS}"
            chains.append(f"[{audio_in}:a:0]{audio}[a{index}]")
            joined.append(f"[a{index}]")

    count = len(segments)
    audio_flag = 1 if has_audio else 0
    if count > 1:
        outs = "[vj][aj]" if has_audio else "[vj]"
        chains.append(f"{''.join(joined)}concat=n={count}:v=1:a={audio_flag}{outs}")
        video_label, audio_label = "[vj]", "[aj]"
    else:
        video_label, audio_label = "[v0]", "[a0]"

    if subtitles is not None:
        option = f"subtitles=filename={_escape_filter_path(subtitles)}"
        if fonts_dir is not None:
            option += f":fontsdir={_escape_filter_path(fonts_dir)}"
        chains.append(f"{video_label}{option}[vs]")
        video_label = "[vs]"

    command += ["-filter_complex", ";".join(chains), "-map", video_label]
    if has_audio:
        command += ["-map", audio_label]
    command += [
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", "-profile:v", "high",
    ]
    if has_audio:
        command += ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    command += ["-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", str(output)]
    return command


def render_cut(source: Path, segments: Sequence[Segment], output: Path, **kwargs) -> None:
    command = build_command(source, segments, output, **kwargs)
    duration = sum(segment.duration for segment in segments)
    timeout = int(max(1800, duration * 8))
    logger.debug("ffmpeg: %s", " ".join(command))
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0 or not output.exists():
        raise RuntimeError(f"ffmpeg failed for {output.name}:\n{result.stderr[-3000:]}")


def render_thumbnail(
    source: Path,
    at: float,
    output: Path,
    *,
    source_size: tuple[int, int],
    window: tuple[float, float],
    fit: Fit,
) -> None:
    """Best-looking frame from a few seconds around ``at`` (ffmpeg's thumbnail filter), 1280x720."""
    start = max(window[0], at - 3.0)
    end = min(window[1], start + 6.0)
    frame = frame_filter(source_size[0], source_size[1], 1280, 720, fit)
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{start:.3f}", "-t", f"{max(0.5, end - start):.3f}", "-i", str(source),
        "-filter_complex", f"[0:v:0]thumbnail=90,{frame},format=yuvj420p[t]", "-map", "[t]",
        "-frames:v", "1", "-q:v", "2", str(output),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if result.returncode != 0 or not output.exists():
        raise RuntimeError(f"thumbnail failed:\n{result.stderr[-2000:]}")

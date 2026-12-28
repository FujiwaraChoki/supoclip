"""Show logos on clips: checking an upload, where a logo sits, and burning it into a render.

A placement is ``{id, x, y, size, opacity, enabled}`` with optional ``timing``. ``size`` is the logo's longest side as a
fraction of the frame's short side, and ``x``/``y`` say where it sits in the space it leaves free
(0 = left/top edge, 1 = right/bottom edge), so it never leaves the frame at any size or aspect.
``frontend/src/lib/brand-logo.ts`` has the same maths for the previews and the browser export.

The logo is always drawn last and only onto finished frames: never into ``clean.mp4`` or
``layout.mp4``, which edits and re-renders start from.
"""

from __future__ import annotations

import hashlib
import io
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_LOGO_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_LOGO_PIXELS = 40_000_000
# Longest side kept. A logo as wide as a 1080p clip is still drawn at about its own size.
STORED_LOGO_SIDE = 1024
LOGO_FORMATS = ("PNG", "JPEG", "WEBP")
MIN_LOGO_SIZE, MAX_LOGO_SIZE = 0.05, 1.0


class LogoError(ValueError):
    """An upload or placement that can't be used. The message is shown to the user."""


class LogoTiming(BaseModel):
    """A repeating cycle in whole seconds, starting visible at the beginning of each clip."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    show_seconds: int = Field(ge=1, le=600)
    hide_seconds: int = Field(ge=1, le=600)


class LogoPlacement(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)

    id: str = Field(min_length=1, max_length=36, pattern=r"^[0-9a-fA-F-]+$")
    x: float = Field(default=0.94, ge=0, le=1)
    y: float = Field(default=0.06, ge=0, le=1)
    size: float = Field(default=0.2, ge=MIN_LOGO_SIZE, le=MAX_LOGO_SIZE)
    opacity: float = Field(default=1.0, ge=0.1, le=1)
    enabled: bool = True
    timing: Optional[LogoTiming] = Field(default=None, exclude_if=lambda value: value is None)


# Stored on a clip whose logo was taken off, so it no longer follows the project's.
LOGO_OFF: dict[str, Any] = {"enabled": False}


def parse_placement(raw: Any) -> Optional[LogoPlacement]:
    """A placement from a request body. None, false and ``{"enabled": false}`` mean no logo."""
    if raw is None or raw is False or raw == LOGO_OFF:
        return None
    if not isinstance(raw, dict):
        raise LogoError("logo must be an object with the id of an uploaded logo, or null for none")
    try:
        return LogoPlacement.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"]) or "logo"
        raise LogoError(f"logo.{field}: {first['msg']}") from None


def stored_placement(raw: Any) -> Optional[LogoPlacement]:
    """The logo a stored value puts on a clip: None when unset, switched off or unreadable."""
    try:
        placement = parse_placement(raw)
    except LogoError:
        return None
    return placement if placement is not None and placement.enabled else None


def clip_placement(task_logo: Any, clip_logo: Any) -> Optional[LogoPlacement]:
    """A clip's own logo state, or the project's when the clip has none."""
    return stored_placement(clip_logo if clip_logo is not None else task_logo)


@dataclass(frozen=True)
class StoredLogo:
    png: bytes
    width: int
    height: int
    sha256: str


def normalize_logo(data: bytes) -> StoredLogo:
    """Decode an uploaded picture and re-encode it as a clean sRGB PNG with alpha.

    What was uploaded is never stored or served: re-encoding drops metadata and anything
    appended to the file, and the format is what the decoder saw, not what the name says.
    """
    from PIL import Image, ImageOps

    if not data:
        raise LogoError("The logo file is empty.")
    if len(data) > MAX_LOGO_UPLOAD_BYTES:
        raise LogoError("Logos can be up to 5 MB.")
    try:
        image = Image.open(io.BytesIO(data), formats=LOGO_FORMATS)
        # Checked from the header, before any pixels are decoded.
        if image.width * image.height > MAX_LOGO_PIXELS:
            raise LogoError("That picture is too large. Use a logo under 40 megapixels.")
        image.load()
        image = _to_srgb(ImageOps.exif_transpose(image)).convert("RGBA")
    except LogoError:
        raise
    except Exception:  # noqa: BLE001 - any decoder failure means the file isn't a usable picture
        raise LogoError("Use a PNG, JPEG or WebP picture. A PNG with a transparent background works best.") from None

    # Empty margins would push the logo away from the corner it is placed in.
    visible = image.getchannel("A").point(lambda alpha: 255 if alpha > 4 else 0).getbbox()
    if visible is None:
        raise LogoError("That logo is completely transparent.")
    image = image.crop(visible)
    longest = max(image.size)
    if longest > STORED_LOGO_SIDE:
        scale = STORED_LOGO_SIDE / longest
        image = _resize(image, max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    buffer = io.BytesIO()
    # A new image, so no text chunks or profiles of the original come along.
    clean = Image.new("RGBA", image.size)
    clean.paste(image)
    clean.save(buffer, "PNG", optimize=True)
    png = buffer.getvalue()
    return StoredLogo(png, clean.width, clean.height, hashlib.sha256(png).hexdigest())


def _to_srgb(image):
    """Colours as the file means them: print logos are often CMYK or carry their own profile."""
    profile = image.info.get("icc_profile")
    if not profile:
        return image
    from PIL import ImageCms

    try:
        if image.mode not in ("RGB", "RGBA", "CMYK", "L"):
            image = image.convert("RGBA")
        alpha = image.getchannel("A") if image.mode == "RGBA" else None
        base = image.convert("RGB") if alpha is not None else image
        result = ImageCms.profileToProfile(
            base, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB"), outputMode="RGB",
        )
        if alpha is not None:
            result.putalpha(alpha)
        return result
    except (ImageCms.PyCMSError, OSError, ValueError):
        return image


def _resize(image, width: int, height: int):
    """Resize on premultiplied colour, so transparent pixels never tint the edges."""
    from PIL import Image

    return image.convert("RGBa").resize((width, height), Image.Resampling.LANCZOS).convert("RGBA")


def logo_box(logo_width: int, logo_height: int, placement: "LogoPlacement | LogoOverlay",
             frame_width: int, frame_height: int) -> tuple[int, int, int, int]:
    """``(left, top, width, height)`` in frame pixels. Left and top are even, as 4:2:0 video needs."""
    scale = placement.size * min(frame_width, frame_height) / max(logo_width, logo_height)
    width = min(frame_width, max(2, round(logo_width * scale)))
    height = min(frame_height, max(2, round(logo_height * scale)))
    left = int((frame_width - width) * placement.x / 2 + 0.5) * 2
    top = int((frame_height - height) * placement.y / 2 + 0.5) * 2
    return min(left, frame_width - width), min(top, frame_height - height), width, height


@dataclass(frozen=True)
class LogoOverlay:
    """A logo ready to burn: its pixels travel with the render job, so no shared disk is needed."""

    png: bytes
    x: float
    y: float
    size: float
    opacity: float = 1.0
    timing: Optional[LogoTiming] = None

    @classmethod
    def of(cls, png: bytes, placement: LogoPlacement) -> "LogoOverlay":
        return cls(png, placement.x, placement.y, placement.size, placement.opacity, placement.timing)


def _names_no_matrix(video: Path) -> bool:
    """Does this video leave out its colour matrix? HD players then read it as BT.709."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_space",
         "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, timeout=60,
    )
    return result.returncode == 0 and result.stdout.strip().strip(",") in ("", "unknown", "unspecified")


def logo_filter(logo: LogoOverlay, frame_width: int, frame_height: int, scratch: Path, *,
                source: Optional[Path] = None) -> str:
    """An ffmpeg filter that draws ``logo`` over frames of this size.

    It goes at the end of a chain, in ``-vf`` or ``-filter_complex``, like the subtitle filter. The
    logo is scaled here to the exact pixels it covers and written to ``scratch``; ffmpeg only
    composites it. ``source`` is the video ffmpeg reads the frames from; without one they are still
    RGB (the dynamic-edits chain).
    """
    from PIL import Image

    from .media.ffmpeg import ffmpeg_escape_filter_path

    image = Image.open(io.BytesIO(logo.png), formats=("PNG",)).convert("RGBA")
    left, top, width, height = logo_box(image.width, image.height, logo, frame_width, frame_height)
    image = _resize(image, width, height)
    if logo.opacity < 1:
        image.putalpha(image.getchannel("A").point(lambda alpha: round(alpha * logo.opacity)))
    name = hashlib.sha256(repr((logo, frame_width, frame_height)).encode()).hexdigest()[:16]
    path = Path(scratch) / f"logo-{name}.png"
    image.save(path, "PNG")
    mark = f"movie=filename={ffmpeg_escape_filter_path(path)},format=rgba"
    # Both paths receive the final clip timeline, after cuts and speed changes.
    gate = ""
    if logo.timing:
        visible = logo.timing.show_seconds
        period = visible + logo.timing.hide_seconds
        gate = f":enable='lt(mod(t+0.000001,{period}),{visible})'"
    if source is None:
        return (f"null[lgo_base];{mark}[lgo_mark];[lgo_base][lgo_mark]overlay={left}:{top}:format=gbrp{gate}")
    # ffmpeg converts the logo to the video's own colour matrix. A video that names none would get BT.601 and
    # shifted brand colours, so it counts as BT.709 while the logo is drawn, and stays unnamed afterwards.
    unnamed = _names_no_matrix(source)
    named, restored = (",setparams=colorspace=bt709", ",setparams=colorspace=unknown") if unnamed else ("", "")
    return (f"format=yuv420p{named}[lgo_base];"
            f"{mark},scale=out_color_matrix=bt709:out_range=tv,format=yuva420p[lgo_mark];"
            f"[lgo_base][lgo_mark]overlay={left}:{top}:format=yuv420{gate}{restored}")


def overlay_filters(subtitles: Optional[str], logo: Optional[LogoOverlay], frame_width: int, frame_height: int,
                    scratch: Path, *, source: Optional[Path] = None) -> Optional[str]:
    """What is burned onto a finished picture: the subtitles, then the logo on top. None for neither."""
    if logo is None:
        return subtitles
    drawn = logo_filter(logo, frame_width, frame_height, scratch, source=source)
    return f"{subtitles},{drawn}" if subtitles else drawn

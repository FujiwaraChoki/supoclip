"""What is known about the original video, for the credit in each description.

From YouTube: title, channel, publish date, the start of its description, and its license (YouTube offers
"Standard YouTube License" or "Creative Commons Attribution"). The model reads these, plus the transcript, to
write the credit line ("Palestra "X", de Fulano, no Evento 2015 do Canal." / "Entrevista de Fulano ao Podcast
X."). Everything here is best effort: a lookup that fails leaves the field empty and the line out.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)

CC_BY_PT = "Creative Commons Atribuição (CC BY)"
DESCRIPTION_CHARS = 1500


@dataclass
class SourceInfo:
    url: Optional[str] = None
    title: Optional[str] = None
    channel: Optional[str] = None
    upload_date: Optional[str] = None  # YYYYMMDD
    description: str = ""
    license: Optional[str] = None  # as YouTube words it
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def is_cc_by(self) -> bool:
        return is_cc_by(self.license)

    def year(self) -> Optional[str]:
        return self.upload_date[:4] if self.upload_date and len(self.upload_date) >= 4 else None

    def prompt_block(self) -> str:
        """The facts the model may use for the credit line."""
        lines = []
        if self.title:
            lines.append(f"Original title: {self.title}")
        if self.channel:
            lines.append(f"Channel: {self.channel}")
        if self.upload_date:
            d = self.upload_date
            lines.append(f"Published: {d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else f"Published: {d}")
        if self.description.strip():
            text = self.description.strip()
            text = text[:DESCRIPTION_CHARS] + ("…" if len(text) > DESCRIPTION_CHARS else "")
            lines.append(f"Original description (start):\n{text}")
        return "Original video details:\n" + "\n".join(lines) if lines else ""


def is_cc_by(license_text: Optional[str]) -> bool:
    text = (license_text or "").lower()
    return "creative commons" in text or "cc by" in text or text.strip() == "creativecommon"


def license_label(license_text: Optional[str]) -> Optional[str]:
    """The license line for the description: only Creative Commons is worth stating."""
    if not license_text:
        return None
    if is_cc_by(license_text):
        return CC_BY_PT
    return None


def _license(url: str) -> Optional[str]:
    import yt_dlp

    from src.youtube_utils import _build_info_options

    options = _build_info_options()
    options["socket_timeout"] = 20
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
    return (info or {}).get("license")


def fetch(url: Optional[str]) -> SourceInfo:
    """Details of a YouTube video. Other links (and files) get an empty SourceInfo with just the link."""
    info = SourceInfo(url=url)
    if not url:
        return info
    try:
        from src.youtube_utils import get_youtube_video_info, validate_youtube_url

        if not validate_youtube_url(url):
            return info
        data = get_youtube_video_info(url) or {}
        info.title = data.get("title")
        info.channel = data.get("uploader")
        info.upload_date = data.get("upload_date")
        info.description = data.get("description") or ""
    except Exception as error:  # noqa: BLE001 - the credit is a nicety; the cut goes on without it
        logger.info("   couldn't read the original video's details: %s", str(error).splitlines()[0] if str(error) else error)
        return info
    try:
        info.license = _license(url)
    except Exception as error:  # noqa: BLE001
        logger.info("   couldn't read the original video's license: %s", str(error).splitlines()[0] if str(error) else error)
    return info

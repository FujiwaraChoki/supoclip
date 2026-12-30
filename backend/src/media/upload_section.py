"""One part of an uploaded video, read straight from the bucket.

A render worker on another machine has no copy of an upload. Fetching a whole
12-hour file to clip one hour of it, once per part, would move and store the
file a dozen times over. ffmpeg reads the object through a signed URL with
ranged requests instead: the container's index, then only the packets of the
part. Nothing is encoded, so the section starts on the keyframe before the part.

The section carries a ``.timeline.json`` that maps it back to the whole video,
like a YouTube or Twitch section, and every render already reads that.
``fetch_upload_section`` returns None when the whole file should be used: it is
on this machine's disk, storage is local, or the section could not be cut.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Optional

from ..config import get_config
from ..media_storage import STORAGE_ERRORS, MediaStorage
from ..utils.async_helpers import run_in_thread
from ..youtube_source import (
    COVERAGE_TOLERANCE_SECONDS,
    TimeMap,
    TimeSpan,
    save_time_map,
)

logger = logging.getLogger(__name__)

# Footage kept on both sides, for a clip that opens or closes on the part's own edge.
PADDING_SECONDS = 10.0
# Past this the whole file is downloaded instead, as before.
FETCH_TIMEOUT_SECONDS = 1800
PROBE_TIMEOUT_SECONDS = 120
URL_LIFETIME_SECONDS = 6 * 60 * 60
# A part that is most of the video saves nothing.
MAX_SHARE = 0.75
# What a part is written to, by the upload's own container. Only containers with an index seek to an exact
# frame (an MPEG-TS lands a few frames off), so any other upload is downloaded whole.
_SECTION_SUFFIXES = {".mp4": ".mp4", ".mov": ".mov", ".m4v": ".mp4", ".mkv": ".mkv", ".webm": ".mkv"}
# An uploaded playlist must not send ffmpeg to files on this machine.
_INPUT = [
    "-protocol_whitelist", "http,https,tls,tcp",
    "-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "10",
    "-rw_timeout", "60000000",
]


class SectionUnavailable(Exception):
    """The part can't be cut out of the stored file. Never carries the signed URL."""


def _run(command: list[str], deadline: float) -> str:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=max(1.0, deadline - time.monotonic()),
        )
    except subprocess.TimeoutExpired:
        raise SectionUnavailable(f"{command[0]} timed out") from None
    if result.returncode != 0:
        # stderr names the signed URL, so it is not repeated.
        raise SectionUnavailable(f"{command[0]} exited with {result.returncode}")
    return result.stdout


def _first_frame_at(url: str, seek: float, deadline: float) -> float:
    """Source time of the first video packet a stream copy from ``seek`` starts with."""
    output = _run([
        "ffmpeg", "-nostdin", "-v", "error", "-copyts", "-start_at_zero", *_INPUT,
        "-ss", f"{seek:.3f}", "-i", url,
        "-map", "0:v:0", "-c", "copy", "-frames:v", "1", "-f", "framecrc", "-",
    ], min(deadline, time.monotonic() + PROBE_TIMEOUT_SECONDS))
    base = None
    for line in output.splitlines():
        if line.startswith("#tb 0:"):
            numerator, denominator = line.split(":", 1)[1].strip().split("/")
            base = int(numerator) / int(denominator)
        elif line and not line.startswith("#") and base is not None:
            return int(line.split(",")[2]) * base
    raise SectionUnavailable("no video packet at the start of the part")


def _local_times(path: Path, deadline: float) -> tuple[float, float, float]:
    """``(container start, first video packet, length)`` of the cut file."""
    payload = json.loads(_run([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
        "-show_entries", "packet=pts_time:format=start_time,duration", "-of", "json", str(path),
    ], deadline))
    try:
        start = float(payload["format"].get("start_time") or 0.0)
        return start, float(payload["packets"][0]["pts_time"]), float(payload["format"]["duration"])
    except (KeyError, IndexError, TypeError, ValueError):
        raise SectionUnavailable("the cut file can't be read") from None


def cut_section(
    url: str, start: float, end: float, dest: Path, *, source_duration: Optional[float] = None,
) -> Path:
    """Copy ``start``-``end`` of the video at ``url`` into ``dest`` and save its timeline.

    Raises ``SectionUnavailable`` unless the file holds the whole part.
    """
    deadline = time.monotonic() + FETCH_TIMEOUT_SECONDS
    seek = max(0.0, float(start) - PADDING_SECONDS)
    until = float(end) + PADDING_SECONDS
    if source_duration:
        until = min(until, float(source_duration))
    first_frame = _first_frame_at(url, seek, deadline)
    _run([
        "ffmpeg", "-y", "-nostdin", "-v", "error", *_INPUT,
        "-ss", f"{seek:.3f}", "-i", url, "-t", f"{until - seek:.3f}",
        "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-c", "copy",
        "-avoid_negative_ts", "make_zero", str(dest),
    ], deadline)
    local_start, local_frame, length = _local_times(dest, deadline)
    # Players and ffmpeg count a file's time from its container start.
    opens_at = first_frame - (local_frame - local_start)
    closes_at = opens_at + length
    if source_duration:
        closes_at = min(closes_at, float(source_duration))
    if opens_at > float(start) + COVERAGE_TOLERANCE_SECONDS or closes_at < float(end) - 1.0:
        raise SectionUnavailable(f"the cut file holds {opens_at:.2f}-{closes_at:.2f}s")
    save_time_map(dest, TimeMap((TimeSpan(opens_at, closes_at, 0.0),), source_duration=source_duration))
    return dest


async def _object_reference(url: str) -> Optional[str]:
    """The upload's object in the bucket, or None when this machine should read the file itself."""
    storage = MediaStorage()
    if not storage.enabled or not isinstance(url, str) or not url.startswith("upload://"):
        return None
    if url.startswith("upload://s3/"):
        return storage.source_reference(url)
    from ..database import AsyncSessionLocal
    from ..repositories.upload_repository import get_stored_upload
    from .upload_ingest import local_upload_path, read_upload_reference

    path = local_upload_path(url)
    if path.is_file():
        return None
    reference = read_upload_reference(path)
    if reference:
        return reference
    async with AsyncSessionLocal() as db:
        row = await get_stored_upload(db, url)
    return row.storage_reference if row is not None else None


async def fetch_upload_section(
    url: str, start: float, end: float, directory: Path, *, source_duration: Optional[float],
) -> Optional[Path]:
    """``start``-``end`` of an upload as a file in ``directory``, or None to use the whole file."""
    if not source_duration or end <= start or end - start > MAX_SHARE * source_duration:
        return None
    dest: Optional[Path] = None
    try:
        reference = await _object_reference(url)
        if reference is None:
            return None
        suffix = _SECTION_SUFFIXES.get(Path(reference).suffix.lower())
        if suffix is None:
            return None
        directory.mkdir(parents=True, exist_ok=True)
        dest = directory / f"section{suffix}"
        signed = await run_in_thread(
            MediaStorage().signed_url, reference, "source.mp4", expires_in=URL_LIFETIME_SECONDS,
        )
        started = time.monotonic()
        await run_in_thread(cut_section, signed, start, end, dest, source_duration=source_duration)
        logger.info(
            "upload_section_fetched start=%.0f end=%.0f bytes=%d seconds=%.1f",
            start, end, dest.stat().st_size, time.monotonic() - started,
        )
        return dest
    except (SectionUnavailable, ValueError, OSError, *STORAGE_ERRORS) as exc:
        reason = str(exc) if isinstance(exc, SectionUnavailable) else type(exc).__name__
        logger.warning("Could not cut a part out of the stored upload (%s); using the whole file", reason)
        if dest is not None:
            dest.unlink(missing_ok=True)
        return None


async def section_for_edit(url: str, ranges: list, metadata: Optional[dict]) -> Optional[Path]:
    """The footage of ``ranges`` for editing a clip of a picked part, in a directory of its own.

    None for a clip of a whole video, and whenever the whole file should be used.
    ``release_part_link`` removes the directory.
    """
    from ..source_range import EDIT_LINK_PREFIX, SourceRange

    source_range = SourceRange.from_metadata(metadata)
    if source_range is None or not ranges:
        return None
    directory = Path(get_config().temp_dir) / "source-ranges" / f"{EDIT_LINK_PREFIX}{uuid.uuid4().hex[:12]}"
    section: Optional[Path] = None
    try:
        section = await fetch_upload_section(
            url, min(float(start) for start, _end in ranges), max(float(end) for _start, end in ranges),
            directory, source_duration=source_range.source_duration,
        )
        return section
    finally:
        if section is None:
            shutil.rmtree(directory, ignore_errors=True)


__all__ = ["SectionUnavailable", "cut_section", "fetch_upload_section", "section_for_edit"]

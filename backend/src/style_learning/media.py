"""A learning run's clips: checked, given a poster and stored.

The files come from anybody. Their name is only ever shown, never used as a path. ffmpeg opens them with a short list
of containers, so a playlist or a script that calls itself a video can't make it read other files or addresses.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional
from uuid import uuid4
from weakref import WeakValueDictionary

import cv2
import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from ..config import get_config
from ..media.ffmpeg import parse_ffprobe_video_size
from ..media.upload_ingest import UploadRejected, publish_spooled_upload
from ..media_storage import MediaStorage, media_work, owner_key
from ..repositories.style_learning_repository import DuplicateClip, RunFull, StyleLearningRepository
from ..utils.async_helpers import run_in_thread
from .contracts import (
    MAX_CLIP_BYTES, MAX_CLIP_SECONDS, MAX_POSTER_BYTES, MIN_CLIP_SECONDS, UPLOADS_AT_ONCE,
)

FOLDER = "learning"
# ffmpeg's name of each container we take, and the ending the file is stored under. A .mov is stored as .mp4: it is
# the same container, and browsers play it when it is called that.
_CONTAINERS = {
    "mov,mp4,m4a,3gp,3g2,mj2": ".mp4", "matroska,webm": ".webm", "avi": ".avi", "mpegts": ".ts", "mpeg": ".mpg",
    "flv": ".flv", "asf": ".wmv",
}
_OPEN = ["-protocol_whitelist", "file", "-format_whitelist", ",".join(_CONTAINERS)]
_MAX_SIDE = 8192
_PROBE_SECONDS, _FRAME_SECONDS = 20, 20
_POSTER_AT = (0.3, 0.2, 0.4, 0.25, 0.35)
_DARK = 24.0                        # mean brightness, of 255
_looking = asyncio.Semaphore(2)
_uploading: WeakValueDictionary[str, asyncio.Semaphore] = WeakValueDictionary()


class BadClip(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def too_large() -> BadClip:
    return BadClip(413, "CLIP_TOO_LARGE", f"A clip can be up to {MAX_CLIP_BYTES // (1024 * 1024)} MB.")


def _not_a_video() -> BadClip:
    return BadClip(422, "NOT_A_VIDEO", "That file isn't a video we can read.")


@dataclass(frozen=True)
class Seen:
    duration: float
    width: int
    height: int
    suffix: str
    poster: bytes


def shown_name(raw: Optional[str]) -> str:
    """The file's own name, as text for the page."""
    name = re.split(r"[\\/]", raw or "")[-1]
    return "".join(char for char in name if char.isprintable()).strip()[:200] or "clip"


def uploads_of(user_id: str) -> asyncio.Semaphore:
    """Holds back one person's uploads beyond a few at once, so a folder dropped on the page can't fill the disk."""
    waiting = _uploading.get(user_id)
    if waiting is None:
        waiting = _uploading[user_id] = asyncio.Semaphore(UPLOADS_AT_ONCE)
    return waiting


def _probe(path: Path) -> tuple[float, int, int, str, int]:
    """Duration, shown size, container and the index of the picture stream. ``BadClip`` when it isn't a video."""
    try:
        done = subprocess.run(
            ["ffprobe", "-v", "error", *_OPEN, "-show_entries",
             "format=format_name,duration:stream=index,codec_type,width,height:stream_disposition=attached_pic"
             ":stream_tags=rotate:stream_side_data=rotation", "-of", "json", "-i", str(path)],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=_PROBE_SECONDS,
        )
        found = json.loads(done.stdout or b"{}")
        container = _CONTAINERS[found["format"]["format_name"]]
        # An audio file's cover is a video stream too.
        stream = next(stream for stream in found["streams"] if stream.get("codec_type") == "video"
                      and not (stream.get("disposition") or {}).get("attached_pic"))
        width, height = parse_ffprobe_video_size({"streams": [stream]})
        duration = float(found["format"]["duration"])
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError, StopIteration):
        raise _not_a_video() from None
    if done.returncode or not math.isfinite(duration) or max(width, height) > _MAX_SIDE:
        raise _not_a_video()
    return duration, width, height, container, int(stream["index"])


def _frame(path: Path, stream: int, seconds: float) -> Optional[np.ndarray]:
    try:
        done = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", *_OPEN, "-threads", "2", "-ss", f"{seconds:.3f}", "-i", str(path),
             "-map", f"0:{stream}", "-frames:v", "1", "-vf",
             "scale='min(540,iw)':'min(1200,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
             "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "2", "-"],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=_FRAME_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return None
    return cv2.imdecode(np.frombuffer(done.stdout, np.uint8), cv2.IMREAD_COLOR) if done.stdout else None


def _poster(path: Path, stream: int, duration: float) -> bytes:
    """A frame from the first half that isn't black, as a small JPEG. A video none of whose frames decode is no use."""
    best, brightness = None, -1.0
    for share in _POSTER_AT:
        frame = _frame(path, stream, duration * share)
        if frame is not None and float(frame.mean()) > brightness:
            best, brightness = frame, float(frame.mean())
        if brightness >= _DARK:
            break
    if best is not None:
        for quality in (82, 65, 45, 25):
            ok, jpeg = cv2.imencode(".jpg", best, [cv2.IMWRITE_JPEG_QUALITY, quality])
            if ok and jpeg.size <= MAX_POSTER_BYTES:
                return jpeg.tobytes()
    raise _not_a_video()


def look_at(path: Path) -> Seen | BadClip:
    """What the clip is, or why it can't be used. Returned rather than raised: a bad file is an answer, not an error
    to log."""
    try:
        duration, width, height, suffix, stream = _probe(path)
        if not MIN_CLIP_SECONDS <= duration <= MAX_CLIP_SECONDS:
            return BadClip(422, "CLIP_LENGTH",
                           f"A clip has to be {MIN_CLIP_SECONDS:.0f} seconds to {MAX_CLIP_SECONDS / 60:.0f} minutes long.")
        return Seen(duration, width, height, suffix, _poster(path, stream, duration))
    except BadClip as bad:
        return bad


@media_work
async def add_clip(
    db: AsyncSession, run: Mapping[str, Any], upload: UploadFile, *, added_by: str,
) -> dict[str, Any]:
    """Check an uploaded file and add it to the run. Raises ``BadClip``, ``DuplicateClip`` or ``RunFull``.

    Nothing stays behind when it is refused. If this process dies halfway, the orphan sweep finds the file.
    """
    storage = MediaStorage()
    clip_id = str(uuid4())
    path = Path(get_config().temp_dir) / FOLDER / f"{clip_id}.mp4"
    keep = False
    try:
        try:
            digest, size = await publish_spooled_upload(upload, path, MAX_CLIP_BYTES)
        except UploadRejected as refused:
            raise (too_large() if refused.status_code == 413 else _not_a_video()) from None
        if await StyleLearningRepository.has_clip(db, run["id"], digest):
            raise DuplicateClip("That clip is already here.")
        # Looking at it and storing it take a while; neither needs a pooled connection.
        await db.close()
        async with _looking:
            seen = await run_in_thread(look_at, path)
        if isinstance(seen, BadClip):
            raise seen
        path = path.rename(path.with_suffix(seen.suffix))
        reference = str(path)
        if storage.enabled:
            key = storage.key(FOLDER, owner_key(run["user_id"]), run["id"], path.name)
            reference = await run_in_thread(storage.upload_file, path, key)
        try:
            clip = await StyleLearningRepository.add_clip(
                db, run["id"], clip_id=clip_id, filename=shown_name(upload.filename), added_by=added_by,
                sha256=digest, reference=reference, size_bytes=size, duration_seconds=seen.duration,
                width=seen.width, height=seen.height, poster=seen.poster,
            )
        except (RunFull, DuplicateClip):
            if storage.enabled:
                await run_in_thread(storage.delete, reference)
            raise
        keep = not storage.enabled
        return clip
    finally:
        if not keep:
            path.unlink(missing_ok=True)

"""Lightweight WebP clip thumbnail resolution, caching, and lazy extraction.

Resolution order for a clip thumbnail:
1. Pre-generated ``<clip_stem>.thumb.webp`` sidecar (written during render when
   available; zero extra ffmpeg spawn).
2. Disk cache under ``<TEMP_DIR>/clip-thumbnails/`` keyed by clip path and
   bucketed width.
3. Single-frame lazy extraction via ``ffmpeg`` (reading local disk or a
   short-lived S3 presigned URL via HTTP range requests) protected by a
   per-key singleflight lock so concurrent requests never spawn duplicate runs.
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Optional

from ..config import get_config
from ..media_storage import MediaStorage, STORAGE_ERRORS, is_s3

logger = logging.getLogger(__name__)

THUMBNAIL_SIDECAR_SUFFIX = ".thumb.webp"
DEFAULT_THUMBNAIL_WIDTH = 360
ALLOWED_THUMBNAIL_WIDTHS = (180, 240, 360, 480, 720)
_FFMPEG_TIMEOUT_SECONDS = 15
_MISSING_SIDECAR_TTL_SECONDS = 3600

_LOCKS_GUARD = threading.Lock()
_KEY_LOCKS: dict[str, threading.Lock] = {}


class ClipThumbnailNotFoundError(FileNotFoundError):
    """Raised when the source clip file is missing."""


class ClipThumbnailGenerationError(RuntimeError):
    """Raised when thumbnail extraction fails."""


def normalize_thumbnail_width(width: Optional[int]) -> int:
    """Snap *width* to the nearest allowed bucket to avoid cache-busting DoS."""
    if width is None:
        return DEFAULT_THUMBNAIL_WIDTH
    return min(ALLOWED_THUMBNAIL_WIDTHS, key=lambda bucket: (abs(bucket - width), bucket))


def thumbnail_version_tag(filename: Optional[str]) -> Optional[str]:
    """Short stable version tag derived from the clip filename for cache busting."""
    if not filename:
        return None
    return hashlib.blake2b(filename.encode("utf-8"), digest_size=4).hexdigest()


def clip_thumbnail_url(
    task_id: str,
    clip_id: str,
    filename: Optional[str] = None,
    *,
    share_token: Optional[str] = None,
) -> str:
    """Build the relative thumbnail URL for an authenticated or shared clip."""
    if share_token:
        base = f"/tasks/shared/{share_token}/clips/{clip_id}/thumbnail"
    else:
        base = f"/tasks/{task_id}/clips/{clip_id}/thumbnail"
    version = thumbnail_version_tag(filename)
    return f"{base}?v={version}" if version else base


def thumbnail_etag(clip_id: str, filename: Optional[str], width: int) -> str:
    """Deterministic strong ETag for a clip thumbnail at *width*."""
    seed = f"{clip_id}:{filename or ''}:{width}".encode("utf-8")
    return f'"{hashlib.blake2b(seed, digest_size=12).hexdigest()}"'


def _strip_weak_prefix(tag: str) -> str:
    tag = tag.strip()
    if tag.startswith("W/") or tag.startswith("w/"):
        return tag[2:].strip()
    return tag


def etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    """RFC 9110 weak comparison for ``If-None-Match``."""
    if not if_none_match or not etag:
        return False
    target = _strip_weak_prefix(etag)
    for item in if_none_match.split(","):
        token = item.strip()
        if not token:
            continue
        if token == "*" or _strip_weak_prefix(token) == target:
            return True
    return False


def _lock_for_key(cache_key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _KEY_LOCKS.get(cache_key)
        if lock is None:
            # Bound map growth on long-lived API workers.
            if len(_KEY_LOCKS) > 4096:
                _KEY_LOCKS.clear()
            lock = threading.Lock()
            _KEY_LOCKS[cache_key] = lock
        return lock


def _cache_dir(temp_dir: Optional[Path] = None) -> Path:
    root = Path(temp_dir) if temp_dir is not None else Path(get_config().temp_dir)
    directory = root / "clip-thumbnails"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _read_nonempty(path: Path) -> Optional[bytes]:
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path.read_bytes()
    except OSError:
        return None
    return None


def _run_ffmpeg_thumbnail(
    input_source: str,
    target_path: Path,
    *,
    width: int,
    seek_seconds: float,
    codec: str,
) -> bool:
    tmp_path = target_path.with_name(f".{target_path.name}.{uuid.uuid4().hex}.tmp")
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-ss",
        f"{seek_seconds:.2f}",
        "-i",
        input_source,
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-2:flags=fast_bilinear",
    ]
    if codec == "webp":
        cmd.extend(["-c:v", "libwebp", "-quality", "75", "-compression_level", "4", "-f", "webp"])
    else:
        cmd.extend(["-c:v", "mjpeg", "-q:v", "5", "-f", "mjpeg"])
    cmd.extend(["-y", str(tmp_path)])

    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=_FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode == 0 and tmp_path.is_file() and tmp_path.stat().st_size > 0:
            tmp_path.replace(target_path)
            return True
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("ffmpeg thumbnail attempt failed (%s, ss=%.2f): %s", codec, seek_seconds, exc)
    finally:
        tmp_path.unlink(missing_ok=True)
    return False


def _extract_thumbnail_to_cache(
    input_source: str,
    webp_path: Path,
    jpeg_path: Path,
    *,
    width: int,
) -> tuple[bytes, str]:
    for seek in (0.5, 0.0):
        if _run_ffmpeg_thumbnail(input_source, webp_path, width=width, seek_seconds=seek, codec="webp"):
            data = _read_nonempty(webp_path)
            if data:
                return data, "image/webp"

    for seek in (0.5, 0.0):
        if _run_ffmpeg_thumbnail(input_source, jpeg_path, width=width, seek_seconds=seek, codec="jpeg"):
            data = _read_nonempty(jpeg_path)
            if data:
                return data, "image/jpeg"

    raise ClipThumbnailGenerationError("Could not extract thumbnail frame from clip")


def resolve_or_generate_clip_thumbnail(
    clip: Mapping[str, Any],
    *,
    width: Optional[int] = None,
    temp_dir: Optional[Path] = None,
) -> tuple[bytes, str]:
    """Return ``(image_bytes, media_type)`` for *clip* at bucketed *width*."""
    file_path = str(clip.get("file_path") or "")
    if not file_path:
        raise ClipThumbnailNotFoundError("Clip file path is missing")

    bucket_width = normalize_thumbnail_width(width)
    cache_directory = _cache_dir(temp_dir)
    cache_key = hashlib.sha256(f"{file_path}|{bucket_width}".encode("utf-8")).hexdigest()
    webp_cache = cache_directory / f"{cache_key}.webp"
    jpeg_cache = cache_directory / f"{cache_key}.jpg"

    # 1. Pre-generated local sidecar (fast path when default width requested).
    if not is_s3(file_path):
        clip_path = Path(file_path)
        if not clip_path.is_file():
            raise ClipThumbnailNotFoundError(f"Clip file not found: {clip_path.name}")
        if bucket_width == DEFAULT_THUMBNAIL_WIDTH:
            sidecar_bytes = _read_nonempty(clip_path.with_suffix(THUMBNAIL_SIDECAR_SUFFIX))
            if sidecar_bytes:
                return sidecar_bytes, "image/webp"
        clip_mtime = clip_path.stat().st_mtime
        if webp_cache.is_file() and webp_cache.stat().st_mtime >= clip_mtime:
            cached = _read_nonempty(webp_cache)
            if cached:
                return cached, "image/webp"
        if jpeg_cache.is_file() and jpeg_cache.stat().st_mtime >= clip_mtime:
            cached = _read_nonempty(jpeg_cache)
            if cached:
                return cached, "image/jpeg"
    else:
        cached = _read_nonempty(webp_cache)
        if cached:
            return cached, "image/webp"
        cached = _read_nonempty(jpeg_cache)
        if cached:
            return cached, "image/jpeg"

    # 2. Singleflight lock for sidecar fetch / lazy ffmpeg extraction.
    with _lock_for_key(cache_key):
        if is_s3(file_path):
            cached = _read_nonempty(webp_cache)
            if cached:
                return cached, "image/webp"
            cached = _read_nonempty(jpeg_cache)
            if cached:
                return cached, "image/jpeg"

            storage = MediaStorage()
            if bucket_width == DEFAULT_THUMBNAIL_WIDTH:
                missing_marker = cache_directory / f".{cache_key}.sidecar.missing"
                marker_fresh = (
                    missing_marker.is_file()
                    and time.time() - missing_marker.stat().st_mtime < _MISSING_SIDECAR_TTL_SECONDS
                )
                if not marker_fresh:
                    try:
                        if storage.download_clip_thumbnail(file_path, webp_cache):
                            downloaded = _read_nonempty(webp_cache)
                            if downloaded:
                                return downloaded, "image/webp"
                        missing_marker.touch()
                    except STORAGE_ERRORS:
                        logger.debug("Optional S3 clip thumbnail sidecar unavailable")

            try:
                signed_url = storage.signed_url(file_path, str(clip.get("filename") or "clip.mp4"))
            except STORAGE_ERRORS as exc:
                raise ClipThumbnailGenerationError("Could not sign clip URL for thumbnail") from exc

            return _extract_thumbnail_to_cache(
                signed_url, webp_cache, jpeg_cache, width=bucket_width
            )

        # Local clip singleflight re-check after acquiring lock.
        clip_path = Path(file_path)
        if not clip_path.is_file():
            raise ClipThumbnailNotFoundError(f"Clip file not found: {clip_path.name}")
        clip_mtime = clip_path.stat().st_mtime
        if webp_cache.is_file() and webp_cache.stat().st_mtime >= clip_mtime:
            cached = _read_nonempty(webp_cache)
            if cached:
                return cached, "image/webp"
        if jpeg_cache.is_file() and jpeg_cache.stat().st_mtime >= clip_mtime:
            cached = _read_nonempty(jpeg_cache)
            if cached:
                return cached, "image/jpeg"

        return _extract_thumbnail_to_cache(
            str(clip_path), webp_cache, jpeg_cache, width=bucket_width
        )

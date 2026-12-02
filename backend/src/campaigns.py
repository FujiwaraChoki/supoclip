"""Logo asset validation and durable storage helpers for clipping campaigns."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple
import logging
import uuid

from .config import get_config
from .media_storage import MediaStorage, is_s3, owner_key

logger = logging.getLogger(__name__)

MAX_CAMPAIGN_LOGO_BYTES = 5 * 1024 * 1024  # 5 MB

_LOGO_MIME_TYPES = {
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
}


def detect_logo_extension(data: bytes) -> Optional[str]:
    """Identify image format from file magic bytes (PNG, WebP, or JPEG)."""
    if len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    return None


def logo_media_type(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return _LOGO_MIME_TYPES.get(suffix, "application/octet-stream")


def validate_logo_bytes(data: bytes) -> str:
    """Validate size and image magic bytes, returning the canonical extension."""
    if not data:
        raise ValueError("Logo image file is empty")
    if len(data) > MAX_CAMPAIGN_LOGO_BYTES:
        raise ValueError("Logo image must be 5 MB or smaller")
    ext = detect_logo_extension(data)
    if ext is None:
        raise ValueError("Only PNG, WebP, or JPEG logo images are supported")
    return ext


def save_campaign_logo(user_id: str, data: bytes) -> Tuple[str, str]:
    """Persist a validated campaign logo locally and (when enabled) to S3.

    Returns ``(storage_reference, extension)``.
    """
    ext = validate_logo_bytes(data)
    config = get_config()
    storage = MediaStorage(config)
    user_dir = Path(config.temp_dir) / "campaigns" / owner_key(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    local_file = user_dir / filename
    local_file.write_bytes(data)

    if storage.enabled:
        key = storage.key("campaigns", owner_key(user_id), filename)
        ref = storage.upload_file(local_file, key)
        return ref, ext

    return str(local_file), ext


def resolve_campaign_logo_path(reference: str) -> Path:
    """Resolve a stored campaign logo reference into a readable local path."""
    storage = MediaStorage()
    return storage.local_path(reference)


def delete_campaign_logo_file(reference: str) -> None:
    """Best-effort removal of a campaign logo from local disk or S3."""
    if not reference:
        return
    try:
        if is_s3(reference):
            storage = MediaStorage()
            if storage.enabled:
                storage.client.delete_object(
                    Bucket=storage.bucket, Key=storage.parse(reference)
                )
            return
        Path(reference).unlink(missing_ok=True)
    except Exception:
        logger.warning("Could not remove campaign logo %s", reference, exc_info=True)

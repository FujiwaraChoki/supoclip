"""Per-user clip appearance: composition, ratios, and downloadable overlays.

A style is the answer to "how should my clips look": how much of the frame the
streamer gets, how much the gameplay gets, whether the hook sits in its own
band, and which overlay images can be burned in at download time.

Settings are stored per user and read at render time, so changing the
appearance applies to the next render without editing the task. Overlay images
live on the shared uploads volume; only their metadata is stored here, so a
library of overlays never bloats the settings row.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

OUTPUT_HEIGHT = 1920
OUTPUT_WIDTH = 1080
MAX_OVERLAYS = 100
MAX_OVERLAY_BYTES = 3 * 1024 * 1024
UPLOADS_ROOT = Path(os.getenv("UPLOADS_DIR") or "/app/uploads")

OVERLAY_POSITIONS = (
    "top_left",
    "top_center",
    "top_right",
    "middle_left",
    "center",
    "middle_right",
    "bottom_left",
    "bottom_center",
    "bottom_right",
)

# The reference format, measured off the user's screenshot: the webcam owns the
# top 640 of 1920px (33.3%), the gameplay fills the remaining 1280px edge to
# edge (cropped, never letterboxed), the hook sits just under the seam and the
# captions sit over the bottom of the game. No black strip anywhere.
STYLE_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "streamer_split",
        "name": "Streamer Split",
        "description": "Streamer on top, gameplay filling the rest. The reference format.",
        "composition": "split",
        "cam_percent": 33.3,
        "headline_band_percent": 0.0,
        "game_fit": "fill",
        "caption_template": "gaming_stream",
        "badge": "Default",
    },
    {
        "id": "streamer_split_blur",
        "name": "Streamer Split · Full Frame",
        "description": "Same split, but the whole game frame stays visible over a blurred fill.",
        "composition": "split",
        "cam_percent": 33.3,
        "headline_band_percent": 0.0,
        "game_fit": "fit_blur",
        "caption_template": "gaming_stream",
    },
    {
        "id": "streamer_band",
        "name": "Streamer · Headline Band",
        "description": "A dedicated strip between cam and game keeps the hook off both.",
        "composition": "banded",
        "cam_percent": 33.3,
        "headline_band_percent": 12.5,
        "game_fit": "fill",
        "caption_template": "gaming_stream",
    },
    {
        "id": "classic_split",
        "name": "Classic Split",
        "description": "The taller 720/1200 streamer band used before the reference format.",
        "composition": "split",
        "cam_percent": 37.5,
        "headline_band_percent": 0.0,
        "game_fit": "fill",
        "caption_template": "gaming_stream",
    },
    {
        "id": "gameplay_focus",
        "name": "Gameplay Focus",
        "description": "A smaller streamer band leaves most of the frame to the game.",
        "composition": "split",
        "cam_percent": 25.0,
        "headline_band_percent": 0.0,
        "game_fit": "fill",
        "caption_template": "gaming_stream",
    },
    {
        "id": "cam_focus",
        "name": "Streamer Focus",
        "description": "A taller streamer band for reaction-heavy moments.",
        "composition": "split",
        "cam_percent": 45.0,
        "headline_band_percent": 0.0,
        "game_fit": "fill",
        "caption_template": "gaming_stream",
    },
]

DEFAULT_STYLE_ID = "streamer_split"
# How far below the cam/game seam the hook sits when there is no headline band.
DEFAULT_HOOK_OFFSET_PX = 88
DEFAULT_SETTINGS: Dict[str, Any] = {
    "style_id": DEFAULT_STYLE_ID,
    "cam_percent": 33.3,
    "headline_band_percent": 0.0,
    "game_fit": "fill",
    "cam_inset": None,
    "overlays": [],
}

_PRESETS_BY_ID = {preset["id"]: preset for preset in STYLE_PRESETS}
_DATA_URL = re.compile(r"^data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+)$")
_IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
)


class AppearanceError(ValueError):
    """A payload that cannot be stored as an appearance."""


def list_styles() -> List[Dict[str, Any]]:
    return [dict(preset) for preset in STYLE_PRESETS]


def get_style(style_id: str) -> Dict[str, Any]:
    return dict(_PRESETS_BY_ID.get(style_id, _PRESETS_BY_ID[DEFAULT_STYLE_ID]))


def _number(value: Any, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return float(value)


def _even(value: float) -> int:
    return max(2, int(round(value / 2.0)) * 2)


def _overlay_dir(user_id: str) -> Path:
    # User ids come from the auth layer; still strip separators so a crafted
    # header cannot escape the uploads volume.
    safe = re.sub(r"[^A-Za-z0-9_-]", "", user_id)[:64] or "anonymous"
    return UPLOADS_ROOT / "overlays" / safe


def overlay_file_path(overlay: Dict[str, Any]) -> Optional[Path]:
    """Absolute path of a stored overlay image, if it still exists."""
    stored = overlay.get("file")
    if not isinstance(stored, str) or not stored:
        return None
    root = UPLOADS_ROOT.resolve()
    candidate = (root / stored).resolve()
    if root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def _decode_image(data_url: Any, index: int) -> bytes:
    if not isinstance(data_url, str):
        raise AppearanceError(f"Overlay {index + 1} is missing its image")
    match = _DATA_URL.match(data_url.strip())
    if not match:
        raise AppearanceError(
            f"Overlay {index + 1} must be a PNG, JPEG, or WebP data URL"
        )
    try:
        decoded = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AppearanceError(f"Overlay {index + 1} is not valid base64") from exc
    if not decoded:
        raise AppearanceError(f"Overlay {index + 1} is empty")
    if len(decoded) > MAX_OVERLAY_BYTES:
        raise AppearanceError(
            f"Overlay {index + 1} is larger than "
            f"{MAX_OVERLAY_BYTES // (1024 * 1024)} MB"
        )
    if not (
        any(decoded.startswith(magic) for magic, _ in _IMAGE_MAGIC)
        or (decoded[:4] == b"RIFF" and decoded[8:12] == b"WEBP")
    ):
        raise AppearanceError(f"Overlay {index + 1} is not a PNG, JPEG, or WebP")
    return decoded


def _position_center(position: str, width_percent: float) -> tuple[float, float]:
    """Centre point of a legacy fixed position, in frame percent."""
    half = width_percent / 2.0
    if position.endswith("_left"):
        x = 4.0 + half
    elif position.endswith("_right"):
        x = 96.0 - half
    else:
        x = 50.0
    if position.startswith("top"):
        y = 8.0
    elif position.startswith("bottom"):
        y = 92.0
    else:
        y = 50.0
    return min(100.0, max(0.0, x)), min(100.0, max(0.0, y))


def _overlay_meta(raw: Dict[str, Any], index: int, overlay_id: str, file: str) -> Dict[str, Any]:
    position = raw.get("position", "top_right")
    if position not in OVERLAY_POSITIONS:
        position = "top_right"
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        name = f"Overlay {index + 1}"
    width_percent = min(
        100.0, max(2.0, round(_number(raw.get("width_percent"), 20.0), 1))
    )
    default_x, default_y = _position_center(position, width_percent)
    return {
        "id": overlay_id,
        "name": name.strip()[:80],
        "file": file,
        "position": position,
        "x_percent": min(100.0, max(0.0, round(_number(raw.get("x_percent"), default_x), 2))),
        "y_percent": min(100.0, max(0.0, round(_number(raw.get("y_percent"), default_y), 2))),
        "width_percent": width_percent,
        "opacity": min(1.0, max(0.1, round(_number(raw.get("opacity"), 1.0), 2))),
        "rotation": min(180.0, max(-180.0, round(_number(raw.get("rotation"), 0.0), 1))),
    }


def _clean_overlays(raw: Any) -> List[Dict[str, Any]]:
    """Stored overlay metadata only; unreadable entries are dropped."""
    overlays: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return overlays
    for index, item in enumerate(raw[:MAX_OVERLAYS]):
        if not isinstance(item, dict):
            continue
        stored = item.get("file")
        overlay_id = item.get("id")
        if not isinstance(stored, str) or not stored or not isinstance(overlay_id, str):
            continue
        overlays.append(_overlay_meta(item, index, overlay_id[:64], stored))
    return overlays


def _inset(value: Any) -> Optional[List[float]]:
    """A pinned webcam rectangle as [x, y, w, h] fractions of the source frame."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        nums = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    if any(n < 0.0 or n > 1.0 for n in nums):
        return None
    x, y, w, h = nums
    if w <= 0.0 or h <= 0.0 or x + w > 1.001 or y + h > 1.001:
        return None
    return [round(n, 4) for n in nums]


def normalize_settings(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return a complete, validated appearance; never raises on missing keys."""
    raw = payload if isinstance(payload, dict) else {}
    style = get_style(str(raw.get("style_id") or DEFAULT_STYLE_ID))
    cam_percent = _number(raw.get("cam_percent"), float(style["cam_percent"]))
    headline = _number(
        raw.get("headline_band_percent"), float(style["headline_band_percent"])
    )
    game_fit = raw.get("game_fit")
    if game_fit not in {"fit_blur", "fill"}:
        game_fit = style["game_fit"]
    return {
        "style_id": style["id"] if style["id"] in _PRESETS_BY_ID else DEFAULT_STYLE_ID,
        "cam_percent": round(min(50.0, max(20.0, cam_percent)), 1),
        "headline_band_percent": round(min(15.0, max(0.0, headline)), 1),
        "game_fit": game_fit,
        "cam_inset": _inset(raw.get("cam_inset")),
        "overlays": _clean_overlays(raw.get("overlays")),
    }


def render_layout(settings: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Resolve stored settings into the primitives the renderer consumes."""
    normalized = normalize_settings(settings)
    style = get_style(normalized["style_id"])
    headline = float(normalized["headline_band_percent"])
    cam_height = _even(OUTPUT_HEIGHT * normalized["cam_percent"] / 100.0)
    headline_h = int(round(OUTPUT_HEIGHT * headline / 100.0))
    headline_h -= headline_h % 2
    headline_h = max(0, headline_h)
    # Never let a wide headline strip eat the gameplay: at least 40% of the
    # frame stays with the game.
    headline_h = min(headline_h, max(0, OUTPUT_HEIGHT - cam_height - 768))
    return {
        "style_id": normalized["style_id"],
        "composition": "banded" if headline_h > 0 else "split",
        "cam_height": cam_height,
        "headline_band": headline_h,
        "game_fit": normalized["game_fit"],
        "cam_inset": normalized["cam_inset"],
        "hook_offset": DEFAULT_HOOK_OFFSET_PX,
        "prefer_facecam": True,
        "caption_template": style.get("caption_template") or "gaming_stream",
    }


def select_overlays(
    settings: Optional[Dict[str, Any]], overlay_ids: Optional[List[str]]
) -> List[Dict[str, Any]]:
    """The saved overlays the user picked for one download, in order."""
    normalized = normalize_settings(settings)
    if not overlay_ids:
        return []
    by_id = {overlay["id"]: overlay for overlay in normalized["overlays"]}
    selected: List[Dict[str, Any]] = []
    for overlay_id in overlay_ids:
        overlay = by_id.get(str(overlay_id))
        if overlay is not None:
            selected.append(overlay)
    if overlay_ids and not selected:
        raise AppearanceError("None of the selected overlays still exist")
    return selected


def _persist_overlays(user_id: str, raw_overlays: Any, existing: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Write new images to the uploads volume and keep the metadata list."""
    if not isinstance(raw_overlays, list):
        return existing
    directory = _overlay_dir(user_id)
    by_id = {overlay["id"]: overlay for overlay in existing}
    kept: List[Dict[str, Any]] = []
    for index, item in enumerate(raw_overlays[:MAX_OVERLAYS]):
        if not isinstance(item, dict):
            continue
        data_url = item.get("data_url")
        if isinstance(data_url, str) and data_url.strip():
            image = _decode_image(data_url, index)
            overlay_id = uuid.uuid4().hex[:16]
            directory.mkdir(parents=True, exist_ok=True)
            suffix = ".png" if image.startswith(b"\x89PNG") else ".jpg"
            if image[:4] == b"RIFF":
                suffix = ".webp"
            destination = directory / f"{overlay_id}{suffix}"
            destination.write_bytes(image)
            relative = destination.relative_to(UPLOADS_ROOT).as_posix()
            kept.append(_overlay_meta(item, index, overlay_id, relative))
            continue
        overlay_id = item.get("id")
        stored = by_id.get(str(overlay_id)) if overlay_id else None
        if stored is not None and overlay_file_path(stored) is not None:
            # The Appearance page still offers the nine fixed positions. A
            # changed position must win over coordinates saved by the
            # Watermarks page, so drop them and let the position derive them.
            position = item.get("position")
            if isinstance(position, str) and position != stored.get("position"):
                item = {
                    key: value
                    for key, value in item.items()
                    if key not in ("x_percent", "y_percent")
                }
            else:
                # The Appearance page edits names, sizes, and the fixed
                # position only. Keep the placement the Watermarks page saved
                # when the client does not send it back.
                item = {
                    **{
                        key: stored[key]
                        for key in ("position", "x_percent", "y_percent", "rotation")
                        if key in stored and key not in item
                    },
                    **item,
                }
            kept.append(_overlay_meta(item, index, stored["id"], stored["file"]))
    # Delete files the user removed from the library.
    keep_ids = {overlay["id"] for overlay in kept}
    for overlay in existing:
        if overlay["id"] not in keep_ids:
            path = overlay_file_path(overlay)
            if path is not None:
                try:
                    path.unlink()
                except OSError:
                    logger.warning("Could not delete overlay %s", path, exc_info=True)
    return kept


async def load_appearance(db: AsyncSession, user_id: str) -> Dict[str, Any]:
    try:
        result = await db.execute(
            text("SELECT payload FROM appearance_settings WHERE user_id = :user_id"),
            {"user_id": user_id},
        )
        payload = result.scalar_one_or_none()
    except Exception:
        # A read before the migration (or in a test database) uses the default
        # style rather than failing the page.
        logger.warning("Could not read appearance settings", exc_info=True)
        payload = None
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            payload = None
    return normalize_settings(payload)


async def save_appearance(
    db: AsyncSession, user_id: str, payload: Dict[str, Any]
) -> Dict[str, Any]:
    existing = (await load_appearance(db, user_id))["overlays"]
    normalized = normalize_settings(payload)
    normalized["overlays"] = _persist_overlays(
        user_id, (payload or {}).get("overlays"), existing
    )
    await db.execute(
        text(
            """
            INSERT INTO appearance_settings (user_id, payload, updated_at)
            VALUES (:user_id, CAST(:payload AS jsonb), NOW())
            ON CONFLICT (user_id) DO UPDATE
            SET payload = EXCLUDED.payload, updated_at = NOW()
            """
        ),
        {"user_id": user_id, "payload": json.dumps(normalized)},
    )
    await db.commit()
    return normalized

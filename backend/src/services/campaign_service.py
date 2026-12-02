"""Business logic for managing clipping campaign watermark presets."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from ..campaigns import delete_campaign_logo_file, save_campaign_logo
from ..media.watermark_overlay import (
    DEFAULT_WATERMARK_MARGIN_X,
    DEFAULT_WATERMARK_MARGIN_Y,
    DEFAULT_WATERMARK_OPACITY,
    DEFAULT_WATERMARK_POSITION,
    DEFAULT_WATERMARK_SCALE_PCT,
    MAX_WATERMARK_MARGIN,
    MAX_WATERMARK_OPACITY,
    MAX_WATERMARK_SCALE_PCT,
    MIN_WATERMARK_MARGIN,
    MIN_WATERMARK_OPACITY,
    MIN_WATERMARK_SCALE_PCT,
    VALID_WATERMARK_POSITIONS,
)
from ..repositories.campaign_repository import CampaignRepository

MAX_CAMPAIGN_NAME_LENGTH = 100


def _validate_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("Campaign name is required")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Campaign name is required")
    if len(cleaned) > MAX_CAMPAIGN_NAME_LENGTH:
        raise ValueError(f"Campaign name must be at most {MAX_CAMPAIGN_NAME_LENGTH} characters")
    return cleaned


def _validate_position(position: Any) -> str:
    if position is None:
        return DEFAULT_WATERMARK_POSITION
    value = str(position).strip().lower()
    if value not in VALID_WATERMARK_POSITIONS:
        raise ValueError(f"Position must be one of: {', '.join(VALID_WATERMARK_POSITIONS)}")
    return value


def _validate_float_range(value: Any, name: str, minimum: float, maximum: float, default: float) -> float:
    if value is None or value == "":
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number") from exc
    if parsed != parsed or parsed < minimum or parsed > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return parsed


def _validate_int_range(value: Any, name: str, minimum: int, maximum: int, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return parsed


def serialize_campaign(campaign: Dict[str, Any]) -> Dict[str, Any]:
    """Format a campaign row for API responses without leaking filesystem paths."""
    return {
        "id": campaign["id"],
        "name": campaign["name"],
        "position": campaign["position"],
        "opacity": campaign["opacity"],
        "scale_pct": campaign["scale_pct"],
        "margin_x": campaign["margin_x"],
        "margin_y": campaign["margin_y"],
        "logo_url": f"/api/campaigns/{campaign['id']}/logo",
        "created_at": campaign.get("created_at"),
        "updated_at": campaign.get("updated_at"),
    }


def task_watermark_snapshot(campaign: Dict[str, Any]) -> Dict[str, Any]:
    """Create the immutable watermark snapshot stored in ``tasks.source_metadata``."""
    return {
        "campaign_id": campaign["id"],
        "campaign_name": campaign["name"],
        "logo_path": campaign["logo_path"],
        "position": campaign["position"],
        "opacity": campaign["opacity"],
        "scale_pct": campaign["scale_pct"],
        "margin_x": campaign["margin_x"],
        "margin_y": campaign["margin_y"],
    }


class CampaignService:
    """Service layer for campaign CRUD and logo storage."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_campaigns(self, user_id: str) -> List[Dict[str, Any]]:
        rows = await CampaignRepository.list_by_user(self.db, user_id)
        return [serialize_campaign(row) for row in rows]

    async def get_campaign(self, campaign_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        return await CampaignRepository.get_by_id_for_user(self.db, campaign_id, user_id)

    async def create_campaign(
        self,
        *,
        user_id: str,
        name: str,
        logo_bytes: bytes,
        position: Any = None,
        opacity: Any = None,
        scale_pct: Any = None,
        margin_x: Any = None,
        margin_y: Any = None,
    ) -> Dict[str, Any]:
        cleaned_name = _validate_name(name)
        valid_position = _validate_position(position)
        valid_opacity = _validate_float_range(
            opacity, "opacity", MIN_WATERMARK_OPACITY, MAX_WATERMARK_OPACITY, DEFAULT_WATERMARK_OPACITY
        )
        valid_scale = _validate_float_range(
            scale_pct, "scale_pct", MIN_WATERMARK_SCALE_PCT, MAX_WATERMARK_SCALE_PCT, DEFAULT_WATERMARK_SCALE_PCT
        )
        valid_mx = _validate_int_range(
            margin_x, "margin_x", MIN_WATERMARK_MARGIN, MAX_WATERMARK_MARGIN, DEFAULT_WATERMARK_MARGIN_X
        )
        valid_my = _validate_int_range(
            margin_y, "margin_y", MIN_WATERMARK_MARGIN, MAX_WATERMARK_MARGIN, DEFAULT_WATERMARK_MARGIN_Y
        )

        logo_path, _ = save_campaign_logo(user_id, logo_bytes)
        try:
            row = await CampaignRepository.create(
                self.db,
                user_id=user_id,
                name=cleaned_name,
                logo_path=logo_path,
                position=valid_position,
                opacity=valid_opacity,
                scale_pct=valid_scale,
                margin_x=valid_mx,
                margin_y=valid_my,
            )
        except BaseException:
            delete_campaign_logo_file(logo_path)
            raise
        return serialize_campaign(row)

    async def update_campaign(
        self,
        *,
        campaign_id: str,
        user_id: str,
        name: Any = None,
        logo_bytes: Optional[bytes] = None,
        position: Any = None,
        opacity: Any = None,
        scale_pct: Any = None,
        margin_x: Any = None,
        margin_y: Any = None,
    ) -> Optional[Dict[str, Any]]:
        existing = await CampaignRepository.get_by_id_for_user(self.db, campaign_id, user_id)
        if not existing:
            return None

        updates: Dict[str, Any] = {}
        if name is not None:
            updates["name"] = _validate_name(name)
        if position is not None:
            updates["position"] = _validate_position(position)
        if opacity is not None:
            updates["opacity"] = _validate_float_range(
                opacity, "opacity", MIN_WATERMARK_OPACITY, MAX_WATERMARK_OPACITY, existing["opacity"]
            )
        if scale_pct is not None:
            updates["scale_pct"] = _validate_float_range(
                scale_pct, "scale_pct", MIN_WATERMARK_SCALE_PCT, MAX_WATERMARK_SCALE_PCT, existing["scale_pct"]
            )
        if margin_x is not None:
            updates["margin_x"] = _validate_int_range(
                margin_x, "margin_x", MIN_WATERMARK_MARGIN, MAX_WATERMARK_MARGIN, existing["margin_x"]
            )
        if margin_y is not None:
            updates["margin_y"] = _validate_int_range(
                margin_y, "margin_y", MIN_WATERMARK_MARGIN, MAX_WATERMARK_MARGIN, existing["margin_y"]
            )

        new_logo_path: Optional[str] = None
        if logo_bytes is not None:
            new_logo_path, _ = save_campaign_logo(user_id, logo_bytes)
            updates["logo_path"] = new_logo_path

        try:
            updated = await CampaignRepository.update(self.db, campaign_id, user_id, **updates)
        except BaseException:
            if new_logo_path:
                delete_campaign_logo_file(new_logo_path)
            raise

        if new_logo_path and existing["logo_path"] != new_logo_path:
            if not await CampaignRepository.has_active_task_using_logo(self.db, user_id, existing["logo_path"]):
                delete_campaign_logo_file(existing["logo_path"])

        return serialize_campaign(updated) if updated else None

    async def delete_campaign(self, campaign_id: str, user_id: str) -> bool:
        deleted = await CampaignRepository.delete(self.db, campaign_id, user_id)
        if not deleted:
            return False
        if not await CampaignRepository.has_active_task_using_logo(self.db, user_id, deleted["logo_path"]):
            delete_campaign_logo_file(deleted["logo_path"])
        return True

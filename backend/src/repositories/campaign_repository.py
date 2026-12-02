"""Repository for clipping campaign watermark presets."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class CampaignRepository:
    """Database access for user-owned clipping campaigns."""

    @staticmethod
    def _row_to_dict(row: Any) -> Dict[str, Any]:
        return {
            "id": str(row.id),
            "user_id": str(row.user_id),
            "name": row.name,
            "logo_path": row.logo_path,
            "position": row.position,
            "opacity": float(row.opacity),
            "scale_pct": float(row.scale_pct),
            "margin_x": int(row.margin_x),
            "margin_y": int(row.margin_y),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    @staticmethod
    async def list_by_user(db: AsyncSession, user_id: str) -> List[Dict[str, Any]]:
        result = await db.execute(
            text(
                """
                SELECT id, user_id, name, logo_path, position, opacity,
                       scale_pct, margin_x, margin_y, created_at, updated_at
                FROM campaigns
                WHERE user_id = :user_id
                ORDER BY created_at DESC
                """
            ),
            {"user_id": user_id},
        )
        return [CampaignRepository._row_to_dict(row) for row in result.fetchall()]

    @staticmethod
    async def get_by_id_for_user(
        db: AsyncSession, campaign_id: str, user_id: str
    ) -> Optional[Dict[str, Any]]:
        result = await db.execute(
            text(
                """
                SELECT id, user_id, name, logo_path, position, opacity,
                       scale_pct, margin_x, margin_y, created_at, updated_at
                FROM campaigns
                WHERE id = :campaign_id AND user_id = :user_id
                LIMIT 1
                """
            ),
            {"campaign_id": campaign_id, "user_id": user_id},
        )
        row = result.fetchone()
        return CampaignRepository._row_to_dict(row) if row else None

    @staticmethod
    async def create(
        db: AsyncSession,
        *,
        user_id: str,
        name: str,
        logo_path: str,
        position: str,
        opacity: float,
        scale_pct: float,
        margin_x: int,
        margin_y: int,
    ) -> Dict[str, Any]:
        campaign_id = str(uuid4())
        result = await db.execute(
            text(
                """
                INSERT INTO campaigns (
                    id, user_id, name, logo_path, position,
                    opacity, scale_pct, margin_x, margin_y,
                    created_at, updated_at
                )
                VALUES (
                    :id, :user_id, :name, :logo_path, :position,
                    :opacity, :scale_pct, :margin_x, :margin_y,
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                RETURNING id, user_id, name, logo_path, position, opacity,
                          scale_pct, margin_x, margin_y, created_at, updated_at
                """
            ),
            {
                "id": campaign_id,
                "user_id": user_id,
                "name": name,
                "logo_path": logo_path,
                "position": position,
                "opacity": opacity,
                "scale_pct": scale_pct,
                "margin_x": margin_x,
                "margin_y": margin_y,
            },
        )
        row = result.fetchone()
        await db.commit()
        return CampaignRepository._row_to_dict(row)

    @staticmethod
    async def update(
        db: AsyncSession,
        campaign_id: str,
        user_id: str,
        *,
        name: Optional[str] = None,
        logo_path: Optional[str] = None,
        position: Optional[str] = None,
        opacity: Optional[float] = None,
        scale_pct: Optional[float] = None,
        margin_x: Optional[int] = None,
        margin_y: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        updates: List[str] = []
        params: Dict[str, Any] = {"campaign_id": campaign_id, "user_id": user_id}
        for field, value in (
            ("name", name),
            ("logo_path", logo_path),
            ("position", position),
            ("opacity", opacity),
            ("scale_pct", scale_pct),
            ("margin_x", margin_x),
            ("margin_y", margin_y),
        ):
            if value is not None:
                updates.append(f"{field} = :{field}")
                params[field] = value

        if not updates:
            return await CampaignRepository.get_by_id_for_user(db, campaign_id, user_id)

        updates.append("updated_at = CURRENT_TIMESTAMP")
        result = await db.execute(
            text(
                f"""
                UPDATE campaigns
                SET {', '.join(updates)}
                WHERE id = :campaign_id AND user_id = :user_id
                RETURNING id, user_id, name, logo_path, position, opacity,
                          scale_pct, margin_x, margin_y, created_at, updated_at
                """
            ),
            params,
        )
        row = result.fetchone()
        await db.commit()
        return CampaignRepository._row_to_dict(row) if row else None

    @staticmethod
    async def delete(
        db: AsyncSession, campaign_id: str, user_id: str
    ) -> Optional[Dict[str, Any]]:
        result = await db.execute(
            text(
                """
                DELETE FROM campaigns
                WHERE id = :campaign_id AND user_id = :user_id
                RETURNING id, user_id, name, logo_path, position, opacity,
                          scale_pct, margin_x, margin_y, created_at, updated_at
                """
            ),
            {"campaign_id": campaign_id, "user_id": user_id},
        )
        row = result.fetchone()
        await db.commit()
        return CampaignRepository._row_to_dict(row) if row else None

    @staticmethod
    async def has_active_task_using_logo(
        db: AsyncSession, user_id: str, logo_path: str
    ) -> bool:
        """Return True if an unfinished task references ``logo_path`` in metadata."""
        result = await db.execute(
            text(
                """
                SELECT 1
                FROM tasks
                WHERE user_id = :user_id
                  AND status IN ('pending', 'queued', 'processing')
                  AND source_metadata->'watermark'->>'logo_path' = :logo_path
                LIMIT 1
                """
            ),
            {"user_id": user_id, "logo_path": logo_path},
        )
        return result.scalar() is not None

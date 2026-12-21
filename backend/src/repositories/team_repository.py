"""Team membership and lookup helpers for multi-tenant backend authorization."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


TEAM_MANAGER_ROLES = frozenset({"owner", "admin"})


class TeamRepository:
    """Read-focused team queries used for backend auth, billing, and isolation."""

    @staticmethod
    async def get_member_role(
        db: AsyncSession, team_id: str, user_id: str
    ) -> Optional[str]:
        """Return the user's role in `team_id` ('owner'|'admin'|'member'), or None."""
        if not team_id or not user_id:
            return None
        result = await db.execute(
            text(
                """
                SELECT role
                FROM team_members
                WHERE team_id = :team_id AND user_id = :user_id
                LIMIT 1
                """
            ),
            {"team_id": team_id, "user_id": user_id},
        )
        row = result.fetchone()
        return str(row.role).lower() if row and row.role else None

    @staticmethod
    async def is_member(db: AsyncSession, team_id: str, user_id: str) -> bool:
        return (await TeamRepository.get_member_role(db, team_id, user_id)) is not None

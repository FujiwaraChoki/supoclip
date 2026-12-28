"""
Computers signed in to the desktop app.

The desktop app is an OAuth client of its own (``api/routes/desktop_oauth.py``). It never holds an API key:
it gets an access token for an hour and a refresh token that is swapped for a new one every time it is used.
Only SHA-256 hashes are stored (``desktop_sessions``); signing out deletes the row.
"""

from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..analytics import capture_event
from ..auth_headers import DESKTOP_ACCESS_PREFIX, hash_api_key

REFRESH_PREFIX = "sdr_"
ACCESS_TTL_SECONDS = 3600
# Counted from the last use, so an app that is opened now and then stays signed in.
REFRESH_TTL_SECONDS = 90 * 24 * 3600
# An answer can get lost on the way: the refresh token just replaced works a little longer.
REUSE_GRACE_SECONDS = 60
MAX_SESSIONS_PER_USER = 20


class DesktopSessionError(Exception):
    """The refresh token is no good (any more). ``suspended``: it is, but its account is suspended."""

    def __init__(self, message: str, *, suspended: bool = False):
        super().__init__(message)
        self.suspended = suspended


class DesktopSessionService:
    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _new_tokens() -> Dict[str, Any]:
        return {
            "access_token": DESKTOP_ACCESS_PREFIX + secrets.token_urlsafe(32),
            "refresh_token": REFRESH_PREFIX + secrets.token_urlsafe(48),
            "token_type": "Bearer",
            "expires_in": ACCESS_TTL_SECONDS,
            "scope": "supoclip",
        }

    @staticmethod
    def _stored(tokens: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "access": hash_api_key(tokens["access_token"]), "refresh": hash_api_key(tokens["refresh_token"]),
            "access_ttl": ACCESS_TTL_SECONDS, "refresh_ttl": REFRESH_TTL_SECONDS,
        }

    async def create(self, user_id: str, device: str) -> Dict[str, Any]:
        tokens = self._new_tokens()
        await self.db.execute(
            text(
                """
                INSERT INTO desktop_sessions (id, user_id, device, access_hash, access_expires_at, refresh_hash, expires_at)
                VALUES (:id, :user_id, :device, :access, NOW() + make_interval(secs => :access_ttl),
                        :refresh, NOW() + make_interval(secs => :refresh_ttl))
                """
            ),
            {"id": str(uuid4()), "user_id": user_id, "device": device, **self._stored(tokens)},
        )
        # Old ones make room, so nobody is ever locked out by a limit.
        await self.db.execute(
            text(
                """
                DELETE FROM desktop_sessions
                WHERE user_id = :user_id AND (expires_at <= NOW() OR id NOT IN (
                    SELECT id FROM desktop_sessions WHERE user_id = :user_id
                    ORDER BY last_used_at DESC, created_at DESC LIMIT :most
                ))
                """
            ),
            {"user_id": user_id, "most": MAX_SESSIONS_PER_USER},
        )
        await self.db.commit()
        capture_event(
            "desktop_signed_in", user_id, {"client": "desktop", "device": device},
            set_properties={"desktop_app": True, "desktop_device": device},
        )
        return tokens

    async def refresh(self, refresh_token: str) -> Dict[str, Any]:
        """New tokens for the current refresh token. One that was replaced a while ago was copied: that ends the session."""
        given = hash_api_key(refresh_token)
        row = (
            await self.db.execute(
                text(
                    """
                    SELECT s.id, s.refresh_hash = :given AS current, u.suspended_at IS NOT NULL AS suspended,
                           s.refreshed_at > NOW() - make_interval(secs => :grace) AS just_replaced
                    FROM desktop_sessions s JOIN users u ON u.id = s.user_id
                    WHERE (s.refresh_hash = :given OR s.previous_refresh_hash = :given) AND s.expires_at > NOW()
                    FOR UPDATE OF s
                    """
                ),
                {"given": given, "grace": REUSE_GRACE_SECONDS},
            )
        ).fetchone()
        if row is None:
            await self.db.rollback()
            raise DesktopSessionError("Sign in again.")
        if row.suspended:
            await self.db.rollback()
            raise DesktopSessionError("This account is suspended.", suspended=True)
        if not row.current and not row.just_replaced:
            await self.db.execute(text("DELETE FROM desktop_sessions WHERE id = :id"), {"id": row.id})
            await self.db.commit()
            raise DesktopSessionError("Sign in again.")

        tokens = self._new_tokens()
        await self.db.execute(
            text(
                """
                UPDATE desktop_sessions
                SET access_hash = :access, access_expires_at = NOW() + make_interval(secs => :access_ttl),
                    refresh_hash = :refresh, expires_at = NOW() + make_interval(secs => :refresh_ttl),
                    previous_refresh_hash = :given, last_used_at = NOW(),
                    refreshed_at = CASE WHEN :current THEN NOW() ELSE refreshed_at END
                WHERE id = :id
                """
            ),
            {"id": row.id, "given": given, "current": row.current, **self._stored(tokens)},
        )
        await self.db.commit()
        return tokens

    async def resolve(self, access_token: str) -> Optional[Dict[str, Any]]:
        """``{"user_id": ...}`` of a valid access token, with ``"suspended": True`` when its owner is suspended."""
        row = (
            await self.db.execute(
                text(
                    """
                    SELECT s.id, s.user_id, u.suspended_at IS NOT NULL AS suspended,
                           s.last_used_at < NOW() - INTERVAL '1 minute' AS stale
                    FROM desktop_sessions s JOIN users u ON u.id = s.user_id
                    WHERE s.access_hash = :access AND s.access_expires_at > NOW()
                    """
                ),
                {"access": hash_api_key(access_token)},
            )
        ).fetchone()
        if row is None:
            return None
        if row.stale and not row.suspended:
            await self.db.execute(text("UPDATE desktop_sessions SET last_used_at = NOW() WHERE id = :id"), {"id": row.id})
            await self.db.commit()
        return {"user_id": row.user_id, "suspended": row.suspended}

    async def end_by_token(self, token: str) -> None:
        """Signing out in the app, with either of its tokens."""
        await self.db.execute(
            text("DELETE FROM desktop_sessions WHERE access_hash = :given OR refresh_hash = :given"),
            {"given": hash_api_key(token)},
        )
        await self.db.commit()

    async def list(self, user_id: str) -> List[Dict[str, Any]]:
        rows = await self.db.execute(
            text(
                """
                SELECT id, device, created_at, last_used_at FROM desktop_sessions
                WHERE user_id = :user_id AND expires_at > NOW() ORDER BY last_used_at DESC
                """
            ),
            {"user_id": user_id},
        )
        return [
            {
                "id": row.id, "device": row.device,
                "created_at": row.created_at.isoformat(), "last_used_at": row.last_used_at.isoformat(),
            }
            for row in rows.fetchall()
        ]

    async def end(self, user_id: str, session_id: str) -> bool:
        result = await self.db.execute(
            text("DELETE FROM desktop_sessions WHERE id = :id AND user_id = :user_id RETURNING id"),
            {"id": session_id, "user_id": user_id},
        )
        row = result.fetchone()
        await self.db.commit()
        return row is not None

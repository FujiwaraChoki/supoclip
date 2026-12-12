"""
Social repository - database operations for connected social accounts,
OAuth handshakes, published posts and their performance metrics.

Tokens are stored encrypted (see ``runtime_settings.encrypt_setting_value``);
this layer never decrypts them. Serialized account rows never include token
columns so they are safe to return from API routes.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from ..social.tiktok import UNAUDITED_PRIVATE_ACCOUNT_ERROR, UNAUDITED_PRIVATE_ACCOUNT_MESSAGE

logger = logging.getLogger(__name__)

POST_STATUSES = (
    "scheduled",
    "queued",
    "publishing",
    "published",
    "failed",
    "cancelled",
)
TERMINAL_POST_STATUSES = {"published", "failed", "cancelled"}
CANCELLABLE_POST_STATUSES = ("scheduled", "queued")
RETRYABLE_POST_STATUSES = ("failed", "cancelled")
# Rows a worker may still be acting on; they must not be deleted underneath it.
ACTIVE_POST_STATUSES = ("queued", "publishing")

_ACCOUNT_PUBLIC_COLUMNS = """
    id, user_id, team_id, provider, external_account_id, display_name, username,
    avatar_url, token_expires_at, scopes, metadata, status, last_error,
    created_at, updated_at, revoked_at, last_refreshed_at
"""

_POST_COLUMNS = """
    p.id, p.user_id, p.team_id, p.task_id, p.clip_id, p.social_account_id, p.provider,
    p.status, p.scheduled_for, p.title, p.caption, p.hashtags, p.privacy_level,
    p.media_token, p.media_token_expires_at, p.source_file_path,
    p.pending_handle, p.external_post_id, p.external_url, p.error_message, p.attempts,
    p.claimed_at,
    p.hook_type, p.hook_title, p.virality_score, p.hook_score,
    p.engagement_score, p.value_score, p.shareability_score, p.clip_duration,
    p.published_at, p.last_metrics_at, p.metrics, p.created_at, p.updated_at,
    a.display_name AS account_display_name, a.username AS account_username,
    a.avatar_url AS account_avatar_url, a.status AS account_status
"""

# Where a post sits on the posting calendar.
_CALENDAR_TIME = "COALESCE(p.scheduled_for, p.published_at, p.created_at)"

_POST_UPDATABLE_COLUMNS = {
    "status",
    "scheduled_for",
    "title",
    "caption",
    "hashtags",
    "privacy_level",
    "media_token",
    "media_token_expires_at",
    "source_file_path",
    "pending_handle",
    "external_post_id",
    "external_url",
    "error_message",
    "attempts",
    "published_at",
    "last_metrics_at",
    "metrics",
    "social_account_id",
}


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def present_post_error(provider: str, message: Optional[str]) -> Optional[str]:
    # Older privacy-validation failures guessed the app's audit state. Preserve
    # the actual failure and its history, but do not display that unsupported claim.
    suffix = " (Unaudited TikTok apps can only post privately until TikTok approves the app.)"
    if provider == "tiktok" and message and message.startswith("TikTok does not allow '"):
        return message.removesuffix(suffix)
    # Posts that failed before the readable message existed stored TikTok's raw code.
    if provider == "tiktok" and message and UNAUDITED_PRIVATE_ACCOUNT_ERROR in message:
        return UNAUDITED_PRIVATE_ACCOUNT_MESSAGE
    return message


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


class SocialRepository:
    """Repository for social publishing tables."""

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------
    @staticmethod
    async def upsert_account(
        db: AsyncSession,
        *,
        user_id: str,
        provider: str,
        external_account_id: str,
        display_name: Optional[str],
        username: Optional[str],
        avatar_url: Optional[str],
        access_token_encrypted: str,
        refresh_token_encrypted: Optional[str],
        token_expires_at: Optional[datetime],
        scopes: Optional[str],
        metadata: Dict[str, Any],
        team_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        # A team's account belongs to the team: its user_id is NULL, so it never
        # collides with (or is overwritten by) the same person's personal
        # connection to the same channel. Each scope upserts on its own index.
        if team_id:
            owner_columns = "NULL, :team_id"
            conflict_target = (
                "(team_id, provider, external_account_id) WHERE team_id IS NOT NULL"
            )
        else:
            owner_columns = ":user_id, NULL"
            conflict_target = "(user_id, provider, external_account_id)"
        result = await db.execute(
            text(
                f"""
                INSERT INTO social_accounts (
                    id, user_id, team_id, provider, external_account_id, display_name, username,
                    avatar_url, access_token_encrypted, refresh_token_encrypted,
                    token_expires_at, scopes, metadata, status, last_error,
                    created_at, updated_at, revoked_at, last_refreshed_at
                )
                VALUES (
                    :id, {owner_columns}, :provider, :external_account_id, :display_name, :username,
                    :avatar_url, :access_token_encrypted, :refresh_token_encrypted,
                    :token_expires_at, :scopes, CAST(:metadata AS jsonb), 'active', NULL,
                    NOW(), NOW(), NULL, NOW()
                )
                ON CONFLICT {conflict_target}
                DO UPDATE SET
                    display_name = EXCLUDED.display_name,
                    username = EXCLUDED.username,
                    avatar_url = EXCLUDED.avatar_url,
                    access_token_encrypted = EXCLUDED.access_token_encrypted,
                    refresh_token_encrypted = COALESCE(
                        EXCLUDED.refresh_token_encrypted, social_accounts.refresh_token_encrypted
                    ),
                    token_expires_at = EXCLUDED.token_expires_at,
                    scopes = EXCLUDED.scopes,
                    metadata = social_accounts.metadata || EXCLUDED.metadata,
                    status = 'active',
                    last_error = NULL,
                    revoked_at = NULL,
                    last_refreshed_at = NOW(),
                    api_data_purged_at = NULL,
                    updated_at = NOW()
                RETURNING {_ACCOUNT_PUBLIC_COLUMNS}
                """
            ),
            {
                "id": str(uuid4()),
                "user_id": user_id,
                "team_id": team_id,
                "provider": provider,
                "external_account_id": external_account_id,
                "display_name": display_name,
                "username": username,
                "avatar_url": avatar_url,
                "access_token_encrypted": access_token_encrypted,
                "refresh_token_encrypted": refresh_token_encrypted,
                "token_expires_at": token_expires_at,
                "scopes": scopes,
                "metadata": json.dumps(metadata or {}),
            },
        )
        row = result.fetchone()
        await db.commit()
        return SocialRepository.serialize_account(row)

    @staticmethod
    async def list_accounts(
        db: AsyncSession,
        user_id: str,
        include_revoked: bool = False,
        *,
        team_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        revoked_clause = "" if include_revoked else "AND revoked_at IS NULL"
        scope = "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                SELECT {_ACCOUNT_PUBLIC_COLUMNS}
                FROM social_accounts
                WHERE {scope} {revoked_clause}
                ORDER BY provider ASC, created_at ASC
                """
            ),
            {"user_id": user_id, "team_id": team_id},
        )
        return [SocialRepository.serialize_account(row) for row in result.fetchall()]

    @staticmethod
    async def get_account_with_tokens(
        db: AsyncSession, account_id: str
    ) -> Optional[Dict[str, Any]]:
        """Internal: returns the account including encrypted token columns."""
        result = await db.execute(
            text(
                f"""
                SELECT {_ACCOUNT_PUBLIC_COLUMNS},
                       access_token_encrypted, refresh_token_encrypted
                FROM social_accounts
                WHERE id = :id
                """
            ),
            {"id": account_id},
        )
        row = result.fetchone()
        if not row:
            return None
        account = SocialRepository.serialize_account(row)
        account["access_token_encrypted"] = row.access_token_encrypted
        account["refresh_token_encrypted"] = row.refresh_token_encrypted
        return account

    @staticmethod
    async def get_user_account(
        db: AsyncSession,
        user_id: str,
        account_id: str,
        *,
        team_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        scope = "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                SELECT {_ACCOUNT_PUBLIC_COLUMNS}
                FROM social_accounts
                WHERE id = :id AND {scope}
                """
            ),
            {"id": account_id, "user_id": user_id, "team_id": team_id},
        )
        row = result.fetchone()
        return SocialRepository.serialize_account(row) if row else None

    @staticmethod
    async def update_account_tokens(
        db: AsyncSession,
        account_id: str,
        *,
        access_token_encrypted: str,
        refresh_token_encrypted: Optional[str],
        token_expires_at: Optional[datetime],
    ) -> bool:
        """Store refreshed tokens; ``False`` when the account was disconnected meanwhile."""
        result = await db.execute(
            text(
                """
                UPDATE social_accounts
                SET access_token_encrypted = :access_token_encrypted,
                    refresh_token_encrypted = COALESCE(:refresh_token_encrypted, refresh_token_encrypted),
                    token_expires_at = :token_expires_at,
                    status = 'active',
                    last_error = NULL,
                    updated_at = NOW()
                WHERE id = :id AND revoked_at IS NULL
                RETURNING id
                """
            ),
            {
                "id": account_id,
                "access_token_encrypted": access_token_encrypted,
                "refresh_token_encrypted": refresh_token_encrypted,
                "token_expires_at": token_expires_at,
            },
        )
        row = result.fetchone()
        await db.commit()
        return row is not None

    @staticmethod
    async def set_account_status(
        db: AsyncSession, account_id: str, status: str, last_error: Optional[str]
    ) -> None:
        await db.execute(
            text(
                """
                UPDATE social_accounts
                SET status = :status, last_error = :last_error, updated_at = NOW()
                WHERE id = :id AND revoked_at IS NULL
                """
            ),
            {"id": account_id, "status": status, "last_error": last_error},
        )
        await db.commit()

    @staticmethod
    async def revoke_account(
        db: AsyncSession,
        user_id: str,
        account_id: str,
        *,
        team_id: Optional[str] = None,
    ) -> bool:
        scope = "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                UPDATE social_accounts
                SET status = 'revoked',
                    revoked_at = NOW(),
                    access_token_encrypted = '',
                    refresh_token_encrypted = NULL,
                    updated_at = NOW()
                WHERE id = :id AND {scope} AND revoked_at IS NULL
                RETURNING id
                """
            ),
            {"id": account_id, "user_id": user_id, "team_id": team_id},
        )
        row = result.fetchone()
        if row:
            # Scheduled posts can no longer be delivered without credentials.
            await db.execute(
                text(
                    """
                    UPDATE social_posts
                    SET status = 'cancelled',
                        error_message = 'Account disconnected before publishing',
                        updated_at = NOW()
                    WHERE social_account_id = :id AND status IN ('scheduled', 'queued')
                    """
                ),
                {"id": account_id},
            )
        await db.commit()
        return row is not None

    @staticmethod
    async def revoke_account_by_id(
        db: AsyncSession, account_id: str, *, reason: str
    ) -> bool:
        """Disconnect an account on the platform's word (its grant was revoked)."""
        result = await db.execute(
            text(
                """
                UPDATE social_accounts
                SET status = 'revoked',
                    revoked_at = NOW(),
                    access_token_encrypted = '',
                    refresh_token_encrypted = NULL,
                    updated_at = NOW()
                WHERE id = :id AND revoked_at IS NULL
                RETURNING id
                """
            ),
            {"id": account_id},
        )
        row = result.fetchone()
        if row:
            await db.execute(
                text(
                    """
                    UPDATE social_posts
                    SET status = 'cancelled', error_message = :reason, updated_at = NOW()
                    WHERE social_account_id = :id AND status IN ('scheduled', 'queued')
                    """
                ),
                {"id": account_id, "reason": reason},
            )
        await db.commit()
        return row is not None

    @staticmethod
    def serialize_account(row: Any) -> Dict[str, Any]:
        return {
            "id": row.id,
            "user_id": row.user_id,
            "team_id": getattr(row, "team_id", None),
            "provider": row.provider,
            "external_account_id": row.external_account_id,
            "display_name": row.display_name,
            "username": row.username,
            "avatar_url": row.avatar_url,
            "token_expires_at": _iso(row.token_expires_at),
            "scopes": row.scopes,
            "metadata": _json_value(row.metadata) or {},
            "status": row.status,
            "last_error": row.last_error,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
            "revoked_at": _iso(row.revoked_at),
            # When the channel profile was last read from the platform.
            "last_refreshed_at": _iso(getattr(row, "last_refreshed_at", None)),
        }

    # ------------------------------------------------------------------
    # OAuth state
    # ------------------------------------------------------------------
    @staticmethod
    async def create_oauth_state(
        db: AsyncSession,
        *,
        state: str,
        user_id: str,
        provider: str,
        code_verifier: Optional[str],
        redirect_uri: str,
        ttl_seconds: int = 600,
        team_id: Optional[str] = None,
    ) -> None:
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
        await db.execute(
            text(
                """
                INSERT INTO social_oauth_states (
                    state, user_id, team_id, provider, code_verifier, redirect_uri, created_at, expires_at
                )
                VALUES (:state, :user_id, :team_id, :provider, :code_verifier, :redirect_uri, NOW(), :expires_at)
                """
            ),
            {
                "state": state,
                "user_id": user_id,
                "team_id": team_id,
                "provider": provider,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
                "expires_at": expires_at,
            },
        )
        await db.commit()

    @staticmethod
    async def consume_oauth_state(
        db: AsyncSession, state: str
    ) -> Optional[Dict[str, Any]]:
        """Delete and return the state row; ``None`` when unknown or expired."""
        result = await db.execute(
            text(
                """
                DELETE FROM social_oauth_states
                WHERE state = :state
                RETURNING state, user_id, team_id, provider, code_verifier, redirect_uri, expires_at
                """
            ),
            {"state": state},
        )
        row = result.fetchone()
        await db.commit()
        if not row:
            return None
        expires_at = row.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at is not None and expires_at < datetime.now(timezone.utc):
            return None
        return {
            "state": row.state,
            "user_id": row.user_id,
            "team_id": getattr(row, "team_id", None),
            "provider": row.provider,
            "code_verifier": row.code_verifier,
            "redirect_uri": row.redirect_uri,
        }

    @staticmethod
    async def purge_expired_oauth_states(db: AsyncSession) -> int:
        result = await db.execute(
            text("DELETE FROM social_oauth_states WHERE expires_at < NOW() RETURNING state")
        )
        rows = result.fetchall()
        await db.commit()
        return len(rows)

    # ------------------------------------------------------------------
    # Posts
    # ------------------------------------------------------------------
    @staticmethod
    async def create_post(
        db: AsyncSession,
        *,
        user_id: str,
        task_id: Optional[str],
        clip_id: Optional[str],
        social_account_id: str,
        provider: str,
        status: str,
        scheduled_for: Optional[datetime],
        title: Optional[str],
        caption: Optional[str],
        hashtags: List[str],
        privacy_level: str,
        media_token: Optional[str],
        source_file_path: Optional[str],
        clip_snapshot: Dict[str, Any],
        team_id: Optional[str] = None,
        post_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        post_id = post_id or str(uuid4())
        await db.execute(
            text(
                """
                INSERT INTO social_posts (
                    id, user_id, team_id, task_id, clip_id, social_account_id, provider, status,
                    scheduled_for, title, caption, hashtags, privacy_level, media_token,
                    source_file_path, hook_type, hook_title, virality_score, hook_score,
                    engagement_score, value_score, shareability_score, clip_duration,
                    created_at, updated_at
                )
                VALUES (
                    :id, :user_id, :team_id, :task_id, :clip_id, :social_account_id, :provider, :status,
                    :scheduled_for, :title, :caption, :hashtags, :privacy_level, :media_token,
                    :source_file_path, :hook_type, :hook_title, :virality_score, :hook_score,
                    :engagement_score, :value_score, :shareability_score, :clip_duration,
                    NOW(), NOW()
                )
                """
            ),
            {
                "id": post_id,
                "user_id": user_id,
                "team_id": team_id,
                "task_id": task_id,
                "clip_id": clip_id,
                "social_account_id": social_account_id,
                "provider": provider,
                "status": status,
                "scheduled_for": scheduled_for,
                "title": title,
                "caption": caption,
                "hashtags": list(hashtags or []),
                "privacy_level": privacy_level,
                "media_token": media_token,
                "source_file_path": source_file_path,
                "hook_type": clip_snapshot.get("hook_type"),
                "hook_title": clip_snapshot.get("hook_title"),
                "virality_score": clip_snapshot.get("virality_score"),
                "hook_score": clip_snapshot.get("hook_score"),
                "engagement_score": clip_snapshot.get("engagement_score"),
                "value_score": clip_snapshot.get("value_score"),
                "shareability_score": clip_snapshot.get("shareability_score"),
                "clip_duration": clip_snapshot.get("duration"),
            },
        )
        await db.commit()
        post = await SocialRepository.get_post(db, post_id)
        assert post is not None
        return post

    @staticmethod
    async def create_post_once(
        db: AsyncSession,
        *,
        post_id: str,
        duplicate_window: Optional[timedelta],
        keyed: bool = False,
        **fields: Any,
    ) -> tuple[Dict[str, Any], bool]:
        """Insert a post unless this request already made one: ``(post, created)``.

        A transaction-scoped advisory lock per user serializes creates, so two
        racing requests see each other's row. The lock is held until
        ``create_post`` commits. An existing ``post_id`` (an idempotency key
        replay) is returned as is. With ``duplicate_window``, a live post of the
        same clip to the same account and time made inside the window is
        returned instead of a second one. When ``keyed`` (``post_id`` came from
        an idempotency key), that key is remembered for the returned post so a
        later replay of it gets the same post, not a new one.
        """
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"social_post_create:{fields['user_id']}"},
        )
        existing = await SocialRepository.get_post_for_key(db, post_id)
        if existing is not None:
            await db.commit()
            return existing, False
        if duplicate_window is not None:
            result = await db.execute(
                text(
                    """
                    SELECT id FROM social_posts
                    WHERE user_id = :user_id
                      AND clip_id = :clip_id
                      AND social_account_id = :social_account_id
                      AND provider = :provider
                      AND scheduled_for IS NOT DISTINCT FROM CAST(:scheduled_for AS TIMESTAMPTZ)
                      AND status IN ('scheduled', 'queued', 'publishing', 'published')
                      AND created_at > NOW() - make_interval(secs => :window)
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                ),
                {
                    "user_id": fields["user_id"],
                    "clip_id": fields["clip_id"],
                    "social_account_id": fields["social_account_id"],
                    "provider": fields["provider"],
                    "scheduled_for": fields["scheduled_for"],
                    "window": duplicate_window.total_seconds(),
                },
            )
            duplicate_id = result.scalar()
            if duplicate_id is not None:
                duplicate = await SocialRepository.get_post(db, duplicate_id)
                if keyed:
                    await db.execute(
                        text(
                            """
                            INSERT INTO social_post_idempotency_keys (key_id, user_id, post_id)
                            VALUES (:key_id, :user_id, :post_id)
                            ON CONFLICT (key_id) DO NOTHING
                            """
                        ),
                        {"key_id": post_id, "user_id": fields["user_id"], "post_id": duplicate_id},
                    )
                await db.commit()
                assert duplicate is not None
                return duplicate, False
        post = await SocialRepository.create_post(db, post_id=post_id, **fields)
        return post, True

    @staticmethod
    async def get_post_for_key(db: AsyncSession, key_id: str) -> Optional[Dict[str, Any]]:
        """The post an idempotency key made, or the one it was answered with."""
        post = await SocialRepository.get_post(db, key_id)
        if post is not None:
            return post
        result = await db.execute(
            text("SELECT post_id FROM social_post_idempotency_keys WHERE key_id = :key_id"),
            {"key_id": key_id},
        )
        mapped = result.scalar()
        return await SocialRepository.get_post(db, mapped) if mapped else None

    @staticmethod
    async def get_post(db: AsyncSession, post_id: str) -> Optional[Dict[str, Any]]:
        result = await db.execute(
            text(
                f"""
                SELECT {_POST_COLUMNS}
                FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.id = :id
                """
            ),
            {"id": post_id},
        )
        row = result.fetchone()
        return SocialRepository.serialize_post(row) if row else None

    @staticmethod
    async def get_user_post(
        db: AsyncSession,
        user_id: str,
        post_id: str,
        *,
        team_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        post = await SocialRepository.get_post(db, post_id)
        if not post:
            return None
        if team_id:
            return post if post.get("team_id") == team_id else None
        if post.get("team_id") is not None or post.get("user_id") != user_id:
            return None
        return post

    @staticmethod
    async def get_post_by_media_token(
        db: AsyncSession, media_token: str
    ) -> Optional[Dict[str, Any]]:
        result = await db.execute(
            text(
                f"""
                SELECT {_POST_COLUMNS}
                FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.media_token = :media_token
                """
            ),
            {"media_token": media_token},
        )
        row = result.fetchone()
        return SocialRepository.serialize_post(row) if row else None

    @staticmethod
    async def list_posts(
        db: AsyncSession,
        user_id: str,
        *,
        task_id: Optional[str] = None,
        clip_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
        team_id: Optional[str] = None,
        starts_at: Optional[datetime] = None,
        ends_at: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Posts newest first, or in calendar order when a window is given.

        A post sits on the calendar at its scheduled time, else when it was
        published, else when it was created (queued, failed).
        """
        clauses = ["p.team_id = :team_id"] if team_id else ["p.user_id = :user_id", "p.team_id IS NULL"]
        params: Dict[str, Any] = {
            "user_id": user_id,
            "team_id": team_id,
            "limit": max(1, min(limit, 500)),
        }
        if task_id:
            clauses.append("p.task_id = :task_id")
            params["task_id"] = task_id
        if clip_id:
            clauses.append("p.clip_id = :clip_id")
            params["clip_id"] = clip_id
        if status:
            clauses.append("p.status = :status")
            params["status"] = status
        order = "p.created_at DESC"
        if starts_at is not None or ends_at is not None:
            when = _CALENDAR_TIME
            if starts_at is not None:
                clauses.append(f"{when} >= :starts_at")
                params["starts_at"] = starts_at
            if ends_at is not None:
                clauses.append(f"{when} < :ends_at")
                params["ends_at"] = ends_at
            order = f"{when} ASC, p.created_at ASC"
        result = await db.execute(
            text(
                f"""
                SELECT {_POST_COLUMNS}
                FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE {' AND '.join(clauses)}
                ORDER BY {order}
                LIMIT :limit
                """
            ),
            params,
        )
        return [SocialRepository.serialize_post(row) for row in result.fetchall()]

    @staticmethod
    async def update_post(
        db: AsyncSession, post_id: str, *, publishing_attempt: Optional[int] = None, **fields: Any
    ) -> bool:
        unknown = set(fields) - _POST_UPDATABLE_COLUMNS
        if unknown:
            raise ValueError(f"Cannot update social post columns: {sorted(unknown)}")
        if not fields:
            return False
        assignments = []
        params: Dict[str, Any] = {"id": post_id}
        for column, value in fields.items():
            if column == "metrics":
                assignments.append("metrics = CAST(:metrics AS jsonb)")
                params["metrics"] = json.dumps(value) if value is not None else None
            elif column == "hashtags":
                assignments.append("hashtags = :hashtags")
                params["hashtags"] = list(value or [])
            else:
                assignments.append(f"{column} = :{column}")
                params[column] = value
        assignments.append("updated_at = NOW()")
        condition = "id = :id"
        if publishing_attempt is not None:
            condition += " AND status = 'publishing' AND attempts = :attempt"
            params["attempt"] = publishing_attempt
        result = await db.execute(
            text(f"UPDATE social_posts SET {', '.join(assignments)} WHERE {condition} RETURNING id"),
            params,
        )
        updated = result.first() is not None
        await db.commit()
        return updated

    @staticmethod
    async def delete_post(
        db: AsyncSession,
        user_id: str,
        post_id: str,
        *,
        team_id: Optional[str] = None,
    ) -> bool:
        """Delete a post the worker is not acting on; ``False`` otherwise."""
        scope = "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                DELETE FROM social_posts
                WHERE id = :id AND {scope}
                  AND status NOT IN ('queued', 'publishing')
                RETURNING id
                """
            ),
            {"id": post_id, "user_id": user_id, "team_id": team_id},
        )
        row = result.fetchone()
        await db.commit()
        return row is not None

    @staticmethod
    async def claim_post(
        db: AsyncSession, post_id: str, *, media_token_expires_at: datetime
    ) -> Optional[Dict[str, Any]]:
        """
        Atomically move a ``queued`` post to ``publishing``.

        Exactly one worker can win the claim. ``None`` means another worker
        already claimed it or it left the queue (cancelled, deleted, ...), and
        the caller must not upload anything. ``source_file_path`` becomes the
        clip's current file, or NULL when the clip was deleted.
        """
        result = await db.execute(
            text(
                """
                UPDATE social_posts
                SET status = 'publishing',
                    attempts = attempts + 1,
                    claimed_at = NOW(),
                    error_message = NULL,
                    media_token_expires_at = :media_token_expires_at,
                    -- Publish the clip's current render, not the one that
                    -- existed when the post was created (edits replace it).
                    -- While publishing, media cleanup keeps this file.
                    source_file_path = CASE
                        WHEN pending_handle IS NULL THEN (
                            SELECT c.file_path FROM generated_clips c
                            WHERE c.id = social_posts.clip_id
                        )
                        ELSE source_file_path
                    END,
                    updated_at = NOW()
                WHERE id = :id AND status = 'queued'
                RETURNING id
                """
            ),
            {"id": post_id, "media_token_expires_at": media_token_expires_at},
        )
        row = result.fetchone()
        await db.commit()
        if not row:
            return None
        return await SocialRepository.get_post(db, post_id)

    @staticmethod
    async def cancel_unpublished_for_clips(
        db: AsyncSession, *, clip_id: Optional[str] = None, task_id: Optional[str] = None
    ) -> None:
        """
        Cancel scheduled/queued posts of clips about to be deleted.

        Runs inside the caller's transaction, before the clip rows go, so a
        post never outlives its media. A missing table (worker deployed before
        the API migrated) must not break clip deletion.
        """
        if clip_id:
            clause, params = "clip_id = :clip_id", {"clip_id": clip_id}
        elif task_id:
            clause = "clip_id IN (SELECT id FROM generated_clips WHERE task_id = :task_id)"
            params = {"task_id": task_id}
        else:
            return
        try:
            async with db.begin_nested():
                await db.execute(
                    text(
                        f"""
                        UPDATE social_posts
                        SET status = 'cancelled',
                            error_message = 'The clip was deleted before publishing.',
                            updated_at = NOW()
                        WHERE {clause} AND status IN ('scheduled', 'queued')
                        """
                    ),
                    params,
                )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                raise

    @staticmethod
    async def cancel_post(
        db: AsyncSession,
        user_id: str,
        post_id: str,
        *,
        team_id: Optional[str] = None,
    ) -> bool:
        """Cancel a post that has not been claimed yet; ``False`` if it moved on."""
        scope = "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                UPDATE social_posts
                SET status = 'cancelled', updated_at = NOW()
                WHERE id = :id AND {scope}
                  AND status IN ('scheduled', 'queued')
                RETURNING id
                """
            ),
            {"id": post_id, "user_id": user_id, "team_id": team_id},
        )
        row = result.fetchone()
        await db.commit()
        return row is not None

    @staticmethod
    async def update_scheduled_post(
        db: AsyncSession,
        user_id: str,
        post_id: str,
        *,
        fields: Dict[str, Any],
        team_id: Optional[str] = None,
    ) -> bool:
        """Change a post that is still waiting for its time; ``False`` once it moved on.

        Conditional on ``status = 'scheduled'``, so the dispatcher claiming it at
        the same moment wins cleanly: the post goes out unchanged instead of half-edited.
        """
        allowed = {"scheduled_for", "title", "caption", "hashtags"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Cannot edit scheduled post columns: {sorted(unknown)}")
        scope = "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        params: Dict[str, Any] = {"id": post_id, "user_id": user_id, "team_id": team_id}
        assignments = []
        for column, value in fields.items():
            params[column] = list(value or []) if column == "hashtags" else value
            assignments.append(f"{column} = :{column}")
        assignments.append("updated_at = NOW()")
        result = await db.execute(
            text(
                f"""
                UPDATE social_posts
                SET {', '.join(assignments)}
                WHERE id = :id AND {scope} AND status = 'scheduled'
                RETURNING id
                """
            ),
            params,
        )
        row = result.fetchone()
        await db.commit()
        return row is not None

    @staticmethod
    async def requeue_post(
        db: AsyncSession,
        user_id: str,
        post_id: str,
        *,
        media_token: str,
        team_id: Optional[str] = None,
    ) -> Optional[int]:
        """
        Move a failed or cancelled post back to ``queued``.

        Returns the post's attempt count when this call made the transition,
        ``None`` when the post was not retryable (e.g. a concurrent retry won).
        ``pending_handle`` is kept: an upload the platform accepted must only
        be polled again, never uploaded twice.
        """
        scope = "team_id = :team_id" if team_id else "user_id = :user_id AND team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                UPDATE social_posts
                SET status = 'queued',
                    error_message = NULL,
                    scheduled_for = NULL,
                    media_token = COALESCE(media_token, :media_token),
                    updated_at = NOW()
                WHERE id = :id AND {scope}
                  AND status IN ('failed', 'cancelled')
                  AND social_account_id IS NOT NULL
                RETURNING attempts
                """
            ),
            {"id": post_id, "user_id": user_id, "team_id": team_id, "media_token": media_token},
        )
        row = result.fetchone()
        await db.commit()
        return int(row.attempts or 0) if row else None

    @staticmethod
    async def fail_stale_publishing(
        db: AsyncSession, *, older_than_seconds: int, message: str
    ) -> List[str]:
        """
        Fail posts stuck in ``publishing`` without an upload handle.

        A worker that died or was cancelled mid-upload leaves the post here.
        The platform may or may not have the video, so it is never uploaded
        again automatically; the user decides after checking their account.
        """
        result = await db.execute(
            text(
                """
                UPDATE social_posts
                SET status = 'failed', error_message = :message, updated_at = NOW()
                WHERE status = 'publishing'
                  AND pending_handle IS NULL
                  AND COALESCE(claimed_at, updated_at) < NOW() - make_interval(secs => CAST(:seconds AS integer))
                RETURNING id
                """
            ),
            {"seconds": older_than_seconds, "message": message},
        )
        ids = [row.id for row in result.fetchall()]
        await db.commit()
        return ids

    @staticmethod
    async def claim_due_scheduled_posts(
        db: AsyncSession, limit: int = 50
    ) -> List[str]:
        """Atomically move due scheduled posts to ``queued`` and return their ids."""
        result = await db.execute(
            text(
                """
                UPDATE social_posts
                SET status = 'queued', updated_at = NOW()
                WHERE id IN (
                    SELECT id FROM social_posts
                    WHERE status = 'scheduled'
                      AND scheduled_for IS NOT NULL
                      AND scheduled_for <= NOW()
                    ORDER BY scheduled_for ASC
                    LIMIT :limit
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id
                """
            ),
            {"limit": limit},
        )
        ids = [row.id for row in result.fetchall()]
        await db.commit()
        return ids

    @staticmethod
    async def list_posts_for_metrics_refresh(
        db: AsyncSession,
        *,
        refreshed_before: datetime,
        max_age_days: int,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        result = await db.execute(
            text(
                f"""
                SELECT {_POST_COLUMNS}
                FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.status = 'published'
                  AND p.external_post_id IS NOT NULL
                  AND p.social_account_id IS NOT NULL
                  AND a.revoked_at IS NULL
                  AND a.status = 'active'
                  AND p.published_at >= NOW() - (:max_age_days * INTERVAL '1 day')
                  AND (p.last_metrics_at IS NULL OR p.last_metrics_at <= :refreshed_before)
                ORDER BY p.last_metrics_at ASC NULLS FIRST
                LIMIT :limit
                """
            ),
            {
                "refreshed_before": refreshed_before,
                "max_age_days": max_age_days,
                "limit": limit,
            },
        )
        return [SocialRepository.serialize_post(row) for row in result.fetchall()]

    @staticmethod
    async def list_pending_publishes(
        db: AsyncSession, limit: int = 100
    ) -> List[Dict[str, Any]]:
        """Posts whose platform accepted the upload but has not surfaced a post id yet."""
        result = await db.execute(
            text(
                f"""
                SELECT {_POST_COLUMNS}
                FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.status = 'publishing'
                  AND p.external_post_id IS NULL
                  AND p.pending_handle IS NOT NULL
                ORDER BY p.updated_at ASC
                LIMIT :limit
                """
            ),
            {"limit": limit},
        )
        return [SocialRepository.serialize_post(row) for row in result.fetchall()]

    @staticmethod
    async def get_post_notification_context(
        db: AsyncSession, post_id: str
    ) -> Optional[Dict[str, Any]]:
        result = await db.execute(
            text(
                """
                SELECT
                    p.id,
                    p.task_id,
                    p.clip_id,
                    p.provider,
                    p.title,
                    p.hook_title,
                    p.external_url,
                    p.publish_notification_sent_at,
                    u.notify_on_publish,
                    u.email AS user_email,
                    u.name AS user_name,
                    u.first_name AS user_first_name,
                    a.display_name AS account_display_name,
                    a.username AS account_username
                FROM social_posts p
                JOIN users u ON u.id = p.user_id
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.id = :post_id
                """
            ),
            {"post_id": post_id},
        )
        row = result.fetchone()
        # Release the read transaction before waiting on the mail provider.
        await db.commit()
        if not row:
            return None
        return {
            "post_id": row.id,
            "task_id": getattr(row, "task_id", None),
            "clip_id": getattr(row, "clip_id", None),
            "provider": row.provider,
            "title": getattr(row, "title", None),
            "hook_title": getattr(row, "hook_title", None),
            "external_url": getattr(row, "external_url", None),
            "publish_notification_sent_at": getattr(
                row, "publish_notification_sent_at", None
            ),
            "notify_on_publish": getattr(row, "notify_on_publish", False),
            "user_email": getattr(row, "user_email", None),
            "user_name": getattr(row, "user_name", None),
            "user_first_name": getattr(row, "user_first_name", None),
            "account_display_name": getattr(row, "account_display_name", None),
            "account_username": getattr(row, "account_username", None),
        }

    @staticmethod
    async def mark_publish_notification_sent(
        db: AsyncSession, post_id: str
    ) -> bool:
        result = await db.execute(
            text(
                """
                UPDATE social_posts
                SET publish_notification_sent_at = NOW(),
                    updated_at = NOW()
                WHERE id = :post_id
                  AND publish_notification_sent_at IS NULL
                RETURNING publish_notification_sent_at
                """
            ),
            {"post_id": post_id},
        )
        await db.commit()
        return result.fetchone() is not None

    @staticmethod
    def serialize_post(row: Any) -> Dict[str, Any]:
        metrics = _json_value(row.metrics)
        return {
            "id": row.id,
            "user_id": row.user_id,
            "team_id": getattr(row, "team_id", None),
            "task_id": row.task_id,
            "clip_id": row.clip_id,
            "social_account_id": row.social_account_id,
            "provider": row.provider,
            "status": row.status,
            "scheduled_for": _iso(row.scheduled_for),
            "title": row.title,
            "caption": row.caption,
            "hashtags": list(row.hashtags or []),
            "privacy_level": row.privacy_level,
            "media_token": row.media_token,
            "media_token_expires_at": _iso(row.media_token_expires_at),
            "source_file_path": row.source_file_path,
            "pending_handle": row.pending_handle,
            "external_post_id": row.external_post_id,
            "external_url": row.external_url,
            "error_message": present_post_error(row.provider, row.error_message),
            "attempts": row.attempts,
            "claimed_at": _iso(row.claimed_at),
            "hook_type": row.hook_type,
            "hook_title": row.hook_title,
            "virality_score": row.virality_score,
            "hook_score": row.hook_score,
            "engagement_score": row.engagement_score,
            "value_score": row.value_score,
            "shareability_score": row.shareability_score,
            "clip_duration": row.clip_duration,
            "published_at": _iso(row.published_at),
            "last_metrics_at": _iso(row.last_metrics_at),
            "metrics": metrics,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
            "account": {
                "display_name": row.account_display_name,
                "username": row.account_username,
                "avatar_url": row.account_avatar_url,
                "status": row.account_status,
            },
        }

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------
    @staticmethod
    async def insert_metrics(
        db: AsyncSession, post_id: str, metrics: Dict[str, Any], raw: Optional[Dict[str, Any]]
    ) -> None:
        await db.execute(
            text(
                """
                INSERT INTO social_post_metrics (
                    id, post_id, captured_at, views, likes, comments, shares, saves, raw
                )
                VALUES (
                    :id, :post_id, NOW(), :views, :likes, :comments, :shares, :saves,
                    CAST(:raw AS jsonb)
                )
                """
            ),
            {
                "id": str(uuid4()),
                "post_id": post_id,
                "views": metrics.get("views"),
                "likes": metrics.get("likes"),
                "comments": metrics.get("comments"),
                "shares": metrics.get("shares"),
                "saves": metrics.get("saves"),
                "raw": json.dumps(raw or {}, default=str),
            },
        )
        await db.execute(
            text(
                """
                UPDATE social_posts
                SET metrics = CAST(:metrics AS jsonb), last_metrics_at = NOW(), updated_at = NOW()
                WHERE id = :id
                """
            ),
            {"id": post_id, "metrics": json.dumps(metrics, default=str)},
        )
        await db.commit()

    @staticmethod
    async def list_metrics_history(
        db: AsyncSession, post_id: str, limit: int = 100
    ) -> List[Dict[str, Any]]:
        result = await db.execute(
            text(
                """
                SELECT captured_at, views, likes, comments, shares, saves
                FROM social_post_metrics
                WHERE post_id = :post_id
                ORDER BY captured_at DESC
                LIMIT :limit
                """
            ),
            {"post_id": post_id, "limit": limit},
        )
        return [
            {
                "captured_at": _iso(row.captured_at),
                "views": row.views,
                "likes": row.likes,
                "comments": row.comments,
                "shares": row.shares,
                "saves": row.saves,
            }
            for row in result.fetchall()
        ]

    # ------------------------------------------------------------------
    # Performance aggregates (the feedback loop)
    # ------------------------------------------------------------------
    @staticmethod
    async def get_performance_by_hook_type(
        db: AsyncSession, user_id: str, *, team_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        scope = "p.team_id = :team_id" if team_id else "p.user_id = :user_id AND p.team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                SELECT
                    COALESCE(NULLIF(p.hook_type, ''), 'none') AS hook_type,
                    COUNT(*) AS posts,
                    AVG((p.metrics->>'views')::numeric) AS avg_views,
                    PERCENTILE_CONT(0.5) WITHIN GROUP (
                        ORDER BY (p.metrics->>'views')::numeric
                    ) AS median_views,
                    AVG((p.metrics->>'likes')::numeric) AS avg_likes,
                    AVG((p.metrics->>'comments')::numeric) AS avg_comments,
                    AVG((p.metrics->>'shares')::numeric) AS avg_shares,
                    AVG(p.clip_duration) AS avg_duration,
                    AVG(p.virality_score) AS avg_predicted_score,
                    AVG(
                        CASE
                            WHEN COALESCE((p.metrics->>'views')::numeric, 0) > 0 THEN
                                (
                                    COALESCE((p.metrics->>'likes')::numeric, 0)
                                    + COALESCE((p.metrics->>'comments')::numeric, 0)
                                    + COALESCE((p.metrics->>'shares')::numeric, 0)
                                ) / (p.metrics->>'views')::numeric
                            ELSE NULL
                        END
                    ) AS avg_engagement_rate
                FROM social_posts p
                WHERE {scope}
                  AND p.status = 'published'
                  AND p.metrics IS NOT NULL
                  AND (p.metrics->>'views') IS NOT NULL
                GROUP BY COALESCE(NULLIF(p.hook_type, ''), 'none')
                ORDER BY avg_views DESC NULLS LAST
                """
            ),
            {"user_id": user_id, "team_id": team_id},
        )
        return [
            {
                "hook_type": row.hook_type,
                "posts": int(row.posts or 0),
                "avg_views": _to_float(row.avg_views),
                "median_views": _to_float(row.median_views),
                "avg_likes": _to_float(row.avg_likes),
                "avg_comments": _to_float(row.avg_comments),
                "avg_shares": _to_float(row.avg_shares),
                "avg_duration": _to_float(row.avg_duration),
                "avg_predicted_score": _to_float(row.avg_predicted_score),
                "avg_engagement_rate": _to_float(row.avg_engagement_rate),
            }
            for row in result.fetchall()
        ]

    @staticmethod
    async def get_performance_by_provider(
        db: AsyncSession, user_id: str, *, team_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        scope = "p.team_id = :team_id" if team_id else "p.user_id = :user_id AND p.team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                SELECT
                    p.provider,
                    COUNT(*) AS posts,
                    COUNT(*) FILTER (WHERE p.metrics IS NOT NULL) AS measured_posts,
                    SUM((p.metrics->>'views')::numeric) AS total_views,
                    AVG((p.metrics->>'views')::numeric) AS avg_views,
                    SUM((p.metrics->>'likes')::numeric) AS total_likes,
                    SUM((p.metrics->>'comments')::numeric) AS total_comments,
                    SUM((p.metrics->>'shares')::numeric) AS total_shares,
                    -- The stalest of these numbers: every one is at least this fresh.
                    MIN(p.last_metrics_at) FILTER (WHERE p.metrics IS NOT NULL) AS last_refreshed_at
                FROM social_posts p
                WHERE {scope} AND p.status = 'published'
                GROUP BY p.provider
                ORDER BY total_views DESC NULLS LAST
                """
            ),
            {"user_id": user_id, "team_id": team_id},
        )
        return [
            {
                "provider": row.provider,
                "posts": int(row.posts or 0),
                "measured_posts": int(row.measured_posts or 0),
                "total_views": _to_float(row.total_views),
                "avg_views": _to_float(row.avg_views),
                "total_likes": _to_float(row.total_likes),
                "total_comments": _to_float(row.total_comments),
                "total_shares": _to_float(row.total_shares),
                "last_refreshed_at": _iso(row.last_refreshed_at),
            }
            for row in result.fetchall()
        ]

    @staticmethod
    async def get_daily_new_views(
        db: AsyncSession, user_id: str, *, days: int, team_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Views gained per UTC day and platform over the last ``days`` days.

        Snapshots hold cumulative counts, so each post's last snapshot of a day
        is compared with its previous day's; the first measured day counts
        everything gained since publishing. Differences are computed over the
        full history before the window is applied. YouTube snapshots are only
        kept for 30 days, so for a YouTube post published before that the
        first kept snapshot is a baseline, not a day's gain.
        """
        scope = "p.team_id = :team_id" if team_id else "p.user_id = :user_id AND p.team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                WITH daily AS (
                    SELECT m.post_id, p.provider,
                           (p.provider = 'youtube'
                            AND COALESCE(p.published_at, p.created_at) < NOW() - INTERVAL '30 days') AS trimmed,
                           (m.captured_at AT TIME ZONE 'UTC')::date AS day,
                           MAX(m.views) AS views
                    FROM social_post_metrics m
                    JOIN social_posts p ON p.id = m.post_id
                    WHERE {scope} AND m.views IS NOT NULL
                    GROUP BY m.post_id, p.provider, trimmed, day
                ), deltas AS (
                    SELECT provider, day,
                           CASE
                               WHEN trimmed AND LAG(views) OVER w IS NULL THEN 0
                               ELSE GREATEST(views - COALESCE(LAG(views) OVER w, 0), 0)
                           END AS new_views
                    FROM daily
                    WINDOW w AS (PARTITION BY post_id ORDER BY day)
                )
                SELECT day, provider, SUM(new_views) AS views
                FROM deltas
                WHERE day > (NOW() AT TIME ZONE 'UTC')::date - CAST(:days AS INTEGER)
                GROUP BY day, provider
                ORDER BY day, provider
                """
            ),
            {"user_id": user_id, "team_id": team_id, "days": days},
        )
        return [
            {"day": row.day, "provider": row.provider, "views": int(row.views or 0)}
            for row in result.fetchall()
        ]

    @staticmethod
    async def get_duration_performance(
        db: AsyncSession, user_id: str, *, team_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Average views by clip-length bucket, to learn what length lands."""
        scope = "p.team_id = :team_id" if team_id else "p.user_id = :user_id AND p.team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                SELECT
                    CASE
                        WHEN p.clip_duration < 20 THEN 'under_20s'
                        WHEN p.clip_duration < 35 THEN '20_to_35s'
                        WHEN p.clip_duration < 50 THEN '35_to_50s'
                        ELSE 'over_50s'
                    END AS bucket,
                    COUNT(*) AS posts,
                    AVG((p.metrics->>'views')::numeric) AS avg_views
                FROM social_posts p
                WHERE {scope}
                  AND p.status = 'published'
                  AND p.clip_duration IS NOT NULL
                  AND (p.metrics->>'views') IS NOT NULL
                GROUP BY 1
                ORDER BY avg_views DESC NULLS LAST
                """
            ),
            {"user_id": user_id, "team_id": team_id},
        )
        return [
            {
                "bucket": row.bucket,
                "posts": int(row.posts or 0),
                "avg_views": _to_float(row.avg_views),
            }
            for row in result.fetchall()
        ]

    @staticmethod
    async def get_top_posts(
        db: AsyncSession, user_id: str, limit: int = 5, *, team_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        scope = "p.team_id = :team_id" if team_id else "p.user_id = :user_id AND p.team_id IS NULL"
        result = await db.execute(
            text(
                f"""
                SELECT {_POST_COLUMNS}
                FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE {scope}
                  AND p.status = 'published'
                  AND (p.metrics->>'views') IS NOT NULL
                ORDER BY (p.metrics->>'views')::numeric DESC
                LIMIT :limit
                """
            ),
            {"user_id": user_id, "team_id": team_id, "limit": limit},
        )
        return [SocialRepository.serialize_post(row) for row in result.fetchall()]


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None

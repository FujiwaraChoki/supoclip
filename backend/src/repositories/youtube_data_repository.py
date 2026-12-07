"""
YouTube API data retention: the SQL that deletes, finds and counts stored
YouTube API data (docs/youtube-data-retention.md).

What is YouTube API data here (deleted on disconnect, a revoked grant, or when
it can't be refreshed within 30 days):

- ``social_accounts``: tokens, scopes, token expiry, channel id, title,
  handle, avatar URL and ``metadata`` (all read from Google).
- ``social_posts``: ``external_post_id`` (the video id YouTube returned),
  ``external_url`` (built from it), ``metrics`` and ``last_metrics_at``.
- ``social_post_metrics``: every statistics snapshot, ``raw`` included.
- Creator agent chats: tool results that carried any of the above.

Our own records stay: the account and post ids, owner, provider, status,
timestamps, and what the user wrote or we generated (title, caption,
hashtags, privacy, hook and scores, the clip they came from).

Every function here is idempotent.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

YOUTUBE = "youtube"
# Policy limit (YouTube API Services Developer Policies III.E.4): stored API
# data is refreshed or deleted within this many days. Not configurable.
MAX_AGE_DAYS = 30
SNAPSHOT_DELETE_BATCH = 5000
AGENT_SCRUB_BATCH = 200

# Creator agent tools whose results can carry channel names, video links or
# statistics (agent/tools.py).
AGENT_SOCIAL_TOOLS = (
    "get_overview",
    "get_project",
    "get_calendar",
    "suggest_posting_times",
    "schedule_post",
    "publish_now",
    "update_post",
    "post_action",
    "get_performance",
)
AGENT_SCRUBBED_TEXT = (
    "[Removed: this result held data from a connected platform that is no longer stored. "
    "Call the tool again for current data.]"
)

# A post still holds YouTube API data.
_POST_HAS_API_DATA = """(
    p.metrics IS NOT NULL OR p.last_metrics_at IS NOT NULL
    OR p.external_post_id IS NOT NULL OR p.external_url IS NOT NULL
    OR EXISTS (SELECT 1 FROM social_post_metrics m WHERE m.post_id = p.id)
)"""
# When a post's YouTube data was last confirmed by YouTube. A video id that
# was never refreshed dates from publishing.
_POST_DATA_AT = "COALESCE(p.last_metrics_at, p.published_at, p.created_at)"
# When an account's channel profile was last read from YouTube.
_ACCOUNT_DATA_AT = "COALESCE(a.last_refreshed_at, a.created_at)"


def _days(value: int) -> str:
    return f"make_interval(days => {int(value)})"


class YouTubeDataRepository:
    # ------------------------------------------------------------------
    # Deletion
    # ------------------------------------------------------------------
    @staticmethod
    async def purge_account(db: AsyncSession, account_id: str) -> Optional[Dict[str, Any]]:
        """Delete every piece of YouTube API data held for a disconnected account.

        Only an account that is already revoked (tokens cleared) is touched, so
        a reconnect that won the race keeps its fresh grant. The row stays as a
        tombstone with our own fields; its channel id is replaced so the same
        channel can be connected again as a new row.
        """
        row = (
            await db.execute(
                text(
                    """
                    UPDATE social_accounts
                    SET external_account_id = 'purged:' || id,
                        display_name = NULL,
                        username = NULL,
                        avatar_url = NULL,
                        metadata = '{}'::jsonb,
                        scopes = NULL,
                        token_expires_at = NULL,
                        access_token_encrypted = '',
                        refresh_token_encrypted = NULL,
                        last_error = NULL,
                        last_refreshed_at = NULL,
                        status = 'revoked',
                        api_data_purged_at = COALESCE(api_data_purged_at, NOW()),
                        updated_at = NOW()
                    WHERE id = :id AND provider = :provider AND revoked_at IS NOT NULL
                    RETURNING id, user_id, team_id
                    """
                ),
                {"id": account_id, "provider": YOUTUBE},
            )
        ).fetchone()
        if row is None:
            await db.commit()
            return None
        post_ids = [
            r.id
            for r in (
                await db.execute(
                    text(
                        "SELECT id FROM social_posts WHERE social_account_id = :id AND provider = :provider"
                    ),
                    {"id": account_id, "provider": YOUTUBE},
                )
            ).fetchall()
        ]
        posts, snapshots = await YouTubeDataRepository._purge_posts(db, post_ids)
        await db.commit()
        scrubbed = await YouTubeDataRepository.scrub_agent_results(
            db, user_id=row.user_id, team_id=row.team_id
        )
        return {"account_id": row.id, "posts": posts, "snapshots": snapshots, "agent_results": scrubbed}

    @staticmethod
    async def purge_posts(db: AsyncSession, post_ids: Sequence[str]) -> Dict[str, int]:
        """Delete the YouTube API data of these posts; the posts themselves stay."""
        posts, snapshots = await YouTubeDataRepository._purge_posts(db, list(post_ids))
        await db.commit()
        return {"posts": posts, "snapshots": snapshots}

    @staticmethod
    async def _purge_posts(db: AsyncSession, post_ids: List[str]) -> tuple[int, int]:
        if not post_ids:
            return 0, 0
        snapshots = await db.execute(
            text(
                """
                DELETE FROM social_post_metrics
                WHERE post_id = ANY(:ids)
                  AND post_id IN (SELECT id FROM social_posts WHERE provider = :provider)
                """
            ),
            {"ids": post_ids, "provider": YOUTUBE},
        )
        posts = await db.execute(
            text(
                """
                UPDATE social_posts
                SET metrics = NULL,
                    last_metrics_at = NULL,
                    external_post_id = NULL,
                    external_url = NULL,
                    api_data_purged_at = NOW(),
                    updated_at = NOW()
                WHERE id = ANY(:ids) AND provider = :provider
                  AND (metrics IS NOT NULL OR last_metrics_at IS NOT NULL
                       OR external_post_id IS NOT NULL OR external_url IS NOT NULL)
                """
            ),
            {"ids": post_ids, "provider": YOUTUBE},
        )
        return int(posts.rowcount or 0), int(snapshots.rowcount or 0)

    @staticmethod
    async def delete_old_snapshots(db: AsyncSession, *, max_age_days: int = MAX_AGE_DAYS) -> int:
        """Statistics snapshots can't be refreshed: past the limit they go."""
        deleted = 0
        while True:
            result = await db.execute(
                text(
                    f"""
                    DELETE FROM social_post_metrics
                    WHERE id IN (
                        SELECT m.id FROM social_post_metrics m
                        JOIN social_posts p ON p.id = m.post_id
                        WHERE p.provider = :provider
                          AND m.captured_at < NOW() - {_days(max_age_days)}
                        LIMIT :batch
                    )
                    """
                ),
                {"provider": YOUTUBE, "batch": SNAPSHOT_DELETE_BATCH},
            )
            await db.commit()
            count = int(result.rowcount or 0)
            deleted += count
            if count < SNAPSHOT_DELETE_BATCH:
                return deleted

    # ------------------------------------------------------------------
    # Creator agent chats
    # ------------------------------------------------------------------
    @staticmethod
    async def scrub_agent_results(
        db: AsyncSession,
        *,
        user_id: Optional[str] = None,
        team_id: Optional[str] = None,
        older_than_days: Optional[int] = None,
        dry_run: bool = False,
    ) -> int:
        """Replace social tool results that mention YouTube with a placeholder.

        Scoped to one workspace (a disconnect) or to results older than
        ``older_than_days`` (the sweep). Returns how many results were (or, in
        a dry run, would be) replaced.
        """
        clauses = [
            "m.role = 'user'",
            "m.display->>'kind' = 'tool_results'",
            "m.content::text ILIKE '%youtube%'",
            """EXISTS (
                SELECT 1 FROM jsonb_each(COALESCE(m.display->'cards', '{}'::jsonb)) card
                WHERE jsonb_typeof(card.value) = 'object'
                  AND card.value->>'name' = ANY(:tools)
                  AND NOT card.value ? 'scrubbed'
            )""",
        ]
        params: Dict[str, Any] = {"tools": list(AGENT_SOCIAL_TOOLS), "batch": AGENT_SCRUB_BATCH}
        if team_id:
            clauses.append("c.team_id = :team_id")
            params["team_id"] = team_id
        elif user_id:
            clauses.append("c.user_id = :user_id AND c.team_id IS NULL")
            params["user_id"] = user_id
        if older_than_days is not None:
            clauses.append(f"m.created_at < NOW() - {_days(older_than_days)}")
        last_id = 0
        scrubbed = 0
        while True:
            params["last_id"] = last_id
            rows = (
                await db.execute(
                    text(
                        f"""
                        SELECT m.id, m.content, m.display
                        FROM agent_messages m
                        JOIN agent_conversations c ON c.id = m.conversation_id
                        WHERE m.id > :last_id AND {' AND '.join(clauses)}
                        ORDER BY m.id
                        LIMIT :batch
                        """
                    ),
                    params,
                )
            ).fetchall()
            if not rows:
                break
            for row in rows:
                last_id = row.id
                content, display, count = scrub_tool_results(_json(row.content), _json(row.display))
                if not count:
                    continue
                scrubbed += count
                if dry_run:
                    continue
                await db.execute(
                    text(
                        """
                        UPDATE agent_messages
                        SET content = CAST(:content AS jsonb), display = CAST(:display AS jsonb)
                        WHERE id = :id
                        """
                    ),
                    {"id": row.id, "content": json.dumps(content), "display": json.dumps(display)},
                )
            if not dry_run:
                await db.commit()
        return scrubbed

    # ------------------------------------------------------------------
    # The sweep's work lists
    # ------------------------------------------------------------------
    @staticmethod
    async def revoked_accounts_with_data(db: AsyncSession) -> List[str]:
        rows = await db.execute(
            text(
                """
                SELECT id FROM social_accounts
                WHERE provider = :provider AND revoked_at IS NOT NULL AND api_data_purged_at IS NULL
                ORDER BY revoked_at
                """
            ),
            {"provider": YOUTUBE},
        )
        return [row.id for row in rows.fetchall()]

    @staticmethod
    async def orphaned_post_ids(db: AsyncSession) -> List[str]:
        """Posts with YouTube data whose account is gone or disconnected."""
        rows = await db.execute(
            text(
                f"""
                SELECT p.id FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.provider = :provider
                  AND (a.id IS NULL OR a.revoked_at IS NOT NULL)
                  AND {_POST_HAS_API_DATA}
                """
            ),
            {"provider": YOUTUBE},
        )
        return [row.id for row in rows.fetchall()]

    @staticmethod
    async def accounts_due_for_refresh(db: AsyncSession, *, refresh_after_days: int) -> List[str]:
        """Connected accounts whose profile or any post's data is due, stalest first."""
        rows = await db.execute(
            text(
                f"""
                SELECT a.id FROM social_accounts a
                WHERE a.provider = :provider AND a.revoked_at IS NULL
                  AND (
                    {_ACCOUNT_DATA_AT} < NOW() - {_days(refresh_after_days)}
                    OR EXISTS (
                        SELECT 1 FROM social_posts p
                        WHERE p.social_account_id = a.id AND p.provider = :provider
                          AND {_POST_HAS_API_DATA}
                          AND {_POST_DATA_AT} < NOW() - {_days(refresh_after_days)}
                    )
                  )
                ORDER BY {_ACCOUNT_DATA_AT} ASC
                """
            ),
            {"provider": YOUTUBE},
        )
        return [row.id for row in rows.fetchall()]

    @staticmethod
    async def posts_due_for_refresh(
        db: AsyncSession, account_id: str, *, refresh_after_days: int
    ) -> List[Dict[str, Any]]:
        """Due posts of one account. Without a video id nothing can be refreshed."""
        rows = await db.execute(
            text(
                f"""
                SELECT p.id, p.external_post_id FROM social_posts p
                WHERE p.social_account_id = :account_id AND p.provider = :provider
                  AND {_POST_HAS_API_DATA}
                  AND {_POST_DATA_AT} < NOW() - {_days(refresh_after_days)}
                ORDER BY {_POST_DATA_AT} ASC
                """
            ),
            {"account_id": account_id, "provider": YOUTUBE},
        )
        return [{"id": row.id, "external_post_id": row.external_post_id} for row in rows.fetchall()]

    @staticmethod
    async def expired_account_ids(db: AsyncSession, *, max_age_days: int = MAX_AGE_DAYS) -> List[str]:
        rows = await db.execute(
            text(
                f"""
                SELECT a.id FROM social_accounts a
                WHERE a.provider = :provider AND a.revoked_at IS NULL
                  AND {_ACCOUNT_DATA_AT} < NOW() - {_days(max_age_days)}
                """
            ),
            {"provider": YOUTUBE},
        )
        return [row.id for row in rows.fetchall()]

    @staticmethod
    async def expired_post_ids(db: AsyncSession, *, max_age_days: int = MAX_AGE_DAYS) -> List[str]:
        rows = await db.execute(
            text(
                f"""
                SELECT p.id FROM social_posts p
                WHERE p.provider = :provider AND {_POST_HAS_API_DATA}
                  AND {_POST_DATA_AT} < NOW() - {_days(max_age_days)}
                """
            ),
            {"provider": YOUTUBE},
        )
        return [row.id for row in rows.fetchall()]

    @staticmethod
    async def update_profile(
        db: AsyncSession,
        account_id: str,
        *,
        display_name: Optional[str],
        username: Optional[str],
        avatar_url: Optional[str],
        metadata: Dict[str, Any],
    ) -> bool:
        result = await db.execute(
            text(
                """
                UPDATE social_accounts
                SET display_name = :display_name,
                    username = :username,
                    avatar_url = :avatar_url,
                    metadata = metadata || CAST(:metadata AS jsonb),
                    last_refreshed_at = NOW(),
                    updated_at = NOW()
                WHERE id = :id AND revoked_at IS NULL
                RETURNING id
                """
            ),
            {
                "id": account_id,
                "display_name": display_name,
                "username": username,
                "avatar_url": avatar_url,
                "metadata": json.dumps(metadata or {}),
            },
        )
        stored = result.fetchone() is not None
        await db.commit()
        return stored

    # ------------------------------------------------------------------
    # Dry run
    # ------------------------------------------------------------------
    @staticmethod
    async def counts(db: AsyncSession, *, refresh_after_days: int) -> Dict[str, int]:
        """What one sweep would do, from the database alone (no API calls)."""
        params = {"provider": YOUTUBE}
        due = _days(refresh_after_days)
        limit = _days(MAX_AGE_DAYS)
        queries = {
            "revoked_accounts_to_purge": """
                SELECT COUNT(*) FROM social_accounts a
                WHERE a.provider = :provider AND a.revoked_at IS NOT NULL AND a.api_data_purged_at IS NULL
            """,
            "orphaned_posts_to_purge": f"""
                SELECT COUNT(*) FROM social_posts p
                LEFT JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.provider = :provider AND (a.id IS NULL OR a.revoked_at IS NOT NULL)
                  AND {_POST_HAS_API_DATA}
            """,
            "connected_accounts": """
                SELECT COUNT(*) FROM social_accounts a
                WHERE a.provider = :provider AND a.revoked_at IS NULL
            """,
            "accounts_to_refresh": f"""
                SELECT COUNT(*) FROM social_accounts a
                WHERE a.provider = :provider AND a.revoked_at IS NULL
                  AND ({_ACCOUNT_DATA_AT} < NOW() - {due}
                       OR EXISTS (SELECT 1 FROM social_posts p
                                  WHERE p.social_account_id = a.id AND p.provider = :provider
                                    AND {_POST_HAS_API_DATA} AND {_POST_DATA_AT} < NOW() - {due}))
            """,
            "accounts_needing_reconnect": """
                SELECT COUNT(*) FROM social_accounts a
                WHERE a.provider = :provider AND a.revoked_at IS NULL AND a.status <> 'active'
            """,
            "accounts_past_30_days": f"""
                SELECT COUNT(*) FROM social_accounts a
                WHERE a.provider = :provider AND a.revoked_at IS NULL
                  AND {_ACCOUNT_DATA_AT} < NOW() - {limit}
            """,
            "posts_to_refresh": f"""
                SELECT COUNT(*) FROM social_posts p
                JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.provider = :provider AND a.revoked_at IS NULL
                  AND {_POST_HAS_API_DATA} AND {_POST_DATA_AT} < NOW() - {due}
            """,
            "posts_past_30_days": f"""
                SELECT COUNT(*) FROM social_posts p
                JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.provider = :provider AND a.revoked_at IS NULL
                  AND {_POST_HAS_API_DATA} AND {_POST_DATA_AT} < NOW() - {limit}
            """,
            "posts_without_video_id": f"""
                SELECT COUNT(*) FROM social_posts p
                JOIN social_accounts a ON a.id = p.social_account_id
                WHERE p.provider = :provider AND a.revoked_at IS NULL
                  AND p.external_post_id IS NULL AND {_POST_HAS_API_DATA}
            """,
            "snapshots_to_delete": f"""
                SELECT COUNT(*) FROM social_post_metrics m
                JOIN social_posts p ON p.id = m.post_id
                WHERE p.provider = :provider AND m.captured_at < NOW() - {limit}
            """,
        }
        results: Dict[str, int] = {}
        for key, sql in queries.items():
            results[key] = int((await db.execute(text(sql), params)).scalar() or 0)
        return results


def scrub_tool_results(content: Any, display: Any) -> tuple[Any, Any, int]:
    """Blank social tool results that mention YouTube; mark their cards scrubbed."""
    if not isinstance(content, list) or not isinstance(display, dict):
        return content, display, 0
    cards = display.get("cards") if isinstance(display.get("cards"), dict) else {}
    new_content = []
    new_cards = dict(cards)
    count = 0
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_result":
            new_content.append(block)
            continue
        tool_use_id = block.get("tool_use_id")
        card = cards.get(tool_use_id) if isinstance(cards.get(tool_use_id), dict) else None
        mentions = "youtube" in json.dumps(block).lower() or (
            card is not None and "youtube" in json.dumps(card).lower()
        )
        if card is None or card.get("name") not in AGENT_SOCIAL_TOOLS or card.get("scrubbed") or not mentions:
            new_content.append(block)
            continue
        scrubbed_block = {"type": "tool_result", "tool_use_id": tool_use_id, "content": AGENT_SCRUBBED_TEXT}
        if block.get("is_error"):
            scrubbed_block["is_error"] = True
        new_content.append(scrubbed_block)
        new_cards[tool_use_id] = {"name": card.get("name"), "ok": card.get("ok", True), "scrubbed": True}
        count += 1
    if not count:
        return content, display, 0
    return new_content, {**display, "cards": new_cards}, count


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None

"""
The YouTube API data retention sweep (docs/youtube-data-retention.md).

Every stored YouTube API datum is refreshed while the user's authorization is
valid, or deleted, so none of it is older than 30 days:

1. Disconnected accounts that still hold data are purged.
2. Posts with YouTube data whose account is gone or disconnected are purged.
3. Each connected account whose channel profile or post data is due
   (``YOUTUBE_DATA_REFRESH_AFTER_DAYS``, default 7) is refreshed: its token is
   refreshed (a revoked grant purges the account), its channel profile read
   again, and its posts' statistics read 50 videos per call (a deleted video
   loses its id and statistics).
4. Whatever is still older than 30 days is deleted: the whole connection for
   an account, the YouTube fields for a post. Skipped when the run stopped
   early (quota spent or time up), so accounts nobody tried are not deleted.
5. Statistics snapshots older than 30 days are deleted (they can't be refreshed).
6. Creator agent tool results older than 30 days that mention YouTube are blanked.

A dry run makes no API calls and writes nothing; it reports what a run would
touch.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from ..config import Config, get_config
from ..repositories.youtube_data_repository import MAX_AGE_DAYS, YOUTUBE, YouTubeDataRepository
from ..social import SocialProviderError, get_provider
from ..social.base import redact
from ..social.youtube import VIDEOS_PER_REQUEST
from .social_service import SocialService

logger = logging.getLogger(__name__)

# Transient failures (5xx, rate limits, timeouts) are retried with these waits.
RETRY_DELAYS_SECONDS = (2.0, 8.0)
# One run stops refreshing after this long; the cron job's timeout is 50 minutes.
RUN_BUDGET_SECONDS = 40 * 60


class QuotaExhausted(Exception):
    """The YouTube Data API quota is spent for today; stop calling it."""


class YouTubeDataRetention:
    def __init__(
        self,
        db,
        config: Optional[Config] = None,
        *,
        social: Optional[SocialService] = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        budget_seconds: float = RUN_BUDGET_SECONDS,
    ):
        self.db = db
        self.config = config or get_config()
        self.social = social or SocialService(db, self.config)
        self.repo = YouTubeDataRepository
        self._sleep = sleep
        self._clock = clock
        self.budget_seconds = budget_seconds

    @property
    def refresh_after_days(self) -> int:
        return self.config.youtube_data_refresh_after_days

    # ------------------------------------------------------------------
    async def dry_run(self) -> Dict[str, Any]:
        counts = await self.repo.counts(self.db, refresh_after_days=self.refresh_after_days)
        counts["agent_results_to_scrub"] = await self.repo.scrub_agent_results(
            self.db, older_than_days=MAX_AGE_DAYS, dry_run=True
        )
        report = {
            "dry_run": True,
            "refresh_after_days": self.refresh_after_days,
            "max_age_days": MAX_AGE_DAYS,
            **counts,
        }
        logger.info("YouTube data retention dry run: %s", report)
        return report

    async def run(self) -> Dict[str, Any]:
        started = self._clock()
        report: Dict[str, Any] = {
            "dry_run": False,
            "revoked_accounts_purged": 0,
            "orphaned_posts_purged": 0,
            "accounts_due": 0,
            "accounts_refreshed": 0,
            "accounts_failed": 0,
            "accounts_purged_revoked": 0,
            "accounts_purged_no_channel": 0,
            "posts_refreshed": 0,
            "posts_purged_video_gone": 0,
            "stopped": None,
            "accounts_purged_expired": 0,
            "posts_purged_expired": 0,
            "snapshots_deleted": 0,
            "agent_results_scrubbed": 0,
        }

        # 1. Disconnected accounts that still hold data.
        for account_id in await self.repo.revoked_accounts_with_data(self.db):
            if await self.social.purge_youtube_account(account_id, reason="disconnected earlier"):
                report["revoked_accounts_purged"] += 1

        # 2. Posts left with data after their account went away.
        orphaned = await self.repo.orphaned_post_ids(self.db)
        if orphaned:
            report["orphaned_posts_purged"] = (await self.repo.purge_posts(self.db, orphaned))["posts"]

        # 3. Refresh what is due.
        due = await self.repo.accounts_due_for_refresh(
            self.db, refresh_after_days=self.refresh_after_days
        )
        report["accounts_due"] = len(due)
        provider = get_provider(YOUTUBE, self.config)
        if due and not provider.is_configured:
            # Connected accounts but no OAuth client: a broken deploy, not a
            # reason to delete everyone's connection.
            report["stopped"] = "youtube_not_configured"
            logger.error("YouTube data retention can't refresh: YouTube OAuth is not configured")
        for account_id in due if provider.is_configured else []:
            if self._clock() - started > self.budget_seconds:
                report["stopped"] = "time_budget"
                break
            try:
                outcome = await self._refresh_account(provider, account_id, report)
            except QuotaExhausted:
                report["stopped"] = "quota_exceeded"
                break
            except Exception as exc:  # noqa: BLE001 - one account must not stop the rest
                outcome = "failed"
                logger.warning(
                    "YouTube data refresh failed for social account %s (%s): %s",
                    account_id,
                    type(exc).__name__,
                    redact(exc),
                )
            report[f"accounts_{outcome}"] += 1

        # 4. Delete what could not be refreshed in time. Only after a full pass:
        # an account the run never reached gets its next try first.
        if report["stopped"] is None:
            for account_id in await self.repo.expired_account_ids(self.db):
                await self.social.retire_youtube_account(
                    account_id, reason="not refreshed in 30 days", revoke_grant=True
                )
                report["accounts_purged_expired"] += 1
            expired_posts = await self.repo.expired_post_ids(self.db)
            if expired_posts:
                report["posts_purged_expired"] = (
                    await self.repo.purge_posts(self.db, expired_posts)
                )["posts"]
        else:
            logger.warning(
                "YouTube data retention stopped early (%s); data past 30 days is kept until a full pass",
                report["stopped"],
            )

        # 5. and 6. History and chat copies can't be refreshed.
        report["snapshots_deleted"] = await self.repo.delete_old_snapshots(self.db)
        report["agent_results_scrubbed"] = await self.repo.scrub_agent_results(
            self.db, older_than_days=MAX_AGE_DAYS
        )
        report["seconds"] = round(self._clock() - started, 1)
        logger.info("YouTube data retention: %s", report)
        return report

    # ------------------------------------------------------------------
    async def _refresh_account(self, provider, account_id: str, report: Dict[str, Any]) -> str:
        """Refresh one account and its due posts. Returns the outcome counter suffix."""
        account = await self.social.repo.get_account_with_tokens(self.db, account_id)
        if not account or account.get("revoked_at"):
            return "failed"
        try:
            token = await self._retrying(self.social._get_valid_access_token, account)
        except SocialProviderError as exc:
            if exc.revoked:
                return "purged_revoked"
            raise

        try:
            profile = await self._retrying(self.social._call_provider, provider.fetch_profile, token)
        except SocialProviderError as exc:
            if exc.gone:
                # The Google account no longer has a channel: nothing to keep.
                await self.social.retire_youtube_account(
                    account_id, reason="channel deleted", revoke_grant=True
                )
                return "purged_no_channel"
            raise
        if profile.external_account_id != account.get("external_account_id"):
            logger.warning(
                "Social account %s now answers for a different YouTube channel", account_id
            )
        await self.repo.update_profile(
            self.db,
            account_id,
            display_name=profile.display_name,
            username=profile.username,
            avatar_url=profile.avatar_url,
            metadata=profile.metadata,
        )

        posts = await self.repo.posts_due_for_refresh(
            self.db, account_id, refresh_after_days=self.refresh_after_days
        )
        with_id = [post for post in posts if post["external_post_id"]]
        # Data without a video id can't be checked against YouTube.
        without_id = [post["id"] for post in posts if not post["external_post_id"]]
        if without_id:
            report["posts_purged_video_gone"] += (await self.repo.purge_posts(self.db, without_id))["posts"]
        for start in range(0, len(with_id), VIDEOS_PER_REQUEST):
            batch = with_id[start : start + VIDEOS_PER_REQUEST]
            stats = await self._retrying(
                self.social._call_provider,
                provider.fetch_video_statistics,
                token,
                [post["external_post_id"] for post in batch],
            )
            gone: List[str] = []
            for post in batch:
                metrics = stats.get(post["external_post_id"])
                if metrics is None:
                    gone.append(post["id"])
                    continue
                await self.social.repo.insert_metrics(self.db, post["id"], metrics.as_dict(), metrics.raw)
                report["posts_refreshed"] += 1
            if gone:
                # III.E.4.b: statistics of a deleted video are not kept.
                report["posts_purged_video_gone"] += (await self.repo.purge_posts(self.db, gone))["posts"]
        return "refreshed"

    async def _retrying(self, func, *args):
        for attempt, delay in enumerate((*RETRY_DELAYS_SECONDS, None)):
            try:
                return await func(*args)
            except SocialProviderError as exc:
                if exc.quota_exceeded:
                    raise QuotaExhausted() from None
                if not exc.retryable or delay is None:
                    raise
                logger.info("Retrying a YouTube call in %ss (attempt %s): %s", delay, attempt + 1, exc)
                await self._sleep(delay)
        raise AssertionError("unreachable")


async def run_youtube_data_retention(
    db,
    config: Optional[Config] = None,
    *,
    social: Optional[SocialService] = None,
    dry_run: Optional[bool] = None,
) -> Dict[str, Any]:
    """One sweep, unless ``YOUTUBE_DATA_RETENTION_ENABLED`` is off.

    ``dry_run`` overrides ``YOUTUBE_DATA_RETENTION_DRY_RUN``.
    """
    config = config or get_config()
    if dry_run is None:
        if not config.youtube_data_retention_enabled:
            logger.info("YouTube data retention is off (YOUTUBE_DATA_RETENTION_ENABLED)")
            return {"enabled": False}
        dry_run = config.youtube_data_retention_dry_run
    sweep = YouTubeDataRetention(db, config, social=social)
    return await (sweep.dry_run() if dry_run else sweep.run())

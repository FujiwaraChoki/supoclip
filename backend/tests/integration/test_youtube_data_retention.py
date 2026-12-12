"""YouTube API data retention against real PostgreSQL (docs/youtube-data-retention.md)."""

import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.runtime_settings import encrypt_setting_value
from src.services import social_service
from src.services.social_service import SocialService
from src.services.youtube_data_retention import YouTubeDataRetention, run_youtube_data_retention
from src.social.base import AccountProfile, OAuthTokens, PostMetrics, SocialProviderError
from src.workers import youtube_data_retention as retention_cli
from tests.fixtures.factories import create_user
from tests.unit.test_social_service import FakeProvider

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src/migrations/sql/20261204_0001_youtube_data_retention.sql"
)


# Chats this module creates; each test starts without the previous run's.
CHAT_TITLE = "youtube-retention-test"


class SweepProvider(FakeProvider):
    """Google, as seen through each account's refresh token."""

    def __init__(self):
        super().__init__()
        self.videos = {"v-live": 500, "v-old": 42}
        self.profile_calls = []
        self.stats_calls = []
        self.quota_on_profile = False

    def refresh_tokens(self, refresh_token):
        self.refresh_calls += 1
        if refresh_token == "refresh-revoked":
            raise SocialProviderError(
                "YouTube token refresh failed: invalid_grant: Token has been expired or revoked.",
                reauth=True,
                revoked=True,
            )
        return OAuthTokens(
            access_token=f"access:{refresh_token}",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )

    def fetch_profile(self, access_token):
        self.profile_calls.append(access_token)
        if self.quota_on_profile:
            raise SocialProviderError("quota", retryable=True, quota_exceeded=True)
        if access_token.endswith("refresh-flaky"):
            raise SocialProviderError("Backend Error", retryable=True)
        if access_token.endswith("refresh-nochannel"):
            raise SocialProviderError("no channel", gone=True)
        return AccountProfile(
            external_account_id=f"chan-{access_token}",
            display_name="Renamed Channel",
            username="@renamed",
            avatar_url="https://yt3.example/new.jpg",
            metadata={"custom_url": "@renamed"},
        )

    def fetch_video_statistics(self, access_token, video_ids):
        self.stats_calls.append(list(video_ids))
        return {vid: PostMetrics(views=self.videos[vid], likes=1, comments=0) for vid in video_ids if vid in self.videos}


@pytest.fixture
async def google(db_session, monkeypatch):
    monkeypatch.setenv("APP_SETTINGS_ENCRYPTION_KEY", "retention-integration-test-key")
    provider = SweepProvider()
    monkeypatch.setattr(social_service, "get_provider", lambda name, config=None: provider)
    from src.services import youtube_data_retention as module

    monkeypatch.setattr(module, "get_provider", lambda name, config=None: provider)
    # Every test sees only its own social data: the sweep is global.
    for table in ("social_post_metrics", "social_posts", "social_accounts"):
        await db_session.execute(text(f"DELETE FROM {table}"))
    await db_session.execute(text("DELETE FROM agent_conversations WHERE title = :title"), {"title": CHAT_TITLE})
    await db_session.commit()
    return provider


def _headers_for(user_id: str) -> dict:
    """Session headers like ``auth_headers``, for a user this module may delete."""
    timestamp = str(int(time.time()))
    signature = hmac.new(
        b"test-backend-auth-secret", f"{user_id}:{timestamp}".encode(), hashlib.sha256
    ).hexdigest()
    return {"x-supoclip-user-id": user_id, "x-supoclip-ts": timestamp, "x-supoclip-signature": signature}


def _ago(days: float):
    return datetime.now(timezone.utc) - timedelta(days=days)


async def _account(
    db,
    user_id,
    *,
    refresh="refresh-ok",
    refreshed_days=None,
    created_days=1,
    expired_token=True,
    revoked_days=None,
    team_id=None,
):
    account_id = str(uuid4())
    await db.execute(
        text(
            """
            INSERT INTO social_accounts (
                id, user_id, team_id, provider, external_account_id, display_name, username, avatar_url,
                access_token_encrypted, refresh_token_encrypted, token_expires_at, scopes, metadata,
                status, created_at, updated_at, revoked_at, last_refreshed_at
            ) VALUES (
                :id, :user_id, :team_id, 'youtube', :channel, 'My Channel', '@mine', 'https://yt3.example/a.jpg',
                :access, :refresh, :expires, 'youtube.upload youtube.readonly', '{"channel_id": "UC-test"}',
                CASE WHEN CAST(:revoked AS timestamptz) IS NULL THEN 'active' ELSE 'revoked' END,
                :created, :created, :revoked, :refreshed
            )
            """
        ),
        {
            "id": account_id,
            "user_id": None if team_id else user_id,
            "team_id": team_id,
            "channel": f"UC-{account_id[:8]}",
            "access": "" if revoked_days is not None else encrypt_setting_value(f"access:{refresh}"),
            "refresh": None if revoked_days is not None else encrypt_setting_value(refresh),
            "expires": _ago(1) if expired_token else _ago(-1),
            "created": _ago(created_days),
            "revoked": _ago(revoked_days) if revoked_days is not None else None,
            "refreshed": _ago(refreshed_days) if refreshed_days is not None else None,
        },
    )
    await db.commit()
    return account_id


async def _post(db, user_id, account_id, *, video, metrics_days, published_days=5, snapshots=(), team_id=None):
    post_id = str(uuid4())
    await db.execute(
        text(
            """
            INSERT INTO social_posts (
                id, user_id, team_id, social_account_id, provider, status, title, caption, privacy_level,
                external_post_id, external_url, published_at, last_metrics_at, metrics, hook_title
            ) VALUES (
                :id, :user_id, :team_id, :account_id, 'youtube', 'published', 'Our title', 'Our caption', 'public',
                :video, :url, :published, :metrics_at, CAST(:metrics AS jsonb), 'Our hook'
            )
            """
        ),
        {
            "id": post_id,
            "user_id": user_id,
            "team_id": team_id,
            "account_id": account_id,
            "video": video,
            "url": f"https://www.youtube.com/shorts/{video}" if video else None,
            "published": _ago(published_days),
            "metrics_at": _ago(metrics_days) if metrics_days is not None else None,
            "metrics": json.dumps({"views": 1, "likes": 0}) if metrics_days is not None else None,
        },
    )
    for days in snapshots:
        await db.execute(
            text(
                """
                INSERT INTO social_post_metrics (id, post_id, captured_at, views, likes, raw)
                VALUES (:id, :post_id, :at, 1, 0, '{"viewCount": "1"}')
                """
            ),
            {"id": str(uuid4()), "post_id": post_id, "at": _ago(days)},
        )
    await db.commit()
    return post_id


async def _agent_result(db, user_id, *, days, tool="get_performance", body="youtube: 1,234 views", team_id=None):
    conversation_id = str(uuid4())
    await db.execute(
        text("INSERT INTO agent_conversations (id, user_id, team_id, title) VALUES (:id, :user_id, :team_id, :title)"),
        {"id": conversation_id, "user_id": user_id, "team_id": team_id, "title": CHAT_TITLE},
    )
    row = await db.execute(
        text(
            """
            INSERT INTO agent_messages (conversation_id, role, content, display, created_at)
            VALUES (:conversation_id, 'user', CAST(:content AS jsonb), CAST(:display AS jsonb), :created)
            RETURNING id
            """
        ),
        {
            "conversation_id": conversation_id,
            "content": json.dumps([{"type": "tool_result", "tool_use_id": "tu_1", "content": body}]),
            "display": json.dumps({"kind": "tool_results", "cards": {"tu_1": {"name": tool, "ok": True, "card": {"text": body}}}}),
            "created": _ago(days),
        },
    )
    await db.commit()
    return row.scalar()


async def _row(db, table, row_id):
    return (await db.execute(text(f"SELECT * FROM {table} WHERE id = :id"), {"id": row_id})).mappings().one()


async def _snapshot_count(db, post_id):
    return (
        await db.execute(text("SELECT COUNT(*) FROM social_post_metrics WHERE post_id = :id"), {"id": post_id})
    ).scalar()


async def _message(db, message_id):
    row = await _row(db, "agent_messages", message_id)
    return row["content"], row["display"]


def _assert_account_purged(account):
    assert account["revoked_at"] is not None and account["status"] == "revoked"
    assert account["api_data_purged_at"] is not None
    assert account["external_account_id"] == f"purged:{account['id']}"
    for column in ("display_name", "username", "avatar_url", "scopes", "token_expires_at",
                   "refresh_token_encrypted", "last_refreshed_at", "last_error"):
        assert account[column] is None, column
    assert account["access_token_encrypted"] == ""
    assert account["metadata"] == {}


def _assert_post_purged(post):
    for column in ("external_post_id", "external_url", "metrics", "last_metrics_at"):
        assert post[column] is None, column
    assert post["api_data_purged_at"] is not None
    # Our own records stay.
    assert (post["status"], post["title"], post["caption"], post["hook_title"]) == (
        "published", "Our title", "Our caption", "Our hook",
    )


def _sweep(db, **kwargs):
    async def no_wait(_seconds):
        return None

    return YouTubeDataRetention(db, social=SocialService(db), sleep=no_wait, **kwargs)


# ----------------------------------------------------------------------
# Disconnect, revocation, account deletion
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_disconnect_deletes_the_youtube_api_data_and_keeps_our_records(
    app, client, db_session, auth_headers, google, monkeypatch
):
    monkeypatch.setattr(app.state.config, "social_publishing_access", "all")
    await create_user(db_session, user_id="user-1")
    account_id = await _account(db_session, "user-1", refreshed_days=2)
    post_id = await _post(db_session, "user-1", account_id, video="v-live", metrics_days=1, snapshots=(1, 2))
    chat = await _agent_result(db_session, "user-1", days=1)
    other_user = await create_user(db_session)
    others_chat = await _agent_result(db_session, other_user["id"], days=1)

    response = await client.delete(f"/social/connections/{account_id}", headers=auth_headers)
    assert response.status_code == 200

    _assert_account_purged(await _row(db_session, "social_accounts", account_id))
    _assert_post_purged(await _row(db_session, "social_posts", post_id))
    assert await _snapshot_count(db_session, post_id) == 0
    content, display = await _message(db_session, chat)
    assert "1,234" not in json.dumps(content) and "1,234" not in json.dumps(display)
    assert display["cards"]["tu_1"] == {"name": "get_performance", "ok": True, "scrubbed": True}
    assert "1,234" in json.dumps(await _message(db_session, others_chat))
    assert google.revoked  # the grant ends at Google too

    # Disconnected accounts disappear; connecting the channel again starts a new row.
    listed = await client.get("/social/connections", headers=auth_headers)
    assert listed.json()["connections"] == []
    service = SocialService(db_session)
    start = await service.start_connection("user-1", "youtube")
    reconnected = await service.complete_connection("user-1", "youtube", code="good-code", state=start["state"])
    assert reconnected["id"] != account_id
    assert reconnected["last_refreshed_at"] is not None


@pytest.mark.asyncio
async def test_a_grant_revoked_at_google_deletes_the_data(db_session, google):
    await create_user(db_session, user_id="user-rev")
    account_id = await _account(db_session, "user-rev", refresh="refresh-revoked", refreshed_days=10)
    post_id = await _post(db_session, "user-rev", account_id, video="v-live", metrics_days=1, snapshots=(1,))
    scheduled = str(uuid4())
    await db_session.execute(
        text(
            "INSERT INTO social_posts (id, user_id, social_account_id, provider, status, scheduled_for) "
            "VALUES (:id, 'user-rev', :account, 'youtube', 'scheduled', NOW() + INTERVAL '1 day')"
        ),
        {"id": scheduled, "account": account_id},
    )
    await db_session.commit()

    # The hourly metrics refresh is where an expired token meets the revoked grant.
    service = SocialService(db_session)
    post = await service.repo.get_post(db_session, post_id)
    with pytest.raises(social_service.SocialValidationError):
        await service.refresh_post_metrics(post)

    _assert_account_purged(await _row(db_session, "social_accounts", account_id))
    _assert_post_purged(await _row(db_session, "social_posts", post_id))
    assert await _snapshot_count(db_session, post_id) == 0
    assert (await _row(db_session, "social_posts", scheduled))["status"] == "cancelled"
    assert google.revoked == []  # nothing left to revoke


@pytest.mark.asyncio
async def test_account_deletion_leaves_no_youtube_data(app, client, db_session, google, monkeypatch):
    monkeypatch.setattr(app.state.config, "social_publishing_access", "all")
    await create_user(db_session, user_id="user-leaving")
    account_id = await _account(db_session, "user-leaving", refreshed_days=2)
    post_id = await _post(db_session, "user-leaving", account_id, video="v-live", metrics_days=1, snapshots=(1,))
    chat = await _agent_result(db_session, "user-leaving", days=1)

    # The frontend's prepareAccountDeletion revokes every connection first...
    response = await client.delete("/social/connections", headers=_headers_for("user-leaving"))
    assert response.status_code == 200 and response.json()["removed"] == 1
    _assert_account_purged(await _row(db_session, "social_accounts", account_id))
    assert "1,234" not in json.dumps(await _message(db_session, chat))
    # ...then Better Auth deletes the user and everything cascades.
    await db_session.execute(text("DELETE FROM users WHERE id = 'user-leaving'"))
    await db_session.commit()
    for table, column, value in (
        ("social_accounts", "id", account_id),
        ("social_posts", "id", post_id),
        ("social_post_metrics", "post_id", post_id),
        ("agent_messages", "id", chat),
    ):
        count = (await db_session.execute(text(f"SELECT COUNT(*) FROM {table} WHERE {column} = :v"), {"v": value})).scalar()
        assert count == 0, table


# ----------------------------------------------------------------------
# The 30-day sweep
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sweep_refreshes_what_it_can_and_deletes_the_rest(db_session, google):
    await create_user(db_session, user_id="user-sweep")
    uid = "user-sweep"
    ok = await _account(db_session, uid, refreshed_days=10, created_days=200)
    live = await _post(db_session, uid, ok, video="v-live", metrics_days=10, published_days=90, snapshots=(10, 45))
    old = await _post(db_session, uid, ok, video="v-old", metrics_days=None, published_days=120)
    deleted = await _post(db_session, uid, ok, video="v-deleted", metrics_days=12, published_days=100)
    flaky = await _account(db_session, uid, refresh="refresh-flaky", created_days=40)
    flaky_post = await _post(db_session, uid, flaky, video="v-live", metrics_days=31, published_days=60)
    revoked = await _account(db_session, uid, refresh="refresh-revoked", refreshed_days=8)
    no_channel = await _account(db_session, uid, refresh="refresh-nochannel", refreshed_days=8)
    left_behind = await _account(db_session, uid, revoked_days=3, refreshed_days=5)
    left_post = await _post(db_session, uid, left_behind, video="v-live", metrics_days=4, snapshots=(4,))
    fresh = await _account(db_session, uid, refresh="refresh-fresh", refreshed_days=1, expired_token=False)
    fresh_post = await _post(db_session, uid, fresh, video="v-live", metrics_days=0.5, snapshots=(0.5, 20))
    # Chats of a workspace whose YouTube stays connected: only age removes their copies.
    await create_user(db_session, user_id="user-chats")
    old_chat = await _agent_result(db_session, "user-chats", days=40)
    new_chat = await _agent_result(db_session, "user-chats", days=3)
    old_unrelated = await _agent_result(
        db_session, "user-chats", days=40, tool="create_project", body="Started https://youtube.com/watch?v=abc"
    )

    report = await _sweep(db_session).run()

    assert report["stopped"] is None
    assert report["revoked_accounts_purged"] == 1
    assert report["accounts_due"] == 4  # ok, flaky, revoked, no_channel
    assert report["accounts_refreshed"] == 1
    assert report["accounts_failed"] == 1
    assert report["accounts_purged_revoked"] == 1
    assert report["accounts_purged_no_channel"] == 1
    assert report["accounts_purged_expired"] == 1
    assert report["posts_refreshed"] == 2
    assert report["posts_purged_video_gone"] == 1
    assert report["snapshots_deleted"] == 1
    assert report["agent_results_scrubbed"] >= 1  # other modules may leave old chats too

    refreshed = await _row(db_session, "social_accounts", ok)
    assert refreshed["display_name"] == "Renamed Channel" and refreshed["avatar_url"] == "https://yt3.example/new.jpg"
    assert refreshed["last_refreshed_at"] > _ago(0.01)
    assert (await _row(db_session, "social_posts", live))["metrics"]["views"] == 500
    assert (await _row(db_session, "social_posts", old))["metrics"]["views"] == 42
    assert await _snapshot_count(db_session, live) == 2  # the 45-day one went, a new one came
    assert sorted(google.stats_calls[0]) == ["v-deleted", "v-live", "v-old"]  # one call for the account
    _assert_post_purged(await _row(db_session, "social_posts", deleted))

    # Could not be refreshed and was past 30 days: the connection goes, grant revoked at Google.
    _assert_account_purged(await _row(db_session, "social_accounts", flaky))
    _assert_post_purged(await _row(db_session, "social_posts", flaky_post))
    assert any(refresh == "refresh-flaky" for _, refresh in google.revoked)
    for account_id in (revoked, no_channel, left_behind):
        _assert_account_purged(await _row(db_session, "social_accounts", account_id))
    _assert_post_purged(await _row(db_session, "social_posts", left_post))

    # Fresh data is left alone, apart from history past 30 days.
    assert (await _row(db_session, "social_accounts", fresh))["display_name"] == "My Channel"
    assert (await _row(db_session, "social_posts", fresh_post))["metrics"] == {"views": 1, "likes": 0}
    assert await _snapshot_count(db_session, fresh_post) == 2
    assert all(not token.endswith("refresh-fresh") for token in google.profile_calls)

    assert "1,234" not in json.dumps(await _message(db_session, old_chat))
    assert "1,234" in json.dumps(await _message(db_session, new_chat))
    assert "watch?v=abc" in json.dumps(await _message(db_session, old_unrelated))

    # Idempotent: a second run right after has nothing to do.
    again = await _sweep(db_session).run()
    assert again["accounts_due"] == 0
    assert sum(again[key] for key in (
        "revoked_accounts_purged", "orphaned_posts_purged", "accounts_purged_expired",
        "posts_purged_expired", "snapshots_deleted", "agent_results_scrubbed",
    )) == 0


@pytest.mark.asyncio
async def test_sweep_that_runs_out_of_quota_deletes_nothing_it_did_not_try(db_session, google):
    await create_user(db_session, user_id="user-quota")
    first = await _account(db_session, "user-quota", created_days=60)
    second = await _account(db_session, "user-quota", created_days=50)
    post = await _post(db_session, "user-quota", second, video="v-live", metrics_days=40, snapshots=(40,))
    google.quota_on_profile = True

    report = await _sweep(db_session).run()

    assert report["stopped"] == "quota_exceeded"
    assert len(google.profile_calls) == 1  # no retries against a spent quota, and no second account
    for account_id in (first, second):
        assert (await _row(db_session, "social_accounts", account_id))["revoked_at"] is None
    assert (await _row(db_session, "social_posts", post))["external_post_id"] == "v-live"
    assert report["snapshots_deleted"] == 1  # history can't be refreshed: it goes regardless


@pytest.mark.asyncio
async def test_sweep_stops_on_its_time_budget(db_session, google):
    await create_user(db_session, user_id="user-slow")
    stale = await _account(db_session, "user-slow", created_days=60)
    ticks = iter([0.0, 10_000.0, 10_000.0])
    report = await _sweep(db_session, clock=lambda: next(ticks), budget_seconds=60).run()
    assert report["stopped"] == "time_budget"
    assert (await _row(db_session, "social_accounts", stale))["revoked_at"] is None


@pytest.mark.asyncio
async def test_dry_run_reports_and_changes_nothing(db_session, google, monkeypatch):
    await create_user(db_session, user_id="user-dry")
    uid = "user-dry"
    ok = await _account(db_session, uid, refreshed_days=10, created_days=100)
    await _post(db_session, uid, ok, video="v-live", metrics_days=35, published_days=90, snapshots=(35, 2))
    gone = await _account(db_session, uid, revoked_days=3)
    await _post(db_session, uid, gone, video="v-live", metrics_days=4, snapshots=(4,))
    await _account(db_session, uid, refresh="refresh-fresh", refreshed_days=1)
    await _agent_result(db_session, uid, days=40)

    async def dump():
        rows = []
        for table in ("social_accounts", "social_posts", "social_post_metrics", "agent_messages"):
            rows.append([dict(r) for r in (await db_session.execute(text(f"SELECT * FROM {table} ORDER BY 1"))).mappings()])
        return json.dumps(rows, default=str, sort_keys=True)

    before = await dump()
    # The CLI forces a read-only database session on top of the dry run.
    monkeypatch.setattr("src.database.close_db", _noop_async)
    report = await retention_cli._main(dry_run=True)
    assert await dump() == before
    assert google.refresh_calls == 0 and google.profile_calls == [] and google.stats_calls == []
    assert report == {
        "dry_run": True,
        "refresh_after_days": 7,
        "max_age_days": 30,
        "revoked_accounts_to_purge": 1,
        "orphaned_posts_to_purge": 1,
        "connected_accounts": 2,
        "accounts_to_refresh": 1,
        "accounts_needing_reconnect": 0,
        "accounts_past_30_days": 0,
        "posts_to_refresh": 1,
        "posts_past_30_days": 1,
        "posts_without_video_id": 0,
        "snapshots_to_delete": 1,
        "agent_results_to_scrub": 1,
    }


async def _noop_async(*_args, **_kwargs):
    return None


@pytest.mark.asyncio
async def test_switches_turn_the_job_off_or_into_a_dry_run(db_session, google):
    await create_user(db_session, user_id="user-off")
    account_id = await _account(db_session, "user-off", revoked_days=2)
    config = SocialService(db_session).config
    config.youtube_data_retention_enabled = False
    try:
        assert await run_youtube_data_retention(db_session, config) == {"enabled": False}
        config.youtube_data_retention_enabled = True
        config.youtube_data_retention_dry_run = True
        assert (await run_youtube_data_retention(db_session, config))["dry_run"] is True
        assert (await _row(db_session, "social_accounts", account_id))["api_data_purged_at"] is None
    finally:
        config.youtube_data_retention_enabled = True
        config.youtube_data_retention_dry_run = False


@pytest.mark.asyncio
async def test_views_chart_starts_from_the_first_kept_youtube_snapshot(db_session, google):
    await create_user(db_session, user_id="user-chart")
    account_id = await _account(db_session, "user-chart", refreshed_days=1)
    post_id = await _post(db_session, "user-chart", account_id, video="v-live", metrics_days=1, published_days=200)
    for days, views in ((3, 10_000), (2, 10_050), (1, 10_100)):
        await db_session.execute(
            text("INSERT INTO social_post_metrics (id, post_id, captured_at, views) VALUES (:id, :post, :at, :views)"),
            {"id": str(uuid4()), "post": post_id, "at": _ago(days), "views": views},
        )
    await db_session.commit()
    series = await SocialService(db_session).get_views_timeseries("user-chart", days=30)
    # 200 days of views are not one day's gain.
    assert sum(day["views"] for day in series["days"]) == 100


@pytest.mark.asyncio
async def test_analytics_and_settings_say_when_youtube_data_was_refreshed(db_session, google):
    await create_user(db_session, user_id="user-fresh")
    account_id = await _account(db_session, "user-fresh", refreshed_days=2)
    await _post(db_session, "user-fresh", account_id, video="v-live", metrics_days=1)
    await _post(db_session, "user-fresh", account_id, video="v-old", metrics_days=5)
    await _post(db_session, "user-fresh", account_id, video=None, metrics_days=None)
    service = SocialService(db_session)
    summary = await service.get_performance_summary("user-fresh")
    [youtube] = summary["by_provider"]
    # The stalest measured post decides how old the platform's numbers may be.
    assert abs(datetime.fromisoformat(youtube["last_refreshed_at"]) - _ago(5)) < timedelta(minutes=1)
    [connection] = await service.list_connections("user-fresh")
    assert abs(datetime.fromisoformat(connection["last_refreshed_at"]) - _ago(2)) < timedelta(minutes=1)


@pytest.mark.asyncio
async def test_migration_can_be_undone_and_applied_again(db_session):
    sql = MIGRATION.read_text()
    undo_block = sql.split("-- Undo:", 1)[1].split("\nALTER TABLE", 1)[0]
    undo = [line.strip().lstrip("-").strip() for line in undo_block.splitlines()]
    undo = [statement for statement in " ".join(undo).split(";") if statement.strip()]
    apply = [line for line in sql.splitlines() if line and not line.startswith("--")]
    apply = [statement for statement in "\n".join(apply).split(";") if statement.strip()]

    async def columns():
        rows = await db_session.execute(
            text(
                "SELECT table_name || '.' || column_name FROM information_schema.columns "
                "WHERE column_name IN ('last_refreshed_at', 'api_data_purged_at') "
                "AND table_name IN ('social_accounts', 'social_posts')"
            )
        )
        return sorted(row[0] for row in rows)

    expected = ["social_accounts.api_data_purged_at", "social_accounts.last_refreshed_at", "social_posts.api_data_purged_at"]
    assert await columns() == expected
    try:
        for statement in undo:
            await db_session.execute(text(statement))
        assert await columns() == []
        assert re.search(r"DELETE FROM schema_migrations", " ".join(undo))
    finally:
        for statement in apply:
            await db_session.execute(text(statement))
        await db_session.execute(
            text("INSERT INTO schema_migrations (version) VALUES (:v) ON CONFLICT DO NOTHING"),
            {"v": MIGRATION.name},
        )
        await db_session.commit()
    assert await columns() == expected

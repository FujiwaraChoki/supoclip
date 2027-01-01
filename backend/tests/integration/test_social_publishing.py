import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from src.media_storage import MediaStorage
from src.services import social_service
from src.workers.media_cleanup import reference_index, referenced
from src.services.social_service import SocialService
from src.social.base import PublishResult, SocialProviderError
from tests.fixtures.factories import create_clip, create_source, create_task, create_user
from tests.unit.test_social_service import FakeProvider, FakeQueue


@pytest.fixture
async def social_setup(app, client, db_session, auth_headers, monkeypatch, tmp_path):
    # Publishing is off by default; these tests exercise the enabled rollout.
    monkeypatch.setattr(app.state.config, "social_publishing_access", "all")
    provider = FakeProvider()
    monkeypatch.setattr(social_service, "get_provider", lambda name, config=None: provider)
    monkeypatch.setenv("APP_SETTINGS_ENCRYPTION_KEY", "social-integration-test-key")
    await create_user(db_session, user_id="user-1")
    source = await create_source(db_session)
    task = await create_task(db_session, user_id="user-1", source_id=source["id"])
    clip = await create_clip(db_session, task_id=task["id"])
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"test clip content")
    await db_session.execute(
        text("UPDATE generated_clips SET file_path = :path WHERE id = :id"),
        {"path": str(media), "id": clip["id"]},
    )
    await db_session.commit()

    started = await client.post("/social/connections/youtube/authorize", headers=auth_headers)
    assert started.status_code == 200
    state = started.json()["state"]
    connected = await client.post(
        "/social/connections/youtube/callback", headers=auth_headers,
        json={"code": "good-code", "state": state},
    )
    assert connected.status_code == 200
    account = connected.json()["connection"]
    assert "access_token_encrypted" not in account
    # Real PostgreSQL state consumption is one-use.
    replay = await client.post(
        "/social/connections/youtube/callback", headers=auth_headers,
        json={"code": "good-code", "state": state},
    )
    assert replay.status_code == 400
    return provider, {
        "task_id": task["id"], "clip_id": clip["id"],
        "social_account_id": account["id"], "privacy_level": "private",
    }


@pytest.mark.asyncio
async def test_schedule_publish_and_metrics_with_real_repository(
    social_setup, client, db_session, auth_headers,
):
    provider, payload = social_setup
    payload["scheduled_for"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    response = await client.post("/social/posts", headers=auth_headers, json=payload)
    assert response.status_code == 200
    post = response.json()["post"]
    assert post["status"] == "scheduled"
    service = SocialService(db_session, queue_adapter=FakeQueue())
    assert await service.dispatch_scheduled_posts() == []
    await db_session.execute(
        text("UPDATE social_posts SET scheduled_for = NOW() - INTERVAL '1 minute' WHERE id = :id"),
        {"id": post["id"]},
    )
    await db_session.commit()
    assert await service.dispatch_scheduled_posts() == [post["id"]]
    assert await service.dispatch_scheduled_posts() == []
    published = await service.publish_post(post["id"])
    assert published["status"] == "published"
    refreshed = await client.post(f"/social/posts/{post['id']}/refresh-metrics", headers=auth_headers)
    assert refreshed.status_code == 200
    assert refreshed.json()["post"]["metrics"]["views"] == 100
    detail = await client.get(f"/social/posts/{post['id']}", headers=auth_headers)
    assert len(detail.json()["post"]["metrics_history"]) == 1
    assert len(provider.publish_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("is_admin", [True, False])
async def test_youtube_admin_trial_enforces_api_and_worker_gates(
    social_setup, app, client, db_session, auth_headers, monkeypatch, is_admin,
):
    provider, payload = social_setup
    config = app.state.config
    monkeypatch.setattr(config, "social_publishing_access", "admins")
    monkeypatch.setattr(config, "social_publishing_allowed_emails", frozenset())
    monkeypatch.setattr(config, "social_publishing_providers", frozenset({"youtube"}))
    # Configured credentials must not accidentally enable pending platforms.
    for field in ("youtube_oauth_client_id", "youtube_oauth_client_secret",
                  "tiktok_client_key", "tiktok_client_secret",
                  "instagram_app_id", "instagram_app_secret"):
        monkeypatch.setattr(config, field, "test-credential")
    monkeypatch.setattr(config, "monetization_enabled", True)
    await db_session.execute(
        text("UPDATE users SET is_admin = :admin WHERE id = 'user-1'"), {"admin": is_admin},
    )
    await db_session.commit()
    response = await client.get("/social/providers", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["enabled"] is is_admin
    assert data["can_schedule"] is is_admin
    statuses = {row["provider"]: row["configured"] for row in data["providers"]}
    assert statuses == {"youtube": is_admin, "tiktok": False, "instagram": False}

    payload["scheduled_for"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    response = await client.post("/social/posts", headers=auth_headers, json=payload)
    if not is_admin:
        assert response.status_code == 403
        assert (await client.get("/social/connections", headers=auth_headers)).status_code == 403
        assert (await client.post("/social/connections/youtube/authorize", headers=auth_headers)).status_code == 403
        assert provider.publish_calls == []
        return

    assert response.status_code == 200
    post = response.json()["post"]
    assert post["status"] == "scheduled"
    for platform in ("tiktok", "instagram"):
        assert (await client.post(f"/social/connections/{platform}/authorize", headers=auth_headers)).status_code == 503
        assert (await client.post(
            f"/social/connections/{platform}/callback", headers=auth_headers,
            json={"code": "good-code", "state": "old-state"},
        )).status_code == 503

    await db_session.execute(
        text("UPDATE social_posts SET scheduled_for = NOW() - INTERVAL '1 minute' WHERE id = :id"),
        {"id": post["id"]},
    )
    await db_session.commit()
    service = SocialService(db_session, config=config, queue_adapter=FakeQueue())
    assert await service.dispatch_scheduled_posts() == [post["id"]]
    assert (await service.publish_post(post["id"]))["status"] == "published"
    assert len(provider.publish_calls) == 1


@pytest.mark.asyncio
async def test_pending_private_publish_survives_transient_status_failure(
    social_setup, client, db_session, auth_headers,
):
    provider, payload = social_setup
    response = await client.post("/social/posts", headers=auth_headers, json=payload)
    post = response.json()["post"]
    provider.publish_result = PublishResult(None, None, pending_handle="accepted")
    service = SocialService(db_session, queue_adapter=FakeQueue())
    await service.publish_post(post["id"])

    def unavailable(token, handle):
        raise SocialProviderError("temporarily unavailable", retryable=True)

    provider.resolve_pending = unavailable
    assert await service.resolve_pending_posts() == 1
    provider.resolve_pending = lambda token, handle: PublishResult(None, None)
    assert await service.resolve_pending_posts() == 1
    assert await service.resolve_pending_posts() == 0
    result = await service.get_post("user-1", post["id"])
    assert result["status"] == "published"
    assert result["external_post_id"] is None
    assert result["pending_handle"] is None
    assert result["published_at"] is not None
    assert len(provider.publish_calls) == 1


@pytest.mark.asyncio
async def test_post_ownership_and_media_token_expiration(
    social_setup, client, db_session, auth_headers,
):
    _, payload = social_setup
    response = await client.post("/social/posts", headers=auth_headers, json=payload)
    post = response.json()["post"]
    service = SocialService(db_session, queue_adapter=FakeQueue())
    assert await service.repo.get_user_post(db_session, "another-user", post["id"]) is None
    assert (await client.get(f"/social/posts/{post['id']}")).status_code == 401
    media_url = f"/social/media/{post['media_token']}"
    assert (await client.get(media_url)).status_code == 404
    await service.publish_post(post["id"])
    media = await client.get(media_url)
    assert media.status_code == 200
    assert media.content == b"test clip content"
    await service.repo.update_post(
        db_session, post["id"],
        media_token_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    assert (await client.get(media_url)).status_code == 404


@pytest.mark.asyncio
async def test_publish_claim_is_atomic_with_real_repository(
    social_setup, client, db_session, auth_headers,
):
    provider, payload = social_setup
    response = await client.post("/social/posts", headers=auth_headers, json=payload)
    post = response.json()["post"]
    service = SocialService(db_session, queue_adapter=FakeQueue())
    expires = datetime.now(timezone.utc) + timedelta(hours=1)

    claimed = await service.repo.claim_post(db_session, post["id"], media_token_expires_at=expires)
    assert claimed["status"] == "publishing"
    assert claimed["attempts"] == 1
    assert claimed["claimed_at"] is not None
    assert await service.repo.claim_post(
        db_session, post["id"], media_token_expires_at=expires
    ) is None

    # A second job for the same post must not upload.
    skipped = await service.publish_post(post["id"])
    assert skipped["status"] == "publishing"
    assert provider.publish_calls == []
    # Nor can the post be cancelled or deleted underneath the worker.
    assert (await client.post(f"/social/posts/{post['id']}/cancel", headers=auth_headers)).status_code == 400
    assert (await client.delete(f"/social/posts/{post['id']}", headers=auth_headers)).status_code == 400


@pytest.mark.asyncio
async def test_retry_and_cancel_are_conditional_with_real_repository(
    social_setup, client, db_session, auth_headers,
):
    _, payload = social_setup
    payload["scheduled_for"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    post = (await client.post("/social/posts", headers=auth_headers, json=payload)).json()["post"]
    cancel_url = f"/social/posts/{post['id']}/cancel"
    retry_url = f"/social/posts/{post['id']}/retry"

    assert (await client.post(cancel_url, headers=auth_headers)).status_code == 200
    assert (await client.post(cancel_url, headers=auth_headers)).status_code == 400

    service = SocialService(db_session, queue_adapter=FakeQueue())
    assert await service.repo.requeue_post(
        db_session, "user-1", post["id"], media_token="unused-token"
    ) == 0
    # The second click of a double click finds the post already queued.
    assert await service.repo.requeue_post(
        db_session, "user-1", post["id"], media_token="unused-token"
    ) is None
    assert (await client.post(retry_url, headers=auth_headers)).status_code == 400
    detail = (await client.get(f"/social/posts/{post['id']}", headers=auth_headers)).json()["post"]
    assert detail["status"] == "queued"
    assert detail["scheduled_for"] is None
    assert detail["media_token"] == post["media_token"]


@pytest.mark.asyncio
async def test_stale_publishing_sweep_with_real_repository(
    social_setup, client, db_session, auth_headers,
):
    provider, payload = social_setup
    payload["repost"] = True  # three separate posts of one clip
    ids = []
    for _ in range(3):
        response = await client.post("/social/posts", headers=auth_headers, json=payload)
        ids.append(response.json()["post"]["id"])
    stale, polling, fresh = ids
    service = SocialService(db_session, queue_adapter=FakeQueue())
    for post_id in ids:
        assert await service.repo.claim_post(db_session, post_id, media_token_expires_at=None)
    await db_session.execute(
        text(
            "UPDATE social_posts SET claimed_at = NOW() - INTERVAL '3 hours' "
            "WHERE id IN (:stale, :polling)"
        ),
        {"stale": stale, "polling": polling},
    )
    await db_session.execute(
        text("UPDATE social_posts SET pending_handle = 'accepted' WHERE id = :id"),
        {"id": polling},
    )
    await db_session.commit()

    assert await service.sweep_stale_publishing() == [stale]
    assert await service.sweep_stale_publishing() == []
    swept = await service.get_post("user-1", stale)
    assert swept["status"] == "failed"
    assert swept["error_message"] == social_service.OUTCOME_UNKNOWN_MESSAGE
    assert (await service.get_post("user-1", polling))["status"] == "publishing"
    assert (await service.get_post("user-1", fresh))["status"] == "publishing"
    assert provider.publish_calls == []
    # Failed posts stay dismissable.
    assert (await client.delete(f"/social/posts/{stale}", headers=auth_headers)).status_code == 200


@pytest.mark.asyncio
async def test_deleting_a_clip_or_task_cancels_its_unpublished_posts(
    social_setup, client, db_session, auth_headers,
):
    provider, payload = social_setup
    payload["repost"] = True  # a queued and a published post of one clip
    scheduled_payload = {
        **payload,
        "scheduled_for": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }
    scheduled = (await client.post("/social/posts", headers=auth_headers, json=scheduled_payload)).json()["post"]
    queued = (await client.post("/social/posts", headers=auth_headers, json=payload)).json()["post"]
    published = (await client.post("/social/posts", headers=auth_headers, json=payload)).json()["post"]
    service = SocialService(db_session, queue_adapter=FakeQueue())
    await service.publish_post(published["id"])

    deleted = await client.delete(
        f"/tasks/{payload['task_id']}/clips/{payload['clip_id']}", headers=auth_headers
    )
    assert deleted.status_code == 200
    for post_id in (scheduled["id"], queued["id"]):
        post = await service.get_post("user-1", post_id)
        assert post["status"] == "cancelled"
        assert post["error_message"] == "The clip was deleted before publishing."
    # Published history survives the clip (clip_id is nulled by the FK).
    kept = await service.get_post("user-1", published["id"])
    assert kept["status"] == "published"
    assert kept["clip_id"] is None
    # A queued job that runs anyway cannot claim a cancelled post.
    assert (await service.publish_post(queued["id"]))["status"] == "cancelled"
    assert len(provider.publish_calls) == 1


@pytest.mark.asyncio
async def test_task_deletion_cancels_scheduled_posts(
    social_setup, client, db_session, auth_headers,
):
    _, payload = social_setup
    payload["scheduled_for"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    post = (await client.post("/social/posts", headers=auth_headers, json=payload)).json()["post"]
    assert (await client.delete(f"/tasks/{payload['task_id']}", headers=auth_headers)).status_code == 200
    service = SocialService(db_session, queue_adapter=FakeQueue())
    detail = await service.get_post("user-1", post["id"])
    assert detail["status"] == "cancelled"
    assert detail["task_id"] is None


@pytest.mark.asyncio
async def test_claim_publishes_current_render_and_cleanup_keeps_it(
    social_setup, client, db_session, auth_headers, tmp_path,
):
    _, payload = social_setup
    post = (await client.post("/social/posts", headers=auth_headers, json=payload)).json()["post"]
    edited = tmp_path / "edited.mp4"
    edited.write_bytes(b"edited")
    await db_session.execute(
        text("UPDATE generated_clips SET file_path = :path WHERE id = :id"),
        {"path": str(edited), "id": payload["clip_id"]},
    )
    await db_session.commit()
    service = SocialService(db_session, queue_adapter=FakeQueue())
    claimed = await service.repo.claim_post(db_session, post["id"], media_token_expires_at=None)
    assert claimed["source_file_path"] == str(edited)

    # The clip is edited again while the upload runs: the old render is kept.
    await db_session.execute(
        text("UPDATE generated_clips SET file_path = '/tmp/newer.mp4' WHERE id = :id"),
        {"id": payload["clip_id"]},
    )
    await db_session.commit()
    storage = MediaStorage()
    assert await referenced(db_session, str(edited), storage)
    assert str(edited) in (await reference_index(db_session, storage))["clips"]

    await service.repo.update_post(db_session, post["id"], status="published")
    assert not await referenced(db_session, str(edited), storage)


@pytest.mark.asyncio
async def test_refreshed_tokens_cannot_revive_a_disconnected_account(
    social_setup, client, db_session, auth_headers,
):
    provider, payload = social_setup
    account_id = payload["social_account_id"]
    service = SocialService(db_session, queue_adapter=FakeQueue())
    assert await service.repo.update_account_tokens(
        db_session, account_id, access_token_encrypted="enc", refresh_token_encrypted=None,
        token_expires_at=None,
    ) is True
    assert (await client.delete("/social/connections", headers=auth_headers)).json()["removed"] == 1
    assert provider.revoked
    assert await service.repo.update_account_tokens(
        db_session, account_id, access_token_encrypted="enc", refresh_token_encrypted=None,
        token_expires_at=None,
    ) is False
    await service.repo.set_account_status(db_session, account_id, "reauth_required", "x")
    account = await service.repo.get_account_with_tokens(db_session, account_id)
    assert account["status"] == "revoked"
    assert account["access_token_encrypted"] == ""


@pytest.mark.asyncio
async def test_providers_report_tiktok_paused_by_its_flag(app, client, auth_headers, feature_flag, monkeypatch):
    from src import feature_flags

    config = app.state.config
    monkeypatch.setattr(config, "social_publishing_access", "all")
    monkeypatch.setattr(config, "social_publishing_providers", frozenset({"youtube", "tiktok"}))
    for field in ("youtube_oauth_client_id", "youtube_oauth_client_secret", "tiktok_client_key", "tiktok_client_secret"):
        monkeypatch.setattr(config, field, "test-credential")

    async def providers():
        feature_flags.clear_cache()
        response = await client.get("/social/providers", headers=auth_headers)
        assert response.status_code == 200, response.text
        return {row["provider"]: row for row in response.json()["providers"]}

    # Seeded off: TikTok reads as unconfigured (older clients hide it) and paused.
    rows = await providers()
    assert rows["tiktok"]["configured"] is False and rows["tiktok"]["paused"] is True
    assert rows["youtube"]["configured"] is True and "paused" not in rows["youtube"]
    blocked = await client.post("/social/connections/tiktok/authorize", headers=auth_headers)
    assert blocked.status_code == 503 and "paused" in blocked.json()["detail"]

    await feature_flag("tiktok_publishing", web_enabled=True)
    rows = await providers()
    assert rows["tiktok"]["configured"] is True and "paused" not in rows["tiktok"]
    feature_flags.clear_cache()


@pytest.mark.asyncio
async def test_providers_gate_instagram_behind_flag_with_admin_bypass(
    app, client, db_session, auth_headers, feature_flag, monkeypatch
):
    from src import feature_flags
    from tests.integration.test_feature_flags import headers_for

    await create_user(db_session, user_id="user-1", is_admin=False)
    await create_user(db_session, user_id="admin-1", is_admin=True)

    config = app.state.config
    monkeypatch.setattr(config, "social_publishing_access", "all")
    monkeypatch.setattr(config, "social_publishing_providers", frozenset({"youtube", "instagram"}))
    for field in ("youtube_oauth_client_id", "youtube_oauth_client_secret", "instagram_app_id", "instagram_app_secret"):
        monkeypatch.setattr(config, field, "test-credential")

    async def providers(headers):
        feature_flags.clear_cache()
        response = await client.get("/social/providers", headers=headers)
        assert response.status_code == 200, response.text
        return {row["provider"]: row for row in response.json()["providers"]}

    # Seeded off with admins_bypass=True: regular users see Coming soon (no paused banner),
    # while admins can connect and test Instagram Reels.
    user_rows = await providers(auth_headers)
    assert user_rows["instagram"]["configured"] is False
    assert "paused" not in user_rows["instagram"]
    blocked = await client.post("/social/connections/instagram/authorize", headers=auth_headers)
    assert blocked.status_code == 503 and "not available" in blocked.json()["detail"]

    admin_headers = headers_for("admin-1")
    admin_rows = await providers(admin_headers)
    assert admin_rows["instagram"]["configured"] is True
    assert "paused" not in admin_rows["instagram"]
    started = await client.post("/social/connections/instagram/authorize", headers=admin_headers)
    assert started.status_code == 200

    await feature_flag("instagram_publishing", web_enabled=True)
    user_rows = await providers(auth_headers)
    assert user_rows["instagram"]["configured"] is True
    feature_flags.clear_cache()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "get_post_notification_context", "mark_publish_notification_sent"])
async def test_pending_publish_has_one_winner_and_notification_errors_are_isolated(
    social_setup, client, db_session, auth_headers, monkeypatch, initialized_database, failure,
):
    import asyncio
    from sqlalchemy.ext.asyncio import async_sessionmaker

    provider, payload = social_setup
    await db_session.execute(text("UPDATE users SET notify_on_publish = true WHERE id = 'user-1'"))
    await db_session.commit()
    response = await client.post("/social/posts", headers=auth_headers, json=payload)
    post_id = response.json()["post"]["id"]
    service = SocialService(db_session, queue_adapter=FakeQueue())
    provider.publish_result = PublishResult(None, None, pending_handle="accepted")
    pending = await service.publish_post(post_id)
    provider.resolve_pending = lambda *_: PublishResult("completed", None)
    events = []
    monkeypatch.setattr(social_service, "capture_event", lambda event, *args: events.append(event))
    sent = []

    class Mail:
        is_configured = True

        async def send_clip_published_email(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(social_service, "SocialPublishEmailService", lambda config: Mail())

    async def fail_query(db, post_id):
        await db.execute(text("SELECT 1 / 0"))

    if failure:
        monkeypatch.setattr(service.repo, failure, fail_query)
    async with async_sessionmaker(initialized_database)() as other_db:
        second = SocialService(other_db, queue_adapter=FakeQueue())
        results = await asyncio.gather(
            service.resolve_pending_post(pending), second.resolve_pending_post(pending)
        )
        assert all(result["status"] == "published" for result in results)
        assert events == ["social_post_published"]
        assert len(sent) == (0 if failure == "get_post_notification_context" else 1)
        assert results[0]["published_at"] == results[1]["published_at"]


@pytest.mark.asyncio
async def test_publish_notification_respects_user_setting_and_stamps_once(
    social_setup, client, db_session, auth_headers, monkeypatch,
):
    _, payload = social_setup
    sent = []

    class FakePublishEmailService:
        def __init__(self, config):
            self.config = config

        is_configured = True

        async def send_clip_published_email(self, **kwargs):
            sent.append(kwargs)
            return {"MessageId": f"msg-{len(sent)}"}

    monkeypatch.setattr(social_service, "SocialPublishEmailService", FakePublishEmailService)
    payload["repost"] = True  # the clip is published twice on purpose

    # Publish notifications are off by default.
    first_res = await client.post("/social/posts", headers=auth_headers, json=payload)
    assert first_res.status_code == 200
    first_post = first_res.json()["post"]

    service = SocialService(db_session, queue_adapter=FakeQueue())
    published = await service.publish_post(first_post["id"])
    assert published["status"] == "published"
    assert sent == []

    first_row = (
        await db_session.execute(
            text("SELECT publish_notification_sent_at FROM social_posts WHERE id = :id"),
            {"id": first_post["id"]},
        )
    ).fetchone()
    assert first_row.publish_notification_sent_at is None

    # Turn on publish notifications for the user and publish another clip.
    await db_session.execute(
        text("UPDATE users SET notify_on_publish = true WHERE id = 'user-1'")
    )
    await db_session.commit()

    second_res = await client.post("/social/posts", headers=auth_headers, json=payload)
    assert second_res.status_code == 200
    second_post = second_res.json()["post"]

    published_second = await service.publish_post(second_post["id"])
    assert published_second["status"] == "published"
    assert len(sent) == 1
    assert sent[0]["recipient"].email == "user-1@example.com"

    second_row = (
        await db_session.execute(
            text("SELECT publish_notification_sent_at FROM social_posts WHERE id = :id"),
            {"id": second_post["id"]},
        )
    ).fetchone()
    assert second_row.publish_notification_sent_at is not None


@pytest.mark.asyncio
async def test_calendar_window_and_rescheduling_a_scheduled_post(
    social_setup, client, db_session, auth_headers,
):
    """The posting calendar reads one window in time order and moves or rewords scheduled posts only."""
    _provider, payload = social_setup
    when = datetime.now(timezone.utc) + timedelta(days=2)
    created = await client.post(
        "/social/posts", headers=auth_headers,
        json={**payload, "scheduled_for": when.isoformat(), "caption": "first"},
    )
    assert created.status_code == 200
    post_id = created.json()["post"]["id"]

    window = {"starts_at": (when - timedelta(days=1)).isoformat(), "ends_at": (when + timedelta(days=1)).isoformat()}
    listed = await client.get("/social/posts", headers=auth_headers, params=window)
    assert [p["id"] for p in listed.json()["posts"]] == [post_id]
    outside = await client.get(
        "/social/posts", headers=auth_headers,
        params={"starts_at": (when + timedelta(days=3)).isoformat(), "ends_at": (when + timedelta(days=4)).isoformat()},
    )
    assert outside.json()["posts"] == []
    too_wide = await client.get(
        "/social/posts", headers=auth_headers,
        params={"starts_at": when.isoformat(), "ends_at": (when + timedelta(days=200)).isoformat()},
    )
    assert too_wide.status_code == 400

    later = when + timedelta(days=1, hours=3)
    moved = await client.patch(
        f"/social/posts/{post_id}", headers=auth_headers,
        json={"scheduled_for": later.isoformat(), "caption": "  new words  ", "hashtags": ["#Clips", "clips"]},
    )
    assert moved.status_code == 200, moved.text
    post = moved.json()["post"]
    assert post["caption"] == "new words"
    assert datetime.fromisoformat(post["scheduled_for"]) == later.replace(microsecond=later.microsecond)

    past = await client.patch(
        f"/social/posts/{post_id}", headers=auth_headers,
        json={"scheduled_for": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()},
    )
    assert past.status_code == 400

    cancelled = await client.post(f"/social/posts/{post_id}/cancel", headers=auth_headers)
    assert cancelled.status_code == 200
    after_cancel = await client.patch(f"/social/posts/{post_id}", headers=auth_headers, json={"caption": "late"})
    assert after_cancel.status_code == 400


async def _post_count(db_session, clip_id):
    return (await db_session.execute(
        text("SELECT count(*) FROM social_posts WHERE clip_id = :clip_id"), {"clip_id": clip_id},
    )).scalar_one()


@pytest.mark.asyncio
async def test_concurrent_identical_posts_make_one_post(
    social_setup, client, db_session, auth_headers, monkeypatch,
):
    _provider, payload = social_setup
    # Both requests pass every check before either writes a row.
    barrier = asyncio.Barrier(2)
    original = SocialService._media_exists

    async def media_exists(self, reference):
        await asyncio.wait_for(barrier.wait(), 5)
        return await original(self, reference)

    monkeypatch.setattr(SocialService, "_media_exists", media_exists)
    first, second = await asyncio.gather(
        client.post("/social/posts", headers=auth_headers, json=payload),
        client.post("/social/posts", headers=auth_headers, json=payload),
    )
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json()["post"]["id"] == second.json()["post"]["id"]
    assert await _post_count(db_session, payload["clip_id"]) == 1


@pytest.mark.asyncio
async def test_repeated_idempotency_key_returns_the_same_post_with_real_repository(
    social_setup, client, db_session, auth_headers,
):
    _provider, payload = social_setup
    headers = {**auth_headers, "Idempotency-Key": "publish-dialog-1:acc"}
    body = {**payload, "repost": True}
    first = await client.post("/social/posts", headers=headers, json=body)
    second = await client.post("/social/posts", headers=headers, json=body)
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json()["post"]["id"] == second.json()["post"]["id"]
    # A replay of this request's own key is not someone else's post.
    assert first.json()["duplicate"] is second.json()["duplicate"] is False
    in_body = await client.post(
        "/social/posts", headers=auth_headers,
        json={**body, "idempotency_key": "publish-dialog-1:acc"},
    )
    assert in_body.json()["post"]["id"] == first.json()["post"]["id"]
    assert await _post_count(db_session, payload["clip_id"]) == 1


@pytest.mark.asyncio
async def test_intentional_repost_creates_a_second_post_with_real_repository(
    social_setup, client, db_session, auth_headers,
):
    _provider, payload = social_setup
    first = await client.post("/social/posts", headers=auth_headers, json=payload)
    duplicate = await client.post("/social/posts", headers=auth_headers, json=payload)
    repost = await client.post("/social/posts", headers=auth_headers, json={**payload, "repost": True})
    assert first.status_code == duplicate.status_code == repost.status_code == 200
    assert duplicate.json()["post"]["id"] == first.json()["post"]["id"]
    assert repost.json()["post"]["id"] != first.json()["post"]["id"]
    # Only the answer that reused another request's post says so.
    assert [r.json()["duplicate"] for r in (first, duplicate, repost)] == [False, True, False]
    assert await _post_count(db_session, payload["clip_id"]) == 2


@pytest.mark.asyncio
async def test_a_second_key_answered_with_a_recent_post_keeps_that_post_after_the_window(
    social_setup, client, db_session, auth_headers,
):
    # Two publish sheets (two keys) for the same clip and account, moments apart:
    # the second gets the first post back. Replaying the second key later, when
    # the duplicate window is over, must still return that post.
    _provider, payload = social_setup
    first = await client.post(
        "/social/posts", headers={**auth_headers, "Idempotency-Key": "sheet-a:acc"}, json=payload,
    )
    second = await client.post(
        "/social/posts", headers={**auth_headers, "Idempotency-Key": "sheet-b:acc"}, json=payload,
    )
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    post_id = first.json()["post"]["id"]
    assert second.json()["post"]["id"] == post_id
    assert second.json()["duplicate"] is True
    await db_session.execute(
        text("UPDATE social_posts SET created_at = NOW() - INTERVAL '1 hour' WHERE id = :id"),
        {"id": post_id},
    )
    await db_session.commit()

    replay = await client.post(
        "/social/posts", headers={**auth_headers, "Idempotency-Key": "sheet-b:acc"}, json=payload,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["post"]["id"] == post_id
    assert await _post_count(db_session, payload["clip_id"]) == 1


class _DedupQueue:
    """Like JobQueue: a job id that already exists is refused."""

    def __init__(self, interrupt_first: bool = False):
        self.jobs: list[str] = []
        self._interrupt = interrupt_first

    async def enqueue_job(self, function_name, *args, **kwargs):
        if self._interrupt:
            self._interrupt = False
            # The request is cut off after the post's commit, before its job exists.
            raise asyncio.CancelledError()
        job_id = kwargs["_job_id"]
        if job_id in self.jobs:
            raise social_service.DuplicateJobError(f"Job {job_id} already exists")
        self.jobs.append(job_id)
        return job_id


@pytest.mark.asyncio
async def test_replaying_a_request_cut_off_before_its_enqueue_queues_the_post_once(
    social_setup, db_session,
):
    _provider, payload = social_setup
    queue = _DedupQueue(interrupt_first=True)
    service = SocialService(db_session, queue_adapter=queue)
    args = dict(
        task_id=payload["task_id"], clip_id=payload["clip_id"],
        social_account_id=payload["social_account_id"], title="t", caption="c", hashtags=None,
        privacy_level="private", scheduled_for=None, idempotency_key="sheet-c:acc",
    )
    with pytest.raises(asyncio.CancelledError):
        await service.create_post("user-1", **args)
    stranded = (await db_session.execute(
        text("SELECT id, status FROM social_posts WHERE clip_id = :clip_id"), {"clip_id": payload["clip_id"]},
    )).one()
    assert stranded.status == "queued"
    assert queue.jobs == []

    replayed = await service.create_post("user-1", **args)
    assert replayed["id"] == stranded.id
    assert queue.jobs == [f"social:{stranded.id}:0"]
    # Another replay, or the original job still being there, adds nothing.
    await service.create_post("user-1", **args)
    assert queue.jobs == [f"social:{stranded.id}:0"]
    assert await _post_count(db_session, payload["clip_id"]) == 1


@pytest.mark.asyncio
async def test_settings_keep_scheduled_clip_and_claim_uses_new_render(
    social_setup, client, db_session, auth_headers, tmp_path,
):
    from unittest.mock import AsyncMock
    from src.services.task_service import TaskService

    _, payload = social_setup
    payload["scheduled_for"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    post = (await client.post("/social/posts", headers=auth_headers, json=payload)).json()["post"]
    edited = tmp_path / "edited.mp4"
    edited.write_bytes(b"edited")
    service = TaskService(db_session)
    service.task_repo.get_task_by_id = AsyncMock(return_value={
        "source_type": "video_url", "source_url": "upload://input.mp4",
    })
    service.video_service.resolve_local_video_path = lambda _: edited
    service._load_task_source_settings = AsyncMock(return_value={"output_format": "original"})
    service.video_service.create_video_clips = AsyncMock(return_value=[{
        "clip_id": 1, "filename": edited.name, "path": str(edited), "start_time": "00:00",
        "end_time": "00:10", "duration": 10,
    }])
    await service.regenerate_all_clips_for_task(payload["task_id"], None, 28, None, "default")
    publishing = SocialService(db_session, queue_adapter=FakeQueue())
    detail = await publishing.get_post("user-1", post["id"])
    assert detail["status"] == "scheduled"
    assert detail["clip_id"] == payload["clip_id"]
    await publishing.repo.update_post(db_session, post["id"], status="queued")
    claimed = await publishing.repo.claim_post(db_session, post["id"], media_token_expires_at=None)
    assert claimed["source_file_path"] == str(edited)

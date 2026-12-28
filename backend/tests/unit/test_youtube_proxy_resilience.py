"""Resilience tests for exhausted proxy accounts (407) and non-sticky fallback."""

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src import youtube_proxy_trial as t
from src.youtube_proxy import ByteBudget, is_bot_check_error, is_proxy_account_error, is_transient_proxy_error


@pytest.fixture(autouse=True)
def clean_cooldowns():
    t._clear_local_cooldowns()
    yield
    t._clear_local_cooldowns()


def test_proxy_account_error_classification_and_context_isolation():
    exhausted = RuntimeError(
        "ERROR: [youtube] abc: Unable to download API page: "
        "('Unable to connect to proxy', OSError('Tunnel connection failed: 407 TRAFFIC_EXHAUSTED'))"
    )
    assert is_proxy_account_error(exhausted)
    assert t.is_proxy_exhausted_error(exhausted)
    assert not is_transient_proxy_error(exhausted)

    bare_407 = RuntimeError("HTTP Error 407: Proxy Authentication Required")
    assert is_proxy_account_error(bare_407)
    assert not t.is_proxy_exhausted_error(bare_407)
    assert not is_transient_proxy_error(bare_407)

    transient = RuntimeError("Tunnel connection failed: 502 NO_HOST_CONNECTION")
    assert not is_proxy_account_error(transient)
    assert is_transient_proxy_error(transient)

    bot_curly = RuntimeError("ERROR: [youtube] abc: Sign in to confirm you\u2019re not a bot.")
    assert is_bot_check_error(bot_curly)
    assert not is_proxy_account_error(bot_curly)

    # Implicit __context__ from an outer 407 handler must not mark an unrelated
    # inner error as a proxy account error.
    unrelated = None
    try:
        try:
            raise exhausted
        except RuntimeError:
            raise ValueError("bad video format")
    except ValueError as err:
        unrelated = err
    assert unrelated is not None and unrelated.__context__ is exhausted
    assert not is_proxy_account_error(unrelated)


def test_failed_407_fallback_does_not_pin_provider_and_trips_cooldown():
    route = t.Route("test:resilience", "task-1", 0, "http://u:p@proxy.geonode.io:10000", active="geonode")
    events = []
    calls = []
    fake_redis = MagicMock()
    fake_redis.get.return_value = None

    def attempt(_op, **kw):
        prov = t._provider.get()
        calls.append(prov)
        if prov == "geonode":
            raise RuntimeError("primary failed")
        raise RuntimeError("Tunnel connection failed: 407 TRAFFIC_EXHAUSTED")

    token = t._route.set(route)
    try:
        with (
            patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER="geonode"),
            patch.object(t, "_sync_redis", return_value=fake_redis),
            patch.object(t, "_record", side_effect=lambda r, e, **v: events.append((e, v))),
        ):
            with pytest.raises(RuntimeError, match="407 TRAFFIC_EXHAUSTED"):
                t.trial_retry(attempt)(None, budget=ByteBudget(500))
    finally:
        t._route.reset(token)

    assert calls == ["geonode", "dataimpulse"]
    assert route.active == "geonode"
    assert not any(e == "fallback" for e, _ in events)
    assert any(e == "fallback_attempt" and v["provider"] == "dataimpulse" for e, v in events)
    fake_redis.setex.assert_called_once_with(
        "test:resilience:cooldown:dataimpulse", t._PROVIDER_COOLDOWN_SECONDS, "1"
    )

    # Next task skips the exhausted fallback immediately and surfaces primary error.
    calls.clear()
    route2 = t.Route("test:resilience", "task-2", 0, "http://u:p@proxy.geonode.io:10000", active="geonode")
    token2 = t._route.set(route2)
    try:
        with (
            patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER="geonode"),
            patch.object(t, "_sync_redis", return_value=fake_redis),
            patch.object(t, "_record"),
        ):
            with pytest.raises(RuntimeError, match="primary failed"):
                t.trial_retry(attempt)(None, budget=ByteBudget(500))
    finally:
        t._route.reset(token2)

    assert calls == ["geonode"]


def test_pinned_secondary_407_fails_over_to_healthy_primary():
    route = t.Route("test:sec407", "task-pinned", 0, "http://u:p@proxy.geonode.io:10000", active="dataimpulse")
    calls = []
    events = []
    fake_redis = MagicMock()
    fake_redis.get.return_value = None

    def attempt(_op, **kw):
        prov = t._provider.get()
        calls.append(prov)
        if prov == "dataimpulse":
            raise RuntimeError("Tunnel connection failed: 407 TRAFFIC_EXHAUSTED")
        return "recovered-on-primary"

    token = t._route.set(route)
    try:
        with (
            patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER="geonode"),
            patch.object(t, "_sync_redis", return_value=fake_redis),
            patch.object(t, "_record", side_effect=lambda r, e, **v: events.append((e, v))),
        ):
            assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "recovered-on-primary"
    finally:
        t._route.reset(token)

    assert calls == ["dataimpulse", "geonode"]
    assert route.active == "geonode"
    assert any(e == "fallback" and v["provider"] == "geonode" and v["error_type"] == "RuntimeError" for e, v in events)


@pytest.mark.parametrize("primary,secondary", [("geonode", "dataimpulse"), ("dataimpulse", "geonode")])
def test_407_on_primary_skips_to_healthy_fallback_without_pinning_cooldown_skips(primary, secondary):
    calls = []
    events = []
    fake_redis = MagicMock()
    fake_redis.get.return_value = None

    def attempt(_op, **kw):
        prov = t._provider.get()
        calls.append(prov)
        if prov == primary:
            raise RuntimeError("Tunnel connection failed: 407 TRAFFIC_EXHAUSTED")
        return "ok"

    prefix = f"test:pri407:{primary}"
    with (
        patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER=primary, YOUTUBE_PROXY_TRIAL_PREFIX=prefix),
        patch.object(t, "_template", return_value="http://u:p@proxy.geonode.io:10000"),
        patch.object(t, "_sync_redis", return_value=fake_redis),
        patch.object(t, "_record", side_effect=lambda r, e, **v: events.append((e, v))),
    ):
        assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "ok"
        assert calls == [primary, secondary]

        # Subsequent job bypasses the exhausted primary via cooldown, and must
        # NOT pin the secondary to Redis as a permanent fallback.
        calls.clear()
        events.clear()
        route2 = t.Route(prefix, "task-cooldown", 0, "http://u:p@proxy.geonode.io:10000", active=primary)
        token = t._route.set(route2)
        try:
            assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "ok"
        finally:
            t._route.reset(token)

        assert calls == [secondary]
        assert route2.active == primary
        assert not any(e == "fallback" for e, _ in events)


def test_bare_407_requires_two_strikes_before_tripping_shorter_cooldown():
    fake_redis = MagicMock()
    fake_redis.get.return_value = None
    calls = []

    def attempt(_op, **kw):
        prov = t._provider.get()
        calls.append(prov)
        if prov == "dataimpulse":
            raise RuntimeError("HTTP Error 407: Proxy Authentication Required")
        return "ok"

    with (
        patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER="dataimpulse", YOUTUBE_PROXY_TRIAL_PREFIX="test:bare407"),
        patch.object(t, "_template", return_value="http://u:p@proxy.geonode.io:10000"),
        patch.object(t, "_sync_redis", return_value=fake_redis),
        patch.object(t, "_record"),
    ):
        # Strike 1: fails over to geonode, does NOT trip fleet-wide cooldown yet.
        assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "ok"
        assert calls == ["dataimpulse", "geonode"]
        fake_redis.setex.assert_not_called()

        # Strike 2: trips shorter cooldown (60s).
        calls.clear()
        assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "ok"
        assert calls == ["dataimpulse", "geonode"]
        fake_redis.setex.assert_called_once_with(
            "test:bare407:cooldown:dataimpulse", t._BARE_407_COOLDOWN_SECONDS, "1"
        )

        # Call 3: now in cooldown, skips dataimpulse.
        calls.clear()
        assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "ok"
        assert calls == ["geonode"]


def test_failed_job_clears_active_provider_but_cancellation_keeps_it():
    async def exercise():
        redis = AsyncMock()
        redis.hget.return_value = b"dataimpulse"
        redis.get.side_effect = lambda key: b"1" if key.endswith(":cooldown:dataimpulse") else None
        seen = []

        async def fail_job(**_kw):
            seen.append(t._route.get().active)
            raise RuntimeError("boom")

        async def cancel_job(**_kw):
            raise asyncio.CancelledError()

        with (
            patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER="geonode", YOUTUBE_PROXY_TRIAL_PREFIX="test:retry"),
            patch.object(t, "_template", return_value="http://u:p@proxy.geonode.io:10000"),
        ):
            with pytest.raises(RuntimeError, match="boom"):
                await t.run_trial_job(fail_job, redis, "task-retry", "youtube")
            assert seen == ["geonode"]
            redis.hdel.assert_awaited_once_with("test:retry:job:task-retry", "active_provider")

            redis.hdel.reset_mock()
            with pytest.raises(asyncio.CancelledError):
                await t.run_trial_job(cancel_job, redis, "task-cancel", "youtube")
            redis.hdel.assert_not_awaited()

    asyncio.run(exercise())

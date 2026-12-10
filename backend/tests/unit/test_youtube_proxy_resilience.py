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


def test_proxy_account_error_classification():
    exhausted = RuntimeError(
        "ERROR: [youtube] abc: Unable to download API page: "
        "('Unable to connect to proxy', OSError('Tunnel connection failed: 407 TRAFFIC_EXHAUSTED'))"
    )
    assert is_proxy_account_error(exhausted)
    assert not is_transient_proxy_error(exhausted)
    assert t._is_proxy_account_error(exhausted)

    transient = RuntimeError("Tunnel connection failed: 502 NO_HOST_CONNECTION")
    assert not is_proxy_account_error(transient)
    assert is_transient_proxy_error(transient)

    bot_curly = RuntimeError("ERROR: [youtube] abc: Sign in to confirm you\u2019re not a bot.")
    assert is_bot_check_error(bot_curly)
    assert not is_proxy_account_error(bot_curly)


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
    # Never pinned to the failed fallback provider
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


def test_407_on_primary_skips_directly_to_healthy_fallback():
    calls = []
    fake_redis = MagicMock()
    fake_redis.get.return_value = None

    def attempt(_op, **kw):
        prov = t._provider.get()
        calls.append(prov)
        if prov == "geonode":
            raise RuntimeError("Tunnel connection failed: 407 TRAFFIC_EXHAUSTED")
        return "ok"

    with (
        patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER="geonode", YOUTUBE_PROXY_TRIAL_PREFIX="test:pri407"),
        patch.object(t, "_template", return_value="http://u:p@proxy.geonode.io:10000"),
        patch.object(t, "_sync_redis", return_value=fake_redis),
        patch.object(t, "_record"),
    ):
        assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "ok"
        assert calls == ["geonode", "dataimpulse"]

        calls.clear()
        assert t.trial_retry(attempt)(None, budget=ByteBudget(500)) == "ok"
        assert calls == ["dataimpulse"]


def test_failed_job_clears_active_provider_and_bypasses_cooldown():
    async def exercise():
        redis = AsyncMock()
        redis.hget.return_value = b"dataimpulse"
        redis.get.side_effect = lambda key: b"1" if key.endswith(":cooldown:dataimpulse") else None
        seen = []

        async def fail_job(**_kw):
            seen.append(t._route.get().active)
            raise RuntimeError("boom")

        with (
            patch.dict(os.environ, YOUTUBE_PROXY_DEFAULT_PROVIDER="geonode", YOUTUBE_PROXY_TRIAL_PREFIX="test:retry"),
            patch.object(t, "_template", return_value="http://u:p@proxy.geonode.io:10000"),
        ):
            with pytest.raises(RuntimeError, match="boom"):
                await t.run_trial_job(fail_job, redis, "task-retry", "youtube")

        assert seen == ["geonode"]
        redis.hdel.assert_awaited_once_with("test:retry:job:task-retry", "active_provider")

    asyncio.run(exercise())

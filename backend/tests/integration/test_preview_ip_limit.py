"""Free previews per network (src/onboarding/preview_ip_limit.py), against real Redis."""

import asyncio
from uuid import uuid4

import pytest
import redis.asyncio as redis
from starlette.requests import Request

from src.config import get_config
from src.onboarding import preview_ip_limit as limiter
from tests.fixtures.factories import create_user
from tests.integration.test_preview_onboarding import _preview, hosted  # noqa: F401

NETWORK = "1.1.1.1"


@pytest.fixture
async def places(app):
    """Real Redis, with this file's networks forgotten before and after."""
    config = get_config()
    client = redis.Redis(host=config.redis_host, port=config.redis_port)
    try:
        await client.ping()
    except Exception:
        pytest.skip("Redis is not reachable")
    await client.delete(limiter._key(NETWORK))
    yield client
    await client.delete(limiter._key(NETWORK))
    await client.aclose()


def _request(headers):
    return Request({"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})


async def test_the_fourth_account_on_a_network_is_refused(client, auth_headers, db_session, hosted, places):  # noqa: F811
    await create_user(db_session, user_id="user-1", email_verified=True)
    headers = {**auth_headers, "x-supoclip-client-ip": NETWORK}
    for _ in range(3):
        assert await limiter.take_place(NETWORK, str(uuid4()))

    status = (await client.get("/onboarding/status", headers=headers)).json()["preview"]
    assert (status["eligible"], status["reason"]) == (False, "network_limit")
    refused = await _preview(client, headers)
    assert refused.status_code == 403 and refused.json()["detail"]["reason"] == "network_limit"

    # The same person at another address, or with no known address, is fine.
    assert (await _preview(client, auth_headers)).status_code == 200


async def test_creating_a_preview_takes_a_place_and_looking_does_not(client, auth_headers, db_session, hosted, places):  # noqa: F811
    await create_user(db_session, user_id="user-1", email_verified=True)
    headers = {**auth_headers, "x-supoclip-client-ip": NETWORK}
    await client.get("/onboarding/status", headers=headers)
    assert await places.zcard(limiter._key(NETWORK)) == 0
    assert (await _preview(client, headers)).status_code == 200
    assert await places.zcard(limiter._key(NETWORK)) == 1
    assert 0 < await places.ttl(limiter._key(NETWORK)) <= 24 * 3600


async def test_simultaneous_accounts_share_three_places_and_a_retry_keeps_its_own(places, monkeypatch):
    users = [str(uuid4()) for _ in range(10)]
    taken = await asyncio.gather(*(limiter.take_place(NETWORK, user) for user in users))
    assert sum(taken) == 3
    winner = users[taken.index(True)]
    assert await limiter.take_place(NETWORK, winner)

    # A day later the places are free again.
    now = limiter.time.time()
    monkeypatch.setattr(limiter.time, "time", lambda: now + limiter.WINDOW_SECONDS + 1)
    assert await limiter.take_place(NETWORK, users[taken.index(False)])


async def test_the_limit_can_be_off_and_an_outage_refuses_nobody(places, monkeypatch):
    for _ in range(3):
        await limiter.take_place(NETWORK, str(uuid4()))
    monkeypatch.setenv("PREVIEW_IP_DAILY_LIMIT", "0")
    assert await limiter.take_place(NETWORK, "someone")
    monkeypatch.delenv("PREVIEW_IP_DAILY_LIMIT")
    monkeypatch.setattr(get_config(), "redis_port", 1)
    assert await limiter.take_place(NETWORK, "someone")


async def test_a_redis_that_never_answers_does_not_hold_the_request(app, monkeypatch):
    async def silent(reader, writer):
        await reader.read()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    try:
        monkeypatch.setattr(get_config(), "redis_host", "127.0.0.1")
        monkeypatch.setattr(get_config(), "redis_port", server.sockets[0].getsockname()[1])
        monkeypatch.setattr(limiter, "REDIS_SECONDS", 0.2)
        assert await asyncio.wait_for(limiter.take_place(NETWORK, "someone"), 5)
    finally:
        server.close()


@pytest.mark.parametrize("headers, network", [
    ({"x-supoclip-signature": "s", "x-supoclip-client-ip": "1.1.1.1", "x-real-ip": "8.8.8.8"}, "1.1.1.1"),
    # Not signed by the web server: its header can be made up.
    ({"authorization": "Bearer sk_x", "x-supoclip-client-ip": "1.1.1.1", "x-real-ip": "8.8.8.8"}, "8.8.8.8"),
    ({"authorization": "Bearer sk_x", "x-supoclip-signature": "s", "x-supoclip-client-ip": "1.1.1.1", "x-real-ip": "8.8.8.8"}, "8.8.8.8"),
    ({"x-forwarded-for": "9.9.9.9, 8.8.8.8"}, "8.8.8.8"),
    ({"x-real-ip": "2606:4700:4700:1:2:3:4:5"}, "2606:4700:4700:1::/64"),
    ({"x-real-ip": "::ffff:8.8.8.8"}, "8.8.8.8"),
    ({"x-real-ip": "172.18.0.4"}, None),
    ({"x-real-ip": "not-an-address"}, None),
    ({"x-supoclip-signature": "s"}, None),
])
def test_whose_address_counts(headers, network):
    assert limiter.client_network(_request(headers)) == network

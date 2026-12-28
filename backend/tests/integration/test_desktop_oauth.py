"""The desktop app's sign-in against real PostgreSQL and Redis, as a stock self-hosted server runs it."""

import socket
from urllib.parse import parse_qs, urlsplit

import pytest
import redis.asyncio as redis
from sqlalchemy import text

from src.config import get_config
from src.services.mcp_oauth_service import DESKTOP_CLIENT_ID, pkce_challenge
from tests.fixtures.factories import create_user

VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
REDIRECT = "http://127.0.0.1:53124/callback"


@pytest.fixture
async def server(app, db_session):
    config = get_config()
    try:
        socket.create_connection((config.redis_host, config.redis_port), 1).close()
    except OSError:
        pytest.skip("Redis is not reachable")
    # Earlier runs count against the same limits.
    async with redis.Redis(host=config.redis_host, port=config.redis_port, decode_responses=True) as client:
        async for key in client.scan_iter("mcp_oauth:rate:desktop*"):
            await client.delete(key)
    # No MCP server and no mail: what a fresh self-hosted install looks like.
    config.mcp_oauth_secret = None
    config.app_base_url = "http://localhost:3107"
    await create_user(db_session, user_id="user-1", email_verified=False)
    yield config
    await db_session.execute(text("DELETE FROM desktop_sessions WHERE user_id = 'user-1'"))
    await db_session.commit()


def start(client, **changes):
    params = {
        "response_type": "code", "client_id": DESKTOP_CLIENT_ID, "redirect_uri": REDIRECT, "state": "st",
        "code_challenge": pkce_challenge(VERIFIER), "code_challenge_method": "S256", "device": "Mac", **changes,
    }
    return client.get("/oauth/authorize", params=params, follow_redirects=False)


def swap(client, code, **changes):
    return client.post("/oauth/token", data={
        "grant_type": "authorization_code", "client_id": DESKTOP_CLIENT_ID, "code": code,
        "redirect_uri": REDIRECT, "code_verifier": VERIFIER, **changes,
    })


async def allowed_code(client, auth_headers):
    started = await start(client)
    assert started.status_code == 302, started.text
    consent = urlsplit(started.headers["location"])
    assert (consent.netloc, consent.path) == ("localhost:3107", "/oauth/consent")
    request_id = parse_qs(consent.query)["request"][0]
    shown = (await client.get(f"/oauth/requests/{request_id}", headers=auth_headers)).json()
    assert (shown["kind"], shown["client_name"], shown["redirect_host"], shown["email_verified"]) == (
        "desktop", "SupoClip Desktop", "127.0.0.1", True)
    decided = await client.post(f"/oauth/requests/{request_id}/decision", headers=auth_headers, json={"approve": True})
    back = urlsplit(decided.json()["redirect_url"])
    assert back.netloc == "127.0.0.1:53124" and parse_qs(back.query)["state"] == ["st"]
    return parse_qs(back.query)["code"][0]


def renew(client, refresh_token):
    return client.post("/oauth/token", data={
        "grant_type": "refresh_token", "client_id": DESKTOP_CLIENT_ID, "refresh_token": refresh_token,
    })


async def works(client, access_token):
    """The status of a request the app makes all the time."""
    return (await client.get("/tasks/billing/summary", headers={"Authorization": f"Bearer {access_token}"})).status_code


async def signed_in(client, auth_headers):
    issued = await swap(client, await allowed_code(client, auth_headers))
    assert issued.status_code == 200, issued.text
    assert issued.headers["cache-control"] == "no-store"
    return issued.json()


async def test_signs_in_without_the_mcp_server_or_an_api_key(client, server, auth_headers, db_session):
    assert (await client.get("/oauth/desktop")).json() == {
        "name": "SupoClip", "self_host": True, "app_url": "http://localhost:3107",
    }
    code = await allowed_code(client, auth_headers)
    issued = (await swap(client, code)).json()
    assert issued["access_token"].startswith("sda_") and issued["expires_in"] == 3600
    assert await works(client, issued["access_token"]) == 200
    assert await works(client, issued["refresh_token"]) == 401
    assert (await swap(client, code)).json()["error"] == "invalid_grant"
    assert (await db_session.execute(text("SELECT count(*) FROM api_keys WHERE user_id = 'user-1'"))).scalar() == 0
    kept = str((await db_session.execute(text("SELECT * FROM desktop_sessions"))).fetchall())
    assert issued["access_token"] not in kept and issued["refresh_token"] not in kept


async def test_the_limit_of_api_keys_does_not_count(client, server, auth_headers, monkeypatch):
    monkeypatch.setattr("src.services.mcp_oauth_service.MAX_KEYS_PER_USER", 0)
    await signed_in(client, auth_headers)


async def test_renewing_replaces_both_tokens(client, server, auth_headers, db_session):
    first = await signed_in(client, auth_headers)
    second = (await renew(client, first["refresh_token"])).json()
    assert await works(client, first["access_token"]) == 401
    assert await works(client, second["access_token"]) == 200
    # The answer got lost, so the app asks again with what it has.
    third = (await renew(client, first["refresh_token"])).json()
    assert await works(client, third["access_token"]) == 200
    # Later than that only somebody with a copy would, and nobody stays signed in.
    await db_session.execute(text("UPDATE desktop_sessions SET refreshed_at = NOW() - INTERVAL '2 minutes'"))
    await db_session.commit()
    assert (await renew(client, first["refresh_token"])).json()["error"] == "invalid_grant"
    assert await works(client, third["access_token"]) == 401
    assert (await renew(client, third["refresh_token"])).status_code == 400


async def test_tokens_run_out(client, server, auth_headers, db_session):
    issued = await signed_in(client, auth_headers)
    await db_session.execute(text("UPDATE desktop_sessions SET access_expires_at = NOW()"))
    await db_session.commit()
    assert await works(client, issued["access_token"]) == 401
    issued = (await renew(client, issued["refresh_token"])).json()
    await db_session.execute(text("UPDATE desktop_sessions SET expires_at = NOW()"))
    await db_session.commit()
    assert (await renew(client, issued["refresh_token"])).json()["error"] == "invalid_grant"


async def test_a_suspended_account_is_told_so_and_comes_back(client, server, auth_headers, db_session):
    issued = await signed_in(client, auth_headers)
    await db_session.execute(text("UPDATE users SET suspended_at = NOW() WHERE id = 'user-1'"))
    await db_session.commit()
    assert await works(client, issued["access_token"]) == 403
    assert (await renew(client, issued["refresh_token"])).json()["error"] == "access_denied"
    await db_session.execute(text("UPDATE users SET suspended_at = NULL WHERE id = 'user-1'"))
    await db_session.commit()
    assert (await renew(client, issued["refresh_token"])).status_code == 200


async def test_signing_out_here_and_from_the_website(client, server, auth_headers):
    here, there = await signed_in(client, auth_headers), await signed_in(client, auth_headers)
    assert (await client.post("/oauth/revoke", data={"token": here["refresh_token"]})).status_code == 200
    assert (await client.post("/oauth/revoke", data={"token": "unknown"})).status_code == 200
    assert await works(client, here["access_token"]) == 401
    # The app's own token opens neither the list nor the keys.
    token = {"Authorization": f"Bearer {there['access_token']}"}
    for path in ("/oauth/sessions", "/api-keys/"):
        assert (await client.get(path, headers=token)).status_code == 401
    [left] = (await client.get("/oauth/sessions", headers=auth_headers)).json()["sessions"]
    assert left["device"] == "Mac"
    assert (await client.delete(f"/oauth/sessions/{left['id']}", headers=auth_headers)).status_code == 200
    assert await works(client, there["access_token"]) == 401
    assert (await client.delete(f"/oauth/sessions/{left['id']}", headers=auth_headers)).status_code == 404


async def test_the_oldest_computer_makes_room(client, server, auth_headers, monkeypatch):
    monkeypatch.setattr("src.services.desktop_session_service.MAX_SESSIONS_PER_USER", 1)
    first, second = await signed_in(client, auth_headers), await signed_in(client, auth_headers)
    assert (await works(client, first["access_token"]), await works(client, second["access_token"])) == (401, 200)


@pytest.mark.parametrize("changes", [{"code_verifier": "x" * 43}, {"redirect_uri": "http://127.0.0.1:1/callback"}])
async def test_a_stolen_code_is_worthless_and_burnt(client, server, auth_headers, changes):
    code = await allowed_code(client, auth_headers)
    assert (await swap(client, code, **changes)).status_code == 400
    assert (await swap(client, code)).status_code == 400


@pytest.mark.parametrize("redirect", [
    "https://evil.example.com/callback", "http://192.168.1.4/callback", "http://127.0.0.1.example.com/", "supoclip://x", "https://127.0.0.1/",
])
async def test_only_returns_to_this_computer(client, server, redirect):
    assert (await start(client, redirect_uri=redirect)).status_code == 400


async def test_only_the_desktop_app_with_pkce(client, server):
    assert (await start(client, client_id="other")).status_code == 400
    assert (await start(client, code_challenge_method="plain")).status_code == 400


async def test_hosted_accounts_still_need_a_verified_address(client, server, auth_headers):
    server.self_host = False
    request_id = parse_qs(urlsplit((await start(client)).headers["location"]).query)["request"][0]
    assert (await client.get(f"/oauth/requests/{request_id}", headers=auth_headers)).json()["email_verified"] is False
    decided = await client.post(f"/oauth/requests/{request_id}/decision", headers=auth_headers, json={"approve": True})
    assert decided.status_code == 403

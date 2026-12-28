"""At most ``PREVIEW_IP_DAILY_LIMIT`` accounts per network make a free preview in 24 hours.

One account gets one preview, so this counts accounts, not attempts: retrying a preview that
failed never uses up someone else's. Kept in Redis for a day as a keyed hash of the address, never
the address itself. Deleting the project or the account doesn't free a place.

If Redis is unavailable, or the address is unknown, previews are allowed.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import os
import time
from typing import Optional

import redis.asyncio as redis
from fastapi import Request

from ..auth_headers import SIGNATURE_HEADER, extract_api_key
from ..config import get_config

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 3
WINDOW_SECONDS = 24 * 3600
REDIS_SECONDS = 2.0
# Set by the web server from the address nginx saw (server/backend-api.ts).
CLIENT_IP_HEADER = "x-supoclip-client-ip"

# Drop places older than a day, then take one unless the network is full. One script, so
# requests arriving together can't all take the last place. 0 = full.
_RESERVE = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1] - ARGV[4])
if redis.call('ZSCORE', KEYS[1], ARGV[2]) then return 1 end
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[3]) then return 0 end
if ARGV[5] == '0' then return 1 end
redis.call('ZADD', KEYS[1], ARGV[1], ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[4])
return 1
"""


def daily_limit() -> int:
    """0 turns the limit off."""
    try:
        return max(0, int(os.getenv("PREVIEW_IP_DAILY_LIMIT", str(DEFAULT_LIMIT))))
    except ValueError:
        return DEFAULT_LIMIT


def client_network(request: Request) -> Optional[str]:
    """The caller's address, or their /64 for IPv6 (one home gets a whole /64)."""
    headers = request.headers
    if extract_api_key(request) is None and headers.get(SIGNATURE_HEADER):
        # Only the web server can sign, so its word for the browser's address is good.
        raw = headers.get(CLIENT_IP_HEADER)
    else:
        # A direct caller could send that header itself; nginx sets these.
        raw = headers.get("x-real-ip") or (headers.get("x-forwarded-for") or "").rpartition(",")[2]
    try:
        address = ipaddress.ip_address((raw or "").strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if not address.is_global:
        # A private address is our own proxy, not a person: counting it would refuse everyone.
        return None
    if isinstance(address, ipaddress.IPv6Address):
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def _key(network: str) -> str:
    secret = get_config().backend_auth_secret or "preview-ip"
    return "preview:network:" + hmac.new(secret.encode(), network.encode(), hashlib.sha256).hexdigest()[:32]


async def _run(network: Optional[str], user_id: str, *, take: bool) -> int:
    limit = daily_limit()
    if not limit or not network:
        return 1
    config = get_config()
    client = redis.Redis(host=config.redis_host, port=config.redis_port, password=config.redis_password)
    try:
        # A deadline for all of it: a Redis that accepts connections and never answers must not hold
        # the request (and the account's lock) open.
        async with asyncio.timeout(REDIS_SECONDS):
            return int(
                await client.eval(
                    _RESERVE, 1, _key(network), int(time.time()), user_id, limit, WINDOW_SECONDS, int(take)
                )
            )
    except Exception:
        logger.warning("Preview network limit unavailable", exc_info=True)
        return 1
    finally:
        await client.aclose()


async def has_place(network: Optional[str], user_id: str) -> bool:
    return await _run(network, user_id, take=False) > 0


async def take_place(network: Optional[str], user_id: str) -> bool:
    return await _run(network, user_id, take=True) > 0

"""Is an address on a throwaway (temporary inbox) mail service?

These inboxes receive the verification link like any other, so confirming the email doesn't stop
someone making an account per free preview. Two checks: a public domain list, and the mail server
the domain points at. Temporary mail services change domains about weekly but keep their servers, so
the second one catches domains no list has yet.

Relay services that forward to a person's real inbox (Apple, DuckDuckGo, Firefox, SimpleLogin) are
not throwaway and must stay allowed. Anything unclear counts as fine: a failed lookup never refuses
anyone.
"""

from __future__ import annotations

import logging
import time
from functools import lru_cache
from pathlib import Path

import dns.asyncresolver
import dns.exception
import dns.resolver

logger = logging.getLogger(__name__)

DOMAINS_FILE = Path(__file__).parent / "data" / "throwaway_domains.txt"
# Seen in sign-ups, not on the public list, and on a mail server of their own.
EXTRA_DOMAINS = frozenset({"copper-lane.net", "hidingpost.net", "silent-meadow.org"})
MAIL_SERVERS = (
    "wabblywabble.com", "erinn.biz", "dustmail.net", "yopmail.com", "priyohost.net",
    "smtp.is", "temporary-mail.net", "mail.td", "fex.plus",
)
# Most accounts; no need to look these up.
COMMON_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "icloud.com", "me.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com",
    "proton.me", "protonmail.com", "privaterelay.appleid.com", "duck.com", "mozmail.com",
})
LOOKUP_SECONDS = 2.0
CACHE_SECONDS = 6 * 3600
CACHE_SIZE = 5000
_servers: dict[str, tuple[float, tuple[str, ...]]] = {}


@lru_cache(maxsize=1)
def _listed() -> frozenset[str]:
    lines = DOMAINS_FILE.read_text(encoding="utf-8").splitlines()
    return frozenset(line.strip().lower() for line in lines if line.strip() and not line.startswith("#")) | EXTRA_DOMAINS


def _under(name: str, parents) -> bool:
    """``name`` or a domain above it is in ``parents`` (never matching on a bare top-level domain)."""
    labels = name.split(".")
    return any(".".join(labels[index:]) in parents for index in range(len(labels) - 1))


async def _mail_servers(domain: str) -> tuple[str, ...]:
    now = time.monotonic()
    cached = _servers.get(domain)
    if cached and cached[0] > now:
        return cached[1]
    try:
        answer = await dns.asyncresolver.resolve(domain, "MX", lifetime=LOOKUP_SECONDS)
        servers = tuple(str(record.exchange).rstrip(".").lower() for record in answer)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        servers = ()
    except (dns.exception.DNSException, OSError, UnicodeError) as exc:
        logger.warning("Mail server lookup failed: %s", type(exc).__name__)
        return ()
    if len(_servers) >= CACHE_SIZE:
        _servers.clear()
    _servers[domain] = (now + CACHE_SECONDS, servers)
    return servers


async def is_throwaway_email(email: str | None) -> bool:
    domain = (email or "").rpartition("@")[2].strip().rstrip(".").lower()
    if not domain or domain in COMMON_DOMAINS:
        return False
    if _under(domain, _listed()):
        return True
    return any(_under(server, MAIL_SERVERS) for server in await _mail_servers(domain))

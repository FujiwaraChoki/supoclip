"""Upload tickets: a short-lived token that can only send files.

A hosted MCP server can't read somebody's disk, and their AI agent doesn't hold their API key (the connector does).
So the server trades the key for a ticket, and the agent sends the file itself with one ``curl``. A ticket works on the
upload routes only (``auth_headers.resolve_upload_context``) and stands for its key: revoking the key, suspending the
account or leaving the team ends it at once. Redis keeps hashes, never the ticket or the key.
"""

from __future__ import annotations

import secrets
from typing import Optional

from .auth_headers import hash_api_key
from .workers.job_queue import JobQueue

PREFIX = "sut_"
TTL_SECONDS = 3600


def _redis_key(ticket: str) -> str:
    return f"upload_ticket:{hash_api_key(ticket)}"


async def issue(api_key: str) -> str:
    ticket = f"{PREFIX}{secrets.token_urlsafe(32)}"
    await (await JobQueue.get_pool()).set(_redis_key(ticket), hash_api_key(api_key), ex=TTL_SECONDS)
    return ticket


async def key_hash_of(ticket: str) -> Optional[str]:
    """The hash of the API key a ticket stands for, or None once it has expired."""
    stored = await (await JobQueue.get_pool()).get(_redis_key(ticket))
    return stored.decode() if isinstance(stored, bytes) else stored

"""The key a person's own AI agent adds clips with. It opens ``/learn`` for one run and nothing else."""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth_headers import ACCOUNT_SUSPENDED_MESSAGE, hash_api_key
from ..observability import bind_request_user
from ..repositories.style_learning_repository import StyleLearningRepository
from .access import can_learn
from .contracts import KEY_HOURS, KEY_PREFIX, MAX_LIVE_KEYS


async def make_key(db: AsyncSession, run_id: str) -> dict[str, Any]:
    """A new key, shown this once: only its hash is stored."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    expires = await StyleLearningRepository.add_key(
        db, run_id, hash_api_key(key), hours=KEY_HOURS, keep=MAX_LIVE_KEYS
    )
    return {"key": key, "expires_at": expires.isoformat()}


async def run_of_key(request: Request, db: AsyncSession) -> dict[str, Any]:
    """The run the request's learn key adds to. A key is dead once its run started, was discarded or 24 hours passed."""
    scheme, _, key = (request.headers.get("authorization") or "").partition(" ")
    key = key.strip()
    run = None
    if scheme.lower() == "bearer" and key.startswith(KEY_PREFIX):
        run = await StyleLearningRepository.run_for_key(db, hash_api_key(key))
    if run is None or run["status"] != "adding":
        raise HTTPException(401, {
            "code": "KEY_NOT_VALID",
            "message": "This key doesn't work, or no longer does. Ask for a new one on the page it came from.",
        })
    if await StyleLearningRepository.owner_suspended(db, run["user_id"]):
        raise HTTPException(403, {"code": "ACCOUNT_SUSPENDED", "message": ACCOUNT_SUSPENDED_MESSAGE})
    if not await can_learn(db, request, run["user_id"]):
        raise HTTPException(404, {"code": "NOT_AVAILABLE", "message": "This isn't available for the account."})
    bind_request_user(request, run["user_id"])
    return run

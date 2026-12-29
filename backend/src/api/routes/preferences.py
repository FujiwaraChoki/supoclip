"""The caller's own defaults for new projects and email notifications, for API keys as well as the app's session."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ... import create_defaults
from ...auth_headers import resolve_auth_context
from ...clip_presets import PresetError
from ...config import get_config
from ...database import get_db
from ...repositories.branding_repository import Workspace
from .tasks import _read_json_object

router = APIRouter(prefix="/account/defaults", tags=["account"])


async def _defaults(db: AsyncSession, user_id: str) -> dict[str, Any]:
    defaults = await create_defaults.load(db, user_id)
    if defaults is None:
        raise HTTPException(404, "User not found")
    return {"defaults": defaults}


@router.get("")
async def get_defaults(request: Request, db: AsyncSession = Depends(get_db)):
    """What the create screen starts from, named as ``POST /tasks/`` takes it, and ``notify_on_completion``/``notify_on_publish``."""
    return await _defaults(db, (await resolve_auth_context(request, db, get_config())).user_id)


@router.patch("")
async def update_defaults(request: Request, db: AsyncSession = Depends(get_db)):
    """Change the given ones. ``"logo": null`` takes the default logo off. Projects already made stay as they are."""
    payload = await _read_json_object(request)
    ctx = await resolve_auth_context(request, db, get_config())
    try:
        await create_defaults.save(db, Workspace(ctx.user_id, ctx.team_id), payload)
    except PresetError as exc:
        raise HTTPException(exc.status, exc.to_detail()) from None
    return await _defaults(db, ctx.user_id)

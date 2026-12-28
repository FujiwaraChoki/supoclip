"""
What the desktop app tells its own server about how it is used, for the product events in ``analytics.py``.

The app has no PostHog token and talks to nobody but the server it is signed in to. Without
``POSTHOG_PROJECT_TOKEN``, as on most self-hosted servers, nothing goes any further than this.
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...analytics import capture_clip_export, capture_event, client_properties
from ...auth_headers import resolve_authenticated_user_id
from ...config import get_config
from ...database import get_db
from ...repositories.task_repository import TaskRepository

router = APIRouter(prefix="/desktop", tags=["desktop"])


class Usage(BaseModel):
    """``opened``: started, or looked at again after a while. ``saved`` and ``dragged``: clips that left the app."""

    action: Literal["opened", "saved", "dragged"]
    task_id: Optional[str] = Field(default=None, max_length=64)
    clip_count: int = Field(default=1, ge=1, le=1000)


@router.post("/usage", status_code=204)
async def record_usage(usage: Usage, request: Request, db: AsyncSession = Depends(get_db)):
    user_id = await resolve_authenticated_user_id(request, db, get_config())
    about = client_properties(request)
    if about["client"] != "desktop":
        raise HTTPException(status_code=403, detail="Only for the desktop app")
    if usage.action == "opened":
        known = {f"desktop_{key}": about[key] for key in ("app_version", "device") if key in about}
        capture_event("desktop_app_opened", user_id, about, set_properties={"desktop_app": True, **known})
    elif usage.task_id:
        # Somebody else's project is not counted, and not told apart from one that is gone.
        task = await TaskRepository.get_task_by_id(db, usage.task_id)
        surface = "drag" if usage.action == "dragged" else "original"
        capture_clip_export(request, task, surface=surface, format="original", clip_count=usage.clip_count)
    return Response(status_code=204)

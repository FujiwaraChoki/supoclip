"""Clip appearance: style presets, per-user settings, and overlay images.

The Appearance page reads ``GET /appearance`` (styles + saved settings) and
writes ``PUT /appearance``. Overlay images are uploaded as data URLs in the
same payload, written to the shared uploads volume, and served back from
``GET /appearance/overlays/{id}`` so the browser and the export worker read the
same file.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ...appearance import (
    DEFAULT_STYLE_ID,
    AppearanceError,
    list_styles,
    load_appearance,
    overlay_file_path,
    render_layout,
    save_appearance,
)
from ...auth_headers import resolve_authenticated_user_id
from ...config import get_config
from ...database import get_db
from ..pool_timeout import PoolTimeoutRoute

router = APIRouter(
    prefix="/appearance", tags=["appearance"], route_class=PoolTimeoutRoute
)


class OverlayPayload(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = None
    data_url: Optional[str] = None
    position: Optional[str] = None
    x_percent: Optional[float] = None
    y_percent: Optional[float] = None
    width_percent: Optional[float] = None
    opacity: Optional[float] = None
    rotation: Optional[float] = None


class AppearancePayload(BaseModel):
    style_id: Optional[str] = None
    cam_percent: Optional[float] = None
    headline_band_percent: Optional[float] = None
    game_fit: Optional[str] = None
    cam_inset: Optional[List[float]] = None
    overlays: Optional[List[OverlayPayload]] = None


async def _user_id(request: Request, db: AsyncSession) -> str:
    return await resolve_authenticated_user_id(request, db, get_config())


def _document(settings) -> dict:
    return {
        "styles": list_styles(),
        "default_style_id": DEFAULT_STYLE_ID,
        "settings": settings,
        "layout": render_layout(settings),
    }


@router.get("")
async def get_appearance(
    request: Request, db: AsyncSession = Depends(get_db)
):
    user_id = await _user_id(request, db)
    return _document(await load_appearance(db, user_id))


@router.put("")
async def put_appearance(
    body: AppearancePayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user_id = await _user_id(request, db)
    try:
        settings = await save_appearance(db, user_id, body.model_dump(exclude_none=True))
    except AppearanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _document(settings)


@router.get("/overlays/{overlay_id}")
async def get_overlay(
    overlay_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    user_id = await _user_id(request, db)
    settings = await load_appearance(db, user_id)
    overlay = next(
        (item for item in settings["overlays"] if item["id"] == overlay_id), None
    )
    path = overlay_file_path(overlay) if overlay else None
    if path is None:
        raise HTTPException(status_code=404, detail="Overlay not found")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/overlays/{overlay_id}")
async def delete_overlay(
    overlay_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    user_id = await _user_id(request, db)
    settings = await load_appearance(db, user_id)
    remaining = [item for item in settings["overlays"] if item["id"] != overlay_id]
    if len(remaining) == len(settings["overlays"]):
        raise HTTPException(status_code=404, detail="Overlay not found")
    saved = await save_appearance(db, user_id, {**settings, "overlays": remaining})
    return _document(saved)

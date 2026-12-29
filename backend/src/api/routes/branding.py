"""Clip presets and show logos for the caller's active workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from ...auth_headers import resolve_auth_context, resolve_upload_context
from ...brand_logo import MAX_LOGO_UPLOAD_BYTES, LogoError, normalize_logo
from ...clip_presets import PresetError, clean_name, clean_settings, owned_logo
from ...config import get_config
from ...database import get_db
from ...repositories.branding_repository import (
    BrandingLimitReached, BrandingRepository, PresetNameTaken, Workspace,
)
from ...services.task_service import TaskService
from ...utils.async_helpers import run_in_thread
from .media import _read_limited_upload_form
from .tasks import _read_json_object, _require_task_access

router = APIRouter(tags=["presets"])


async def _workspace(
    request: Request, db: AsyncSession, task_id: str | None = None, *, authenticate=resolve_auth_context,
) -> Workspace:
    """The caller's active workspace, or the one of a project they can open: the clip studio may show
    a team's project while another workspace is active."""
    if task_id:
        _, task = await _require_task_access(request, TaskService(db), db, task_id)
        return Workspace.of_task(task)
    ctx = await authenticate(request, db, get_config())
    return Workspace(ctx.user_id, ctx.team_id)


def _refused(exc: Exception) -> HTTPException:
    if isinstance(exc, PresetError):
        return HTTPException(exc.status, exc.to_detail())
    code = "PRESET_NAME_TAKEN" if isinstance(exc, PresetNameTaken) else "LIMIT_REACHED"
    return HTTPException(409, {"code": code, "message": str(exc)})


@router.post("/logos", status_code=201)
async def upload_logo(request: Request, task_id: str | None = None, db: AsyncSession = Depends(get_db)):
    """Upload a logo (multipart field ``logo``; PNG, JPEG or WebP, up to 5 MB). Returns ``{id, width, height}``.

    ``task_id`` stores it in that project's workspace instead of the active one."""
    workspace = await _workspace(request, db, task_id, authenticate=resolve_upload_context)
    # The upload and the decoding can take a while; neither needs a pooled connection.
    await db.close()
    form = await _read_limited_upload_form(request, MAX_LOGO_UPLOAD_BYTES)
    try:
        upload = form.get("logo")
        if not isinstance(upload, UploadFile):
            raise HTTPException(400, "Choose a logo to upload.")
        data = await upload.read()
    finally:
        await form.close()
    try:
        logo = await run_in_thread(normalize_logo, data)
    except LogoError as exc:
        raise HTTPException(422, {"code": "INVALID_LOGO", "message": str(exc)}) from None
    try:
        return {"logo": await BrandingRepository.save_logo(db, workspace, logo)}
    except BrandingLimitReached as exc:
        raise _refused(exc) from None


@router.get("/logos/{logo_id}")
async def get_logo(logo_id: str, request: Request, task_id: str | None = None, db: AsyncSession = Depends(get_db)):
    """The logo as a PNG. An id always names the same picture, so browsers may keep it."""
    png = await BrandingRepository.logo_png(db, await _workspace(request, db, task_id), logo_id)
    if png is None:
        raise HTTPException(404, "Logo not found")
    return Response(png, media_type="image/png", headers={
        "Cache-Control": "private, max-age=604800, immutable",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'",
    })


@router.get("/presets")
async def list_presets(request: Request, db: AsyncSession = Depends(get_db)):
    return {"presets": await BrandingRepository.list_presets(db, await _workspace(request, db))}


@router.post("/presets", status_code=201)
async def create_preset(request: Request, db: AsyncSession = Depends(get_db)):
    """Save ``{name, settings, logo}``. ``settings`` are create-task fields; ``logo`` is ``{id, x, y, size, opacity}``."""
    payload = await _read_json_object(request)
    workspace = await _workspace(request, db)
    try:
        name, settings = clean_name(payload.get("name")), clean_settings(payload.get("settings"))
        logo = await owned_logo(db, workspace, payload.get("logo"))
        return {"preset": await BrandingRepository.create_preset(
            db, workspace, name, settings, logo.model_dump() if logo else None,
        )}
    except (PresetError, PresetNameTaken, BrandingLimitReached) as exc:
        raise _refused(exc) from None


@router.patch("/presets/{preset_id}")
async def update_preset(preset_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Change the given fields of a preset. ``"logo": null`` takes the logo off. Existing clips stay as they are."""
    payload = await _read_json_object(request)
    workspace = await _workspace(request, db)
    try:
        changes: dict = {}
        if "name" in payload:
            changes["name"] = clean_name(payload["name"])
        if "settings" in payload:
            changes["settings"] = clean_settings(payload["settings"])
        if "logo" in payload:
            logo = await owned_logo(db, workspace, payload["logo"])
            changes["logo"] = logo.model_dump() if logo else None
        if not changes:
            raise PresetError(422, "INVALID_PRESET", "Nothing to change.")
        preset = await BrandingRepository.update_preset(db, workspace, preset_id, changes)
    except (PresetError, PresetNameTaken) as exc:
        raise _refused(exc) from None
    if preset is None:
        raise HTTPException(404, {"code": "PRESET_NOT_FOUND", "message": "That preset isn't in this workspace."})
    return {"preset": preset}


@router.delete("/presets/{preset_id}")
async def delete_preset(preset_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Delete a preset. Clips already made with it keep their look and logo."""
    if not await BrandingRepository.delete_preset(db, await _workspace(request, db), preset_id):
        raise HTTPException(404, {"code": "PRESET_NOT_FOUND", "message": "That preset isn't in this workspace."})
    return {"message": "Preset deleted"}

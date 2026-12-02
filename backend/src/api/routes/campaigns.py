"""API routes for clipping campaign watermark presets."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ...auth_headers import resolve_authenticated_user_id
from ...campaigns import MAX_CAMPAIGN_LOGO_BYTES, logo_media_type, resolve_campaign_logo_path
from ...config import get_config
from ...database import get_db
from ...media_storage import MediaStorage, is_s3
from ...services.campaign_service import CampaignService, serialize_campaign
from ...utils.async_helpers import run_in_thread

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


async def _user_id(request: Request, db: AsyncSession) -> str:
    return await resolve_authenticated_user_id(request, db, get_config())


@router.get("/")
async def list_campaigns(request: Request, db: AsyncSession = Depends(get_db)):
    user_id = await _user_id(request, db)
    campaigns = await CampaignService(db).list_campaigns(user_id)
    return {"campaigns": campaigns, "total": len(campaigns)}


@router.post("/", status_code=201)
async def create_campaign(
    request: Request,
    name: str = Form(...),
    file: UploadFile = File(...),
    position: Optional[str] = Form(None),
    opacity: Optional[float] = Form(None),
    scale_pct: Optional[float] = Form(None),
    margin_x: Optional[int] = Form(None),
    margin_y: Optional[int] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    user_id = await _user_id(request, db)
    data = await file.read(MAX_CAMPAIGN_LOGO_BYTES + 1)
    try:
        campaign = await CampaignService(db).create_campaign(
            user_id=user_id,
            name=name,
            logo_bytes=data,
            position=position,
            opacity=opacity,
            scale_pct=scale_pct,
            margin_x=margin_x,
            margin_y=margin_y,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"campaign": campaign}


@router.patch("/{campaign_id}")
async def update_campaign(
    campaign_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user_id = await _user_id(request, db)
    content_type = (request.headers.get("content-type") or "").lower()

    logo_bytes: Optional[bytes] = None
    fields: dict = {}
    if "multipart/form-data" in content_type:
        form = await request.form()
        for key in ("name", "position", "opacity", "scale_pct", "margin_x", "margin_y"):
            if key in form and form[key] != "":
                fields[key] = form[key]
        upload = form.get("file")
        if upload is not None and hasattr(upload, "read"):
            logo_bytes = await upload.read(MAX_CAMPAIGN_LOGO_BYTES + 1)
    else:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Expected JSON or multipart form body") from None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Expected an object")
        for key in ("name", "position", "opacity", "scale_pct", "margin_x", "margin_y"):
            if key in body and body[key] is not None:
                fields[key] = body[key]

    try:
        updated = await CampaignService(db).update_campaign(
            campaign_id=campaign_id,
            user_id=user_id,
            logo_bytes=logo_bytes,
            **fields,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    if not updated:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return {"campaign": updated}


@router.delete("/{campaign_id}")
async def delete_campaign(
    campaign_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user_id = await _user_id(request, db)
    deleted = await CampaignService(db).delete_campaign(campaign_id, user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return {"deleted": True, "id": campaign_id}


@router.get("/{campaign_id}")
async def get_campaign(
    campaign_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    user_id = await _user_id(request, db)
    row = await CampaignService(db).get_campaign(campaign_id, user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return {"campaign": serialize_campaign(row)}


@router.get("/{campaign_id}/logo")
async def get_campaign_logo(
    campaign_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    user_id = await _user_id(request, db)
    row = await CampaignService(db).get_campaign(campaign_id, user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Campaign not found")

    ref = row["logo_path"]
    media_type = logo_media_type(ref)
    if is_s3(ref):
        storage = MediaStorage()
        if not storage.enabled:
            raise HTTPException(status_code=404, detail="Logo storage unavailable")
        body = await run_in_thread(storage.open_object, ref)
        return StreamingResponse(
            body.iter_chunks(65536),
            media_type=media_type,
            headers={"Cache-Control": "private, max-age=300"},
        )

    local_path = await run_in_thread(resolve_campaign_logo_path, ref)
    if not local_path.is_file():
        raise HTTPException(status_code=404, detail="Logo file not found")
    return FileResponse(
        str(local_path),
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=300"},
    )

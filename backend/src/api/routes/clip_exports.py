"""Non-blocking platform-preset exports.

``GET /tasks/{task_id}/clips/{clip_id}/export`` still encodes in the request
for older clients. These routes enqueue that same encode and let the client poll.
"""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ...analytics import capture_clip_export
from ...clip_editor import EXPORT_PRESETS
from ...config import get_config
from ...database import get_db
from ...media_storage import MediaStorage, is_s3
from ...repositories.clip_repository import ClipRepository
from ...repositories.edit_transaction import TaskEditInProgress, hold_off_task_edits
from ...services.clip_export_service import (
    FILE_MISSING_MESSAGE,
    ExportWorkerUnavailable,
    check_finished_export,
    present_export,
    start_export,
)
from ...services.task_service import TaskService
from ...utils.async_helpers import run_in_thread
from ..pool_timeout import PoolTimeoutRoute
from .tasks import _require_task_reader

router = APIRouter(prefix="/tasks", tags=["tasks"], route_class=PoolTimeoutRoute)


def _preset_name(value: str) -> str:
    preset_name = value.lower().strip()
    if preset_name not in EXPORT_PRESETS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid preset. Use one of: {', '.join(EXPORT_PRESETS.keys())}",
        )
    return preset_name


async def _export_options_from_request(
    request: Request, preset: str
) -> tuple[str, list[str]]:
    """Preset and the appearance overlays chosen for this download."""
    selected = preset
    overlay_ids: list[str] = []
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type.lower():
        raw = await request.body()
        if raw.strip():
            try:
                payload = await request.json()
            except (ValueError, UnicodeDecodeError):
                raise HTTPException(status_code=400, detail="Invalid JSON body")
            if not isinstance(payload, dict):
                raise HTTPException(status_code=400, detail="Request body must be an object")
            if "preset" in payload and payload["preset"] is not None:
                if not isinstance(payload["preset"], str):
                    raise HTTPException(status_code=400, detail="preset must be a string")
                selected = payload["preset"]
            raw_ids = payload.get("overlay_ids")
            if raw_ids is not None:
                if not isinstance(raw_ids, list) or not all(
                    isinstance(item, str) for item in raw_ids
                ):
                    raise HTTPException(
                        status_code=400, detail="overlay_ids must be a list of strings"
                    )
                overlay_ids = [item for item in raw_ids if item][:100]
    return _preset_name(selected), overlay_ids


async def _owned_clip(request: Request, db: AsyncSession, task_id: str, clip_id: str):
    task_service = TaskService(db)
    task = await _require_task_reader(request, task_service, db, task_id)
    return task, await _task_clip(db, task_id, clip_id)


async def _task_clip(db: AsyncSession, task_id: str, clip_id: str) -> dict:
    clip = await ClipRepository.get_clip_by_id(db, clip_id)
    if not clip or clip.get("task_id") != task_id or not clip.get("file_path"):
        raise HTTPException(status_code=404, detail="Clip not found")
    return clip


@router.post("/{task_id}/clips/{clip_id}/exports", status_code=202)
async def start_clip_export(
    task_id: str,
    clip_id: str,
    request: Request,
    preset: str = "tiktok",
    db: AsyncSession = Depends(get_db),
):
    """Queue a preset export. The same clip and options reuse a live or finished job."""
    task, clip = await _owned_clip(request, db, task_id, clip_id)
    # Don't hold a connection while the body uploads or storage answers.
    await db.close()
    preset_name, overlay_ids = await _export_options_from_request(request, preset)
    overlays: list[dict] = []
    if overlay_ids:
        from ...appearance import AppearanceError, load_appearance, select_overlays

        try:
            overlays = select_overlays(
                await load_appearance(db, task["user_id"]), overlay_ids
            )
        except AppearanceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    artifacts = await check_finished_export(
        db,
        clip=clip,
        preset=preset_name,
        overlays=overlays,
    )
    # An edit (a regeneration) may replace this clip. Hold edits off until the
    # export row is committed, and read the clip again under that lock.
    try:
        await hold_off_task_edits(db, task_id)
    except TaskEditInProgress as exc:
        raise HTTPException(
            status_code=409, detail=str(exc), headers={"Retry-After": "5"}
        ) from None
    clip = await _task_clip(db, task_id, clip_id)
    queue = getattr(request.app.state, "queue_adapter", None)
    if queue is None:
        from ...workers.job_queue import JobQueue

        queue = JobQueue
    try:
        return await start_export(
            db,
            task=task,
            clip=clip,
            preset=preset_name,
            queue=queue,
            artifacts=artifacts,
            overlays=overlays,
        )
    except ExportWorkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.get("/{task_id}/clips/{clip_id}/exports/{export_id}")
async def get_clip_export(
    task_id: str,
    clip_id: str,
    export_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Return queued, running, succeeded, or failed for one export job."""
    from ...repositories.clip_export_repository import ClipExportRepository

    await _owned_clip(request, db, task_id, clip_id)
    row = await ClipExportRepository.get_for_task_clip(db, export_id, task_id, clip_id)
    if not row:
        raise HTTPException(status_code=404, detail="Export not found")
    return await present_export(db, row)


@router.get("/{task_id}/clips/{clip_id}/exports/{export_id}/file")
async def download_clip_export(
    task_id: str,
    clip_id: str,
    export_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Stream a finished export, or redirect to a presigned object URL."""
    from ...repositories.clip_export_repository import ClipExportRepository

    task, _clip = await _owned_clip(request, db, task_id, clip_id)
    row = await ClipExportRepository.get_for_task_clip(db, export_id, task_id, clip_id)
    if not row:
        raise HTTPException(status_code=404, detail="Export not found")
    payload = await present_export(db, row)
    if payload["status"] != "succeeded":
        raise HTTPException(status_code=409, detail="Export is not ready")
    current = await ClipExportRepository.get_for_task_clip(db, export_id, task_id, clip_id)
    file_path = (current or {}).get("file_path")
    filename = (current or row)["download_filename"]
    await db.close()
    if not file_path:
        raise HTTPException(status_code=404, detail=FILE_MISSING_MESSAGE)
    capture_clip_export(request, task, surface="preset", format=str((current or row).get("preset") or "preset"))
    if is_s3(file_path):
        download_url = payload.get("download_url") or ""
        if not download_url.startswith("http"):
            download_url = await run_in_thread(
                MediaStorage().signed_url, file_path, filename, attachment=True
            )
        return RedirectResponse(
            download_url,
            status_code=307,
            headers={"Cache-Control": "private, no-store"},
        )
    path = Path(file_path).resolve()
    root = Path(get_config().temp_dir).resolve()
    if not path.is_file() or not path.is_relative_to(root):
        raise HTTPException(status_code=404, detail=FILE_MISSING_MESSAGE)
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=filename,
        content_disposition_type="attachment",
        headers={"Cache-Control": "private, no-store"},
    )

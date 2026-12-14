"""Send a task's clips to DaVinci Resolve Studio running on this machine.

Layered (default): each clip's clean video (no burned captions or effects) on
V1 and its words as exact-length Text+ titles on V2. Clean videos come from the
editor's preparation; clips that aren't prepared yet are started and the
response says how many are still preparing, so the client can retry.
Finished: the generated clips exactly as rendered.
"""

import uuid
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ... import resolve_bridge
from ...auth_headers import get_authenticated_user_id
from ...config import get_config
from ...database import get_db
from ...editor_state import get_store
from ...repositories.clip_repository import ClipRepository
from ...services.task_service import TaskService
from ...utils.async_helpers import run_in_thread
from .editor import _enqueue_prepare, context as editor_context
from .tasks import _require_task_reader

router = APIRouter(prefix="/resolve", tags=["resolve"])


class SendRequest(BaseModel):
    clip_ids: Optional[List[str]] = None
    mode: Literal["layered", "finished"] = "layered"


@router.get("/status")
async def resolve_status(request: Request):
    get_authenticated_user_id(request, get_config())
    return await run_in_thread(resolve_bridge.status)


def _label(task_id: str, clips: list, chosen: bool) -> str:
    if chosen and len(clips) == 1:
        return f"Clip {int(clips[0].get('clip_order') or 0) + 1} {task_id[:8]}"
    return f"Task {task_id[:8]}"


async def _layered_inputs(request, db, task_id: str, clips: list):
    """Clean video + words per clip, or None with the count still preparing."""
    ready, preparing = [], 0
    for clip in clips:
        clip, session = await editor_context(request, db, task_id, clip["id"])
        state = await session.state()
        status = state.get("status")
        if status == "ready":
            directory = Path(session.directory)
            video = next((directory / name for name in ("layout.mp4", "clean.mp4") if (directory / name).exists()), None)
            if video is None:
                raise HTTPException(409, "A prepared clip's clean video is missing. Open it in the editor once, then try again.")
            words = (state.get("draft") or {}).get("document", {}).get("words") or []
            ready.append({"order": int(clip.get("clip_order") or 0), "video": video, "words": words})
            continue
        preparing += 1
        if status != "preparing":
            job = f"editor-prepare:{uuid.uuid4().hex}"
            claimed = await get_store().claim_prepare(session.key, task_id, clip["id"], clip["filename"], job)
            if claimed == "claimed":
                await _enqueue_prepare(get_store(), session, task_id, clip, job)
    return ready, preparing


@router.post("/tasks/{task_id}/send")
async def send_task_clips(task_id: str, body: SendRequest, request: Request, db: AsyncSession = Depends(get_db)):
    if not resolve_bridge.enabled():
        raise HTTPException(status_code=404, detail="Send to Resolve is turned off (RESOLVE_ENABLED)")
    await _require_task_reader(request, TaskService(db), db, task_id)
    clips = await ClipRepository.get_clips_by_task(db, task_id)
    if body.clip_ids:
        wanted = set(body.clip_ids)
        clips = [clip for clip in clips if clip["id"] in wanted]
    if not clips:
        raise HTTPException(status_code=404, detail="No clips to send")
    users = await run_in_thread(resolve_bridge.running_users)
    if len(users) > 1:
        raise HTTPException(status_code=409, detail=(
            f"Resolve is open for several Mac users ({', '.join(users)}). "
            "Close it for all but one, so the clips land in the right project."))
    label = _label(task_id, clips, bool(body.clip_ids))
    try:
        if body.mode == "finished":
            return await run_in_thread(resolve_bridge.send, label, clips)
        ready, preparing = await _layered_inputs(request, db, task_id, clips)
        if preparing:
            return JSONResponse(status_code=202, content={"status": "preparing", "ready": len(ready), "total": len(clips)})
        return {"status": "sent", **await run_in_thread(resolve_bridge.send_layered, label, ready)}
    except resolve_bridge.ResolveError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

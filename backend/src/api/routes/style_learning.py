"""Learn from your clips: a person's run (``/style-learning``) and the door for their own AI agent (``/learn``).

The first takes a session of the web app or the person's own API key, the second only a learn key. See docs/learn-from-clips.md.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse
from starlette.datastructures import UploadFile
from starlette.requests import ClientDisconnect

from ...auth_headers import resolve_auth_context, resolve_authenticated_user_id
from ...clip_presets import PresetError, clean_name, clean_settings, owned_logo
from ...config import get_config
from ...database import AsyncSessionLocal, get_db
from ...media_storage import STORAGE_ERRORS, MediaStorage, is_s3
from ...repositories.branding_repository import BrandingLimitReached, Workspace
from ...repositories.style_learning_repository import (
    DuplicateClip, NothingKept, NotEnoughClips, RunFull, StyleLearningRepository as Repo, clip_view, style_view,
)
from ...style_learning import events, learner, limits, media
from ...style_learning.access import can_learn
from ...style_learning.contracts import (
    AGENT_MESSAGES_PER_DAY, CORRECTIONS_PER_DAY, KEYS_PER_DAY, LIVE_STATUSES, LOCALES, MAX_AGENT_NOTES_CHARS,
    MAX_CLIP_BYTES, MAX_CLIPS, MAX_INSTRUCTION_CHARS, MIN_CLIPS, NEW_RUNS_PER_DAY, RUNS_PER_DAY, STARTS_PER_DAY,
    UPLOADS_PER_DAY,
)
from ...style_learning.keys import make_key, run_of_key
from ...utils.async_helpers import run_in_thread
from ...workers.job_queue import DuplicateJobError
from .media import _read_limited_upload_form
from .tasks import _read_json_object

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/style-learning", tags=["style-learning"])
agent_router = APIRouter(prefix="/learn", tags=["style-learning"])


def _no(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def _not_found() -> HTTPException:
    return _no(404, "NOT_FOUND", "That isn't here (any more).")


def _over() -> HTTPException:
    return _no(409, "RUN_MOVED_ON", "This has already moved on. Load the page again.")


async def _count(what: str, user_id: str, limit: int) -> None:
    if not await limits.spend_if_counted(what, user_id, limit):
        raise _no(429, "TOO_MANY_REQUESTS", "That's a lot for one day. Try again tomorrow.")


def _locale(raw: Any) -> str:
    """The app's language nearest to ``raw``."""
    language = raw.strip().lower()[:2] if isinstance(raw, str) else ""
    return language if language in LOCALES else "en"


async def _person(request: Request, db: AsyncSession) -> str:
    """The person, who may use this. A learn key is nobody here."""
    user_id = await resolve_authenticated_user_id(request, db, get_config())
    if not await can_learn(db, request, user_id):
        raise _no(404, "NOT_AVAILABLE", "This isn't available for your account.")
    return user_id


async def _own_run(run_id: str, request: Request, db: AsyncSession) -> dict[str, Any]:
    user_id = await _person(request, db)
    run = await Repo.get_run(db, run_id, user_id=user_id) if re.fullmatch(r"[0-9a-f-]{36}", run_id) else None
    if run is None:
        raise _not_found()
    return run


async def _own_clip(run_id: str, clip_id: str, request: Request, db: AsyncSession) -> dict[str, Any]:
    run = await _own_run(run_id, request, db)
    clip = await Repo.get_clip(db, run["id"], clip_id) if re.fullmatch(r"[0-9a-f-]{36}", clip_id) else None
    if clip is None:
        raise _not_found()
    return clip


async def _tell(db: AsyncSession, run: dict[str, Any]) -> dict[str, Any]:
    """Send the whole run to the pages open on it. Returns what they got."""
    view = await Repo.run_view(db, run)
    await events.publish(run["id"], "run", {"run": view})
    return view


async def _take_clip(request: Request, db: AsyncSession, run: dict[str, Any], added_by: str) -> dict[str, Any]:
    if run["status"] != "adding" or len(await Repo.clips(db, run["id"])) >= MAX_CLIPS:
        raise _no(409, "RUN_FULL", f"This takes no more clips: up to {MAX_CLIPS}, until the learning starts.")
    # An upload can take minutes; it must not hold a pooled connection.
    await db.close()
    await _count("uploads", run["user_id"], UPLOADS_PER_DAY)
    try:
        async with media.uploads_of(run["user_id"]):
            form = await _read_limited_upload_form(request, MAX_CLIP_BYTES)
            try:
                upload = form.get("file")
                if not isinstance(upload, UploadFile):
                    raise _no(422, "NOT_A_VIDEO", "Send the clip as the multipart field `file`.")
                clip = await media.add_clip(db, run, upload, added_by=added_by)
            finally:
                await form.close()
    except HTTPException as refused:
        if refused.status_code == 413:
            raise _refused(media.too_large()) from None
        raise
    except media.BadClip as bad:
        raise _refused(bad) from None
    except DuplicateClip as exc:
        raise _no(409, "DUPLICATE_CLIP", str(exc)) from None
    except RunFull as exc:
        raise _no(409, "RUN_FULL", str(exc)) from None
    except ClientDisconnect:
        raise HTTPException(400, "The upload was interrupted.") from None
    except STORAGE_ERRORS:
        logger.exception("A learning clip could not be stored")
        raise _no(503, "STORAGE_UNAVAILABLE", "The clip couldn't be stored. Try again in a moment.") from None
    view = clip_view(clip)
    await events.publish(run["id"], "clip", {"clip": view})
    return {"clip": view}


def _refused(bad: media.BadClip) -> HTTPException:
    return _no(bad.status, bad.code, str(bad))


# ---------------------------------------------------------------- the person's page


@router.get("")
async def overview(request: Request, db: AsyncSession = Depends(get_db)):
    """May this account learn from its clips, and the run it has going."""
    user_id = await resolve_authenticated_user_id(request, db, get_config())
    if not await can_learn(db, request, user_id):
        return {"enabled": False, "run": None, "after": "0-0"}
    run = await Repo.open_run(db, user_id)
    if run is None:
        return {"enabled": True, "run": None, "after": "0-0"}
    return {"enabled": True, **await _with_after(db, run)}


async def _with_after(db: AsyncSession, run: dict[str, Any]) -> dict[str, Any]:
    """The run, read again after the event to listen from, so nothing falls between the two."""
    after = await events.latest_id(run["id"])
    return {"run": await Repo.run_view(db, await Repo.get_run(db, run["id"]) or run), "after": after}


@router.post("/runs")
async def open_run(request: Request, db: AsyncSession = Depends(get_db)):
    """The person's open run, or a new one. Its presets go to the workspace that is active now."""
    user_id = await _person(request, db)
    payload = await _read_json_object(request)
    run = await Repo.open_run(db, user_id)
    if run is None:
        ctx = await resolve_auth_context(request, db, get_config())
        await _count("runs", user_id, NEW_RUNS_PER_DAY)
        run = await Repo.create_run(db, user_id, ctx.team_id, _locale(payload.get("locale")))
    return await _with_after(db, run)


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    return await _with_after(db, await _own_run(run_id, request, db))


@router.delete("/runs/{run_id}", status_code=204)
async def discard_run(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Stop, and delete the clips, what was seen in them and the agent's keys."""
    run = await _own_run(run_id, request, db)
    if await Repo.discard_run(db, run["id"]):
        await _tell(db, await Repo.get_run(db, run["id"]) or run)
    elif run["status"] == "saved":
        raise _over()
    return Response(status_code=204)


@router.post("/runs/{run_id}/key", status_code=201)
async def create_key(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """A key for the person's own agent, shown this once."""
    run = await _own_run(run_id, request, db)
    if run["status"] != "adding":
        raise _over()
    await _count("keys", run["user_id"], KEYS_PER_DAY)
    return await make_key(db, run["id"])


@router.post("/runs/{run_id}/notes")
async def write_notes(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """What should be different from the clips, from the person or an agent on their API key."""
    return await _agent_says(db, await _own_run(run_id, request, db), notes=await _notes(request))


@router.post("/runs/{run_id}/clips", status_code=201)
async def upload_clip(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    return await _take_clip(request, db, await _own_run(run_id, request, db), "person")


@router.delete("/runs/{run_id}/clips/{clip_id}", status_code=204)
async def remove_clip(run_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    clip = await _own_clip(run_id, clip_id, request, db)
    if await Repo.remove_clip(db, run_id, clip["id"]) is None:
        raise _over()
    await events.publish(run_id, "clip", {"removed": clip["id"]})
    return Response(status_code=204)


@router.get("/runs/{run_id}/clips/{clip_id}/poster")
async def clip_poster(run_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    clip = await _own_clip(run_id, clip_id, request, db)
    poster = await Repo.poster(db, run_id, clip["id"])
    if poster is None:
        raise _not_found()
    return Response(poster, media_type="image/jpeg", headers={
        "Cache-Control": "private, max-age=86400, immutable",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/runs/{run_id}/clips/{clip_id}/video")
async def clip_video(run_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """The clip for a ``<video>``: a short-lived address in the bucket, or the file with ranges."""
    reference = (await _own_clip(run_id, clip_id, request, db))["reference"]
    # The response outlives this function; the connection must not.
    await db.close()
    if reference is None:
        raise _not_found()
    name = f"clip{Path(reference).suffix}"
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if is_s3(reference):
        url = await run_in_thread(MediaStorage().signed_url, reference, name)
        return RedirectResponse(url, status_code=307, headers=headers)
    if not Path(reference).is_file():
        raise _not_found()
    return FileResponse(reference, filename=name, content_disposition_type="inline", headers=headers)


@router.post("/runs/{run_id}/start", status_code=202)
async def start(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Hand the clips to the learner. A run that failed can start again."""
    run = await _own_run(run_id, request, db)
    since = datetime.now(timezone.utc) - timedelta(days=1)
    if await Repo.runs_started_since(db, run["user_id"], since, besides=run["id"]) >= RUNS_PER_DAY:
        raise _no(429, "DAILY_LIMIT", f"You can learn from your clips {RUNS_PER_DAY} times a day. Try again tomorrow.")
    if not await limits.spend_if_counted("starts", run["user_id"], STARTS_PER_DAY):
        raise _no(429, "DAILY_LIMIT", "This was started many times today. Try again tomorrow.")
    try:
        before = await Repo.start_run(db, run["id"])
    except NotEnoughClips as exc:
        await limits.give_back("starts", run["user_id"])
        raise _no(422, "NOT_ENOUGH_CLIPS", str(exc)) from None
    started = await Repo.get_run(db, run["id"]) or run
    if before is None:
        # A second click, or another tab: it is learning already.
        await limits.give_back("starts", run["user_id"])
        if started["status"] == "learning":
            return {"run": await Repo.run_view(db, started)}
        raise _over()
    try:
        await learner.enqueue_learning(run["id"], started["attempts"])
    except DuplicateJobError:
        pass
    except Exception:  # noqa: BLE001
        logger.exception("A learning run could not be queued")
        if await Repo.undo_start(db, before):
            await limits.give_back("starts", run["user_id"])
            raise _no(503, "LEARNER_UNAVAILABLE", "This can't start right now. Try again in a moment.") from None
    # The agent's keys end here. They stay when the run goes back to adding.
    await Repo.drop_keys(db, run["id"])
    return {"run": await _tell(db, await Repo.get_run(db, run["id"]) or started)}


@router.get("/runs/{run_id}/events")
async def stream_events(run_id: str, request: Request, db: AsyncSession = Depends(get_db), after: Optional[str] = None):
    """SSE: everything that happens in the run after ``after`` (or Last-Event-ID), until it is over."""
    run = await _own_run(run_id, request, db)
    await db.close()
    if run["status"] not in LIVE_STATUSES:
        # 204 is what makes an EventSource stop asking; the page then loads the run as it is.
        return Response(status_code=204)
    cursor = request.headers.get("last-event-id") or after or ""
    if not re.fullmatch(r"\d{1,20}-\d{1,20}", cursor):
        cursor = await events.latest_id(run_id)
    return EventSourceResponse(_follow(run_id, cursor, request), ping=20)


async def _follow(run_id: str, cursor: str, request: Request):
    # Something at once: the way to the browser holds the headers back until there is a body.
    yield {"event": "ping", "data": "{}"}
    async for event_id, event, data in events.listen(run_id, cursor):
        if await request.is_disconnected():
            return
        if event == "ping":
            # The database has the last word, should the event that ended the run be lost.
            ended = await _ended(run_id)
            if ended is None:
                yield {"event": "ping", "data": "{}"}
                continue
            event, data = "run", {"run": ended}
        yield {**({"id": event_id} if event_id else {}), "event": event, "data": json.dumps(data, default=str)}
        if event == "run" and data["run"]["status"] not in LIVE_STATUSES:
            return


async def _ended(run_id: str) -> Optional[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        run = await Repo.get_run(db, run_id)
        return await Repo.run_view(db, run) if run and run["status"] not in LIVE_STATUSES else None


@router.post("/runs/{run_id}/watching", status_code=204)
async def note_watching(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """A page somebody can see says so every 15 s or so, and with ``gone`` that it is hidden now. No email follows what
    somebody just saw. An open stream doesn't tell: it stays open in a hidden tab and on a closed laptop."""
    run = await _own_run(run_id, request, db)
    payload = await _read_json_object(request)
    watcher = payload.get("watcher")
    if not isinstance(watcher, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", watcher):
        raise _no(422, "INVALID_WATCHER", "watcher must be 8 to 64 letters, digits or dashes")
    await (events.unwatch if payload.get("gone") is True else events.watch)(run["id"], watcher)
    return Response(status_code=204)


@router.patch("/runs/{run_id}/styles/{style_id}")
async def update_style(run_id: str, style_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Rename a style, change its settings or its logo (null takes it off), or say whether it is kept."""
    run = await _own_run(run_id, request, db)
    payload = await _read_json_object(request)
    changes: dict[str, Any] = {}
    try:
        if "name" in payload:
            changes["name"] = clean_name(payload["name"])
        if "settings" in payload:
            changes["settings"] = clean_settings(payload["settings"] if payload["settings"] is not None else "")
        if "logo" in payload:
            logo = await owned_logo(db, Workspace(run["user_id"], run["team_id"]), payload["logo"])
            changes["logo"] = logo.model_dump() if logo else None
        if "kept" in payload:
            if not isinstance(payload["kept"], bool):
                raise PresetError(422, "INVALID_PRESET", "kept must be true or false")
            changes["kept"] = payload["kept"]
        if not changes:
            raise PresetError(422, "INVALID_PRESET", "Nothing to change.")
    except PresetError as exc:
        raise HTTPException(exc.status, exc.to_detail()) from None
    if run["status"] != "ready":
        raise _over()
    if style_id not in {style["id"] for style in await Repo.styles(db, run["id"])}:
        raise _not_found()
    style = await Repo.edit_style(db, run["id"], style_id, **changes)
    if style is None:
        raise _over()
    return {"style": style_view(style)}


@router.post("/runs/{run_id}/save")
async def save(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Make a preset of every kept style. A second click gets the same presets."""
    run = await _own_run(run_id, request, db)
    try:
        presets = await Repo.save_run(db, run["id"])
    except NothingKept as exc:
        raise _no(422, "NOTHING_KEPT", str(exc)) from None
    except BrandingLimitReached as exc:
        raise _no(409, "LIMIT_REACHED", str(exc)) from None
    if presets is None:
        raise _over()
    if run["status"] == "ready":
        await _tell(db, await Repo.get_run(db, run["id"]) or run)
    return {"presets": presets}


@router.post("/correct")
async def correct(request: Request, db: AsyncSession = Depends(get_db)):
    """Settings changed the way somebody asks for in plain words. Stores nothing."""
    user_id = await _person(request, db)
    payload = await _read_json_object(request)
    instruction = payload.get("instruction")
    if not isinstance(instruction, str) or not 0 < len(instruction.strip()) <= MAX_INSTRUCTION_CHARS:
        raise _no(422, "INVALID_INSTRUCTION", f"Say what should change, in up to {MAX_INSTRUCTION_CHARS} characters.")
    try:
        settings = clean_settings(payload.get("settings") if payload.get("settings") is not None else "")
    except PresetError as exc:
        raise HTTPException(exc.status, exc.to_detail()) from None
    await db.close()
    unavailable = _no(503, "LEARNER_UNAVAILABLE", "This can't be changed right now. Try again in a moment.")
    try:
        # Every answer is paid for, so nothing is answered uncounted.
        within = await limits.spend("corrections", user_id, CORRECTIONS_PER_DAY)
    except Exception:  # noqa: BLE001
        logger.exception("Could not count a correction")
        raise unavailable from None
    if not within:
        raise _no(429, "DAILY_LIMIT", f"You can ask for {CORRECTIONS_PER_DAY} changes a day. Try again tomorrow.")
    try:
        changed, reply = await learner.correct_settings(settings, instruction.strip(), _locale(payload.get("locale")))
        return {"settings": clean_settings(changed), "reply": reply}
    except learner.LearnerError as exc:
        if exc.code == "not_possible":
            raise _no(422, "NOT_POSSIBLE", str(exc)) from None
        await limits.give_back("corrections", user_id)
        raise unavailable from None
    except PresetError:
        logger.exception("A correction came back with settings a preset can't have")
        raise unavailable from None


# ---------------------------------------------------------------- the person's agent


@agent_router.get("")
async def agent_overview(request: Request, db: AsyncSession = Depends(get_db)):
    run = await run_of_key(request, db)
    return {
        "status": run["status"],
        "clips": [{"filename": clip["filename"], "status": clip["status"]} for clip in await Repo.clips(db, run["id"])],
        "min_clips": MIN_CLIPS, "max_clips": MAX_CLIPS, "max_clip_bytes": MAX_CLIP_BYTES,
    }


@agent_router.post("/clips", status_code=201)
async def agent_upload_clip(request: Request, db: AsyncSession = Depends(get_db)):
    return await _take_clip(request, db, await run_of_key(request, db), "agent")


async def _agent_says(db: AsyncSession, run: dict[str, Any], **words: Any) -> dict[str, Any]:
    await _count("agent-messages", run["user_id"], AGENT_MESSAGES_PER_DAY)
    changed = await Repo.set_agent_words(db, run["id"], **words)
    if changed is None:
        raise _over()
    await _tell(db, changed)
    return {"ok": True}


async def _notes(request: Request) -> str:
    notes = (await _read_json_object(request)).get("notes")
    notes = notes.replace("\x00", "").strip() if isinstance(notes, str) else ""
    if not 0 < len(notes) <= MAX_AGENT_NOTES_CHARS:
        raise _no(422, "INVALID_NOTES", f"Send `notes` as text of up to {MAX_AGENT_NOTES_CHARS} characters.")
    return notes


@agent_router.post("/notes")
async def agent_notes(request: Request, db: AsyncSession = Depends(get_db)):
    """What the person would like to be different from their clips. Sent again, it replaces what was there."""
    return await _agent_says(db, await run_of_key(request, db), notes=await _notes(request))


@agent_router.post("/done")
async def agent_done(request: Request, db: AsyncSession = Depends(get_db)):
    return await _agent_says(db, await run_of_key(request, db), done=True)

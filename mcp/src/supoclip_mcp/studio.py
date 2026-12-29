"""Tools for the clip studio. A clip has one draft; tools change the draft, and a render makes a video of it.

Times in a draft (segments, words, B-roll) are seconds of the clip's uncut source, not of the edited clip.
"""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from . import core
from .client import SupoClipError
from .clips import ClipId, TaskId, clip_path
from .core import destructive_tool, ident, read_tool, to_json, write_tool

JobId = Annotated[str, Field(description="The id a previous call returned.")]
Wait = Annotated[int, Field(description="Seconds to wait before answering that it is still working.", ge=0, le=240)]
# Too long to read by default: every word with its time, and the plan of every effect.
_LONG = ("words", "fx", "captionRows", "captionTransforms")


async def _state(base: str, wait_seconds: float) -> dict[str, Any]:
    """The clip's studio, prepared if nobody opened it before. ``status`` is ``ready`` or ``preparing``."""
    deadline = time.monotonic() + wait_seconds
    state = await core.client().request("GET", base)
    if state.get("status") == "ready":
        return state
    if state.get("status") != "preparing":
        await core.client().request("POST", f"{base}/prepare")
    state = await core.poll(base, {"ready", "failed"}, max(deadline - time.monotonic(), 0))
    if state.get("status") == "failed":
        raise SupoClipError(state.get("error") or "The studio couldn't prepare this clip.")
    return state


def _preparing() -> str:
    return to_json({"status": "preparing", "next": "The clip is being opened for editing, which can take a minute or two. Call this again."})


def _view(document: dict[str, Any], detail: str = "summary") -> dict[str, Any]:
    if detail == "full":
        return document
    words = document.get("words") or []
    view = {key: value for key, value in document.items() if key not in _LONG}
    if detail == "words":
        view["words"] = [[word["id"], word["start"], word["end"], word["text"]] for word in words]
    else:
        view["transcript"] = " ".join(word["text"] for word in words)
    fx = document.get("fx")
    if fx:
        view["effects"] = {"style": fx.get("style"), "count": len(fx.get("cues") or []), "music": fx.get("music")}
    return view


async def _save(base: str, state: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    try:
        return await core.client().request("PATCH", base, json_body={
            "basis": state["basis"], "revision": state["draft"]["revision"], "document": document})
    except SupoClipError as exc:
        if exc.status == 409:
            raise SupoClipError("The draft changed meanwhile, maybe in an open studio. Nothing was saved; try again.") from None
        raise


@read_tool("Open Clip in Studio")
async def supoclip_open_editor(
    task_id: TaskId, clip_id: ClipId,
    detail: Annotated[
        Literal["summary", "words", "full"],
        Field(description="summary: the draft without its long lists. words: every word as [id, start, end, text]. full: everything."),
    ] = "summary",
    wait_seconds: Wait = 90,
) -> str:
    """Read a clip's draft: cuts, captions, framing, picture, sound, title, B-roll, logo and effects.

    The first time a clip is opened it has to be prepared; call again while the status is ``preparing``.
    The person sees the same draft in the studio.

    Returns:
        str: JSON ``{"status", "revision", "duration", "draft": {...}, "ai_edits": usage, "jobs": [renders], "studio": url}``.
    """
    state = await _state(f"{clip_path(task_id, clip_id)}/editor", wait_seconds)
    if state["status"] != "ready":
        return _preparing()
    return to_json({
        "status": "ready", "revision": state["draft"]["revision"], "duration": state.get("duration"),
        "draft": _view(state["draft"]["document"], detail), "caption_templates": sorted(state.get("captionLooks") or {}),
        "ai_edits": state.get("aiEditUsage"), "jobs": state.get("jobs"),
        "studio": f"{core.SETTINGS.app_url}{clip_path(task_id, clip_id).split('/clips/')[0]}/edit?clip={clip_id}",
    })


@write_tool("Edit Clip with AI")
async def supoclip_ai_edit_clip(
    task_id: TaskId, clip_id: ClipId,
    instruction: Annotated[str, Field(description='What to change, in the person\'s words, e.g. "cut the part about the weather and make the captions yellow".', max_length=1000)] = "",
    ai_job_id: Annotated[str, Field(description="To go on waiting for an edit that was still working.")] = "",
    wait_seconds: Wait = 120,
) -> str:
    """Change a clip by saying what you want: cuts, captions, title, framing, colors, sound, B-roll. The first choice for edits.

    The change goes into the clip's draft. When the person is happy with it, make the video with supoclip_render_clip.
    If the answer is ``working``, call this again with only its ``ai_job_id``; don't send the instruction twice.
    """
    base = f"{clip_path(task_id, clip_id)}/editor"
    started = time.monotonic()
    state = await _state(base, wait_seconds)
    if state["status"] != "ready":
        return _preparing()
    job = ai_job_id.strip()
    if not job:
        if not instruction.strip():
            raise SupoClipError("Say what to change.")
        job = (await core.client().request("POST", f"{base}/ai", json_body={
            "basis": state["basis"], "instruction": instruction, "document": state["draft"]["document"]}))["id"]
        # Where the edit started, so a later call can tell whether somebody else changed the draft.
        job = f"{job}-{state['draft']['revision']}"
    raw_id, _, revision = ident(job, "ai_job_id").partition("-")
    result = await core.poll(f"{base}/ai/{raw_id}", {"completed", "failed"}, max(wait_seconds - (time.monotonic() - started), 0))
    if result.get("status") == "failed":
        raise SupoClipError(result.get("error") or "The AI editor couldn't make that change.")
    if result.get("status") != "completed":
        return to_json({"status": "working", "ai_job_id": job})
    answer = {"status": "done", "changed": bool(result.get("changed")), "summary": result.get("summary"), "notes": result.get("notes")}
    if result.get("changed"):
        if revision.isdigit():
            state["draft"]["revision"] = int(revision)
        saved = await _save(base, state, result["document"])
        answer.update(revision=saved["revision"], draft=_view(saved["document"]), next="supoclip_render_clip makes the video.")
    return to_json(answer)


def _with_changes(document: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """Objects are merged, lists and values replaced. Null takes an optional part off."""
    after = dict(document)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(after.get(key), dict):
            after[key] = _with_changes(after[key], value)
        else:
            after[key] = value
    return after


@write_tool("Edit Clip Draft")
async def supoclip_edit_draft(
    task_id: TaskId, clip_id: ClipId,
    changes: Annotated[Optional[dict[str, Any]], Field(description=(
        "Only the parts to change. hookTitle (text), captions {enabled, font, size 20-132, color, accent, y 0.1-0.9, "
        "background, wordsPerLine 1-8, karaoke, uppercase, template}, framing {aspect vertical|square|original, fit "
        "contain|cover|auto, zoom 1-3, x, y}, effects {brightness, contrast, saturation, blur, hue}, volume 0-2, muted, "
        "segments [{id, start, end}] (what plays, in order), broll [{id, start, end, offset, query, footage}], "
        "logo {id, x, y, size, opacity} or null."))] = None,
    word_changes: Annotated[Optional[list[dict[str, Any]]], Field(description=(
        'Caption words to fix by id (detail="words" lists them): [{"id", "text"?, "highlight"?}]. An empty text hides the word.'))] = None,
    wait_seconds: Wait = 90,
) -> str:
    """Set exact values in a clip's draft. Lists replace the whole list, so read them first with supoclip_open_editor.

    For changes in words use supoclip_ai_edit_clip; for zooms, sound effects and music use supoclip_set_effects.
    """
    changes = changes or {}
    if not changes and not word_changes:
        raise SupoClipError("Say what to change.")
    if "fx" in changes or "words" in changes:
        raise SupoClipError("Use supoclip_set_effects for effects and word_changes for words.")
    base = f"{clip_path(task_id, clip_id)}/editor"
    state = await _state(base, wait_seconds)
    if state["status"] != "ready":
        return _preparing()
    document = _with_changes(state["draft"]["document"], changes)
    if word_changes:
        fixes = {str(fix.get("id")): {key: fix[key] for key in ("text", "highlight") if key in fix} for fix in word_changes}
        known = {word["id"] for word in document.get("words") or []}
        if unknown := sorted(set(fixes) - known):
            raise SupoClipError(f"No such word ids: {', '.join(unknown)[:200]}.")
        document["words"] = [{**word, **fixes.get(word["id"], {})} for word in document["words"]]
    saved = await _save(base, state, document)
    return to_json({"status": "saved", "revision": saved["revision"], "draft": _view(saved["document"])})


@write_tool("Set Clip Effects")
async def supoclip_set_effects(
    task_id: TaskId, clip_id: ClipId,
    edit_style: Annotated[dict[str, Any], Field(description=(
        'Dynamic edits of this clip: {"intensity": "off"|"subtle"|"bold"|"max", "music": bool, "sfx": bool, "zooms": bool, '
        '"grade": ..., "censor": ...}. What you leave out stays. Options: supoclip_list_edit_styles.'))],
    plan_job_id: Annotated[str, Field(description="To go on waiting for a plan that was still working.")] = "",
    wait_seconds: Wait = 120,
) -> str:
    """Turn zooms, sound effects, music and color looks of one clip on, off, up or down. Changes the draft.

    The first time, SupoClip plans where the effects go. If the answer is ``planning``, call again with its ``plan_job_id``.
    """
    base = f"{clip_path(task_id, clip_id)}/editor"
    started = time.monotonic()
    state = await _state(base, wait_seconds)
    if state["status"] != "ready":
        return _preparing()
    document = state["draft"]["document"]
    style = {**((document.get("fx") or {}).get("style") or {}), **edit_style}

    async def resolve() -> dict[str, Any]:
        return (await core.client().request("POST", f"{base}/fx/resolve", json_body={"document": document, "style": style}, timeout=120))["document"]

    if not plan_job_id:
        try:
            saved = await _save(base, state, await resolve())
            return to_json({"status": "saved", "revision": saved["revision"], "draft": _view(saved["document"])})
        except SupoClipError as exc:
            if exc.code != "NEEDS_PLAN":
                raise
        plan_job_id = (await core.client().request("POST", f"{base}/fx/plan", json_body={"document": document}))["job_id"]
    plan = await core.poll(
        f"{base}/fx/plan/{ident(plan_job_id, 'plan_job_id')}", {"done", "failed"}, max(wait_seconds - (time.monotonic() - started), 0))
    if plan.get("status") == "failed":
        raise SupoClipError((plan.get("error") or {}).get("message") or "Planning the effects failed. Try again.")
    if plan.get("status") != "done":
        return to_json({"status": "planning", "plan_job_id": plan_job_id})
    beats = plan["beats"]
    document = {**document, "fx": {
        **(document.get("fx") or {}), **{key: beats[key] for key in ("beats", "mood", "sensitivity", "timing") if key in beats}}}
    saved = await _save(base, state, await resolve())
    return to_json({"status": "saved", "revision": saved["revision"], "draft": _view(saved["document"])})


@write_tool("Render Edited Clip")
async def supoclip_render_clip(
    task_id: TaskId, clip_id: ClipId,
    apply_to_clip: Annotated[bool, Field(description=(
        "True puts the result in place of the clip, so downloads and posts use it. False only makes a file."))] = True,
    preset: Annotated[Literal["tiktok", "reels", "shorts"], Field(description="Platform the file is made for.")] = "tiktok",
    wait_seconds: Wait = 120,
) -> str:
    """Make a video of a clip's draft, after supoclip_ai_edit_clip, supoclip_edit_draft or supoclip_set_effects.

    If it is still working when this answers, ask supoclip_get_render; a second call here makes a second video.
    """
    base = f"{clip_path(task_id, clip_id)}/editor"
    state = await _state(base, wait_seconds)
    if state["status"] != "ready":
        return _preparing()
    job = await core.client().request("POST", f"{base}/exports", json_body={
        "basis": state["basis"], "document": state["draft"]["document"], "preset": preset, "apply_to_clip": apply_to_clip})
    return await _render(task_id, clip_id, job["id"], wait_seconds)


async def _render(task_id: str, clip_id: str, job_id: str, wait_seconds: float) -> str:
    path = f"{clip_path(task_id, clip_id)}/editor/exports/{ident(job_id, 'render_id')}"
    job = await core.poll(path, {"completed", "failed", "cancelled"}, wait_seconds, every=4)
    answer = {"render_id": job_id, "clip_id": clip_id, **{key: job[key] for key in ("status", "progress", "error", "applied") if key in job}}
    if job.get("status") == "completed":
        answer.update(await core.fetch_file(f"{path}/file", f"clip_{clip_id}_{job_id[:6]}.mp4"))
    elif job.get("status") in {"queued", "rendering"}:
        answer["next"] = "Ask supoclip_get_render with this render_id and clip_id."
    return to_json(answer)


@read_tool("Get Render")
async def supoclip_get_render(task_id: TaskId, clip_id: ClipId, render_id: JobId, wait_seconds: Wait = 120) -> str:
    """How far a render is, and its file once it is done (a link on the hosted server, a saved file when run locally)."""
    return await _render(task_id, clip_id, render_id, wait_seconds)


@destructive_tool("Cancel Render")
async def supoclip_cancel_render(task_id: TaskId, clip_id: ClipId, render_id: JobId) -> str:
    """Stop a render. The draft stays."""
    return to_json(await core.client().request("DELETE", f"{clip_path(task_id, clip_id)}/editor/exports/{ident(render_id, 'render_id')}"))


@write_tool("Combine Clips into One Video")
async def supoclip_combine_clips(
    task_id: TaskId,
    clip_ids: Annotated[list[str], Field(description="Clips of this task, in the order to play them.", min_length=2, max_length=20)],
    wait_seconds: Wait = 120,
) -> str:
    """Make one video of several clips, each with its draft's edits. The clips themselves stay."""
    deadline = time.monotonic() + wait_seconds
    bases = [f"{clip_path(task_id, clip_id)}/editor" for clip_id in clip_ids]
    # Ask for all of them first, so they are prepared side by side.
    waiting = [base for base in bases if (await _state(base, 0))["status"] != "ready"]
    for base in waiting:
        if (await _state(base, max(deadline - time.monotonic(), 0)))["status"] != "ready":
            return _preparing()
    job = await core.client().request("POST", f"/tasks/{ident(task_id, 'task_id')}/editor/combine", json_body={"clip_ids": clip_ids})
    return await _render(task_id, job["anchor_clip_id"], job["id"], max(deadline - time.monotonic(), 0))


@read_tool("Find B-roll")
async def supoclip_find_broll(
    task_id: TaskId, clip_id: ClipId,
    query: Annotated[str, Field(description="What to show, e.g. \"city at night\". Empty: SupoClip picks shots that fit what is said.", max_length=80)] = "",
    page: Annotated[int, Field(description="More results.", ge=1, le=20)] = 1,
) -> str:
    """Stock footage for a clip. To use a search result, put it into ``broll`` with supoclip_edit_draft as
    ``{"id": "any-new-id", "start", "end", "offset": 0, "query", "footage": <the result>}`` next to the ones already there.
    Suggestions come ready for ``broll``."""
    base = f"{clip_path(task_id, clip_id)}/editor"
    state = await _state(base, 90)
    if state["status"] != "ready":
        return _preparing()
    document = state["draft"]["document"]
    if query.strip():
        aspect = (document.get("framing") or {}).get("aspect") or "vertical"
        return to_json(await core.client().request(
            "GET", f"{base}/broll/search", params={"q": query.strip(), "page": page, "aspect": aspect}))
    return to_json(await core.client().request("POST", f"{base}/broll/suggest", json_body={"document": document}, timeout=180))


@destructive_tool("Reset Clip Draft")
async def supoclip_reset_draft(task_id: TaskId, clip_id: ClipId) -> str:
    """Throw a clip's draft away and start again from the clip as it was made. The person can still download the old draft
    in the studio."""
    base = f"{clip_path(task_id, clip_id)}/editor"
    state = await _state(base, 60)
    if state["status"] != "ready":
        return _preparing()
    return to_json(await core.client().request("POST", f"{base}/rebuild", json_body={"revision": state["draft"]["revision"]}))

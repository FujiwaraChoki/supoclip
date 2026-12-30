"""Tools for a project (a "task" in the API) and its finished clips: look, cut, caption, share, download."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from mcp.server.fastmcp import Image
from pydantic import Field

from . import core
from .client import SupoClipError
from .core import SETTINGS, destructive_tool, given, ident, read_tool, to_json, write_tool

TaskId = Annotated[str, Field(description="The task id.", min_length=1)]
ClipId = Annotated[str, Field(description="The clip id, from supoclip_list_clips.", min_length=1)]


def clip_path(task_id: str, clip_id: str) -> str:
    return f"/tasks/{ident(task_id, 'task_id')}/clips/{ident(clip_id, 'clip_id')}"


async def _edit(method: str, path: str, body: dict[str, Any]) -> str:
    """A cut of a finished clip. Classic clips are done when this returns; clips with dynamic edits give a job."""
    result = await core.client().request(method, path, json_body=body, timeout=core.SLOW_SECONDS)
    if isinstance(result, dict) and result.get("job_id"):
        result = {**result, "next": "Wait with supoclip_wait_for_task, passing this job_id as clip_job_id."}
    return to_json(result)


@read_tool("Check a Video Link")
async def supoclip_check_source(
    url: Annotated[str, Field(description="A YouTube, Twitch or Kick link, or the ``upload://`` path of an uploaded video.", min_length=4)],
) -> str:
    """Read a video's title and length and whether the plan takes it whole. Nothing is charged or made.

    Returns:
        str: JSON with the title, ``duration_seconds``, ``max_duration_seconds`` (the plan's
        per-video limit), ``fits`` and, for a longer video, ``parts_offer`` when it can be
        clipped whole in parts (``whole_video`` of supoclip_create_clip_task). A stream that is
        live now fails with LIVE_STREAM_DETECTED: clip it with ``live_minutes`` or ``keep_clipping``.
    """
    return to_json(await core.client().request("POST", "/tasks/source-check", json_body={"url": url.strip()}, timeout=120))


@write_tool("Rename Task")
async def supoclip_rename_task(
    task_id: TaskId, title: Annotated[str, Field(description="The new title.", min_length=1, max_length=300)],
) -> str:
    """Give a project another title. Its clips stay as they are."""
    return to_json(await core.client().request("PATCH", f"/tasks/{ident(task_id, 'task_id')}", json_body={"title": title}))


@write_tool("Share Task")
async def supoclip_share_task(
    task_id: TaskId,
    shared: Annotated[bool, Field(description="True makes the public link, false turns it off.")] = True,
) -> str:
    """Make a public link where anyone who has it can watch a finished project's clips, or turn it off.

    Returns:
        str: JSON ``{"url": str}``, or a message once the link is off.
    """
    path = f"/tasks/{ident(task_id, 'task_id')}/share"
    if not shared:
        return to_json(await core.client().request("DELETE", path))
    result = await core.client().request("POST", path)
    return to_json({"url": f"{SETTINGS.app_url}{result['share_path']}"})


@write_tool("Unlock Free Preview")
async def supoclip_unlock_task(task_id: TaskId) -> str:
    """Make the locked clips of a free preview, now that the account has a plan. Uses the video's minutes."""
    return to_json(await core.client().request("POST", f"/tasks/{ident(task_id, 'task_id')}/unlock", json_body={}))


@write_tool("Change a Task's Look")
async def supoclip_restyle_task(
    task_id: TaskId,
    caption_template: Annotated[Optional[str], Field(description="Caption template id.", max_length=50)] = None,
    font_family: Annotated[Optional[str], Field(description="Font name from supoclip_list_fonts.", max_length=100)] = None,
    font_size: Annotated[Optional[int], Field(description="Caption size.", ge=12, le=72)] = None,
    font_color: Annotated[Optional[str], Field(description="Caption color, e.g. #FFFFFF.", pattern=r"^#[0-9A-Fa-f]{6}$")] = None,
    include_broll: Annotated[Optional[bool], Field(description="Stock footage over the speech.")] = None,
    edit_style: Annotated[
        Optional[dict], Field(description='Dynamic edits, e.g. {"intensity": "bold", "music": false}. Keys: supoclip_list_edit_styles.')
    ] = None,
    cut_long_pauses: Annotated[Optional[bool], Field(description="Shorten long silences.")] = None,
    pause_threshold_ms: Annotated[Optional[int], Field(description="Silences longer than this are shortened.", ge=250, le=3000)] = None,
    remove_filler_words: Annotated[Optional[bool], Field(description='Cut "um" and "uh".')] = None,
    filtered_words: Annotated[Optional[list[str]], Field(description="Words to cut out; replaces the list.")] = None,
    apply_to_existing: Annotated[bool, Field(description="Make the finished clips again with the new look.")] = True,
) -> str:
    """Change how a project's clips look and make them all again. Only what you pass changes. No minutes are used.

    Clips are replaced, and changes made to a single one with trim, captions or the studio may be lost: ask first when
    the person edited clips by hand. For one clip use supoclip_ai_edit_clip.
    """
    body = given(
        caption_template=caption_template, font_family=font_family, font_size=font_size, font_color=font_color,
        include_broll=include_broll, edit_style=edit_style, cut_long_pauses=cut_long_pauses,
        pause_threshold_ms=pause_threshold_ms, remove_filler_words=remove_filler_words, filtered_words=filtered_words,
    )
    if not body:
        raise SupoClipError("Say what to change.")
    path = f"/tasks/{ident(task_id, 'task_id')}"
    task = await core.client().request("GET", path)
    # The route puts a caption look that isn't sent back to its default.
    for name in ("caption_template", "font_family", "font_size", "font_color"):
        if name not in body and task.get(name) is not None:
            body[name] = task[name]
    return await _edit("POST", f"{path}/settings", {**body, "apply_to_existing": apply_to_existing})


@write_tool("Trim Clip")
async def supoclip_trim_clip(
    task_id: TaskId, clip_id: ClipId,
    cut_from_start: Annotated[float, Field(description="Seconds to take off the beginning.", ge=0)] = 0,
    cut_from_end: Annotated[float, Field(description="Seconds to take off the end.", ge=0)] = 0,
) -> str:
    """Shorten a finished clip at its beginning or end. It can't make one longer."""
    if not (cut_from_start or cut_from_end):
        raise SupoClipError("Say how many seconds to take off.")
    return await _edit("PATCH", clip_path(task_id, clip_id), {"start_offset": cut_from_start, "end_offset": cut_from_end})


@write_tool("Split Clip")
async def supoclip_split_clip(
    task_id: TaskId, clip_id: ClipId,
    split_seconds: Annotated[float, Field(description="Where to cut, in seconds into the clip.", gt=0)],
) -> str:
    """Cut one finished clip into two."""
    return await _edit("POST", f"{clip_path(task_id, clip_id)}/split", {"split_time": split_seconds})


@write_tool("Merge Clips")
async def supoclip_merge_clips(
    task_id: TaskId,
    clip_ids: Annotated[list[str], Field(description="Clips of this task, in the order to play them.", min_length=2)],
) -> str:
    """Join finished clips of one project into one, replacing them. To keep the originals use supoclip_combine_clips."""
    ids = [ident(clip_id, "clip_ids") for clip_id in clip_ids]
    return await _edit("POST", f"/tasks/{ident(task_id, 'task_id')}/clips/merge", {"clip_ids": ids})


@write_tool("Rewrite Captions")
async def supoclip_update_captions(
    task_id: TaskId, clip_id: ClipId,
    caption_text: Annotated[str, Field(description="The whole text of the captions, spelling fixed. It replaces what is there.", min_length=1)],
    position: Annotated[Literal["top", "middle", "bottom"], Field(description="Where the captions sit.")] = "bottom",
    highlight_words: Annotated[Optional[list[str]], Field(description="Words to emphasize.")] = None,
    font_size: Annotated[Optional[int], Field(description="Caption size.", ge=12, le=72)] = None,
    position_y: Annotated[Optional[float], Field(description="Exact height instead: 0.1 near the top, 0.85 near the bottom.", ge=0.1, le=0.85)] = None,
) -> str:
    """Replace the captions of a finished clip. To fix one word or move captions with words, supoclip_ai_edit_clip is easier."""
    if not caption_text.strip():
        raise SupoClipError("caption_text is empty.")
    return await _edit("PATCH", f"{clip_path(task_id, clip_id)}/captions", {
        "caption_text": caption_text, "position": position, "highlight_words": highlight_words or [],
        **given(font_size=font_size, position_y=position_y),
    })


@destructive_tool("Delete Clip")
async def supoclip_delete_clip(task_id: TaskId, clip_id: ClipId) -> str:
    """Delete one clip of a project for good."""
    return to_json(await core.client().request("DELETE", clip_path(task_id, clip_id)))


@read_tool("Look at a Clip", structured_output=False)
async def supoclip_view_clip(task_id: TaskId, clip_id: ClipId) -> Any:
    """See a clip's preview picture, for checking framing and captions or helping somebody choose."""
    data = await core.client().read_file(f"{clip_path(task_id, clip_id)}/thumbnail", 5 * 1024 * 1024)
    kind = "png" if data.startswith(b"\x89PNG") else "webp" if data[8:12] == b"WEBP" else "jpeg"
    return Image(data=data, format=kind)


@read_tool("Download All Clips")
async def supoclip_download_all_clips(task_id: TaskId) -> str:
    """Get every clip of a project: a download link for each on the hosted server, one ZIP file when run locally."""
    task = ident(task_id, "task_id")
    if not core.hosted():
        info = await core.client().request("GET", f"/tasks/{task}/clips/zip/preflight")
        name = core.safe_filename(info.get("filename") or "", "clips.zip", ".zip")
        return to_json(await core.client().download(f"/tasks/{task}/clips/zip", SETTINGS.download_dir, name))
    clips = (await core.client().request("GET", f"/tasks/{task}/clips")).get("clips") or []
    files = []
    for clip in clips:
        file = await core.fetch_file(f"/tasks/{task}/clips/{clip['id']}/file", clip.get("filename") or f"{clip['id']}.mp4")
        files.append({"clip_id": clip["id"], "title": clip.get("hook_title"), "download_url": file.get("download_url")})
    return to_json({"clips": files, "all_as_zip": f"{SETTINGS.app_url}/tasks/{task}"})


@read_tool("List Live Sessions")
async def supoclip_list_live_sessions(
    session_id: Annotated[str, Field(description="One session, or empty for all of them.")] = "",
) -> str:
    """The live streams being clipped as they run (``keep_clipping``), with the tasks each has made."""
    return to_json(await core.client().request("GET", f"/live-sessions/{ident(session_id, 'session_id') if session_id else ''}"))


@destructive_tool("Stop Live Session")
async def supoclip_stop_live_session(
    session_id: Annotated[str, Field(description="From supoclip_list_live_sessions.", min_length=1)],
) -> str:
    """Stop clipping a live stream, or the remaining parts of a long video. Clips already made stay."""
    return to_json(await core.client().request("POST", f"/live-sessions/{ident(session_id, 'session_id')}/stop"))

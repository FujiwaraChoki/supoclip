"""Tools for learning presets from clips somebody already made ("Learn from your clips")."""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any, Optional

from pydantic import Field

from . import core
from .client import SupoClipError
from .core import SETTINGS, destructive_tool, given, ident, read_tool, to_json, write_tool
from .library import Logo, Settings, _logo, _merged

MAX_CLIP_BYTES = 300 * 1024 * 1024


async def _run(create: bool = False) -> dict[str, Any]:
    """The person's one open run."""
    overview = await core.client().request("GET", "/style-learning")
    if overview.get("enabled") is not True:
        raise SupoClipError("Learning from clips isn't available for this account.")
    run = overview.get("run")
    if run is None and create:
        run = (await core.client().request("POST", "/style-learning/runs", json_body={}))["run"]
    if run is None:
        raise SupoClipError("Nothing is being learned right now. Start with supoclip_learning_add_clips.")
    return run


def _path(run: dict[str, Any], rest: str = "") -> str:
    return f"/style-learning/runs/{ident(run['id'], 'run')}{rest}"


@read_tool("Learning Status")
async def supoclip_learning_status(
    wait_seconds: Annotated[int, Field(description="While it is learning, wait up to this long for the result.", ge=0, le=240)] = 0,
) -> str:
    """Learn from your clips: whether this account has it, and where it stands.

    How it goes: add 3 to 20 finished clips the person made before, start, and SupoClip finds the styles in them. Show the
    person the styles it found, change what they want, then save them as presets.

    Returns:
        str: JSON ``{"enabled", "run": {"status": adding|learning|ready|failed, "clips", "styles"} | null}``.
    """
    overview = await core.client().request("GET", "/style-learning")
    run = overview.get("run")
    if wait_seconds and run and run.get("status") == "learning":
        path = _path(run)
        deadline = time.monotonic() + wait_seconds
        while run.get("status") == "learning" and time.monotonic() < deadline:
            await asyncio.sleep(5)
            run = (await core.client().request("GET", path))["run"]
    return to_json({"enabled": overview.get("enabled") is True, "run": run, "page": f"{SETTINGS.app_url}/learn"})


@write_tool("Add Clips to Learn From")
async def supoclip_learning_add_clips(
    paths: Annotated[Optional[list[str]], Field(description="Files on this computer. Only used when this server runs locally.", max_length=20)] = None,
) -> str:
    """Add finished short clips the person made before (3 to 20, each 3 s to 5 min and up to 300 MB).

    Run locally, this sends the files at ``paths``. On the hosted server it returns a ``curl`` command: run it once per clip
    in a terminal on the computer that has them. Without a terminal, the person can drop them on the page it names.
    """
    run = await _run(create=True)
    if run["status"] != "adding":
        raise SupoClipError(f"This is already {run['status']}. See supoclip_learning_status.")
    page = f"{SETTINGS.app_url}/learn"
    if core.hosted():
        key = await core.client().request("POST", _path(run, "/key"))
        return to_json({
            "command": core.curl(f"{SETTINGS.api_url}/learn/clips", key["key"], "file", "mp4"), "page": page,
            "note": "The token in it can only add clips here, for a day.",
        })
    if not paths:
        raise SupoClipError("paths is required: the clips on this computer.")
    results = []
    for path in paths:
        try:
            clip = await core.client().upload(_path(run, "/clips"), "file", core.local_file(path, MAX_CLIP_BYTES))
            results.append({"path": path, "clip_id": clip["clip"]["id"]})
        except SupoClipError as exc:
            results.append({"path": path, "error": str(exc)})
    return to_json({"clips": results, "page": page})


@write_tool("Start Learning")
async def supoclip_learning_start(
    notes: Annotated[str, Field(description="What the person wants different from their clips from now on, in their words.", max_length=4000)] = "",
) -> str:
    """Find the styles in the clips that were added. Takes some minutes and can run three times a day.

    Ask the person first whether anything should change compared to their old clips, and pass it as ``notes``.
    """
    run = await _run()
    if notes.strip() and run["status"] == "adding":
        await core.client().request("POST", _path(run, "/notes"), json_body={"notes": notes.strip()})
    return to_json(await core.client().request("POST", _path(run, "/start")))


@write_tool("Change a Learned Style")
async def supoclip_learning_update_style(
    style_id: Annotated[str, Field(description="From supoclip_learning_status.", min_length=1)],
    instruction: Annotated[str, Field(description='A change in words, e.g. "keep the title on screen all the time".', max_length=500)] = "",
    name: Annotated[Optional[str], Field(description="Another name.", max_length=80)] = None,
    settings: Settings = None,
    logo: Logo = None,
    keep: Annotated[Optional[bool], Field(description="False leaves this style out when saving.")] = None,
) -> str:
    """Rename a style that was found, change its look in words or by setting, give it a logo, or leave it out."""
    run = await _run()
    style = next((style for style in run.get("styles") or [] if style["id"] == style_id), None)
    if style is None:
        raise SupoClipError("That style isn't here. See supoclip_learning_status.")
    body: dict[str, Any] = given(name=name, kept=keep)
    if logo is not None:
        body["logo"] = _logo(logo)
    changed, reply = style.get("settings") or {}, None
    if settings is not None:
        changed = body["settings"] = _merged(changed, settings)
    if instruction.strip():
        answer = await core.client().request("POST", "/style-learning/correct", timeout=core.SLOW_SECONDS, json_body={
            "settings": changed, "instruction": instruction.strip()})
        body["settings"], reply = answer["settings"], answer.get("reply")
    if not body:
        raise SupoClipError("Say what to change.")
    result = await core.client().request("PATCH", _path(run, f"/styles/{ident(style_id, 'style_id')}"), json_body=body)
    return to_json({**result, **({"reply": reply} if reply else {})})


@write_tool("Save Learned Styles")
async def supoclip_learning_save() -> str:
    """Make a preset of every style that is kept. Show the person the styles before this."""
    return to_json(await core.client().request("POST", _path(await _run(), "/save")))


@destructive_tool("Remove Clips from Learning")
async def supoclip_learning_discard(
    clip_id: Annotated[str, Field(description="One clip to take out, or empty to stop and delete everything here.")] = "",
) -> str:
    """Take one clip out before learning starts, or stop and delete the uploaded clips and what was found."""
    run = await _run()
    await core.client().request("DELETE", _path(run, f"/clips/{ident(clip_id, 'clip_id')}" if clip_id else ""))
    return to_json({"removed": clip_id or "everything"})

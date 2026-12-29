"""Tools for what an account keeps: presets, uploaded files (videos, logos, fonts) and the defaults of new projects."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional
from urllib.parse import quote

from pydantic import Field

from . import core
from .client import SupoClipError
from .core import SETTINGS, destructive_tool, given, ident, read_tool, to_json, write_tool

# kind -> (route, multipart field, extension of the example, what to do with the answer)
_UPLOADS = {
    "video": ("/upload", "video", "mp4", "Pass the answer's video_path as url to supoclip_create_clip_task."),
    "logo": ("/logos", "logo", "png", "Pass the answer's logo.id as the logo's id. PNG, JPEG or WebP up to 5 MB."),
    "font": ("/fonts/upload", "file", "ttf", "Use the font by its name in supoclip_list_fonts. TTF or OTF; needs a paid plan."),
}
Settings = Annotated[Optional[dict[str, Any]], Field(description=(
    "Fields of supoclip_create_clip_task: caption_template, output_format, clip_length, add_subtitles, include_broll, "
    "cut_long_pauses, pause_threshold_ms, remove_filler_words, filtered_words (list), "
    "font_options {font_family, font_size, font_color}, edit_style {intensity, music, ...}."))]
Logo = Annotated[Optional[dict[str, Any]], Field(description=(
    'The logo: {"id": from supoclip_upload_file, "x": 0.94, "y": 0.06, "size": 0.2, "opacity": 1}. x and y run 0-1 from '
    'left/top to right/bottom, size is a share of the frame\'s short side. Optional "timing": {"show_seconds", "hide_seconds"}. '
    '{"enabled": false} takes the logo off.'))]


def _logo(logo: dict[str, Any]) -> Optional[dict[str, Any]]:
    return None if logo == {"enabled": False} else logo


@write_tool("Save Preset")
async def supoclip_save_preset(
    preset_id: Annotated[str, Field(description="The preset to change, or empty to make a new one.")] = "",
    name: Annotated[Optional[str], Field(description="The preset's name, usually the show's.", max_length=80)] = None,
    settings: Settings = None,
    logo: Logo = None,
) -> str:
    """Make a preset (a show's look, used again for every episode) or change one.

    When changing, ``settings`` are merged into the preset's own, so pass only what is different; a setting set to null
    goes back to its default. Clips already made stay as they are.
    """
    body: dict[str, Any] = given(name=name)
    if logo is not None:
        body["logo"] = _logo(logo)
    if not preset_id:
        if not name:
            raise SupoClipError("A new preset needs a name.")
        return to_json(await core.client().request("POST", "/presets", json_body={**body, "settings": settings or {}}))
    preset_id = ident(preset_id, "preset_id")
    if settings is not None:
        body["settings"] = _merged((await _preset(preset_id)).get("settings") or {}, settings)
    return to_json(await core.client().request("PATCH", f"/presets/{preset_id}", json_body=body))


async def _preset(preset_id: str) -> dict[str, Any]:
    presets = (await core.client().request("GET", "/presets")).get("presets") or []
    preset = next((preset for preset in presets if preset.get("id") == preset_id), None)
    if preset is None:
        raise SupoClipError("That preset isn't in this workspace. See supoclip_list_presets.")
    return preset


def _merged(before: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """``before`` with ``changes`` inside it; null removes. An edit style keeps the learned look it isn't asked to change."""
    after = dict(before)
    for key, value in changes.items():
        if value is None:
            after.pop(key, None)
        elif isinstance(value, dict) and isinstance(after.get(key), dict):
            after[key] = _merged(after[key], value)
        else:
            after[key] = value
    return after


@destructive_tool("Delete Preset")
async def supoclip_delete_preset(
    preset_id: Annotated[str, Field(description="From supoclip_list_presets.", min_length=1)],
) -> str:
    """Delete a preset for good. Clips made with it keep their look."""
    return to_json(await core.client().request("DELETE", f"/presets/{ident(preset_id, 'preset_id')}"))


@write_tool("Correct a Preset in Words")
async def supoclip_correct_preset(
    preset_id: Annotated[str, Field(description="From supoclip_list_presets.", min_length=1)],
    instruction: Annotated[str, Field(description='What should be different, e.g. "captions smaller and all white".', min_length=1, max_length=500)],
    save: Annotated[bool, Field(description="False only shows what would change.")] = True,
) -> str:
    """Change a preset's look by saying what is wrong, including details of a learned look that settings don't name.

    For accounts that can learn from their clips (supoclip_learning_status); others change it with supoclip_save_preset.
    """
    preset_id = ident(preset_id, "preset_id")
    preset = await _preset(preset_id)
    answer = await core.client().request("POST", "/style-learning/correct", timeout=core.SLOW_SECONDS, json_body={
        "settings": preset.get("settings") or {}, "instruction": instruction})
    if save:
        await core.client().request("PATCH", f"/presets/{preset_id}", json_body={"settings": answer["settings"]})
    return to_json({**answer, "saved": save})


@write_tool("Upload a File")
async def supoclip_upload_file(
    kind: Annotated[Literal["video", "logo", "font"], Field(description="What the file is.")],
    path: Annotated[str, Field(description="Its path on this computer. Only used when this server runs locally.")] = "",
) -> str:
    """Bring in a video to clip, a logo for presets, or a caption font from the person's computer.

    Run locally, this sends the file at ``path``. On the hosted server it returns a ``curl`` command: run it in a
    terminal on the computer that has the file, with the real path filled in. Without a terminal, ask the person to add the
    file on the website, or to give a link to the video.
    """
    route, field, extension, then = _UPLOADS[kind]
    if not core.hosted():
        if not path.strip():
            raise SupoClipError("path is required: the file on this computer.")
        answer = await core.client().upload(route, field, core.local_file(path))
        return to_json({**answer, "next": then})
    ticket = await core.client().request("POST", "/upload/tickets")
    return to_json({
        "command": core.curl(f"{SETTINGS.api_url}{route}", ticket["ticket"], field, extension),
        "expires_in_seconds": ticket["expires_in"], "next": then,
        "note": "The token in it can only upload files, for an hour. The website takes files too: " + SETTINGS.app_url,
    })


@destructive_tool("Delete Font")
async def supoclip_delete_font(
    name: Annotated[str, Field(description="An uploaded font's name, from supoclip_list_fonts.", min_length=1, max_length=100)],
) -> str:
    """Delete a font this account uploaded."""
    if "/" in name or name.startswith("."):
        raise SupoClipError("name must be a font name from supoclip_list_fonts.")
    return to_json(await core.client().request("DELETE", f"/fonts/{quote(name, safe='')}"))


@read_tool("Get Defaults")
async def supoclip_get_defaults() -> str:
    """The person's saved defaults for new projects (captions, format, length, edits, logo) and their email notifications.

    The website's form starts from these. supoclip_create_clip_task does not: pass what should apply.
    """
    return to_json(await core.client().request("GET", "/account/defaults"))


@write_tool("Change Defaults")
async def supoclip_update_defaults(
    settings: Settings = None,
    logo: Logo = None,
    notify_on_completion: Annotated[Optional[bool], Field(description="Email when clips are ready.")] = None,
    notify_on_publish: Annotated[Optional[bool], Field(description="Email when a post goes out.")] = None,
) -> str:
    """Change what new projects start from on the website, and which emails the person gets. The rest stays."""
    body = {**(settings or {}), **given(notify_on_completion=notify_on_completion, notify_on_publish=notify_on_publish)}
    if logo is not None:
        body["logo"] = _logo(logo)
    if not body:
        raise SupoClipError("Say what to change.")
    return to_json(await core.client().request("PATCH", "/account/defaults", json_body=body))

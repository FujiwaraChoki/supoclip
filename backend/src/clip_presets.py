"""Clip presets: a named set of create-task fields and a logo, applied on the server.

A preset stores the fields as ``POST /tasks/`` takes them. A request that names a ``preset_id``
gets the ones it left out, so the web app, the API and MCP clients all make the same clips from it.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from .brand_logo import LogoError, LogoPlacement, parse_placement
from .clip_duration import validate_clip_length
from .edit_fx.settings import EditStyleError, keep_look, parse_edit_style, read_edit_style
from .media.common import VALID_OUTPUT_FORMATS
from .repositories.branding_repository import BrandingRepository, Workspace

MAX_NAME_CHARS = 80
_FLAGS = ("include_broll", "add_subtitles", "cut_long_pauses", "remove_filler_words")
_FONT_FIELDS = ("font_family", "font_size", "font_color")


class PresetError(ValueError):
    """A preset or logo a request can't use, with the HTTP status and code to answer."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code

    def to_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": str(self)}


def _invalid(message: str) -> PresetError:
    return PresetError(422, "INVALID_PRESET", message)


def clean_name(raw: Any) -> str:
    name = re.sub(r"\s+", " ", raw).strip() if isinstance(raw, str) else ""
    if not name:
        raise _invalid("Give the preset a name.")
    if len(name) > MAX_NAME_CHARS:
        raise _invalid(f"Keep the name under {MAX_NAME_CHARS} characters.")
    return name


def clean_settings(raw: Any) -> dict[str, Any]:
    """The create-task fields a preset may hold, checked when it is saved rather than on every episode."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _invalid("settings must be an object")
    known = {*_FLAGS, "font_options", "caption_template", "output_format", "clip_length",
             "pause_threshold_ms", "filtered_words", "edit_style"}
    if unknown := sorted(set(raw) - known):
        raise _invalid(f"Unknown preset settings: {', '.join(unknown)[:200]}")
    settings: dict[str, Any] = {}
    for key in _FLAGS:
        if raw.get(key) is not None:
            if not isinstance(raw[key], bool):
                raise _invalid(f"{key} must be true or false")
            settings[key] = raw[key]
    if raw.get("caption_template") is not None:
        template = raw["caption_template"]
        if not isinstance(template, str) or not re.fullmatch(r"[\w-]{1,50}", template):
            raise _invalid("caption_template must be a caption template id")
        settings["caption_template"] = template
    if raw.get("output_format") is not None:
        if raw["output_format"] not in VALID_OUTPUT_FORMATS:
            raise _invalid(f"output_format must be one of {', '.join(sorted(VALID_OUTPUT_FORMATS))}")
        settings["output_format"] = raw["output_format"]
    if raw.get("clip_length") is not None:
        try:
            settings["clip_length"] = validate_clip_length(raw["clip_length"])
        except ValueError as exc:
            raise _invalid(str(exc)) from None
    if raw.get("pause_threshold_ms") is not None:
        threshold = raw["pause_threshold_ms"]
        if isinstance(threshold, bool) or not isinstance(threshold, int) or not 250 <= threshold <= 3000:
            raise _invalid("pause_threshold_ms must be a whole number from 250 to 3000")
        settings["pause_threshold_ms"] = threshold
    if raw.get("filtered_words") is not None:
        words = raw["filtered_words"]
        if not isinstance(words, list) or len(words) > 200 or not all(
            isinstance(word, str) and len(word) <= 80 for word in words
        ):
            raise _invalid("filtered_words must be a list of words")
        settings["filtered_words"] = words
    if raw.get("font_options") is not None:
        settings["font_options"] = _clean_font(raw["font_options"])
    if raw.get("edit_style") is not None:
        try:
            settings["edit_style"] = parse_edit_style(raw["edit_style"]).to_json()
        except EditStyleError as exc:
            raise _invalid(str(exc)) from None
    return settings


def _clean_font(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) - set(_FONT_FIELDS):
        raise _invalid("font_options takes font_family, font_size and font_color")
    font: dict[str, Any] = {}
    if raw.get("font_family") is not None:
        if not isinstance(raw["font_family"], str) or not 0 < len(raw["font_family"].strip()) <= 100:
            raise _invalid("font_family must be a font name")
        font["font_family"] = raw["font_family"].strip()
    if raw.get("font_size") is not None:
        size = raw["font_size"]
        if isinstance(size, bool) or not isinstance(size, int) or not 12 <= size <= 72:
            raise _invalid("font_size must be a whole number from 12 to 72")
        font["font_size"] = size
    if raw.get("font_color") is not None:
        if not isinstance(raw["font_color"], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", raw["font_color"]):
            raise _invalid("font_color must be a hex colour such as #FFFFFF")
        font["font_color"] = raw["font_color"]
    return font


async def owned_logo(db: AsyncSession, workspace: Workspace, raw: Any) -> Optional[LogoPlacement]:
    """A placement from a request, for a logo this workspace uploaded. None for no logo."""
    try:
        placement = parse_placement(raw)
    except LogoError as exc:
        raise PresetError(422, "INVALID_LOGO", str(exc)) from None
    if placement is not None and await BrandingRepository.logo_info(db, workspace, placement.id) is None:
        raise PresetError(422, "LOGO_NOT_FOUND", "That logo isn't in this workspace. Upload it again.")
    return placement


def _with_look(settings: dict[str, Any], data: dict[str, Any], filled: dict[str, Any]) -> Any:
    """The body's edit style with the preset's look, unless the body has one, drops it or turns edits off."""
    try:
        asked = parse_edit_style(filled["edit_style"])
    except EditStyleError:
        return filled["edit_style"]         # the create route refuses it
    picked = any(data.get(key) is not None and filled[key] != settings.get(key) for key in ("caption_template", "font_options"))
    return keep_look(asked, read_edit_style(settings["edit_style"]), data.get("edit_style"), captions_picked=picked).to_json()


async def apply_preset(db: AsyncSession, workspace: Workspace, data: dict[str, Any]) -> dict[str, Any]:
    """A create-task body with its preset filled in: whatever the body says itself wins.

    The result names no preset and carries the logo itself, so the project, its later parts and
    its retries keep this branding however the preset changes afterwards.
    """
    preset_id = data.get("preset_id")
    if preset_id is None and data.get("logo") is None:
        return {key: value for key, value in data.items() if key not in ("preset_id", "logo")}
    filled = {key: value for key, value in data.items() if key != "preset_id"}
    if preset_id is not None:
        preset = (
            await BrandingRepository.get_preset(db, workspace, preset_id)
            if isinstance(preset_id, str) and len(preset_id) <= 36 else None
        )
        if preset is None:
            raise PresetError(404, "PRESET_NOT_FOUND", "That preset isn't in this workspace.")
        settings = preset["settings"]
        filled = {**settings, "logo": preset["logo"], **filled}
        if isinstance(data.get("font_options"), dict) and settings.get("font_options"):
            filled["font_options"] = {**settings["font_options"], **data["font_options"]}
        if settings.get("edit_style", {}).get("look"):
            filled["edit_style"] = _with_look(settings, data, filled)
    placement = await owned_logo(db, workspace, filled.pop("logo", None))
    if placement is not None and placement.enabled:
        filled["logo"] = placement.model_dump()
    return filled

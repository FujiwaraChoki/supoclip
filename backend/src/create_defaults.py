"""What somebody's new projects start from, and which emails they get: the create screen's saved choices, read and
written with the field names of ``POST /tasks/``. The web app writes the same columns (``/api/preferences``).
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .clip_presets import PresetError, clean_settings, owned_logo
from .repositories.branding_repository import Workspace

# create-task field -> its name in users.create_settings (frontend/src/lib/create-settings.ts)
STORED_NAMES = {
    "caption_template": "captionTemplate",
    "add_subtitles": "addSubtitles",
    "output_format": "outputFormat",
    "include_broll": "includeBroll",
    "cut_long_pauses": "cutLongPauses",
    "pause_threshold_ms": "pauseThresholdMs",
    "remove_filler_words": "removeFillerWords",
}
FONT_COLUMNS = {"font_family": "default_font_family", "font_size": "default_font_size", "font_color": "default_font_color"}
NOTIFICATIONS = ("notify_on_completion", "notify_on_publish")
MAX_DEFAULT_FONT_SIZE = 48      # the web form's limit; one project may go up to 72


def _settings(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    return raw if isinstance(raw, dict) else {}


async def load(db: AsyncSession, user_id: str) -> Optional[dict[str, Any]]:
    """The saved choices, leaving out what was never chosen. None when the account is gone."""
    row = (await db.execute(
        text(f"SELECT {', '.join(FONT_COLUMNS.values())}, default_clip_length, create_settings, "
             f"{', '.join(NOTIFICATIONS)} FROM users WHERE id = :id"),
        {"id": user_id},
    )).mappings().first()
    if row is None:
        return None
    stored = _settings(row["create_settings"])
    defaults: dict[str, Any] = {
        "clip_length": row["default_clip_length"] or "auto",
        "font_options": {field: row[column] for field, column in FONT_COLUMNS.items() if row[column]},
        **{field: stored[name] for field, name in STORED_NAMES.items() if name in stored},
    }
    if isinstance(stored.get("filteredWords"), str):
        defaults["filtered_words"] = [word.strip().lower() for word in stored["filteredWords"].split(",") if word.strip()]
    if isinstance(stored.get("editStyle"), dict):
        defaults["edit_style"] = stored["editStyle"]
    if isinstance(stored.get("logo"), dict):
        defaults["logo"] = stored["logo"]
    completion, publish = (row[column] for column in NOTIFICATIONS)
    return {**defaults, "notify_on_completion": completion is not False, "notify_on_publish": publish is True}


async def save(db: AsyncSession, workspace: Workspace, changes: Mapping[str, Any]) -> None:
    """Change the given fields and keep the rest. ``logo: null`` takes the default logo off. Raises ``PresetError``."""
    changes = dict(changes)
    columns: dict[str, Any] = {}
    for column in NOTIFICATIONS:
        if column in changes:
            columns[column] = changes.pop(column)
            if not isinstance(columns[column], bool):
                raise PresetError(422, "INVALID_DEFAULTS", f"{column} must be true or false")
    patch: dict[str, Any] = {}
    drop: list[str] = []
    if "logo" in changes:
        logo = await owned_logo(db, workspace, changes.pop("logo"))
        if logo:
            patch["logo"] = logo.model_dump()
        else:
            drop.append("logo")
    settings = clean_settings(changes)
    font = settings.pop("font_options", {})
    if font.get("font_size", 0) > MAX_DEFAULT_FONT_SIZE:
        raise PresetError(422, "INVALID_DEFAULTS", f"The default font_size goes up to {MAX_DEFAULT_FONT_SIZE}")
    columns.update({FONT_COLUMNS[field]: value for field, value in font.items()})
    if "clip_length" in settings:
        columns["default_clip_length"] = settings.pop("clip_length")
    if "filtered_words" in settings:
        patch["filteredWords"] = ", ".join(settings.pop("filtered_words"))
        if len(patch["filteredWords"]) > 2000:
            raise PresetError(422, "INVALID_DEFAULTS", "Keep the filtered words under 2000 characters")
    if "edit_style" in settings:
        # Everything at its default is stored as nothing, and here "off" is a choice.
        patch["editStyle"] = settings.pop("edit_style") or {"intensity": "off"}
    patch.update({STORED_NAMES[field]: value for field, value in settings.items()})
    if not (columns or patch or drop):
        raise PresetError(422, "INVALID_DEFAULTS", "Nothing to change.")
    sets = [f"{column} = :{column}" for column in columns]
    if patch or drop:
        sets.append("create_settings = (COALESCE(create_settings, '{}'::jsonb) - CAST(:drop AS TEXT[])) || CAST(:patch AS JSONB)")
        columns.update(drop=drop, patch=json.dumps(patch))
    await db.execute(text(f"UPDATE users SET {', '.join(sets)} WHERE id = :id"), {**columns, "id": workspace.user_id})
    await db.commit()

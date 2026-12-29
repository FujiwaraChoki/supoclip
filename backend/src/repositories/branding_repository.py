"""Logos and clip presets, always scoped to one workspace (a team, or one person's own)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Optional
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..brand_logo import LOGO_OFF, LogoError, LogoOverlay, LogoPlacement, StoredLogo, clip_placement
from .edit_transaction import commit_unless_editing

MAX_LOGOS = 300
MAX_PRESETS = 200


class PresetNameTaken(ValueError):
    pass


class BrandingLimitReached(ValueError):
    pass


@dataclass(frozen=True)
class Workspace:
    """Whose logos and presets: the team's when there is one, else the person's own."""

    user_id: str
    team_id: Optional[str] = None

    @classmethod
    def of_task(cls, task: Mapping[str, Any]) -> "Workspace":
        return cls(str(task["user_id"]), task.get("team_id") or None)

    @property
    def where(self) -> str:
        return "team_id = :owner" if self.team_id else "user_id = :owner"

    @property
    def owner(self) -> str:
        return self.team_id or self.user_id

    @property
    def columns(self) -> dict[str, Optional[str]]:
        return {"user_id": None if self.team_id else self.user_id, "team_id": self.team_id}


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _preset(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "settings": _json(row.settings) or {},
        "logo": _json(row.logo),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


_PRESET_COLUMNS = "id, name, settings, logo, created_at, updated_at"

# Every place that can name a logo. Studio drafts and queued jobs count: a logo switched back on must still be there.
_UNUSED_LOGOS = """
    DELETE FROM brand_logos logo
    WHERE {where} AND logo.created_at < NOW() - INTERVAL '1 day'
      AND NOT EXISTS (SELECT 1 FROM clip_presets p WHERE p.logo->>'id' = logo.id)
      AND NOT EXISTS (SELECT 1 FROM learned_styles s WHERE s.logo->>'id' = logo.id)
      AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.source_metadata->'logo'->>'id' = logo.id)
      AND NOT EXISTS (SELECT 1 FROM generated_clips c WHERE c.logo->>'id' = logo.id)
      AND NOT EXISTS (SELECT 1 FROM live_sessions l WHERE l.options->'logo'->>'id' = logo.id)
      AND NOT EXISTS (SELECT 1 FROM editor_sessions s
                      WHERE s.draft->'logo'->>'id' = logo.id OR s.original->'logo'->>'id' = logo.id)
      AND NOT EXISTS (SELECT 1 FROM editor_jobs j
                      WHERE j.status IN ('queued', 'rendering') AND strpos(j.request::text, logo.id) > 0)
"""


class BrandingRepository:
    # ---------------------------------------------------------------- logos

    @staticmethod
    async def save_logo(db: AsyncSession, workspace: Workspace, logo: StoredLogo) -> dict[str, Any]:
        """Store a logo, or return the workspace's existing copy of the same picture."""
        found = await db.execute(
            text(f"SELECT id, width, height FROM brand_logos WHERE {workspace.where} AND sha256 = :sha"),
            {"owner": workspace.owner, "sha": logo.sha256},
        )
        row = found.first()
        if row is None:
            owner = {"owner": workspace.owner}
            count = text(f"SELECT COUNT(*) FROM brand_logos WHERE {workspace.where}")
            if (await db.execute(count, owner)).scalar_one() >= MAX_LOGOS:
                await db.execute(text(_UNUSED_LOGOS.format(where=workspace.where)), owner)
                if (await db.execute(count, owner)).scalar_one() >= MAX_LOGOS:
                    await db.rollback()
                    raise BrandingLimitReached(f"You can keep up to {MAX_LOGOS} logos in use.")
            conflict = "(team_id, sha256) WHERE team_id IS NOT NULL" if workspace.team_id \
                else "(user_id, sha256) WHERE user_id IS NOT NULL"
            inserted = await db.execute(
                text(f"""
                    INSERT INTO brand_logos (id, user_id, team_id, sha256, width, height, data)
                    VALUES (:id, :user_id, :team_id, :sha, :width, :height, :data)
                    ON CONFLICT {conflict} DO UPDATE SET sha256 = EXCLUDED.sha256
                    RETURNING id, width, height
                """),
                {"id": str(uuid4()), **workspace.columns, "sha": logo.sha256,
                 "width": logo.width, "height": logo.height, "data": logo.png},
            )
            row = inserted.first()
            await db.commit()
        return {"id": row.id, "width": row.width, "height": row.height}

    @staticmethod
    async def logo_info(db: AsyncSession, workspace: Workspace, logo_id: str) -> Optional[dict[str, Any]]:
        result = await db.execute(
            text(f"SELECT id, width, height FROM brand_logos WHERE id = :id AND {workspace.where}"),
            {"id": logo_id, "owner": workspace.owner},
        )
        row = result.first()
        return {"id": row.id, "width": row.width, "height": row.height} if row else None

    @staticmethod
    async def logo_png(db: AsyncSession, workspace: Workspace, logo_id: str) -> Optional[bytes]:
        result = await db.execute(
            text(f"SELECT data FROM brand_logos WHERE id = :id AND {workspace.where}"),
            {"id": logo_id, "owner": workspace.owner},
        )
        data = result.scalar_one_or_none()
        return bytes(data) if data is not None else None

    @staticmethod
    async def overlay(
        db: AsyncSession, workspace: Workspace, placement: Optional[LogoPlacement]
    ) -> Optional[LogoOverlay]:
        """The logo with its pixels, ready to render. A logo that is gone fails the render:
        a clip that silently lost its branding would be published by mistake."""
        if placement is None or not placement.enabled:
            return None
        png = await BrandingRepository.logo_png(db, workspace, placement.id)
        if png is None:
            raise LogoError("This project's logo is no longer available. Choose another logo or turn it off.")
        return LogoOverlay.of(png, placement)

    # ---------------------------------------------------------------- presets

    @staticmethod
    async def list_presets(db: AsyncSession, workspace: Workspace) -> list[dict[str, Any]]:
        result = await db.execute(
            text(f"SELECT {_PRESET_COLUMNS} FROM clip_presets WHERE {workspace.where} ORDER BY lower(name)"),
            {"owner": workspace.owner},
        )
        return [_preset(row) for row in result]

    @staticmethod
    async def get_preset(db: AsyncSession, workspace: Workspace, preset_id: str) -> Optional[dict[str, Any]]:
        result = await db.execute(
            text(f"SELECT {_PRESET_COLUMNS} FROM clip_presets WHERE id = :id AND {workspace.where}"),
            {"id": preset_id, "owner": workspace.owner},
        )
        row = result.first()
        return _preset(row) if row else None

    @staticmethod
    async def create_preset(
        db: AsyncSession, workspace: Workspace, name: str, settings: dict[str, Any], logo: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        count = await db.execute(
            text(f"SELECT COUNT(*) FROM clip_presets WHERE {workspace.where}"), {"owner": workspace.owner}
        )
        if count.scalar_one() >= MAX_PRESETS:
            raise BrandingLimitReached(f"You can keep up to {MAX_PRESETS} presets. Delete one first.")
        return await BrandingRepository._write_preset(db, f"""
            INSERT INTO clip_presets (id, user_id, team_id, name, settings, logo)
            VALUES (:id, :user_id, :team_id, :name, CAST(:settings AS JSONB), CAST(:logo AS JSONB))
            RETURNING {_PRESET_COLUMNS}
        """, {"id": str(uuid4()), **workspace.columns, "name": name, "settings": json.dumps(settings),
              "logo": json.dumps(logo) if logo else None})

    @staticmethod
    async def update_preset(
        db: AsyncSession, workspace: Workspace, preset_id: str, changes: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """Change what is given (``name``, ``settings``, ``logo``); the rest stays."""
        sets, params = ["updated_at = NOW()"], {"id": preset_id, "owner": workspace.owner}
        if "name" in changes:
            sets.append("name = :name")
            params["name"] = changes["name"]
        for column in ("settings", "logo"):
            if column in changes:
                sets.append(f"{column} = CAST(:{column} AS JSONB)")
                value = changes[column]
                params[column] = json.dumps(value) if value is not None else None
        return await BrandingRepository._write_preset(db, f"""
            UPDATE clip_presets SET {', '.join(sets)} WHERE id = :id AND {workspace.where}
            RETURNING {_PRESET_COLUMNS}
        """, params)

    @staticmethod
    async def _write_preset(db: AsyncSession, statement: str, params: dict[str, Any]) -> Any:
        try:
            row = (await db.execute(text(statement), params)).first()
        except IntegrityError as exc:
            await db.rollback()
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise PresetNameTaken("You already have a preset with that name.") from None
            raise
        saved = _preset(row) if row else None
        await db.commit()
        return saved

    @staticmethod
    async def delete_preset(db: AsyncSession, workspace: Workspace, preset_id: str) -> bool:
        result = await db.execute(
            text(f"DELETE FROM clip_presets WHERE id = :id AND {workspace.where} RETURNING id"),
            {"id": preset_id, "owner": workspace.owner},
        )
        deleted = result.first() is not None
        await db.commit()
        return deleted

    # ---------------------------------------------------------------- a project's clips

    @staticmethod
    async def set_clip_logo(
        db: AsyncSession, task_id: str, clip_id: str, placement: Optional[LogoPlacement]
    ) -> None:
        """Record the logo a clip was just rendered with, so later re-renders repeat it.

        A clip that ends up with exactly the project's logo keeps following the project. Commits
        with the caller's edit transaction.
        """
        result = await db.execute(
            text("""SELECT t.source_metadata->'logo' AS project, to_jsonb(c)->'logo' AS own
                    FROM generated_clips c JOIN tasks t ON t.id = c.task_id
                    WHERE c.id = :clip_id AND c.task_id = :task_id"""),
            {"clip_id": clip_id, "task_id": task_id},
        )
        row = result.first()
        if row is None:
            return
        project = _json(row.project)
        wanted = placement if placement is not None and placement.enabled else None
        if clip_placement(project, _json(row.own)) == wanted:
            return
        if clip_placement(project, None) == wanted:
            value = None
        else:
            value = json.dumps(wanted.model_dump() if wanted else LOGO_OFF)
        await db.execute(
            text("UPDATE generated_clips SET logo = CAST(:logo AS JSONB) WHERE id = :clip_id AND task_id = :task_id"),
            {"logo": value, "clip_id": clip_id, "task_id": task_id},
        )
        await commit_unless_editing(db)

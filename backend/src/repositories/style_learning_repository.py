"""Learning runs, their clips, the styles found and the agent's keys (docs/learn-from-clips.md).

Every method commits what it wrote. ``run_view`` is what the API answers and what live events carry.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..style_learning.contracts import MAX_ATTEMPTS, MAX_CLIPS, MEDIA_DAYS_AFTER_SAVE, MIN_CLIPS, STALE_AFTER_SECONDS
from .branding_repository import MAX_PRESETS, BrandingLimitReached, BrandingRepository, Workspace
from .media_repository import queue_delete
from .team_repository import TeamRepository

_OPEN = "status IN ('adding', 'learning', 'ready', 'failed')"
_CLIP = """id, run_id, position, filename, added_by, sha256, reference, size_bytes, duration_seconds, width, height,
           poster IS NOT NULL AS has_poster, status, note, mood, group_index, observation, style_id"""
_RUN_FIELDS = {"locale", "agent_notes", "agent_done", "error_code", "started_at", "heartbeat_at", "finished_at",
               "emailed_at", "media_expires_at", "media_deleted_at"}
_CLIP_FIELDS = {"status", "note", "mood", "group_index", "observation", "style_id", "poster", "reference"}
_STYLE_FIELDS = {"name", "settings", "logo", "limits", "kept", "preset_id"}
_JSON_FIELDS = {"observation", "settings", "logo", "limits"}


class RunFull(ValueError):
    pass


class DuplicateClip(ValueError):
    pass


class NotEnoughClips(ValueError):
    pass


class NothingKept(ValueError):
    pass


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _row(row: Any) -> dict[str, Any]:
    data = dict(row._mapping)
    for key in _JSON_FIELDS & data.keys():
        data[key] = _json(data[key])
    return data


def _assignments(changes: Mapping[str, Any], allowed: set[str]) -> tuple[list[str], dict[str, Any]]:
    if unknown := set(changes) - allowed:
        raise ValueError(f"Unknown columns: {', '.join(sorted(unknown))}")
    sets, params = [], {}
    for key, value in changes.items():
        sets.append(f"{key} = CAST(:{key} AS JSONB)" if key in _JSON_FIELDS else f"{key} = :{key}")
        params[key] = json.dumps(value) if key in _JSON_FIELDS and value is not None else value
    return sets, params


def _numbered(name: str, number: int) -> str:
    """``name``, or ``name 2`` and so on, within a preset name's length."""
    ending = f" {number}" if number > 1 else ""
    return name[:80 - len(ending)].rstrip() + ending


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def clip_view(clip: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": clip["id"], "filename": clip["filename"], "added_by": clip["added_by"],
        "duration_seconds": clip["duration_seconds"], "width": clip["width"], "height": clip["height"],
        "has_poster": bool(clip["has_poster"]), "has_video": clip["reference"] is not None,
        "status": clip["status"], "note": clip["note"], "mood": clip["mood"],
        "group": clip["group_index"], "style_id": clip["style_id"],
    }


def style_view(style: Mapping[str, Any]) -> dict[str, Any]:
    return {key: style[key] for key in ("id", "position", "name", "settings", "logo", "limits", "kept", "preset_id")}


class StyleLearningRepository:
    # ------------------------------------------------------------------ runs

    @staticmethod
    async def get_run(db: AsyncSession, run_id: str, *, user_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        """The run, only when it is ``user_id``'s if one is given."""
        result = await db.execute(
            text("SELECT * FROM style_learning_runs WHERE id = :id AND (CAST(:user AS VARCHAR) IS NULL OR user_id = :user)"),
            {"id": run_id, "user": user_id},
        )
        row = result.first()
        return _row(row) if row else None

    @staticmethod
    async def open_run(db: AsyncSession, user_id: str) -> Optional[dict[str, Any]]:
        """The one run a person has going, if any."""
        result = await db.execute(
            text(f"SELECT * FROM style_learning_runs WHERE user_id = :user AND {_OPEN}"), {"user": user_id}
        )
        row = result.first()
        return _row(row) if row else None

    @staticmethod
    async def create_run(db: AsyncSession, user_id: str, team_id: Optional[str], locale: str) -> dict[str, Any]:
        """A new run, or the open one: two tabs end up in the same."""
        try:
            await db.execute(
                text("""INSERT INTO style_learning_runs (id, user_id, team_id, locale)
                        VALUES (:id, :user, :team, :locale)"""),
                {"id": str(uuid4()), "user": user_id, "team": team_id, "locale": locale},
            )
            await db.commit()
        except IntegrityError:
            await db.rollback()
        run = await StyleLearningRepository.open_run(db, user_id)
        if run is None:
            raise RuntimeError("The learning run was closed while it was created")
        return run

    @staticmethod
    async def move_run(db: AsyncSession, run_id: str, *, from_: Sequence[str], to: str, **changes: Any) -> bool:
        """Change the status, only from one of ``from_``. False when somebody else was first."""
        sets, params = _assignments(changes, _RUN_FIELDS)
        result = await db.execute(
            text(f"""UPDATE style_learning_runs SET {', '.join(['status = :to', 'updated_at = NOW()', *sets])}
                     WHERE id = :id AND status = ANY(:from)"""),
            {**params, "id": run_id, "to": to, "from": list(from_)},
        )
        await db.commit()
        return result.rowcount == 1

    @staticmethod
    async def update_run(db: AsyncSession, run_id: str, **changes: Any) -> None:
        sets, params = _assignments(changes, _RUN_FIELDS)
        await db.execute(
            text(f"UPDATE style_learning_runs SET {', '.join(['updated_at = NOW()', *sets])} WHERE id = :id"),
            {**params, "id": run_id},
        )
        await db.commit()

    @staticmethod
    async def start_run(db: AsyncSession, run_id: str) -> Optional[dict[str, Any]]:
        """Make a run with enough clips a learning one. Returns the run as it was, None when it can't start (any
        more), and raises ``NotEnoughClips``.

        A run that failed starts its tries from the front. ``attempts`` never goes back, because a worker that was
        taken over is recognised by it, so it moves to the next multiple of ``MAX_ATTEMPTS`` instead."""
        result = await db.execute(
            text("SELECT * FROM style_learning_runs WHERE id = :id AND status IN ('adding', 'failed') FOR UPDATE"),
            {"id": run_id},
        )
        row = result.first()
        if row is None:
            await db.rollback()
            return None
        clips = (await db.execute(
            text("SELECT COUNT(*) FROM style_learning_clips WHERE run_id = :id AND reference IS NOT NULL"),
            {"id": run_id},
        )).scalar_one()
        if clips < MIN_CLIPS:
            await db.rollback()
            raise NotEnoughClips(f"Add at least {MIN_CLIPS} clips first.")
        await db.execute(
            text(f"""UPDATE style_learning_runs SET status = 'learning', started_at = NOW(), updated_at = NOW(),
                         heartbeat_at = NULL, finished_at = NULL, emailed_at = NULL, error_code = NULL,
                         attempts = CEIL(attempts / {MAX_ATTEMPTS}.0)::integer * {MAX_ATTEMPTS}
                     WHERE id = :id"""),
            {"id": run_id},
        )
        await db.commit()
        return _row(row)

    @staticmethod
    async def undo_start(db: AsyncSession, before: Mapping[str, Any]) -> bool:
        """Put a run back to what ``start_run`` returned. False when a worker has it after all."""
        result = await db.execute(
            text("""UPDATE style_learning_runs SET status = :status, started_at = :started_at, updated_at = NOW(),
                        finished_at = :finished_at, emailed_at = :emailed_at, error_code = :error_code
                    WHERE id = :id AND status = 'learning' AND heartbeat_at IS NULL"""),
            {key: before[key] for key in ("id", "status", "started_at", "finished_at", "emailed_at", "error_code")},
        )
        await db.commit()
        return result.rowcount == 1

    @staticmethod
    async def give_up(db: AsyncSession, run: Mapping[str, Any], error_code: str) -> Optional[dict[str, Any]]:
        """Fail a stalled run, unless a worker took it since ``run`` was read."""
        result = await db.execute(
            text(f"""UPDATE style_learning_runs SET status = 'failed', error_code = :error, finished_at = NOW(),
                         updated_at = NOW()
                     WHERE id = :id AND status = 'learning' AND attempts = :attempts
                       AND heartbeat_at < NOW() - INTERVAL '{STALE_AFTER_SECONDS} seconds'
                     RETURNING *"""),
            {"id": run["id"], "attempts": run["attempts"], "error": error_code},
        )
        row = result.first()
        await db.commit()
        return _row(row) if row else None

    @staticmethod
    async def set_agent_words(
        db: AsyncSession, run_id: str, *, notes: Optional[str] = None, done: Optional[bool] = None,
    ) -> Optional[dict[str, Any]]:
        """What the person's agent says, while clips are still being added."""
        result = await db.execute(
            text("""UPDATE style_learning_runs SET agent_notes = COALESCE(:notes, agent_notes),
                        agent_done = COALESCE(:done, agent_done), updated_at = NOW()
                    WHERE id = :id AND status = 'adding' RETURNING *"""),
            {"id": run_id, "notes": notes, "done": done},
        )
        row = result.first()
        await db.commit()
        return _row(row) if row else None

    @staticmethod
    async def discard_run(db: AsyncSession, run_id: str) -> bool:
        """Close an open run and forget everything in it. Its files are queued for deletion with the rows, and a
        worker on it finds out at its next heartbeat. The empty run still counts towards the day's limit."""
        result = await db.execute(
            text(f"""UPDATE style_learning_runs SET status = 'cancelled', agent_notes = '', media_deleted_at = NOW(),
                         updated_at = NOW() WHERE id = :id AND {_OPEN}"""),
            {"id": run_id},
        )
        if result.rowcount:
            for table in ("style_learning_clips", "learned_styles", "style_learning_keys"):
                await db.execute(text(f"DELETE FROM {table} WHERE run_id = :id"), {"id": run_id})
        await db.commit()
        return result.rowcount == 1

    @staticmethod
    async def expire_media(db: AsyncSession, limit: int = 100) -> int:
        """Delete the clips of runs whose time is up, and close the ones that can't go on without them."""
        expired = 0
        while expired < limit:
            run_id = (await db.execute(text("""
                SELECT id FROM style_learning_runs
                WHERE media_expires_at < NOW() AND media_deleted_at IS NULL AND status <> 'learning'
                ORDER BY media_expires_at LIMIT 1 FOR UPDATE SKIP LOCKED"""))).scalar_one_or_none()
            if run_id is None:
                break
            references = (await db.execute(
                text("SELECT reference FROM style_learning_clips WHERE run_id = :id AND reference IS NOT NULL"),
                {"id": run_id},
            )).scalars().all()
            for reference in references:
                await queue_delete(db, reference)
            await db.execute(
                text("UPDATE style_learning_clips SET reference = NULL, poster = NULL WHERE run_id = :id"), {"id": run_id}
            )
            await db.execute(
                text("""UPDATE style_learning_runs SET media_deleted_at = NOW(), updated_at = NOW(),
                            status = CASE WHEN status IN ('adding', 'failed') THEN 'cancelled' ELSE status END
                        WHERE id = :id"""),
                {"id": run_id},
            )
            await db.commit()
            expired += 1
        await db.execute(text("DELETE FROM style_learning_keys WHERE expires_at < NOW()"))
        await db.commit()
        return expired

    @staticmethod
    async def claim_email(db: AsyncSession, run_id: str) -> Optional[dict[str, Any]]:
        """The run and its owner, once per finished learning. None when it was claimed before or isn't over."""
        result = await db.execute(
            text("""UPDATE style_learning_runs r SET emailed_at = NOW() FROM users u
                    WHERE r.id = :id AND r.status IN ('ready', 'failed') AND r.emailed_at IS NULL
                      AND u.id = r.user_id AND u.suspended_at IS NULL AND u.notify_on_completion
                    RETURNING r.id, r.status, r.locale, r.error_code, u.email, u.name, u.first_name"""),
            {"id": run_id},
        )
        row = result.first()
        await db.commit()
        return dict(row._mapping) if row else None

    @staticmethod
    async def owner_suspended(db: AsyncSession, user_id: str) -> bool:
        result = await db.execute(text("SELECT suspended_at IS NOT NULL FROM users WHERE id = :id"), {"id": user_id})
        return bool(result.scalar_one_or_none())

    @staticmethod
    async def claim_run(db: AsyncSession, run_id: str) -> Optional[int]:
        """Take a learning run for this worker, unless another one is alive on it. Returns the attempt's number,
        which ``beat`` needs: a worker that was taken over finds out there and stops."""
        result = await db.execute(
            text(f"""UPDATE style_learning_runs SET attempts = attempts + 1, heartbeat_at = NOW(), updated_at = NOW()
                     WHERE id = :id AND status = 'learning'
                       AND (heartbeat_at IS NULL OR heartbeat_at < NOW() - INTERVAL '{STALE_AFTER_SECONDS} seconds')
                     RETURNING attempts"""),
            {"id": run_id},
        )
        attempt = result.scalar_one_or_none()
        await db.commit()
        return attempt

    @staticmethod
    async def beat(db: AsyncSession, run_id: str, attempt: int) -> bool:
        """Still working on it. False once the run was cancelled or taken over."""
        result = await db.execute(
            text("""UPDATE style_learning_runs SET heartbeat_at = NOW()
                    WHERE id = :id AND status = 'learning' AND attempts = :attempt"""),
            {"id": run_id, "attempt": attempt},
        )
        await db.commit()
        return result.rowcount == 1

    @staticmethod
    async def stalled_runs(db: AsyncSession) -> list[dict[str, Any]]:
        """Learning runs nobody works on: never picked up, or their worker went away."""
        result = await db.execute(text(f"""
            SELECT * FROM style_learning_runs WHERE status = 'learning'
              AND COALESCE(heartbeat_at, started_at) < NOW() - INTERVAL '{STALE_AFTER_SECONDS} seconds'
            ORDER BY started_at LIMIT 50"""))
        return [_row(row) for row in result]

    @staticmethod
    async def runs_started_since(
        db: AsyncSession, user_id: str, since: datetime, *, besides: Optional[str] = None,
    ) -> int:
        result = await db.execute(
            text("""SELECT COUNT(*) FROM style_learning_runs WHERE user_id = :user AND started_at >= :since
                    AND id IS DISTINCT FROM CAST(:besides AS VARCHAR)"""),
            {"user": user_id, "since": since, "besides": besides},
        )
        return int(result.scalar_one())

    # ------------------------------------------------------------------ clips

    @staticmethod
    async def add_clip(
        db: AsyncSession, run_id: str, *, clip_id: str, filename: str, added_by: str, sha256: str, reference: str,
        size_bytes: int, duration_seconds: float, width: int, height: int, poster: Optional[bytes],
    ) -> dict[str, Any]:
        """Add a clip to a run that still takes some. Raises ``RunFull`` or ``DuplicateClip``."""
        # The row lock makes the count and the start of the run wait for each other.
        locked = await db.execute(
            text("SELECT 1 FROM style_learning_runs WHERE id = :id AND status = 'adding' FOR UPDATE"), {"id": run_id}
        )
        if locked.first() is None:
            await db.rollback()
            raise RunFull("This run no longer takes clips.")
        taken = (await db.execute(
            text("SELECT COUNT(*), COALESCE(MAX(position), -1) + 1 FROM style_learning_clips WHERE run_id = :id"),
            {"id": run_id},
        )).one()
        if taken[0] >= MAX_CLIPS:
            await db.rollback()
            raise RunFull(f"A run takes up to {MAX_CLIPS} clips.")
        try:
            result = await db.execute(
                text(f"""INSERT INTO style_learning_clips (id, run_id, position, filename, added_by, sha256, reference,
                             size_bytes, duration_seconds, width, height, poster)
                         VALUES (:id, :run_id, :position, :filename, :added_by, :sha256, :reference,
                             :size_bytes, :duration_seconds, :width, :height, :poster)
                         RETURNING {_CLIP}"""),
                {"id": clip_id, "run_id": run_id, "position": taken[1], "filename": filename[:200],
                 "added_by": added_by, "sha256": sha256, "reference": reference, "size_bytes": size_bytes,
                 "duration_seconds": duration_seconds, "width": width, "height": height, "poster": poster},
            )
            clip = _row(result.one())
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise DuplicateClip("That clip is already here.") from None
        return clip

    @staticmethod
    async def has_clip(db: AsyncSession, run_id: str, sha256: str) -> bool:
        return (await db.execute(
            text("SELECT 1 FROM style_learning_clips WHERE run_id = :run AND sha256 = :sha"),
            {"run": run_id, "sha": sha256},
        )).first() is not None

    @staticmethod
    async def clips(db: AsyncSession, run_id: str) -> list[dict[str, Any]]:
        result = await db.execute(
            text(f"SELECT {_CLIP} FROM style_learning_clips WHERE run_id = :id ORDER BY position"), {"id": run_id}
        )
        return [_row(row) for row in result]

    @staticmethod
    async def get_clip(db: AsyncSession, run_id: str, clip_id: str) -> Optional[dict[str, Any]]:
        result = await db.execute(
            text(f"SELECT {_CLIP} FROM style_learning_clips WHERE run_id = :run AND id = :id"),
            {"run": run_id, "id": clip_id},
        )
        row = result.first()
        return _row(row) if row else None

    @staticmethod
    async def poster(db: AsyncSession, run_id: str, clip_id: str) -> Optional[bytes]:
        data = (await db.execute(
            text("SELECT poster FROM style_learning_clips WHERE run_id = :run AND id = :id"),
            {"run": run_id, "id": clip_id},
        )).scalar_one_or_none()
        return bytes(data) if data is not None else None

    @staticmethod
    async def update_clip(db: AsyncSession, clip_id: str, **changes: Any) -> None:
        sets, params = _assignments(changes, _CLIP_FIELDS)
        await db.execute(
            text(f"UPDATE style_learning_clips SET {', '.join(sets)} WHERE id = :id"), {**params, "id": clip_id}
        )
        await db.commit()

    @staticmethod
    async def remove_clip(db: AsyncSession, run_id: str, clip_id: str) -> Optional[str]:
        """Take a clip out while clips are still being added; its file is queued for deletion with the row.
        Returns its media reference."""
        # The same lock as start_run: a clip can't leave between the count and the start.
        await db.execute(text("SELECT 1 FROM style_learning_runs WHERE id = :id FOR UPDATE"), {"id": run_id})
        result = await db.execute(
            text("""DELETE FROM style_learning_clips c USING style_learning_runs r
                    WHERE c.id = :id AND c.run_id = :run AND r.id = c.run_id AND r.status = 'adding'
                    RETURNING c.reference"""),
            {"id": clip_id, "run": run_id},
        )
        reference = result.scalar_one_or_none()
        await db.commit()
        return reference

    # ------------------------------------------------------------------ styles

    @staticmethod
    async def finish_run(
        db: AsyncSession, run_id: str, attempt: int, styles: Sequence[Mapping[str, Any]],
    ) -> bool:
        """Store the styles found and make the run ready, in one step.

        Each style is ``{name, settings, limits, clip_ids}``, best first. False, with nothing written, when the
        run was cancelled or taken over meanwhile."""
        moved = await db.execute(
            text("""UPDATE style_learning_runs SET status = 'ready', finished_at = NOW(), updated_at = NOW()
                    WHERE id = :id AND status = 'learning' AND attempts = :attempt"""),
            {"id": run_id, "attempt": attempt},
        )
        if moved.rowcount != 1:
            await db.rollback()
            return False
        await db.execute(text("DELETE FROM learned_styles WHERE run_id = :id"), {"id": run_id})
        for position, style in enumerate(styles):
            style_id = str(uuid4())
            await db.execute(
                text("""INSERT INTO learned_styles (id, run_id, position, name, settings, limits)
                        VALUES (:id, :run, :position, :name, CAST(:settings AS JSONB), CAST(:limits AS JSONB))"""),
                {"id": style_id, "run": run_id, "position": position, "name": style["name"],
                 "settings": json.dumps(style["settings"]), "limits": json.dumps(list(style.get("limits") or []))},
            )
            await db.execute(
                text("""UPDATE style_learning_clips SET style_id = :style, group_index = :position
                        WHERE run_id = :run AND id = ANY(:clips)"""),
                {"style": style_id, "position": position, "run": run_id, "clips": list(style["clip_ids"])},
            )
        await db.execute(
            text("UPDATE style_learning_clips SET group_index = NULL WHERE run_id = :run AND style_id IS NULL"),
            {"run": run_id},
        )
        await db.commit()
        return True

    @staticmethod
    async def styles(db: AsyncSession, run_id: str) -> list[dict[str, Any]]:
        result = await db.execute(
            text("SELECT * FROM learned_styles WHERE run_id = :id ORDER BY position"), {"id": run_id}
        )
        return [_row(row) for row in result]

    @staticmethod
    async def update_style(
        db: AsyncSession, run_id: str, style_id: str, *, commit: bool = True, **changes: Any,
    ) -> Optional[dict[str, Any]]:
        sets, params = _assignments(changes, _STYLE_FIELDS)
        result = await db.execute(
            text(f"UPDATE learned_styles SET {', '.join(sets)} WHERE id = :id AND run_id = :run RETURNING *"),
            {**params, "id": style_id, "run": run_id},
        )
        row = result.first()
        if commit:
            await db.commit()
        return _row(row) if row else None

    @staticmethod
    async def edit_style(db: AsyncSession, run_id: str, style_id: str, **changes: Any) -> Optional[dict[str, Any]]:
        """Change a style of a ready run. None once the run was saved or discarded."""
        ready = await db.execute(
            text("SELECT 1 FROM style_learning_runs WHERE id = :id AND status = 'ready' FOR UPDATE"), {"id": run_id}
        )
        if ready.first() is None:
            await db.rollback()
            return None
        return await StyleLearningRepository.update_style(db, run_id, style_id, **changes)

    @staticmethod
    async def save_run(db: AsyncSession, run_id: str) -> Optional[list[dict[str, Any]]]:
        """Make a preset of every kept style, all or none. Saving again returns the same presets, and None means the
        run isn't ready. Raises ``NothingKept`` and ``BrandingLimitReached``."""
        row = (await db.execute(
            text("SELECT * FROM style_learning_runs WHERE id = :id AND status IN ('ready', 'saved') FOR UPDATE"),
            {"id": run_id},
        )).first()
        if row is None:
            await db.rollback()
            return None
        # Somebody who left the team since keeps what was learned from their clips, as their own presets.
        in_team = row.team_id and await TeamRepository.get_member_role(db, row.team_id, row.user_id)
        workspace = Workspace(row.user_id, row.team_id if in_team else None)
        styles = [style for style in await StyleLearningRepository.styles(db, run_id) if style["kept"]]
        if row.status == "ready":
            try:
                await StyleLearningRepository._make_presets(db, workspace, styles)
            except Exception:
                await db.rollback()
                raise
            await db.execute(
                text(f"""UPDATE style_learning_runs SET status = 'saved', updated_at = NOW(),
                             media_expires_at = NOW() + INTERVAL '{MEDIA_DAYS_AFTER_SAVE} days' WHERE id = :id"""),
                {"id": run_id},
            )
            await db.execute(text("DELETE FROM style_learning_keys WHERE run_id = :id"), {"id": run_id})
            styles = [style for style in await StyleLearningRepository.styles(db, run_id) if style["kept"]]
        await db.commit()
        saved = {preset["id"]: preset for preset in await BrandingRepository.list_presets(db, workspace)}
        return [saved[style["preset_id"]] for style in styles if style["preset_id"] in saved]

    @staticmethod
    async def _make_presets(db: AsyncSession, workspace: Workspace, styles: Sequence[Mapping[str, Any]]) -> None:
        if not styles:
            raise NothingKept("Keep at least one style to save.")
        existing = await BrandingRepository.list_presets(db, workspace)
        if len(existing) + len(styles) > MAX_PRESETS:
            raise BrandingLimitReached(f"You can keep up to {MAX_PRESETS} presets. Delete some first.")
        for style in styles:
            logo = style["logo"]
            # Whoever left the team since can't take its logo along.
            if logo and await BrandingRepository.logo_info(db, workspace, logo["id"]) is None:
                logo = None
            preset_id, number = None, 0
            while preset_id is None:
                number += 1
                # The unique index decides which names are taken, also by a preset saved at this moment.
                preset_id = (await db.execute(
                    text("""INSERT INTO clip_presets (id, user_id, team_id, name, settings, logo)
                            VALUES (:id, :user_id, :team_id, :name, CAST(:settings AS JSONB), CAST(:logo AS JSONB))
                            ON CONFLICT DO NOTHING RETURNING id"""),
                    {"id": str(uuid4()), **workspace.columns, "name": _numbered(style["name"], number),
                     "settings": json.dumps(style["settings"]), "logo": json.dumps(logo) if logo else None},
                )).scalar_one_or_none()
            await db.execute(
                text("UPDATE learned_styles SET preset_id = :preset WHERE id = :id"),
                {"preset": preset_id, "id": style["id"]},
            )

    # ------------------------------------------------------------------ agent keys

    @staticmethod
    async def add_key(db: AsyncSession, run_id: str, key_hash: str, *, hours: int, keep: int) -> datetime:
        """Store a key's hash and drop the oldest beyond ``keep``. Returns when it stops working."""
        expires = (await db.execute(
            text("""INSERT INTO style_learning_keys (key_hash, run_id, expires_at)
                    VALUES (:hash, :run, NOW() + make_interval(hours => :hours)) RETURNING expires_at"""),
            {"hash": key_hash, "run": run_id, "hours": hours},
        )).scalar_one()
        await db.execute(
            text("""DELETE FROM style_learning_keys WHERE run_id = :run AND key_hash NOT IN (
                        SELECT key_hash FROM style_learning_keys WHERE run_id = :run
                        ORDER BY created_at DESC, key_hash LIMIT :keep)"""),
            {"run": run_id, "keep": keep},
        )
        await db.commit()
        return expires

    @staticmethod
    async def run_for_key(db: AsyncSession, key_hash: str) -> Optional[dict[str, Any]]:
        """The run a live key belongs to. The caller still checks that the run takes clips and its owner may use it."""
        result = await db.execute(
            text("""UPDATE style_learning_keys k SET last_used_at = NOW() FROM style_learning_runs r
                    WHERE k.key_hash = :hash AND k.expires_at > NOW() AND r.id = k.run_id RETURNING r.*"""),
            {"hash": key_hash},
        )
        row = result.first()
        await db.commit()
        return _row(row) if row else None

    @staticmethod
    async def drop_keys(db: AsyncSession, run_id: str) -> None:
        await db.execute(text("DELETE FROM style_learning_keys WHERE run_id = :run"), {"run": run_id})
        await db.commit()

    # ------------------------------------------------------------------ what clients see

    @staticmethod
    async def run_view(db: AsyncSession, run: Mapping[str, Any]) -> dict[str, Any]:
        clips = await StyleLearningRepository.clips(db, run["id"])
        styles = await StyleLearningRepository.styles(db, run["id"])
        return {
            "id": run["id"], "status": run["status"], "agent_notes": run["agent_notes"],
            "agent_done": run["agent_done"], "error_code": run["error_code"],
            "started_at": _iso(run["started_at"]), "finished_at": _iso(run["finished_at"]),
            "clips": [clip_view(clip) for clip in clips], "styles": [style_view(style) for style in styles],
        }

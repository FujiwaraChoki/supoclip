"""Clip studio sessions and render jobs, kept in PostgreSQL.

These used to be JSON files in ``TEMP_DIR/editor/<key>/`` (``asset.json``,
``draft.json``, ``original.json``, ``job-*.json``, ``request-*.json`` and
``cancel-*`` markers) guarded by a file lock. The API and a worker on another
machine do not share that directory. The state is now rows; the directory is
a scratch cache of the session's media, and object storage holds the durable
copy of that media.

A session that only exists as files (written before this module) is imported
the first time it is opened, see ``ensure_session``.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import uuid

from sqlalchemy import text

from .editor_document import editor_dir

logger = logging.getLogger(__name__)

MAX_ACTIVE_JOBS = 3
# A running render writes its progress about once a second.
STALE_RENDER_SECONDS = 180
# A running preparation touches its row every PREPARE_HEARTBEAT_SECONDS.
PREPARE_HEARTBEAT_SECONDS = 20
STALE_PREPARE_SECONDS = 300
# Enqueue happens right after the row is written. A job that is still not in
# Redis after this long was lost, not slow.
LOST_JOB_GRACE_SECONDS = 60
ACTIVE = ("queued", "rendering")
INTERRUPTED_PREPARE = "Preparing this clip was interrupted. Retry."
INTERRUPTED_RENDER = "The export stopped before it finished. Your draft is safe; retry the export."
LOST_RENDER = "The rendering worker did not pick up this export. Your draft is safe; retry the export."


def document_hash(document: dict) -> str:
    """Match an undo to a saved render independently of JSONB key ordering."""
    return hashlib.sha256(json.dumps(document, sort_keys=True, allow_nan=False).encode()).hexdigest()


def editor_key(task_id: str, clip_id: str, filename: str) -> str:
    """Session id: also the scratch directory name and the object storage prefix."""
    return editor_dir("", task_id, clip_id, filename).name


def render_job_id(job_id: str) -> str:
    """Queue id of an export or combine job, so a lost job can be told from a waiting one."""
    return f"editor-job:{job_id}"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _present_session(row) -> dict:
    draft = _json(row["draft"])
    backup = _json(row.get("draft_backup")) if hasattr(row, "get") else None
    return {
        "asset": _json(row["asset"]),
        "draft": None if draft is None else {"revision": row["draft_revision"], "document": draft},
        "original": _json(row["original"]),
        "idle_seconds": float(row["idle_seconds"]),
        "backup": backup,
    }


def backup_summary(backup: dict | None) -> dict | None:
    """What the studio shows about a draft kept by a rebuild, without the document."""
    if not isinstance(backup, dict) or not isinstance(backup.get("document"), dict):
        return None
    return {key: backup.get(key) for key in ("revision", "duration", "savedAt")}


def present_job(row) -> dict:
    """The shape the studio polls: what ``job-<id>.json`` used to contain."""
    job = {"id": row["id"], "status": row["status"], "progress": int(row["progress"] or 0)}
    if row["error"]:
        job["error"] = row["error"]
    if row.get("save_revision") is not None:
        job["saveRevision"] = int(row["save_revision"])
    return {**job, **(_json(row["result"]) or {})}


class EditorStore:
    """Every statement opens its own short session, so a render never holds one."""

    def _session(self):
        from .database import get_session_maker

        return get_session_maker()()

    async def load(self, key: str) -> dict | None:
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT asset, draft, draft_revision, original, draft_backup,
                       EXTRACT(EPOCH FROM (NOW() - updated_at)) AS idle_seconds
                FROM editor_sessions WHERE id = :id
            """), {"id": key})).mappings().first()
        return _present_session(row) if row else None

    async def claim_prepare(self, key: str, task_id: str, clip_id: str, filename: str, job: str) -> str:
        """``claimed`` when the caller must enqueue; otherwise the current ``ready``/``preparing``."""
        asset = json.dumps({"status": "preparing", "job": job})
        async with self._session() as db:
            claimed = (await db.execute(text("""
                INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset)
                VALUES (:id, :task, :clip, :filename, CAST(:asset AS JSONB))
                ON CONFLICT (id) DO UPDATE SET asset = EXCLUDED.asset, updated_at = NOW()
                WHERE editor_sessions.asset->>'status' NOT IN ('ready', 'preparing')
                RETURNING id
            """), {"id": key, "task": task_id, "clip": clip_id, "filename": filename, "asset": asset})).first()
            await db.commit()
            if claimed:
                return "claimed"
            current = (await db.execute(
                text("SELECT asset->>'status' FROM editor_sessions WHERE id = :id"), {"id": key}
            )).scalar()
        return current or "preparing"

    async def begin_prepare(self, key: str, task_id: str, clip_id: str, filename: str) -> None:
        """A worker has the job. Also covers a job queued before this row existed."""
        async with self._session() as db:
            await db.execute(text("""
                INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset)
                VALUES (:id, :task, :clip, :filename, jsonb_build_object('status', 'preparing', 'started', true))
                ON CONFLICT (id) DO UPDATE
                SET asset = CASE WHEN editor_sessions.asset->>'status' = 'ready' THEN editor_sessions.asset
                                 ELSE jsonb_build_object('status', 'preparing', 'started', true)
                                      || jsonb_strip_nulls(jsonb_build_object('job', editor_sessions.asset->'job')) END,
                    updated_at = NOW()
            """), {"id": key, "task": task_id, "clip": clip_id, "filename": filename})
            await db.commit()

    async def touch_prepare(self, key: str) -> None:
        async with self._session() as db:
            await db.execute(text("""
                UPDATE editor_sessions SET updated_at = NOW()
                WHERE id = :id AND asset->>'status' = 'preparing'
            """), {"id": key})
            await db.commit()

    async def finish_prepare(self, key: str, task_id: str, clip_id: str, filename: str, asset: dict, document: dict) -> None:
        """Mark the media ready. An existing draft and its original are kept."""
        async with self._session() as db:
            await db.execute(text("""
                INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset, draft, original)
                VALUES (:id, :task, :clip, :filename, CAST(:asset AS JSONB), CAST(:document AS JSONB), CAST(:document AS JSONB))
                ON CONFLICT (id) DO UPDATE
                SET asset = CASE WHEN (editor_sessions.draft_backup->>'publishedRevision')::int > 0
                        THEN (EXCLUDED.asset - 'appliedHash') || jsonb_build_object(
                            'appliedRevision', editor_sessions.draft_backup->'publishedRevision')
                        ELSE EXCLUDED.asset END,
                    draft = COALESCE(editor_sessions.draft, EXCLUDED.draft),
                    original = COALESCE(editor_sessions.original, EXCLUDED.original),
                    updated_at = NOW()
            """), {"id": key, "task": task_id, "clip": clip_id, "filename": filename,
                   "asset": json.dumps(asset, allow_nan=False), "document": json.dumps(document, allow_nan=False)})
            await db.commit()

    async def fail_prepare(
        self,
        key: str,
        task_id: str,
        clip_id: str,
        filename: str,
        error: str,
        *,
        only_stale: bool = False,
        expected_job: str | None = None,
        min_idle_seconds: float | None = None,
    ) -> None:
        """Record a failed preparation. A ready session and any saved draft stay."""
        asset = json.dumps({"status": "failed", "error": error})
        clauses = ["editor_sessions.asset->>'status' = 'preparing'" if only_stale else "editor_sessions.asset->>'status' <> 'ready'"]
        params: dict = {"id": key, "task": task_id, "clip": clip_id, "filename": filename, "asset": asset}
        if only_stale and expected_job is not None:
            clauses.append("COALESCE(editor_sessions.asset->>'job', '') = :expected_job")
            params["expected_job"] = expected_job
        if only_stale and min_idle_seconds is not None:
            clauses.append("editor_sessions.updated_at < NOW() - make_interval(secs => :min_idle)")
            params["min_idle"] = float(min_idle_seconds)
        where_sql = " AND ".join(clauses)
        async with self._session() as db:
            await db.execute(text(f"""
                INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset)
                VALUES (:id, :task, :clip, :filename, CAST(:asset AS JSONB))
                ON CONFLICT (id) DO UPDATE SET asset = EXCLUDED.asset, updated_at = NOW()
                WHERE {where_sql}
            """), params)
            await db.commit()

    async def rebuild(self, key: str, revision: int, job: str) -> str:
        """Start preparing a ready or failed session again, from a fresh draft.

        The current draft moves to ``draft_backup`` (an earlier backup is kept
        when there is no draft to replace it). The revision is bumped, so a
        save from a tab that still shows the old media fails instead of
        writing old timings over the new source. Returns ``claimed`` when the
        caller must enqueue ``job``, ``conflict`` when ``revision`` is stale,
        ``busy`` while the session prepares or renders, ``missing`` otherwise.
        """
        async with self._session() as db:
            # Serialize with create_job so an export/combine can never slip in
            # between the active-job check and flipping the session to preparing.
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 113471))"), {"key": key})
            claimed = (await db.execute(text("""
                UPDATE editor_sessions
                SET draft_backup = CASE WHEN draft IS NULL THEN draft_backup ELSE jsonb_build_object(
                        'document', draft, 'revision', draft_revision,
                        'publishedRevision', asset->'appliedRevision',
                        'duration', asset->'duration', 'savedAt', to_jsonb(NOW())) END,
                    draft = NULL, original = NULL, draft_revision = draft_revision + 1,
                    asset = jsonb_build_object('status', 'preparing', 'job', CAST(:job AS TEXT)),
                    updated_at = NOW()
                WHERE id = :id AND draft_revision = :revision
                  AND asset->>'status' IN ('ready', 'failed')
                  AND NOT EXISTS (
                      SELECT 1 FROM editor_jobs
                      WHERE session_id = :id AND status IN ('queued', 'rendering'))
                RETURNING id
            """), {"id": key, "revision": revision, "job": job})).first()
            await db.commit()
            if claimed:
                return "claimed"
            row = (await db.execute(text("""
                SELECT asset->>'status' AS status, draft_revision,
                       EXISTS (SELECT 1 FROM editor_jobs
                               WHERE session_id = :id AND status IN ('queued', 'rendering')) AS active
                FROM editor_sessions WHERE id = :id
            """), {"id": key})).mappings().first()
        if row is None:
            return "missing"
        if row["status"] not in {"ready", "failed"} or row["active"]:
            return "busy"
        return "conflict"

    async def draft_backup(self, key: str) -> dict | None:
        async with self._session() as db:
            value = (await db.execute(
                text("SELECT draft_backup FROM editor_sessions WHERE id = :id"), {"id": key}
            )).scalar()
        return _json(value)

    async def save_draft(self, key: str, document: dict, revision: int) -> int | None:
        """Compare-and-swap on the revision. None means another save won."""
        async with self._session() as db:
            saved = (await db.execute(text("""
                UPDATE editor_sessions
                SET draft = CAST(:document AS JSONB), draft_revision = draft_revision + 1,
                    asset = asset || jsonb_build_object('draftHash', CAST(:digest AS TEXT)), updated_at = NOW()
                WHERE id = :id AND draft_revision = :revision AND asset->>'status' = 'ready'
                RETURNING draft_revision
            """), {"id": key, "revision": revision, "document": json.dumps(document, allow_nan=False),
                   "digest": document_hash(document)})).scalar()
            await db.commit()
        return saved

    async def delete(self, key: str) -> None:
        async with self._session() as db:
            await db.execute(text("DELETE FROM editor_sessions WHERE id = :id"), {"id": key})
            await db.commit()

    async def clone_session(
        self,
        old_key: str,
        new_key: str,
        task_id: str,
        clip_id: str,
        new_filename: str,
        *,
        applied_revision: int | None = None,
        applied_document: dict | None = None,
        previous_basis: str | None = None,
        source_ranges: list | None = None,
        source_offsets: list[float] | None = None,
    ) -> bool:
        """Carry a ready session forward when an editor render updates the clip's file."""
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT asset, draft, draft_revision, original, draft_backup
                FROM editor_sessions WHERE id = :id
            """), {"id": old_key})).mappings().first()
            if row is None:
                return False
            asset = dict(_json(row["asset"]) or {})
            if applied_revision is not None:
                asset["appliedRevision"] = int(applied_revision)
            if applied_document is not None:
                asset["appliedHash"] = document_hash(applied_document)
                asset["draftHash"] = document_hash(_json(row["draft"]))
            if previous_basis:
                prev = [b for b in (asset.get("previousBases") or []) if isinstance(b, str) and b != previous_basis]
                prev.append(previous_basis)
                asset["previousBases"] = prev[-5:]
            if source_ranges is not None and "sourceRanges" not in asset:
                asset["sourceRanges"] = source_ranges
            if source_offsets is not None and "sourceOffsets" not in asset:
                asset["sourceOffsets"] = source_offsets
            await db.execute(text("""
                INSERT INTO editor_sessions (
                    id, task_id, clip_id, filename, asset, draft, draft_revision, original, draft_backup
                )
                VALUES (
                    :id, :task, :clip, :filename, CAST(:asset AS JSONB), CAST(:draft AS JSONB),
                    :revision, CAST(:original AS JSONB), CAST(:backup AS JSONB)
                )
                ON CONFLICT (id) DO UPDATE
                SET asset = EXCLUDED.asset,
                    draft = EXCLUDED.draft,
                    draft_revision = EXCLUDED.draft_revision,
                    original = EXCLUDED.original,
                    draft_backup = EXCLUDED.draft_backup,
                    updated_at = NOW()
            """), {
                "id": new_key,
                "task": task_id,
                "clip": clip_id,
                "filename": new_filename,
                "asset": json.dumps(asset, allow_nan=False),
                "draft": json.dumps(_json(row["draft"]), allow_nan=False) if row["draft"] is not None else None,
                "revision": int(row["draft_revision"] or 0),
                "original": json.dumps(_json(row["original"]), allow_nan=False) if row["original"] is not None else None,
                "backup": json.dumps(_json(row["draft_backup"]), allow_nan=False) if row["draft_backup"] is not None else None,
            })
            await db.commit()
        return True

    async def migrate_jobs(self, old_key: str, new_key: str, *, db=None) -> int:
        """Move export/apply job rows from ``old_key`` to ``new_key`` so polling stays valid after filename updates."""
        query = text("UPDATE editor_jobs SET session_id = :new_key WHERE session_id = :old_key")
        params = {"old_key": old_key, "new_key": new_key}
        if db is not None:
            result = await db.execute(query, params)
            return int(result.rowcount or 0)
        async with self._session() as own_db:
            result = await own_db.execute(query, params)
            await own_db.commit()
            return int(result.rowcount or 0)

    async def unapplied_clip_ids(self, task_id: str, clip_filenames: dict[str, str]) -> set[str]:
        """Clip IDs whose active studio session has saved edits not yet applied to the clip video."""
        if not clip_filenames:
            return set()
        async with self._session() as db:
            rows = (await db.execute(text("""
                SELECT clip_id, filename
                FROM editor_sessions
                WHERE task_id = :task_id
                  AND asset->>'status' = 'ready'
                  AND draft IS NOT NULL
                  AND original IS NOT NULL
                  AND (asset->>'draftHash' = asset->>'appliedHash') IS NOT TRUE
                  AND (
                    (asset->>'appliedRevision' IS NOT NULL
                     AND (asset->>'appliedRevision')::int <> draft_revision)
                    OR (asset->>'appliedRevision' IS NULL
                        AND draft IS DISTINCT FROM original)
                  )
            """), {"task_id": task_id})).mappings().all()
        return {
            row["clip_id"]
            for row in rows
            if clip_filenames.get(row["clip_id"]) == row["filename"]
        }

    async def create_job(self, key: str, job_id: str, kind: str, request: dict, *, limit: int = MAX_ACTIVE_JOBS) -> bool:
        """False when the session is no longer ready or already has ``limit`` jobs queued or rendering."""
        async with self._session() as db:
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 113471))"), {"key": key})
            status = (await db.execute(text("""
                SELECT asset->>'status' FROM editor_sessions WHERE id = :key
            """), {"key": key})).scalar()
            if status != "ready":
                await db.rollback()
                return False
            active = (await db.execute(text("""
                SELECT COUNT(*) FROM editor_jobs WHERE session_id = :key AND status IN ('queued', 'rendering')
            """), {"key": key})).scalar()
            if active >= limit:
                await db.rollback()
                return False
            await db.execute(text("""
                INSERT INTO editor_jobs (id, session_id, kind, status, request)
                VALUES (:id, :key, :kind, 'queued', CAST(:request AS JSONB))
            """), {"id": job_id, "key": key, "kind": kind, "request": json.dumps(request, allow_nan=False)})
            await db.commit()
        return True

    async def request_restyle(self, key: str, clip: dict, job_id: str, style: dict) -> bool:
        """Reserve the next revision, without writing over a draft or an edit.

        A worker can prepare a clean preview from retained footage. A draft
        saved after this reservation will prevent publication at commit time.
        """
        params = {"key": key, "task": clip["task_id"], "clip": clip["id"], "file": clip["filename"],
                  "previous": clip["file_path"], "job": job_id}
        preparing = json.dumps({"status": "preparing", "job": render_job_id(job_id)})
        async with self._session() as db:
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 113471))"), params)
            current = (await db.execute(text("""
                SELECT id FROM generated_clips WHERE task_id = :task AND id = :clip
                    AND filename = :file AND file_path = :previous FOR UPDATE
            """), params)).first()
            if not current:
                return False
            await db.execute(text("""
                INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset)
                VALUES (:key, :task, :clip, :file, CAST(:asset AS JSONB))
                ON CONFLICT (id) DO NOTHING
            """), {**params, "asset": preparing})
            row = (await db.execute(text("""
                SELECT draft_revision, asset, draft_backup IS NOT NULL AS backed_up
                FROM editor_sessions WHERE id = :key FOR UPDATE
            """), params)).first()
            asset = _json(row.asset)
            applied = int(asset.get("appliedRevision") or 0)
            # Undoing back to the generated look increments the draft revision.
            # Treat it as clean only when the saved content matches exactly.
            matches_video = bool(asset.get("appliedHash")) and asset.get("draftHash") == asset["appliedHash"]
            if (row.backed_up or (row.draft_revision != applied and not matches_video)
                    or (applied and not asset.get("restyled"))
                    or (asset.get("status") == "preparing" and asset.get("job") != render_job_id(job_id))):
                return False
            if (await db.execute(text("""
                SELECT 1 FROM editor_jobs WHERE session_id = :key
                    AND status IN ('queued', 'rendering') LIMIT 1
            """), params)).first():
                return False
            if asset.get("status") != "ready":
                await db.execute(text("""
                    UPDATE editor_sessions SET asset = CAST(:asset AS JSONB), updated_at = NOW() WHERE id = :key
                """), {**params, "asset": preparing})
            request = {"restyle": style, "preset": "reels", "saveRevision": row.draft_revision + 1}
            await db.execute(text("""
                INSERT INTO editor_jobs (id, session_id, kind, status, request)
                VALUES (:job, :key, 'export', 'queued', CAST(:request AS JSONB))
            """), {**params, "request": json.dumps(request, allow_nan=False)})
            await db.commit()
        return True

    async def request_save(self, key: str, job_id: str, revision: int, document: dict) -> dict | None:
        """Queue one render for an explicit save. Retries join the same render.

        The request is a snapshot of a validated server draft. Autosave can
        keep advancing the draft while the worker applies that snapshot.
        """
        async with self._session() as db:
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 113471))"), {"key": key})
            session = (await db.execute(text("""
                SELECT draft_revision, asset->>'appliedRevision' AS applied, asset->>'mediaVersion' AS media,
                       asset->>'draftHash' = asset->>'appliedHash' AS matches
                FROM editor_sessions WHERE id = :key AND asset->>'status' = 'ready' FOR UPDATE
            """), {"key": key})).first()
            if session is None or session.draft_revision != revision:
                return {"status": "conflict"}
            active = (await db.execute(text("""
                SELECT id, status, progress, error, result, request->>'saveRevision' AS save_revision,
                       request ? 'restyle' AS restyle
                FROM editor_jobs WHERE session_id = :key AND status IN ('queued', 'rendering')
            """), {"key": key})).mappings().all()
            for job in active:
                if job["save_revision"] is not None:
                    if not job["restyle"] and int(job["save_revision"]) == revision:
                        return present_job(job)
                    return {"status": "busy"}
            if int(session.applied or 0) == revision or session.matches:
                return {"status": "completed", "progress": 100, "saveRevision": int(session.applied or 0)}
            if len(active) >= MAX_ACTIVE_JOBS:
                return {"status": "busy"}
            request = {"document": document, "preset": "reels", "saveRevision": revision,
                       "mediaVersion": session.media}
            await db.execute(text("""
                INSERT INTO editor_jobs (id, session_id, kind, status, request)
                VALUES (:id, :key, 'export', 'queued', CAST(:request AS JSONB))
            """), {"id": job_id, "key": key, "request": json.dumps(request, allow_nan=False)})
            await db.commit()
        return None

    async def saved_versions(self, key: str, revision: int | None = None) -> list[dict]:
        """Use successful save snapshots, never draft autosaves or separate exports.

        Rebuilding the editing copy changes its clock. Exclude earlier snapshots
        even if the new source happens to have the same duration.
        """
        async with self._session() as db:
            rows = (await db.execute(text("""
                SELECT (j.request->>'saveRevision')::integer AS revision, j.updated_at,
                       j.request->'document'->>'hookTitle' AS title,
                       j.request->'summary' AS summary,
                       s.asset->>'mediaVersion' AS media,
                       (s.asset->>'appliedRevision')::integer AS applied,
                       CASE WHEN CAST(:revision AS integer) IS NOT NULL
                           THEN j.request->'document' END AS document
                FROM editor_jobs j JOIN editor_sessions s ON j.session_id = s.id
                WHERE j.session_id = :key AND s.asset->>'status' = 'ready'
                  AND j.status = 'completed' AND j.request ? 'saveRevision'
                  AND (j.request->>'saveRevision')::integer > COALESCE((s.draft_backup->>'revision')::integer, -1)
                  AND (NOT (j.request ? 'mediaVersion')
                       OR j.request->>'mediaVersion' IS NOT DISTINCT FROM s.asset->>'mediaVersion')
                  AND (CAST(:revision AS integer) IS NULL OR (j.request->>'saveRevision')::integer = :revision)
                ORDER BY j.updated_at DESC, j.id LIMIT 50
            """), {"key": key, "revision": revision})).mappings().all()
        return [{
            "revision": row["revision"], "savedAt": row["updated_at"].isoformat(),
            "current": row["applied"] == row["revision"], "title": row["title"] or "",
            **({"summary": _json(row["summary"])} if row["summary"] and revision is None else {}),
            **({"document": _json(row["document"]), "mediaVersion": row["media"]} if revision is not None else {}),
        } for row in rows]

    async def job(self, key: str, job_id: str) -> dict | None:
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT id, status, progress, error, result, request->>'saveRevision' AS save_revision FROM editor_jobs
                WHERE id = :id AND session_id = :key
            """), {"id": job_id, "key": key})).mappings().first()
        return present_job(row) if row else None

    async def job_with_request(self, key: str, job_id: str) -> dict | None:
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT id, kind, status, progress, error, result, request FROM editor_jobs
                WHERE id = :id AND session_id = :key
            """), {"id": job_id, "key": key})).mappings().first()
        if not row:
            return None
        return {**present_job(row), "kind": row["kind"], "request": _json(row["request"]) or {}}

    async def job_with_request_for_clip(self, task_id: str, clip_id: str, job_id: str) -> dict | None:
        """Look up a job across sessions belonging to ``(task_id, clip_id)`` (survives filename migration)."""
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT j.id, j.session_id, j.kind, j.status, j.progress, j.error, j.result, j.request
                FROM editor_jobs j
                JOIN editor_sessions s ON s.id = j.session_id
                WHERE j.id = :id AND s.task_id = :task_id AND s.clip_id = :clip_id
            """), {"id": job_id, "task_id": task_id, "clip_id": clip_id})).mappings().first()
        if not row:
            return None
        return {
            **present_job(row),
            "session_id": row["session_id"],
            "kind": row["kind"],
            "request": _json(row["request"]) or {},
        }

    async def job_session(self, job_id: str) -> dict | None:
        """Return the current session id and filename owning ``job_id``."""
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT j.session_id, s.filename
                FROM editor_jobs j
                JOIN editor_sessions s ON s.id = j.session_id
                WHERE j.id = :id
            """), {"id": job_id})).mappings().first()
        return {"session_id": row["session_id"], "filename": row["filename"]} if row else None

    async def update_job_result(self, key: str, job_id: str, result: dict) -> bool:
        async with self._session() as db:
            updated = (await db.execute(text("""
                UPDATE editor_jobs SET result = CAST(:result AS JSONB), updated_at = NOW()
                WHERE id = :id AND session_id = :key AND status = 'completed' RETURNING id
            """), {"id": job_id, "key": key, "result": json.dumps(result, allow_nan=False)})).first()
            await db.commit()
        return updated is not None

    async def create_moment(self, task_id: str, job_id: str, start: float, end: float) -> bool:
        async with self._session() as db:
            row = (await db.execute(text("""
                INSERT INTO editor_jobs (id, kind, moment_task_id, status, request)
                VALUES (:id, 'moment', :task, 'queued', CAST(:request AS JSONB))
                ON CONFLICT DO NOTHING RETURNING id
            """), {"id": job_id, "task": task_id, "request": json.dumps({
                "task": task_id, "start": start, "end": end,
            })})).first()
            await db.commit()
        return row is not None

    async def moment(self, task_id: str, job_id: str | None = None) -> dict | None:
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT id, status, progress, error, result, request,
                       EXTRACT(EPOCH FROM (NOW() - updated_at)) AS idle_seconds
                FROM editor_jobs WHERE moment_task_id = :task AND
                  CASE WHEN CAST(:id AS varchar) IS NULL THEN status IN ('queued', 'rendering')
                       ELSE id = CAST(:id AS varchar) END
            """), {"task": task_id, "id": job_id})).mappings().first()
        if not row:
            return None
        out = present_job(row)
        if row["status"] in ACTIVE and await lost_editor_job(row):
            if await self.fail_job(row["id"], "Clip creation was interrupted.", expected=row["status"]):
                out.update(status="failed", error="Clip creation was interrupted.")
        spec = _json(row["request"])
        return {**out, "start": spec["start"], "end": spec["end"]}

    async def jobs(self, key: str, limit: int = 20) -> list[dict]:
        async with self._session() as db:
            rows = (await db.execute(text("""
                SELECT id, status, progress, error, result, request->>'saveRevision' AS save_revision FROM editor_jobs
                WHERE id IN (
                    (SELECT id FROM editor_jobs WHERE session_id = :key AND kind <> 'apply' AND NOT (request ? 'saveRevision')
                     ORDER BY created_at DESC, id LIMIT :limit)
                    UNION ALL
                    (SELECT id FROM editor_jobs WHERE session_id = :key AND request ? 'saveRevision'
                     ORDER BY created_at DESC, id LIMIT 1)
                ) ORDER BY created_at DESC, id
            """), {"key": key, "limit": limit})).mappings().all()
        return [present_job(row) for row in rows]

    async def stale_saves(self) -> list[dict]:
        async with self._session() as db:
            rows = (await db.execute(text("""
                SELECT id, status, EXTRACT(EPOCH FROM (NOW() - updated_at)) AS idle_seconds
                FROM editor_jobs
                WHERE status IN ('queued', 'rendering') AND request ? 'saveRevision'
                  AND updated_at < NOW() - make_interval(secs => CASE WHEN status = 'queued'
                      THEN CAST(:grace AS int) ELSE CAST(:stale AS int) END)
                ORDER BY updated_at LIMIT 200
            """), {"grace": LOST_JOB_GRACE_SECONDS, "stale": STALE_RENDER_SECONDS})).mappings()
            return [dict(row) for row in rows]

    async def active_jobs(self, key: str) -> list[dict]:
        async with self._session() as db:
            rows = (await db.execute(text("""
                SELECT id, status,
                       EXTRACT(EPOCH FROM (NOW() - updated_at)) AS idle_seconds
                FROM editor_jobs WHERE session_id = :key AND status IN ('queued', 'rendering')
            """), {"key": key})).mappings().all()
        return [{"id": r["id"], "status": r["status"], "idle_seconds": float(r["idle_seconds"])} for r in rows]

    async def fail_job(
        self,
        job_id: str,
        error: str,
        *,
        expected: str,
        min_idle_seconds: float | None = None,
    ) -> bool:
        """Fail a job that is still ``expected`` (``queued`` or ``rendering``)."""
        clauses = ["id = :id", "status = :expected"]
        params: dict = {"id": job_id, "error": error, "expected": expected}
        if min_idle_seconds is not None:
            clauses.append("updated_at < NOW() - make_interval(secs => :min_idle)")
            params["min_idle"] = float(min_idle_seconds)
        async with self._session() as db:
            failed = (await db.execute(text(f"""
                UPDATE editor_jobs SET status = 'failed', progress = 0, error = :error, updated_at = NOW()
                WHERE {' AND '.join(clauses)} RETURNING id, session_id, request ? 'restyle' AS restyle
            """), params)).first()
            if failed and failed.restyle:
                # A lost Restyle may still own an unopened clip's preparation.
                await db.execute(text("""
                    UPDATE editor_sessions SET asset = CAST(:asset AS jsonb), updated_at = NOW()
                    WHERE id = :key AND asset->>'status' = 'preparing' AND asset->>'job' = :job
                """), {"asset": json.dumps({"status": "failed", "error": error}),
                       "key": failed.session_id, "job": render_job_id(job_id)})
            await db.commit()
        return failed is not None

    async def cancel_job(self, key: str, job_id: str) -> str | None:
        """Status to report after the request, or None for an unknown job."""
        async with self._session() as db:
            row = (await db.execute(text("""
                SELECT status FROM editor_jobs WHERE id = :id AND session_id = :key FOR UPDATE
            """), {"id": job_id, "key": key})).first()
            if row is None:
                await db.rollback()
                return None
            status = row.status
            if status == "queued":
                # The worker's claim skips a job that is no longer queued.
                await db.execute(text("""
                    UPDATE editor_jobs SET status = 'cancelled', progress = 0, cancel_requested = TRUE, updated_at = NOW()
                    WHERE id = :id
                """), {"id": job_id})
                status = "cancelled"
            elif status == "rendering":
                await db.execute(text("UPDATE editor_jobs SET cancel_requested = TRUE WHERE id = :id"), {"id": job_id})
                status = "cancelling"
            await db.commit()
        return status

    async def start_job(self, job_id: str) -> dict | None:
        """Claim a queued job for this worker. None when there is nothing to run.

        A job another worker stopped heartbeating can be taken over, so a
        retry after a crash renders once and two live workers never do. The
        returned ``claim`` is this run's proof of ownership: a worker that was
        only slow, and lost the job, can no longer report on it.
        """
        claim = uuid.uuid4().hex
        async with self._session() as db:
            row = (await db.execute(text("""
                UPDATE editor_jobs SET status = 'rendering', progress = 0, claim = :claim, updated_at = NOW()
                WHERE id = :id AND NOT cancel_requested
                  AND (status = 'queued'
                       OR (status = 'rendering' AND updated_at < NOW() - make_interval(secs => :stale)))
                RETURNING id, session_id, kind, request
            """), {"id": job_id, "claim": claim, "stale": STALE_RENDER_SECONDS})).mappings().first()
            await db.commit()
        if row is None:
            return None
        return {"id": row["id"], "session_id": row["session_id"], "kind": row["kind"],
                "request": _json(row["request"]), "claim": claim}

    async def requeue_job(self, job_id: str, claim: str) -> None:
        """Give a job this worker could not finish back to the queue's retry."""
        async with self._session() as db:
            await db.execute(text("""
                UPDATE editor_jobs SET status = 'queued', progress = 0, claim = NULL, updated_at = NOW()
                WHERE id = :id AND status = 'rendering' AND claim = :claim
            """), {"id": job_id, "claim": claim})
            await db.commit()

    async def job_exists(self, job_id: str) -> bool:
        async with self._session() as db:
            return bool((await db.execute(
                text("SELECT 1 FROM editor_jobs WHERE id = :id"), {"id": job_id}
            )).first())

    async def beat_job(self, job_id: str, claim: str, progress: int) -> bool:
        """Record progress. False tells the render to stop: cancelled, or no longer this worker's."""
        async with self._session() as db:
            row = (await db.execute(text("""
                UPDATE editor_jobs SET progress = GREATEST(progress, :progress), updated_at = NOW()
                WHERE id = :id AND status = 'rendering' AND claim = :claim RETURNING cancel_requested
            """), {"id": job_id, "claim": claim, "progress": max(0, min(99, int(progress)))})).first()
            await db.commit()
        return row is not None and not row.cancel_requested

    async def finish_job(self, job_id: str, claim: str, status: str, *, error: str | None = None, result: dict | None = None) -> bool:
        """Close this worker's job. False when it was closed or taken over by someone else."""
        async with self._session() as db:
            closed = (await db.execute(text("""
                UPDATE editor_jobs
                SET status = :status, progress = :progress, error = :error,
                    result = CAST(:result AS JSONB), updated_at = NOW()
                WHERE id = :id AND status = 'rendering' AND claim = :claim RETURNING id
            """), {"id": job_id, "claim": claim, "status": status, "progress": 100 if status == "completed" else 0,
                   "error": error, "result": json.dumps(result or {})})).first()
            await db.commit()
        return closed is not None

    async def import_legacy(self, key: str, task_id: str, clip_id: str, filename: str, legacy: dict) -> None:
        """Copy a file-based session into the tables. A row that already exists wins."""
        draft = legacy.get("draft") or {}
        async with self._session() as db:
            created = (await db.execute(text("""
                INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset, draft, draft_revision, original)
                VALUES (:id, :task, :clip, :filename, CAST(:asset AS JSONB),
                        CAST(:draft AS JSONB), :revision, CAST(:original AS JSONB))
                ON CONFLICT (id) DO NOTHING RETURNING id
            """), {
                "id": key, "task": task_id, "clip": clip_id, "filename": filename,
                "asset": json.dumps(legacy["asset"]),
                "draft": json.dumps(draft["document"]) if draft.get("document") is not None else None,
                "revision": int(draft.get("revision") or 0),
                "original": json.dumps(legacy["original"]) if legacy.get("original") is not None else None,
            })).first()
            if created:
                for job in legacy.get("jobs", []):
                    await db.execute(text("""
                        INSERT INTO editor_jobs (id, session_id, kind, status, progress, error, result, request, created_at)
                        VALUES (:id, :key, :kind, :status, :progress, :error, CAST(:result AS JSONB),
                                CAST(:request AS JSONB), to_timestamp(:created))
                        ON CONFLICT (id) DO NOTHING
                    """), {
                        "id": job["id"], "key": key, "kind": job["kind"], "status": job["status"],
                        "progress": job["progress"], "error": job.get("error"),
                        "result": json.dumps(job.get("result") or {}),
                        "request": json.dumps(job.get("request") or {}), "created": job["created"],
                    })
            await db.commit()


_store: EditorStore | None = None


def get_store() -> EditorStore:
    global _store
    if _store is None:
        _store = EditorStore()
    return _store


def set_store(store) -> None:
    """Tests replace the store; None restores the PostgreSQL one."""
    global _store
    _store = store


def read_legacy_state(directory: Path) -> dict | None:
    """A session as the file-based editor left it in ``directory``, if any."""
    asset_path = directory / "asset.json"
    try:
        asset = json.loads(asset_path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(asset, dict) or asset.get("status") not in {"ready", "failed", "preparing"}:
        return None
    legacy = {"asset": asset, "draft": None, "original": None, "jobs": []}
    if asset["status"] == "preparing":
        # Whatever was preparing it wrote to that file, not to this table.
        legacy["asset"] = {"status": "failed", "error": INTERRUPTED_PREPARE}
    if asset["status"] == "ready":
        try:
            legacy["draft"] = json.loads((directory / "draft.json").read_text())
            legacy["original"] = json.loads((directory / "original.json").read_text())
        except (OSError, ValueError):
            return None
    for path in directory.glob("job-*.json"):
        job_id = path.stem[4:]
        if len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            continue
        try:
            job = json.loads(path.read_text())
            created = path.stat().st_mtime
        except (OSError, ValueError):
            continue
        request = {}
        try:
            request = json.loads((directory / f"request-{job_id}.json").read_text())
        except (OSError, ValueError):
            pass
        status = job.get("status")
        if status not in {"queued", "rendering", "completed", "cancelled", "failed"}:
            continue
        legacy["jobs"].append({
            "id": job_id,
            "kind": "combine" if "inputs" in request else "export",
            "status": status,
            "progress": max(0, min(100, int(job.get("progress") or 0))),
            "error": job.get("error"),
            "result": {"clip_id": job["clip_id"]} if job.get("clip_id") else {},
            "request": request,
            "created": created,
        })
    return legacy


async def ensure_session(key: str, directory: Path, *, task_id: str, clip_id: str, filename: str, s3_backed: bool = False) -> dict | None:
    """The stored session, importing a file-based one on first use."""
    store = get_store()
    session = await store.load(key)
    if session is not None:
        return session
    from .media_storage import MediaStorage, STORAGE_ERRORS
    from .utils.async_helpers import run_in_thread

    def legacy():
        try:
            MediaStorage().restore_legacy_editor_state(directory, s3_backed=s3_backed)
        except STORAGE_ERRORS:
            # Files already on this disk are still worth importing.
            logger.warning("Could not check object storage for an earlier editor session")
        return read_legacy_state(directory)

    found = await run_in_thread(legacy)
    if found is None:
        return None
    await store.import_legacy(key, task_id, clip_id, filename, found)
    return await store.load(key)


async def _jobs_in_queue(job_ids: list[str]) -> dict[str, bool] | None:
    """Whether each queue job still exists in Redis. None when Redis cannot say."""
    if not job_ids:
        return {}
    try:
        from arq.constants import in_progress_key_prefix, job_key_prefix
        from .workers.job_queue import JobQueue

        pool = await JobQueue.get_pool()
        pipe = pool.pipeline()
        for job_id in job_ids:
            pipe.exists(job_key_prefix + job_id, in_progress_key_prefix + job_id)
        found = await pipe.execute()
    except Exception:
        logger.warning("Could not check queued editor jobs", exc_info=True)
        return None
    return {job_id: bool(count) for job_id, count in zip(job_ids, found)}


async def read_state(key: str, session: dict | None, *, task_id: str, clip_id: str, filename: str) -> dict:
    """What the studio shows for a session. Resolves a preparation whose worker is gone."""
    if session is None:
        return {"status": "unprepared"}
    state = dict(session["asset"])
    job = state.pop("job", None)
    started = state.pop("started", False)
    if state.get("status") == "preparing":
        idle = session["idle_seconds"]
        lost = False
        min_idle = None
        if started:
            lost = idle > STALE_PREPARE_SECONDS
            min_idle = STALE_PREPARE_SECONDS
        elif job and idle > LOST_JOB_GRACE_SECONDS:
            lost = (await _jobs_in_queue([job]) or {}).get(job) is False
            min_idle = LOST_JOB_GRACE_SECONDS
        if lost:
            await get_store().fail_prepare(
                key,
                task_id,
                clip_id,
                filename,
                INTERRUPTED_PREPARE,
                only_stale=True,
                expected_job=job,
                min_idle_seconds=min_idle,
            )
            result = {"status": "failed", "error": INTERRUPTED_PREPARE}
            backup = backup_summary(session.get("backup"))
            if backup:
                result["draftBackup"] = backup
            return result
    if state.get("status") == "ready":
        state["draft"] = session["draft"]
        state["original"] = session["original"]
    backup = backup_summary(session.get("backup"))
    if backup:
        state["draftBackup"] = backup
    return state


async def lost_editor_job(row) -> bool:
    if row["status"] == "rendering":
        return row["idle_seconds"] > STALE_RENDER_SECONDS
    if row["status"] == "queued" and row["idle_seconds"] > LOST_JOB_GRACE_SECONDS:
        key = render_job_id(row["id"])
        return (await _jobs_in_queue([key]) or {}).get(key) is False
    return False


async def reap_jobs(key: str) -> None:
    """Fail renders whose worker stopped, and queued jobs that are no longer in the queue."""
    store = get_store()
    await _reap_active(store, await store.active_jobs(key))


async def reap_background_saves(ctx) -> None:
    """Recover lost saves even if nobody opens Studio again."""
    store = get_store()
    await _reap_active(store, await store.stale_saves())


async def _reap_active(store: EditorStore, active: list[dict]) -> None:
    for job in active:
        if job["status"] == "rendering" and job["idle_seconds"] > STALE_RENDER_SECONDS:
            await store.fail_job(
                job["id"],
                INTERRUPTED_RENDER,
                expected="rendering",
                min_idle_seconds=STALE_RENDER_SECONDS,
            )
    waiting = [job["id"] for job in active if job["status"] == "queued" and job["idle_seconds"] > LOST_JOB_GRACE_SECONDS]
    alive = await _jobs_in_queue([render_job_id(job_id) for job_id in waiting])
    if alive is None:
        return
    for job_id in waiting:
        if not alive[render_job_id(job_id)]:
            await store.fail_job(
                job_id,
                LOST_RENDER,
                expected="queued",
                min_idle_seconds=LOST_JOB_GRACE_SECONDS,
            )


def new_job_id() -> str:
    return uuid.uuid4().hex


@dataclass
class OpenSession:
    """One clip's editing session as a request sees it."""

    key: str
    directory: Path
    task_id: str
    clip_id: str
    filename: str
    stored: dict | None

    async def state(self) -> dict:
        return await read_state(
            self.key, self.stored, task_id=self.task_id, clip_id=self.clip_id, filename=self.filename
        )


async def open_session(temp_dir: str, task_id: str, clip: dict) -> OpenSession:
    key = editor_key(task_id, clip["id"], clip["filename"])
    directory = editor_dir(temp_dir, task_id, clip["id"], clip["filename"])
    stored = await ensure_session(
        key,
        directory,
        task_id=task_id,
        clip_id=clip["id"],
        filename=clip["filename"],
        s3_backed=str(clip.get("file_path") or "").startswith("s3://"),
    )
    return OpenSession(key, directory, task_id, clip["id"], clip["filename"], stored)

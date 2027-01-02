"""In-memory stand-in for ``src.editor_state.EditorStore``.

Unit tests of the studio run without PostgreSQL. This keeps the same
contract as the real store; ``tests/integration/test_editor_state.py`` checks
the real one against a database.
"""

from __future__ import annotations

import copy
import time
import uuid

from src.editor_state import MAX_ACTIVE_JOBS, STALE_RENDER_SECONDS, editor_key, present_job, read_state


class MemoryEditorStore:
    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.jobs_by_id: dict[str, dict] = {}

    def _touch(self, key):
        self.sessions[key]["updated"] = time.time()

    async def load(self, key):
        row = self.sessions.get(key)
        if row is None:
            return None
        draft = row["draft"]
        return copy.deepcopy({
            "asset": row["asset"],
            "draft": None if draft is None else {"revision": row["revision"], "document": draft},
            "original": row["original"],
            "idle_seconds": time.time() - row["updated"],
            "backup": row.get("backup"),
        })

    def _upsert(self, key, task_id, clip_id, filename):
        return self.sessions.setdefault(key, {
            "task_id": task_id, "clip_id": clip_id, "filename": filename,
            "asset": None, "draft": None, "revision": 0, "original": None, "updated": time.time(),
        })

    async def claim_prepare(self, key, task_id, clip_id, filename, job):
        row = self.sessions.get(key)
        if row and row["asset"]["status"] in {"ready", "preparing"}:
            return row["asset"]["status"]
        self._upsert(key, task_id, clip_id, filename)["asset"] = {"status": "preparing", "job": job}
        self._touch(key)
        return "claimed"

    async def begin_prepare(self, key, task_id, clip_id, filename):
        row = self._upsert(key, task_id, clip_id, filename)
        if not row["asset"] or row["asset"]["status"] != "ready":
            job = (row["asset"] or {}).get("job")
            row["asset"] = {"status": "preparing", "started": True, **({"job": job} if job else {})}
        self._touch(key)

    async def touch_prepare(self, key):
        if key in self.sessions and self.sessions[key]["asset"]["status"] == "preparing":
            self._touch(key)

    async def finish_prepare(self, key, task_id, clip_id, filename, asset, document):
        row = self._upsert(key, task_id, clip_id, filename)
        row["asset"] = copy.deepcopy(asset)
        if row["draft"] is None:
            row["draft"] = copy.deepcopy(document)
        if row["original"] is None:
            row["original"] = copy.deepcopy(document)
        self._touch(key)

    async def fail_prepare(self, key, task_id, clip_id, filename, error, *, only_stale=False, expected_job=None, min_idle_seconds=None):
        row = self.sessions.get(key)
        if row and row["asset"]:
            status = row["asset"]["status"]
            if status == "ready" or (only_stale and status != "preparing"):
                return
            if only_stale and expected_job is not None and (row["asset"].get("job") or "") != expected_job:
                return
            if only_stale and min_idle_seconds is not None and (time.time() - row["updated"]) <= min_idle_seconds:
                return
        self._upsert(key, task_id, clip_id, filename)["asset"] = {"status": "failed", "error": error}
        self._touch(key)

    async def rebuild(self, key, revision, job):
        row = self.sessions.get(key)
        if row is None:
            return "missing"
        active = any(
            j["session_id"] == key and j["status"] in {"queued", "rendering"} for j in self.jobs_by_id.values()
        )
        if row["asset"]["status"] not in {"ready", "failed"} or active:
            return "busy"
        if row["revision"] != revision:
            return "conflict"
        if row["draft"] is not None:
            row["backup"] = {
                "document": copy.deepcopy(row["draft"]), "revision": row["revision"],
                "duration": row["asset"].get("duration"), "savedAt": "2026-11-12T12:00:00+00:00",
            }
        row.update(draft=None, original=None, revision=row["revision"] + 1,
                   asset={"status": "preparing", "job": job})
        self._touch(key)
        return "claimed"

    async def draft_backup(self, key):
        row = self.sessions.get(key)
        return copy.deepcopy(row.get("backup")) if row else None

    async def save_draft(self, key, document, revision):
        row = self.sessions.get(key)
        if not row or row["revision"] != revision or row["asset"]["status"] != "ready":
            return None
        row["draft"] = copy.deepcopy(document)
        row["revision"] += 1
        self._touch(key)
        return row["revision"]

    async def delete(self, key):
        self.sessions.pop(key, None)
        for job_id in [j for j, job in self.jobs_by_id.items() if job["session_id"] == key]:
            del self.jobs_by_id[job_id]

    async def clone_session(
        self,
        old_key,
        new_key,
        task_id,
        clip_id,
        new_filename,
        *,
        applied_revision=None,
        previous_basis=None,
        source_ranges=None,
        source_offsets=None,
    ):
        row = self.sessions.get(old_key)
        if row is None:
            return False
        cloned = copy.deepcopy(row)
        cloned["task_id"] = task_id
        cloned["clip_id"] = clip_id
        cloned["filename"] = new_filename
        if applied_revision is not None:
            cloned["asset"]["appliedRevision"] = int(applied_revision)
        if previous_basis:
            prev = [b for b in (cloned["asset"].get("previousBases") or []) if isinstance(b, str) and b != previous_basis]
            prev.append(previous_basis)
            cloned["asset"]["previousBases"] = prev[-5:]
        if source_ranges is not None and "sourceRanges" not in cloned["asset"]:
            cloned["asset"]["sourceRanges"] = copy.deepcopy(source_ranges)
        if source_offsets is not None and "sourceOffsets" not in cloned["asset"]:
            cloned["asset"]["sourceOffsets"] = copy.deepcopy(source_offsets)
        cloned["updated"] = time.time()
        self.sessions[new_key] = cloned
        return True

    async def migrate_jobs(self, old_key, new_key, *, db=None):
        count = 0
        for job in self.jobs_by_id.values():
            if job["session_id"] == old_key:
                job["session_id"] = new_key
                count += 1
        return count

    async def unapplied_clip_ids(self, task_id, clip_filenames):
        unapplied = set()
        for row in self.sessions.values():
            if row["task_id"] != task_id or (row["asset"] or {}).get("status") != "ready":
                continue
            cid = row["clip_id"]
            if clip_filenames.get(cid) != row["filename"]:
                continue
            if row["draft"] is None or row["original"] is None:
                continue
            applied_rev = (row["asset"] or {}).get("appliedRevision")
            if applied_rev is not None:
                if int(applied_rev) != int(row["revision"] or 0):
                    unapplied.add(cid)
            elif row["draft"] != row["original"]:
                unapplied.add(cid)
        return unapplied

    async def create_job(self, key, job_id, kind, request, *, limit=MAX_ACTIVE_JOBS):
        row = self.sessions.get(key)
        if row is not None and (row["asset"] or {}).get("status") != "ready":
            return False
        active = [j for j in self.jobs_by_id.values() if j["session_id"] == key and j["status"] in {"queued", "rendering"}]
        if len(active) >= limit:
            return False
        now = time.time()
        self.jobs_by_id[job_id] = {
            "id": job_id, "session_id": key, "kind": kind, "status": "queued", "progress": 0,
            "error": None, "result": {}, "request": copy.deepcopy(request),
            "cancel_requested": False, "created": now, "updated": now,
        }
        return True

    async def create_apply_job(self, key, job_id, source_job_id, *, limit=MAX_ACTIVE_JOBS):
        row = self.sessions.get(key)
        if row is not None and (row["asset"] or {}).get("status") != "ready":
            return None
        for job in self.jobs_by_id.values():
            if (job["session_id"] == key and job["kind"] == "apply" and job["status"] in {"queued", "rendering"}
                    and job["request"].get("source_job_id") == source_job_id):
                return present_job(job), False
        if not await self.create_job(key, job_id, "apply", {"source_job_id": source_job_id}, limit=limit):
            return None
        return present_job(self.jobs_by_id[job_id]), True

    async def job(self, key, job_id):
        job = self.jobs_by_id.get(job_id)
        return present_job(job) if job and job["session_id"] == key else None

    async def job_with_request(self, key, job_id):
        job = self.jobs_by_id.get(job_id)
        if not job or job["session_id"] != key:
            return None
        return {**present_job(job), "kind": job["kind"], "request": copy.deepcopy(job.get("request") or {})}

    async def job_with_request_for_clip(self, task_id, clip_id, job_id):
        job = self.jobs_by_id.get(job_id)
        if not job:
            return None
        session = self.sessions.get(job["session_id"])
        if not session or session["task_id"] != task_id or session["clip_id"] != clip_id:
            return None
        return {
            **present_job(job),
            "session_id": job["session_id"],
            "session_filename": session["filename"],
            "kind": job["kind"],
            "request": copy.deepcopy(job.get("request") or {}),
        }

    async def job_session(self, job_id):
        job = self.jobs_by_id.get(job_id)
        if not job:
            return None
        session = self.sessions.get(job["session_id"])
        if not session:
            return None
        return {"session_id": job["session_id"], "filename": session["filename"]}

    async def update_job_result(self, key, job_id, result):
        job = self.jobs_by_id.get(job_id)
        if not job or job["session_id"] != key or job["status"] != "completed":
            return False
        job["result"] = copy.deepcopy(result)
        job["updated"] = time.time()
        return True

    async def jobs(self, key, limit=20):
        rows = sorted(
            (j for j in self.jobs_by_id.values() if j["session_id"] == key and j.get("kind") != "apply"),
            key=lambda j: j["created"], reverse=True,
        )
        return [present_job(job) for job in rows[:limit]]

    async def active_jobs(self, key):
        now = time.time()
        return [
            {"id": j["id"], "status": j["status"], "idle_seconds": now - j["updated"]}
            for j in self.jobs_by_id.values()
            if j["session_id"] == key and j["status"] in {"queued", "rendering"}
        ]

    async def fail_job(self, job_id, error, *, expected, min_idle_seconds=None):
        job = self.jobs_by_id.get(job_id)
        if not job or job["status"] != expected:
            return False
        if min_idle_seconds is not None and (time.time() - job["updated"]) <= min_idle_seconds:
            return False
        job.update(status="failed", progress=0, error=error, updated=time.time())
        return True

    async def cancel_job(self, key, job_id):
        job = self.jobs_by_id.get(job_id)
        if not job or job["session_id"] != key:
            return None
        if job["status"] == "queued":
            job.update(status="cancelled", progress=0, cancel_requested=True, updated=time.time())
            return "cancelled"
        if job["status"] == "rendering":
            job["cancel_requested"] = True
            return "cancelling"
        return job["status"]

    async def start_job(self, job_id):
        job = self.jobs_by_id.get(job_id)
        if not job or job["cancel_requested"]:
            return None
        stale = job["status"] == "rendering" and time.time() - job["updated"] > STALE_RENDER_SECONDS
        if job["status"] != "queued" and not stale:
            return None
        job.update(status="rendering", progress=0, claim=uuid.uuid4().hex, updated=time.time())
        return copy.deepcopy({k: job[k] for k in ("id", "session_id", "kind", "request", "claim")})

    def _owned(self, job_id, claim):
        job = self.jobs_by_id.get(job_id)
        return job if job and job["status"] == "rendering" and job.get("claim") == claim else None

    async def requeue_job(self, job_id, claim):
        job = self._owned(job_id, claim)
        if job:
            job.update(status="queued", progress=0, claim=None, updated=time.time())

    async def job_exists(self, job_id):
        return job_id in self.jobs_by_id

    async def beat_job(self, job_id, claim, progress):
        job = self._owned(job_id, claim)
        if not job:
            return False
        job.update(progress=max(job["progress"], max(0, min(99, int(progress)))), updated=time.time())
        return not job["cancel_requested"]

    async def finish_job(self, job_id, claim, status, *, error=None, result=None):
        job = self._owned(job_id, claim)
        if not job:
            return False
        job.update(status=status, progress=100 if status == "completed" else 0, error=error,
                   result=copy.deepcopy(result or {}), updated=time.time())
        return True

    async def import_legacy(self, key, task_id, clip_id, filename, legacy):
        if key in self.sessions:
            return
        draft = legacy.get("draft") or {}
        self.sessions[key] = {
            "task_id": task_id, "clip_id": clip_id, "filename": filename,
            "asset": copy.deepcopy(legacy["asset"]), "draft": copy.deepcopy(draft.get("document")),
            "revision": int(draft.get("revision") or 0), "original": copy.deepcopy(legacy.get("original")),
            "updated": time.time(),
        }
        for job in legacy.get("jobs", []):
            self.jobs_by_id.setdefault(job["id"], {
                "id": job["id"], "session_id": key, "kind": job["kind"], "status": job["status"],
                "progress": job["progress"], "error": job.get("error"), "result": job.get("result") or {},
                "request": job.get("request") or {}, "cancel_requested": False,
                "created": job["created"], "updated": time.time(),
            })

    # Test helpers, not part of the store contract.

    def put_ready(self, task_id, clip_id, filename, asset, document, *, revision=0, original=None):
        """Seed a prepared session, as ``finish_prepare`` would leave it."""
        key = editor_key(task_id, clip_id, filename)
        self.sessions[key] = {
            "task_id": task_id, "clip_id": clip_id, "filename": filename,
            "asset": {"status": "ready", **asset}, "draft": copy.deepcopy(document), "revision": revision,
            "original": copy.deepcopy(original if original is not None else document), "updated": time.time(),
        }
        return key


async def stored_state(task_id, clip_id, filename, store=None):
    """The studio's view of a session, for assertions."""
    from src.editor_state import get_store

    store = store or get_store()
    key = editor_key(task_id, clip_id, filename)
    return await read_state(key, await store.load(key), task_id=task_id, clip_id=clip_id, filename=filename)

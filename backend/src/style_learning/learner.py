"""The learner: looks at a run's clips with Claude and turns them into styles. The one door to it for the API and workers.

The heavy modules (OpenCV, the Anthropic SDK) are imported when a job runs: the API only needs the names in here.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from ..config import get_config
from ..database import AsyncSessionLocal
from ..repositories.style_learning_repository import StyleLearningRepository as Repo, clip_view
from ..runtime_settings import load_runtime_settings_cache
from ..services.ai_edit_service import AI_EDIT_QUEUE
from ..workers.job_queue import DuplicateJobError, JobQueue
from . import events, notify
from .claude import LearnerError
from .contracts import HEARTBEAT_SECONDS, MIN_CLIPS

__all__ = ["LEARN_JOB", "LEARN_TIMEOUT_SECONDS", "LearnerError", "correct_settings", "enqueue_learning", "learn_styles_job"]

logger = logging.getLogger(__name__)

LEARN_JOB = "learn_styles_job"
LEARN_TIMEOUT_SECONDS = 20 * 60         # 20 clips take a few minutes; past this the next worker carries on
AT_ONCE = 3
# Measuring decodes video. Three at a time on a worker, however many runs it has, so edits next to it stay quick.
_measuring = ThreadPoolExecutor(max_workers=AT_ONCE, thread_name_prefix="learn")

COMPARING = {
    "en": "Now all of them side by side.", "es": "Ahora todos, uno al lado del otro.",
    "pt": "Agora todos, lado a lado.", "de": "Jetzt alle nebeneinander.",
    "zh": "现在把它们放在一起看。", "id": "Sekarang semuanya berdampingan.",
}
WRITING_ONE = {
    "en": "One style. I'm writing it down.", "es": "Un estilo. Lo estoy apuntando.",
    "pt": "Um estilo. Estou anotando.", "de": "Ein Stil. Ich schreibe ihn auf.",
    "zh": "一种风格，我记下来。", "id": "Satu gaya. Saya catat dulu.",
}
WRITING = {
    "en": "{n} styles. I'm writing them down.", "es": "{n} estilos. Los estoy apuntando.",
    "pt": "{n} estilos. Estou anotando.", "de": "{n} Stile. Ich schreibe sie auf.",
    "zh": "{n} 种风格，我记下来。", "id": "{n} gaya. Saya catat dulu.",
}


async def enqueue_learning(run_id: str, attempts: int) -> None:
    """Hand a run to the AI worker. Asking twice for the same attempt queues it once."""
    try:
        await JobQueue.enqueue_job(LEARN_JOB, run_id, _queue_name=AI_EDIT_QUEUE, _job_id=f"{LEARN_JOB}:{run_id}:{attempts}")
    except DuplicateJobError:
        logger.info("A learning run was already queued")


async def correct_settings(settings: dict[str, Any], instruction: str, locale: str) -> tuple[dict[str, Any], str]:
    """Preset settings changed the way ``instruction`` asks, and one sentence on what changed, in ``locale``.

    Raises ``LearnerError``."""
    from .correct import correct_settings as correct

    return await correct(settings, instruction, locale)


async def learn_styles_job(_ctx: dict[str, Any], run_id: str) -> None:
    """The job on the AI worker. Does nothing when another worker is on the run, and stops when one takes it over."""
    async with AsyncSessionLocal() as db:
        attempt = await Repo.claim_run(db, run_id)
    if attempt is None:
        return
    scratch = Path(tempfile.mkdtemp(prefix="learn-", dir=_scratch_root()))
    learning = _Learning(run_id, attempt, scratch)
    work = asyncio.create_task(learning.run())
    watch = asyncio.create_task(_until_lost(run_id, attempt))
    try:
        await asyncio.wait({work, watch}, return_when=asyncio.FIRST_COMPLETED)
        if work.done() or learning.ending:      # an ended run beats no more either; let it finish telling
            await work
        else:
            logger.info("Learning run was cancelled or taken over; stopping")
    finally:
        work.cancel()
        watch.cancel()
        await asyncio.gather(work, watch, return_exceptions=True)
        shutil.rmtree(scratch, ignore_errors=True)


def _scratch_root() -> str:
    root = Path(get_config().temp_dir)
    root.mkdir(parents=True, exist_ok=True)
    return str(root)


async def _until_lost(run_id: str, attempt: int) -> None:
    """Beats while the run is this worker's. Returns once it was cancelled or taken over."""
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            async with AsyncSessionLocal() as db:
                if not await Repo.beat(db, run_id, attempt):
                    return
        except Exception:  # noqa: BLE001 - the database being away for a moment is no reason to stop
            logger.warning("Could not write the heartbeat of a learning run", exc_info=True)


def _in(texts: Mapping[str, str], locale: str) -> str:
    return texts.get(locale.split("-")[0], texts["en"])


class _Learning:
    """One attempt at a run."""

    def __init__(self, run_id: str, attempt: int, scratch: Path):
        self.run_id, self.attempt, self.scratch = run_id, attempt, scratch
        self.telling = asyncio.Lock()       # one clip's row, group and event at a time
        self.failed = 0
        self.ending = False

    async def run(self) -> None:
        try:
            styles = await self._styles()
        except LearnerError as exc:
            logger.warning("Learning run failed: %s", exc)
            await self._fail(exc.code if exc.code != "not_possible" else "internal")
        except Exception:
            logger.exception("Learning run failed")
            await self._fail("internal")
        else:
            self.ending = True
            async with AsyncSessionLocal() as db:
                if await Repo.finish_run(db, self.run_id, self.attempt, styles):
                    await self._tell_finished(db)

    async def _styles(self) -> list[dict[str, Any]]:
        from .claude import Claude
        from .correct import with_wishes
        from .group import LiveGroups, find_styles
        from .settings import style_settings

        async with AsyncSessionLocal() as db:
            await load_runtime_settings_cache(db)       # an Anthropic key set in /admin
            run = await Repo.get_run(db, self.run_id)
            clips = await Repo.clips(db, self.run_id)
        self.locale, self.total = run["locale"], len(clips)
        self.claude, self.groups = Claude(), LiveGroups()
        self.said = [clip["note"] for clip in clips if clip["observation"] and clip["note"]]
        waiting = []
        for clip in clips:
            if clip["observation"]:
                self.groups.restore(clip["id"], clip["observation"], clip["group_index"])
            else:
                waiting.append(clip)
        try:
            await self._look_at_all(waiting)
            seen = [(clip, self.groups.seen[clip["id"]]) for clip in clips if clip["id"] in self.groups.seen]
            if not seen:
                raise LearnerError("clips_unreadable", "No clip could be read.")
            if len(seen) < MIN_CLIPS:
                raise LearnerError("no_styles", "Too few clips could be read.")
            await self._step(_in(COMPARING, self.locale))
            styles = await find_styles(
                self.claude, [(clip["filename"], observation) for clip, observation in seen], self.locale)
            if not styles:
                raise LearnerError("no_styles", "No three clips look alike.")
            await self._step(_in(WRITING_ONE if len(styles) == 1 else WRITING, self.locale).format(n=len(styles)))
            learned = [(style_settings([seen[index][1] for index in style.clips], style.note), []) for style in styles]
            if run["agent_notes"]:      # what they told their agent they'd like to be different
                learned = await asyncio.gather(*(
                    with_wishes(self.claude, style.name, settings, run["agent_notes"], self.locale)
                    for style, (settings, _cannot) in zip(styles, learned)))
        finally:
            logger.info("Learning run used %s", self.claude.spent())
        return [{
            "name": style.name, "settings": settings, "limits": [*style.cannot_match, *cannot],
            "clip_ids": [seen[index][0]["id"] for index in style.clips],
        } for style, (settings, cannot) in zip(styles, learned)]

    async def _look_at_all(self, clips: list[dict[str, Any]]) -> None:
        left = iter(clips)

        async def worker() -> None:
            for clip in left:
                await self._look_at(clip)

        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(AT_ONCE):
                    group.create_task(worker())
        except ExceptionGroup as failed:        # one that finds Claude gone stops the others
            raise failed.exceptions[0] from None

    async def _look_at(self, clip: dict[str, Any]) -> None:
        from .observe import look_at

        await self._set_status(clip, "looking")
        folder = self.scratch / clip["id"]
        try:
            measures = await asyncio.get_running_loop().run_in_executor(_measuring, _fetch_and_measure, clip["reference"], folder)
            observation = await look_at(self.claude, measures, self.locale, self.said[-8:])
        except LearnerError as exc:
            if exc.code == "learner_unavailable":
                raise
            logger.warning("A clip could not be described: %s", exc)
            await self._skip(clip)
        except Exception:  # noqa: BLE001 - one broken file must not cost the others
            logger.warning("A clip could not be read", exc_info=True)
            await self._skip(clip)
        else:
            await self._remark(clip, observation)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    async def _remark(self, clip: dict[str, Any], observation: dict[str, Any]) -> None:
        async with self.telling:
            learned = len(self.groups.seen) + 1
            total = self.total - self.failed
            index, mood, remark, moved = self.groups.add(clip["id"], observation, total - learned)
            note = observation["remarks"][remark]
            self.said.append(note)
            async with AsyncSessionLocal() as db:
                await Repo.update_clip(db, clip["id"], status="learned", note=note, mood=mood, group_index=index,
                                       observation=observation)
                for other in moved:
                    await Repo.update_clip(db, other, group_index=index)
                    await events.publish(self.run_id, "clip", {"clip": clip_view(await Repo.get_clip(db, self.run_id, other))})
            await events.publish(self.run_id, "note", {
                "clip_id": clip["id"], "text": note, "mood": mood, "group": index, "learned": learned, "total": total})

    async def _skip(self, clip: dict[str, Any]) -> None:
        async with self.telling:
            self.failed += 1
            await self._set_status(clip, "failed")

    async def _set_status(self, clip: dict[str, Any], status: str) -> None:
        async with AsyncSessionLocal() as db:
            await Repo.update_clip(db, clip["id"], status=status)
        await events.publish(self.run_id, "clip", {"clip": clip_view({**clip, "status": status})})

    async def _step(self, text: str) -> None:
        await events.publish(self.run_id, "step", {"text": text})

    async def _fail(self, code: str) -> None:
        async with AsyncSessionLocal() as db:
            if not await Repo.beat(db, self.run_id, self.attempt):
                return
            for clip in await Repo.clips(db, self.run_id):
                if clip["status"] == "looking":
                    await Repo.update_clip(db, clip["id"], status="added")
            self.ending = True
            if await Repo.move_run(db, self.run_id, from_=["learning"], to="failed", error_code=code,
                                   finished_at=datetime.now(timezone.utc)):
                await self._tell_finished(db)

    async def _tell_finished(self, db: Any) -> None:
        run: Optional[dict[str, Any]] = await Repo.get_run(db, self.run_id)
        if run is None:
            return
        await events.publish(self.run_id, "run", {"run": await Repo.run_view(db, run)})
        await notify.run_finished(db, run)


def _fetch_and_measure(reference: Optional[str], folder: Path) -> Any:
    from ..media_storage import MediaStorage, is_s3
    from .measure import UnreadableClip, measure

    if not reference:
        raise UnreadableClip("its file is gone")
    path = Path(reference)
    if is_s3(reference):
        folder.mkdir()      # not its parents: after a cancelled run the scratch folder is gone and stays gone
        path = folder / f"clip{Path(reference).suffix}"
        if not MediaStorage().fetch(reference, path):
            raise UnreadableClip("its file is gone")
    if not path.is_file():
        raise UnreadableClip("its file is gone")
    return measure(path)

"""Turn a user-selected source interval into a new, immediately editable clip."""

import json
import logging
from pathlib import Path
import uuid

from sqlalchemy import text

from ..database import AsyncSessionLocal
from ..editor_document import EditDocument, editor_dir, render_document
from ..editor_state import document_hash, editor_key, get_store
from ..media_storage import MediaStorage, media_work
from ..repositories.edit_transaction import task_edit_transaction
from ..repositories.media_repository import queue_delete
from ..utils.async_helpers import run_in_thread
from .editor_save import source_timeline, write_metadata
from .editor_service import (
    bake_editor_layout, cap_export_for_plan, initial_caption_style, make_assets, release_job,
    tracked_render, write_media_version,
)
from .moment_source import MissingFootage, source_for


def _initial(task, settings, source, storage, directory, start, end):
    directory.mkdir(parents=True, exist_ok=True)
    clean = directory / "clean.mp4"
    left, right = source.cut(storage, start, end, clean)
    asset = make_assets(directory)
    duration = asset["duration"]
    if duration < end - left - .05:
        raise MissingFootage()
    right = min(left + duration, right)
    words = []
    for word in source.words:
        a, b = max(left, word["start"]), min(right, word["end"])
        if b > a:
            words.append({
                "id": f"word-{len(words)}", "text": word["text"][:120],
                "start": round(a - left, 3), "end": round(b - left, 3),
            })
    output_format = settings["output_format"]
    original = output_format == "original"
    # Use only the selected local cut. Preserve the full picture for manual
    # reframing even when an automatic layout follows the speakers.
    if not original and bake_editor_layout(clean, output_format, clean, [(0, duration)], preserve_content=True):
        asset["hasLayout"] = True
        asset.update(json.loads((directory / "layout.json").read_text()))
    width, height = (asset["width"], asset["height"]) if original else (1080, 1920)
    begin, finish = round(start - left, 3), min(duration, round(end - left, 3))
    preferences = settings.get("caption_preferences") or {}
    if preferences.get("corrections"):
        from ..media.spelling import correct_caption_words
        words, _ = correct_caption_words(words, preferences["corrections"], selection=(begin, finish))
        words = [{**word, "id": f"word-{i}"} for i, word in enumerate(words)]
    position = preferences.get("position")
    if position is None:
        position = asset.get("captionY")
    style = initial_caption_style(
        task, {"position_y": position, "position_is_center": position is not None},
        settings["add_subtitles"], width, height,
    )
    fit = "contain" if output_format == "vertical_fit" else "cover"
    document = EditDocument.model_validate({
        "segments": [{"id": "source", "start": begin, "end": finish}],
        "words": words, "captions": style,
        "framing": {
            "aspect": "original" if original else "vertical",
            "fit": "auto" if asset.get("hasLayout") else fit,
        },
    }).validate_duration(duration)
    # Derive the name from the saved transcript, without adding a headline.
    clip = {"workflow_meta": {"burn_hook_title": False, "manual": True}}
    timeline = source_timeline(clip, [(left, right)], [0.0], begin, finish)
    digest = document_hash(document.model_dump())
    asset.update(
        mediaVersion=uuid.uuid4().hex, expectedDuration=right - left,
        sourceTimeline=timeline, appliedHash=digest, draftHash=digest,
        trimRoom={"before": begin, "after": max(0, right - left - finish)},
    )
    return document, asset, clip


async def _publish(job, clip_id, filename, reference, asset, document, meta, path):
    from .task_service import TaskService

    task_id = job["request"]["task"]
    async with AsyncSessionLocal() as db, task_edit_transaction(db, task_id):
        # Claim, media reference and Studio state must become visible together.
        closed = (await db.execute(text("""
            UPDATE editor_jobs SET status = 'completed', progress = 100, updated_at = NOW(),
                result = CAST(:result AS jsonb)
            WHERE id = :id AND moment_task_id = :task AND claim = :claim
                AND status = 'rendering' AND NOT cancel_requested
            RETURNING id
        """), {"id": job["id"], "task": task_id, "claim": job["claim"],
               "result": json.dumps({"clip_id": clip_id})})).first()
        if not closed:
            raise InterruptedError()
        order = await db.scalar(text("""
            SELECT COALESCE(MAX(clip_order), 0) + 1 FROM generated_clips WHERE task_id = :task
        """), {"task": task_id})
        service = TaskService(db)
        await service.clip_repo.create_clip(
            db, task_id, filename, reference, meta["start"], meta["end"], meta["duration"],
            meta["transcript"], 0, "", order, hook_title=meta["title"], clip_id=clip_id,
            workflow_meta=json.loads(meta["workflow"]),
        )
        await db.execute(text("""
            INSERT INTO editor_sessions (id, task_id, clip_id, filename, asset, draft, original)
            VALUES (:key, :task, :clip, :filename, CAST(:asset AS jsonb),
                    CAST(:doc AS jsonb), CAST(:doc AS jsonb))
        """), {
            "key": editor_key(task_id, clip_id, filename), "task": task_id, "clip": clip_id,
            "filename": filename, "asset": json.dumps(asset), "doc": document.model_dump_json(),
        })
        if reference != str(path):
            await queue_delete(db, str(path))
        await db.execute(text("""
            UPDATE tasks SET generated_clips_ids = ARRAY(
                SELECT id FROM generated_clips WHERE task_id = :task ORDER BY clip_order
            ), updated_at = NOW() WHERE id = :task
        """), {"task": task_id})


@media_work
async def render_moment(ctx, job_id: str):
    from .task_service import TaskService

    store = get_store()
    job = await store.start_job(job_id)
    if not job:
        return
    spec = job["request"]
    task_id = spec["task"]
    storage = MediaStorage()
    clip_id, filename = str(uuid.uuid4()), f"moment_{uuid.uuid4().hex}.mp4"
    directory = editor_dir(storage.config.temp_dir, task_id, clip_id, filename)
    path = Path(storage.config.temp_dir) / "clips" / filename
    reference = None
    published = closed = False
    try:
        async with tracked_render(job) as render:
            async with AsyncSessionLocal() as db:
                service = TaskService(db)
                task = await service.task_repo.get_task_by_id(db, task_id)
                if not task or task["status"] != "completed":
                    raise MissingFootage()
                settings = await service._load_task_source_settings(task_id)
                if settings["add_subtitles"]:
                    settings["caption_preferences"] = await service.task_repo.render_caption_preferences(db, task_id)
                source = await source_for(db, task, storage)
            if settings["add_subtitles"]:
                from .editor_service import ensure_render_font
                await run_in_thread(ensure_render_font, task.get("font_family"), task["user_id"])
            document, asset, clip = await run_in_thread(
                _initial, task, settings, source, storage, directory, spec["start"], spec["end"],
            )
            render.report(35)
            if render.stop.is_set():
                raise InterruptedError()
            await run_in_thread(
                render_document, directory, job_id, document, "reels", {},
                should_cancel=render.stop.is_set, on_progress=lambda p: render.report(35 + p // 2),
            )
            output = directory / f"export-{job_id}.mp4"
            await cap_export_for_plan(task_id, output)
            path.parent.mkdir(parents=True, exist_ok=True)
            output.replace(path)
            meta = await run_in_thread(write_metadata, path, document, asset["sourceTimeline"], clip)
            await run_in_thread(storage.publish_editor_media, directory)
            await run_in_thread(write_media_version, directory, asset["mediaVersion"])
            reference = await run_in_thread(storage.persist_clip, str(path), task_id)
            await _publish(job, clip_id, filename, reference, asset, document, meta, path)
            published = closed = True
    except InterruptedError:
        closed = True
        await store.finish_job(job_id, job["claim"], "cancelled")
    except Exception as exc:
        logging.getLogger(__name__).exception("Could not render the selected moment")
        closed = True
        error = "footage_unavailable" if isinstance(exc, MissingFootage) else "render_failed"
        await store.finish_job(job_id, job["claim"], "failed", error=error)
    finally:
        if not closed:
            await release_job(job)
        if not published:
            # Cleanup checks live references before deleting a staged object.
            async with AsyncSessionLocal() as db:
                await queue_delete(db, str(directory), prefix=True)
                await queue_delete(db, str(path))
                if storage.enabled:
                    await queue_delete(db, storage.editor_reference(directory), prefix=True)
                    if reference:
                        await queue_delete(db, reference)
                await db.commit()

"""Replace the playable clip after an explicit Studio save.

The filename identifies the stable Studio session. Only the file reference
changes, so opening the editor again keeps the clean media, undo history and
original edit. A render never needs to prepare or download a source again.
"""

import json
import logging
from pathlib import Path
import uuid

from sqlalchemy import text

from ..analytics import capture_event
from ..broll import editor_piece_to_placement
from ..clip_source_map import (
    load_clip_output_offsets,
    save_clip_broll,
    save_clip_caption_settings,
    save_clip_edit_fx,
    save_clip_source_ranges,
    slice_source_timeline,
    source_range_bounds,
)
from ..edit_fx.warp import warp_from_json
from ..editor_document import (
    EditDocument,
    continuous_segments,
    document_needs_fx,
    edit_duration,
    fx_render_outcome,
    mapped_broll,
    mapped_words,
)
from ..editor_state import document_hash
from ..media.ffmpeg import ffprobe_duration
from ..media.render_ranges import burned_hook_title
from ..media.timeline import source_timestamp
from ..media.transcription import _join_transcript_tokens
from ..media_storage import MediaStorage
from ..repositories.edit_transaction import task_edit_transaction
from ..repositories.media_repository import queue_delete
from ..utils.async_helpers import run_in_thread
from .clip_service import _narrow_planned_meta, _unplanned_meta


def source_timeline(clip: dict, ranges: list, offsets: list, start: float, end: float) -> dict:
    """Preserve the plan and display title even after trimming or hiding a hook."""
    return {
        "ranges": ranges, "offsets": offsets, "baseline": [start, end],
        "workflow": clip.get("workflow_meta") or {},
        "title": clip.get("hook_title"), "hook": (burned_hook_title(clip) or "")[:200],
    }


def editor_source_timeline(service, clip: dict, asset: dict) -> dict:
    """Cuts in Studio always refer to clean.mp4, even after multiple saves."""
    if asset.get("sourceTimeline"):
        return asset["sourceTimeline"]
    # Older Save clip sessions carry the original bounds through a filename change.
    if ranges := asset.get("sourceRanges"):
        offsets = asset.get("sourceOffsets")
        if not offsets or len(offsets) != len(ranges):
            offsets, cursor = [], 0.0
            for start, end in ranges:
                offsets.append(cursor)
                cursor += end - start
        return source_timeline(clip, ranges, offsets, 0, asset["duration"])
    ranges = service._get_clip_source_ranges(clip)
    path = MediaStorage().local_path(clip["file_path"], metadata_only=True)
    return source_timeline(clip, ranges, load_clip_output_offsets(path, ranges), 0, asset["duration"])


def saved_timeline(document: EditDocument, timeline: dict) -> tuple[list, list]:
    ranges, offsets = [], []
    cursor = 0.0
    for segment in continuous_segments(document.segments):
        pieces, starts = slice_source_timeline(
            timeline["ranges"], segment.start, segment.end, timeline["offsets"]
        )
        ranges.extend(pieces)
        offsets.extend(cursor + start for start in starts)
        cursor += segment.end - segment.start
    return ranges, offsets


def saved_workflow(document: EditDocument, timeline: dict, clip: dict, ranges: list, offsets: list):
    """Keep chapter markers on the pieces that still follow the original plan."""
    workflow = dict(timeline.get("workflow", clip.get("workflow_meta")) or {})
    segments = continuous_segments(document.segments)
    baseline = timeline.get("baseline")
    if not baseline or len(segments) != 1 or [segments[0].start, segments[0].end] != baseline:
        ordered = all(a.end <= b.start for a, b in zip(segments, segments[1:]))
        narrowed = _narrow_planned_meta(workflow, ranges, offsets) if ordered else None
        workflow = narrowed if narrowed is not None else _unplanned_meta(workflow)
        # An empty list tells the player these chapters were deliberately
        # removed. A missing list would fall back to the source plan.
        for role, key in (("recap", "points"), ("trailer", "beats")):
            if clip.get("workflow_role") == role:
                workflow.setdefault(key, [])
    title = document.hookTitle.strip()
    if title == (timeline.get("hook") or "").strip():
        # The clip can have a display name with the on-screen title turned off.
        title = timeline.get("title", title)
    else:
        if clip.get("workflow_role") == "part":
            # Part cards derive the name from the updated hook without its part number.
            workflow.pop("title", None)
        if title:
            workflow.pop("burn_hook_title", None)
    return workflow, title or None


def write_metadata(path: Path, document: EditDocument, timeline: dict, clip: dict, fx_outcome=None) -> dict:
    duration = ffprobe_duration(path)
    # Use the speed changes and holds the renderer actually applied. A
    # fallback render can omit the effects requested by the draft.
    _, applied_warp = fx_render_outcome(fx_outcome)
    expected = warp_from_json(applied_warp, edit_duration(document)).out_duration
    if duration <= 0 or duration < expected - max(0.25, expected * 0.01):
        raise ValueError("Saved video is incomplete")
    ranges, offsets = saved_timeline(document, timeline)
    save_clip_source_ranges(path, ranges, offsets)
    save_clip_caption_settings(path, {
        "font_size": round(document.captions.size * 560 / 1080),
        "studio_size": document.captions.size,
        "position_y": document.captions.y,
        "position_is_center": True,
        "highlight_words": [w.text for w in document.words if w.highlight],
    })
    save_clip_broll(path, [editor_piece_to_placement(piece) for piece in mapped_broll(document)])
    words = mapped_words(document)
    fx_meta = None
    if document_needs_fx(document):
        from .editor_service import combined_fx_sidecar

        sidecar = combined_fx_sidecar(document, words, fx_outcome)
        save_clip_edit_fx(path, **sidecar)
        fx_meta = {
            "fx_level": sidecar["fx_level"],
            "timing": document.fx.timing if document.fx else "word",
            "intensity": document.fx.style.intensity if document.fx else "off",
            "template": document.captions.template,
        }
    bounds = source_range_bounds(ranges)
    workflow, title = saved_workflow(document, timeline, clip, ranges, offsets)
    tokens = [word["text"] for word in words]
    if workflow.get("manual") and workflow.get("burn_hook_title") is False:
        # A user-selected passage uses its opening line as a label. Keep that
        # label current after trimming or correcting the transcript.
        title = _join_transcript_tokens(tokens[:9])[:100].strip() or None
    return {
        "duration": duration,
        "start": source_timestamp(bounds[0]) if bounds else clip["start_time"],
        "end": source_timestamp(bounds[1]) if bounds else clip["end_time"],
        "transcript": _join_transcript_tokens(tokens),
        "fx_meta": json.dumps(fx_meta) if fx_meta else None,
        "title": title,
        "workflow": json.dumps(workflow),
    }


async def _commit(db, job: dict, clip: dict, reference: str, metadata: dict, timeline: dict):
    """Publish the file, its metadata and the success signal in one transaction."""
    task_id = clip["task_id"]
    revision = job["request"]["saveRevision"]
    # The source words include trimmed footage. Take the opening from the
    # actual render so history can identify a cut without loading its media.
    document = job["request"]["document"]
    captions = document.get("captions", {})
    transcript = metadata["transcript"].strip()
    summary = {
        "duration": round(metadata["duration"], 3),
        "opening": transcript[:96].rstrip() + ("…" if len(transcript) > 96 else ""),
        "aspect": document.get("framing", {}).get("aspect", "vertical"),
        "wordsPerLine": captions.get("wordsPerLine", 4) if captions.get("enabled", True) else 0,
    }
    async with task_edit_transaction(db, task_id):
        closed = (await db.execute(text("""
            UPDATE editor_jobs SET status = 'completed', progress = 100, updated_at = NOW(),
                request = CAST(:snapshot AS JSONB)
            WHERE id = :id AND session_id = :key AND claim = :claim
              AND status = 'rendering' AND NOT cancel_requested
            RETURNING id
        """), {"id": job["id"], "key": job["session_id"], "claim": job["claim"],
               "snapshot": json.dumps({**job["request"], "summary": summary}, allow_nan=False)})).first()
        if not closed:
            raise InterruptedError()
        restyled = "restyle" in job["request"]
        digest = document_hash(document)
        if restyled:
            # An autosave won if the revision advanced while this was rendering.
            accepted = (await db.execute(text("""
                UPDATE editor_sessions SET draft = CAST(:document AS JSONB), draft_revision = :revision
                WHERE id = :key AND draft_revision = :base AND asset->>'status' = 'ready'
                  AND draft_backup IS NULL AND asset->>'mediaVersion' IS NOT DISTINCT FROM :media
                RETURNING id
            """), {"key": job["session_id"], "revision": revision, "base": revision - 1,
                   "media": job["request"].get("mediaVersion"),
                   "document": json.dumps(document, allow_nan=False)})).first()
            if not accepted:
                raise ValueError("A newer draft prevented the restyle")
        updated = (await db.execute(text("""
            UPDATE editor_sessions SET asset = asset || CAST(:changes AS JSONB), updated_at = NOW()
            WHERE id = :key AND asset->>'status' = 'ready' AND draft_revision >= :revision
              AND COALESCE((asset->>'appliedRevision')::integer, 0) < :revision
            RETURNING id
        """), {
            "key": job["session_id"], "revision": revision,
            "changes": json.dumps({
                "appliedRevision": revision, "sourceTimeline": timeline,
                "appliedHash": digest,
                "restyled": restyled,
                **({"draftHash": digest} if restyled else {}),
            }),
        })).first()
        if not updated:
            raise ValueError("The editing session changed while saving")
        changed = (await db.execute(text("""
            UPDATE generated_clips
            SET file_path = :reference, start_time = :start, end_time = :end, duration = :duration,
                text = :transcript, hook_title = :title, workflow_meta = CAST(:workflow AS JSONB),
                fx_meta = CAST(:fx_meta AS JSONB),
                updated_at = NOW()
            WHERE id = :clip AND task_id = :task AND filename = :filename AND file_path = :previous
            RETURNING id
        """), {
            **metadata, "reference": reference, "clip": clip["id"], "task": task_id,
            "filename": clip["filename"], "previous": clip["file_path"],
        })).first()
        if not changed:
            raise ValueError("The clip changed while saving")
        # Retire just the old rendition. queue_clip_delete would remove
        # the editor source and every outstanding download as well.
        await queue_delete(db, clip["file_path"])
        owner = (await db.execute(
            text("UPDATE tasks SET updated_at = NOW() WHERE id = :task RETURNING user_id"), {"task": task_id},
        )).scalar_one()
    # A successful transition is unique even if a queue delivery is retried.
    # Record it after the commit, including when the user has closed Studio.
    if not restyled:
        capture_event("editor_save_succeeded", owner)


async def apply_render(storage, output: Path, job: dict, clip: dict, document: EditDocument, timeline: dict, *, fx_outcome=None):
    from ..database import AsyncSessionLocal

    destination = Path(storage.config.temp_dir) / "clips" / f"edited_{uuid.uuid4().hex}.mp4"
    destination.parent.mkdir(parents=True, exist_ok=True)
    output.replace(destination)
    reference = str(destination)
    committed = False
    try:
        metadata = await run_in_thread(write_metadata, destination, document, timeline, clip, fx_outcome)
        reference = await run_in_thread(storage.persist_clip, str(destination), clip["task_id"])
        async with AsyncSessionLocal() as db:
            await _commit(db, job, clip, reference, metadata, timeline)
        committed = True
    finally:
        # Cleanup checks live references before deleting, including when
        # connectivity was lost while committing and the outcome is unknown.
        try:
            if not committed or reference != str(destination):
                async with AsyncSessionLocal() as db:
                    if not committed:
                        await queue_delete(db, reference)
                    if reference != str(destination):
                        await queue_delete(db, str(destination))
                    await db.commit()
        except Exception:
            logging.getLogger(__name__).warning("Could not enqueue save cleanup", exc_info=True)

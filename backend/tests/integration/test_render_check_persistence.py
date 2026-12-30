"""What the look at a finished clip leaves in PostgreSQL: one row per clip, scores that add up, and the same after a retry."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from src.media import render_check as rc
from src.repositories.clip_repository import ClipRepository
from src.repositories.task_checkpoint_repository import TaskCheckpointRepository, checkpoint_input_key
from src.repositories.task_repository import TaskRepository
from src.services import video_service
from src.services.video_service import VideoService
from tests.integration.test_clip_edit_atomicity import make_task
from tests.integration.test_processing_cancellation import setup_worker


def moment(start, total):
    return {"start_time": f"00:{start:02d}", "end_time": f"00:{start + 10:02d}", "keep_ranges": [(float(start), start + 10.0)],
            "text": "words", "relevance_score": 0.9, "reasoning": "r", "virality_score": total, "hook_score": total - 66,
            "engagement_score": 22, "value_score": 22, "shareability_score": 22}


async def test_a_poor_render_is_kept_once_with_a_lower_score_and_a_retry_leaves_it_alone(db_session, tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_STORAGE", "local")
    task_id, _, original = await make_task(db_session, tmp_path, count=0, status="queued")
    worker, _, _ = setup_worker(db_session, tmp_path, original)
    segments = [moment(0, 91), moment(20, 84)]
    planned = worker.video_service.process_video_complete.return_value
    planned.update(segments_to_render=segments, analysis_json=json.dumps(segments))
    worker.video_service.create_single_clip = VideoService.create_single_clip
    drawn, second_fails = [], True

    def draw(_video, start, _end, path, *_args, layout_report=None, layout=None, **_kwargs):
        drawn.append((start, layout is not None))
        if start == 20.0 and second_fails:
            return False
        Path(path).write_bytes(b"clip")
        layout_report["vertical_layout"] = {
            "kind": "crop", "video_filter": "null", "mode": "vf", "width": 1920, "height": 1080, "duration": 10.0,
            "framing": {"output_format": "vertical", "shots": []}}
        return True

    monkeypatch.setattr(video_service, "create_optimized_clip", draw)
    monkeypatch.setattr(video_service, "rendered_clip_duration", lambda *_a: 10.0)
    # The first moment lost its camera, and the second take did not bring it back.
    monkeypatch.setattr(rc, "faults", lambda _clip, _video, ranges, *_a: (
        [rc.Fault("webcam_missing", {"kind": "crop"})] if ranges[0][0] == 0.0 else []))

    with pytest.raises(ValueError, match="Your completed clips are saved"):
        await worker.process_task(task_id, "upload://input.mp4", "upload")
    first, = await ClipRepository.get_clips_by_task(db_session, task_id)
    assert first["virality_score"] == rc.ONE_FAULT == sum(first[key] for key in rc.SCORES)
    assert sorted(drawn) == [(0.0, False), (0.0, True), (20.0, False)]      # clips are drawn side by side

    drawn.clear()
    second_fails = False
    await TaskRepository.update_task_status(db_session, task_id, "queued")
    await worker.process_task(task_id, "upload://input.mp4", "upload")
    clips = await ClipRepository.get_clips_by_task(db_session, task_id)
    assert drawn == [(20.0, False)]                     # the poor one is not drawn, stored or counted again
    assert clips[0] == first and len(clips) == 2
    assert [clip["virality_score"] for clip in sorted(clips, key=lambda clip: -clip["virality_score"])] == [84, rc.ONE_FAULT]
    row = (await db_session.execute(text(
        "SELECT status, user_id FROM tasks WHERE id = :id"), {"id": task_id})).one()
    key = checkpoint_input_key("upload://input.mp4", "upload", "fast", "auto", worker.config)
    saved = await TaskCheckpointRepository.get(db_session, task_id, key)
    assert row.status == "completed" and saved["completed_positions"] == [1, 2] and saved["generated_seconds"] == 20.0
    listed = await TaskRepository.get_user_tasks(db_session, row.user_id)
    assert next(task for task in listed if task["id"] == task_id)["top_virality_score"] == 84
    # The analysis every later task of this video starts from has the scores the model gave.
    assert [segment["virality_score"] for segment in segments] == [91, 84]
    assert all([s["virality_score"] for s in json.loads(call.kwargs["analysis_json"])] == [91, 84]
               for call in worker.cache_repo.upsert_cache.await_args_list if call.kwargs.get("analysis_json"))

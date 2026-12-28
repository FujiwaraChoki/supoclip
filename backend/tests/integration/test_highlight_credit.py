"""Allowance credits use the worker's original output and the original charge."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.repositories.task_repository import TaskRepository
from src.services.billing_service import BillingService
from tests.fixtures.factories import create_source, create_user
from tests.integration.test_processing_cancellation import setup_worker
from tests.integration.test_teams_integration import _seed_team


async def credited_minutes(db, task_id: str) -> int:
    result = await db.execute(
        text("""
            SELECT credited_minutes FROM minute_usage_events
            WHERE task_id = :task_id AND refunded_at IS NULL
        """),
        {"task_id": task_id},
    )
    return result.scalar_one_or_none() or 0


async def charged_task(db, seconds, workflow="highlights", metadata=None, *, team=False):
    user = await create_user(db)
    source = await create_source(db, source_type="video_url", url="upload://input.mp4")
    team_id = str(uuid4()) if team else None
    if team:
        await _seed_team(db, team_id=team_id, name="Demo", owner_id=user["id"])
    task = await TaskRepository.create_task(
        db, user["id"], source["id"], source_duration_seconds=seconds,
        charge_minutes=True, workflow=workflow, source_metadata=metadata, team_id=team_id,
    )
    return task, user["id"], team_id


async def complete(db, task, seconds):
    return await TaskRepository.update_task_status(
        db, task, "completed", expected_statuses=["processing"], generated_seconds=seconds,
    )


@pytest.mark.parametrize("duration,output,workflow,metadata,credit", [
    (3600, 60, "highlights", {}, 0),
    (3601, 60, "highlights", {}, 15),
    (7200, 720, "highlights", {}, 0),
    (7200, 719.99, "highlights", {}, 30),
    (7200, 0, "highlights", {}, 0),
    (7200, None, "highlights", {}, 0),
    (7200, 60, "trailer", {}, 0),
    (7200, 60, "highlights", {"live": {}}, 0),
    (7200, 60, "highlights", {"source_range": {"live": True}}, 0),
    (7201, 60, "highlights", {"source_range": {"start_seconds": 60, "end_seconds": 7261}}, 30),
])
async def test_highlight_credit_boundaries(db_session, duration, output, workflow, metadata, credit):
    task, _, _ = await charged_task(db_session, duration, workflow, metadata)
    assert await complete(db_session, task, output)
    assert not await complete(db_session, task, 10)
    assert await credited_minutes(db_session, task) == credit


@pytest.mark.parametrize("team", [False, True])
async def test_original_output_survives_edits_and_deletion(db_session, tmp_path, team):
    db = db_session
    task, user, team_id = await charged_task(db, 7200, team=team)
    billing = BillingService(db)
    now = datetime.now(timezone.utc)
    window = (now - timedelta(days=1), now + timedelta(days=1))
    assert await billing._count_usage(user, *window, team_id=team_id) == (1, 120)
    original = tmp_path / "input.mp4"
    original.touch()
    worker, _, _ = setup_worker(db, tmp_path, original)

    async def edit_before_completion(*args):
        await db.execute(text("UPDATE generated_clips SET duration = 900 WHERE task_id = :id"), {"id": task})
        await db.commit()

    await worker.process_task(task, "upload://input.mp4", "upload", clip_ready_callback=edit_before_completion)
    assert await credited_minutes(db, task) == 30
    assert "credited_minutes" not in await worker.get_task_with_clips(task)
    await db.execute(text("DELETE FROM tasks WHERE id = :id"), {"id": task})
    await db.commit()
    assert await billing._count_usage(user, *window, team_id=team_id) == (1, 90)
    if team:
        assert await billing._count_member_usage(team_id, user, *window) == (1, 90)
        assert (await billing.get_team_member_usage_map(team_id))[user]["usage_minutes"] == 90
        assert await billing._count_usage(user, *window) == (0, 0)


async def test_cancel_wins_over_completion(db_session):
    task, _, _ = await charged_task(db_session, 7200)
    await TaskRepository.update_task_status(db_session, task, "cancelled")
    assert not await complete(db_session, task, 30)
    charge = (await db_session.execute(text("""
        SELECT refunded_at, credited_minutes FROM minute_usage_events WHERE task_id = :id
    """), {"id": task})).one()
    assert charge.refunded_at is not None
    assert charge.credited_minutes == 0


@pytest.mark.parametrize("first_seconds,expected", [(709, 30), (710, 0)])
async def test_retry_counts_each_original_clip_once(db_session, tmp_path, first_seconds, expected):
    task, _, _ = await charged_task(db_session, 7200)
    original = tmp_path / "input.mp4"
    original.touch()
    worker, _, info = setup_worker(db_session, tmp_path, original)
    worker.video_service.process_video_complete.return_value["segments_to_render"] = [{}, {}]
    worker.video_service.create_single_clip.side_effect = [{**info, "duration": first_seconds}, None]
    with pytest.raises(ValueError, match="completed clips are saved"):
        await worker.process_task(task, "upload://input.mp4", "upload")
    assert await credited_minutes(db_session, task) == 0

    # Trimming a clip before resuming cannot move the total below the threshold.
    await db_session.execute(text("UPDATE generated_clips SET duration = 1 WHERE task_id = :id"), {"id": task})
    await TaskRepository.update_task_status(db_session, task, "queued")
    retry, _, _ = setup_worker(db_session, tmp_path, original)
    retry.video_service.process_video_complete.return_value["segments_to_render"] = [{}, {}]
    await retry.process_task(task, "upload://input.mp4", "upload")
    retry.video_service.create_single_clip.assert_awaited_once()
    assert await credited_minutes(db_session, task) == expected

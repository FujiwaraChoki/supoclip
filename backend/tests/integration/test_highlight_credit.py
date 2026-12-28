"""Allowance credits use the worker's original output and the original charge."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src import live_sessions
from src.recording_parts import plan_recording
from src.repositories.clip_repository import ClipRepository
from src.repositories.edit_transaction import task_edit_transaction
from src.repositories.minute_usage_repository import reactivate_minute_usage
from src.repositories.task_repository import TaskRepository
from src.services.billing_service import BillingService
from tests.fixtures.factories import create_source, create_user
from tests.integration.test_processing_cancellation import setup_worker
from tests.integration.test_teams_integration import _seed_team
from tests.integration.test_whole_video_parts import VOD, creator, headers_for, hosted, vod_length  # noqa: F401 - fixtures

FOUR_HOURS = 4 * 3600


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


# ------------------------------------------------ changed transcription settings

@pytest.mark.parametrize("setting,value", [
    ("transcription_provider", "whisper"), ("transcription_language", "de"), ("whisper_model", "changed"),
])
@pytest.mark.parametrize("change,first_seconds,expected", [
    ("trim", 709, 30), ("trim", 710, 0),
    # The deleted clip is made again (10 s) and still counts: 699 + 10 + 10 is under 720.
    ("delete", 699, 30), ("delete", 700, 0),
])
async def test_changed_transcription_settings_keep_the_original_output(
    db_session, tmp_path, setting, value, change, first_seconds, expected
):
    db = db_session
    task, _, _ = await charged_task(db, 7200)
    original = tmp_path / "input.mp4"
    original.touch()
    checkpoints = []

    def attempt():
        worker, _, info = setup_worker(db, tmp_path, original)

        async def analyse(*_args, checkpoint, checkpoint_callback, **_kwargs):
            checkpoints.append(dict(checkpoint))
            await checkpoint_callback({"transcript": "words", "analysis": {"attempt": len(checkpoints)}})
            return {"video_path": str(original), "segments_to_render": [{}, {}], "segments": []}

        worker.video_service.process_video_complete = AsyncMock(side_effect=analyse)
        return worker, info

    worker, info = attempt()
    worker.video_service.create_single_clip.side_effect = [{**info, "duration": first_seconds}, None]
    with pytest.raises(ValueError, match="completed clips are saved"):
        await worker.process_task(task, "upload://input.mp4", "upload")
    await db.execute(text(
        "UPDATE generated_clips SET duration = 1 WHERE task_id = :id" if change == "trim"
        else "DELETE FROM generated_clips WHERE task_id = :id"
    ), {"id": task})
    await TaskRepository.update_task_status(db, task, "queued")

    retry, _ = attempt()
    setattr(retry.config, setting, value)
    await retry.process_task(task, "upload://input.mp4", "upload")
    # Only the total crosses over: the old transcript and plan are not reused.
    assert checkpoints[1] == {"generated_seconds": first_seconds}
    assert await credited_minutes(db, task) == expected


@pytest.mark.parametrize("deleted", [False, True])
async def test_an_unknown_total_stays_unknown_when_settings_change(db_session, tmp_path, deleted):
    db = db_session
    task, _, _ = await charged_task(db, 7200)
    original = tmp_path / "input.mp4"
    original.touch()
    worker, _, info = setup_worker(db, tmp_path, original)
    worker.video_service.process_video_complete.return_value["segments_to_render"] = [{}, {}]
    worker.video_service.create_single_clip.side_effect = [info, None]
    with pytest.raises(ValueError, match="completed clips are saved"):
        await worker.process_task(task, "upload://input.mp4", "upload")
    # As saved before totals were kept.
    await forget_total(db, task)
    if deleted:
        await db.execute(text("DELETE FROM generated_clips WHERE task_id = :id"), {"id": task})
    await TaskRepository.update_task_status(db, task, "queued")
    retry, _, _ = setup_worker(db, tmp_path, original)
    retry.config.transcription_language = "de"
    retry.video_service.process_video_complete.return_value["segments_to_render"] = [{}, {}]
    await retry.process_task(task, "upload://input.mp4", "upload")
    assert await credited_minutes(db, task) == 0


async def forget_total(db, task):
    await db.execute(text("""
        UPDATE task_processing_checkpoints SET payload = payload - 'generated_seconds' WHERE task_id = :id
    """), {"id": task})
    await db.commit()


# --------------------------------------------------------- unlocked free previews

@pytest.mark.parametrize("plan,meanwhile,credit", [
    ("pro", None, 22),
    ("scale", None, 22),  # 1080p: every clip is made again, so the total starts over
    ("pro", "trimmed", 0),
    ("pro", "deleted", 0),
    ("pro", "split", 0),
    ("pro", "newer_total", 0),
])
async def test_unlocking_an_older_preview_counts_the_clip_it_kept(
    client, db_session, hosted, tmp_path, monkeypatch, plan, meanwhile, credit  # noqa: F811
):
    db = db_session
    user = await create_user(db)
    source = await create_source(db, source_type="video_url", url="upload://input.mp4")
    task = await TaskRepository.create_task(
        db, user["id"], source["id"], source_duration_seconds=5400, preview={"status": "pending"},
    )
    original = tmp_path / "input.mp4"
    original.touch()
    segments = [{"virality_score": 50}, {"virality_score": 90}, {"virality_score": 70}]

    async def run():
        worker, _, _ = setup_worker(db, tmp_path, original)
        worker.video_service.process_video_complete.return_value["segments_to_render"] = segments
        await worker.process_task(task, "upload://input.mp4", "upload")
        return worker.video_service.create_single_clip.await_count

    assert await run() == 1
    if meanwhile == "newer_total":
        await db.execute(text("""
            UPDATE task_processing_checkpoints SET payload = payload || '{"generated_seconds": 530}' WHERE task_id = :id
        """), {"id": task})
    else:
        await forget_total(db, task)
    # A paid plan may already edit the clip of a preview that is still locked.
    if meanwhile == "trimmed":
        [clip] = await ClipRepository.get_clips_by_task(db, task)
        await ClipRepository.update_clip(db, clip["id"], "trimmed.mp4", str(original), "00:00", "00:01", 1, "")
    elif meanwhile in {"deleted", "split"}:
        await db.execute(text("DELETE FROM generated_clips WHERE task_id = :id"), {"id": task})
        await db.commit()
    if meanwhile == "split":
        # One half of the original clip is left; it was never changed itself.
        await db.execute(text("""
            INSERT INTO generated_clips (id, task_id, filename, file_path, start_time, end_time, duration,
                                         text, relevance_score, reasoning, clip_order)
            VALUES (:clip, :id, 'half.mp4', :path, '00:00', '00:01', 1, '', 1, '', 1)
        """), {"clip": str(uuid4()), "id": task, "path": str(original)})
    await db.execute(
        text("UPDATE users SET plan = :plan, subscription_status = 'active' WHERE id = :id"),
        {"plan": plan, "id": user["id"]},
    )
    await db.commit()
    monkeypatch.setattr("src.api.routes.tasks.JobQueue.enqueue_processing_job", AsyncMock(return_value="job"))
    unlocked = await client.post(f"/tasks/{task}/unlock", headers=headers_for(user["id"]))
    assert unlocked.status_code == 200, unlocked.text
    assert await credited_minutes(db, task) == 0

    assert await run() == (3 if plan == "scale" else 2)
    # 90 minutes of video cost 68.
    assert await credited_minutes(db, task) == credit


# ----------------------------------------------------- whole recordings in parts

async def recording(db, *, seconds=FOUR_HOURS, team=False, end=True):
    """A whole video clipped in parts: charged tasks, session and part rows as the API and cron write them."""
    user = await create_user(db)
    team_id = str(uuid4()) if team else None
    if team:
        await _seed_team(db, team_id=team_id, name="Demo", owner_id=user["id"])
    source = await create_source(db, source_type="twitch", url=VOD)
    planned = plan_recording(seconds, 3600, 90)
    tasks, session_id = [], None
    for part in planned:
        task = await TaskRepository.create_task(
            db, user["id"], source["id"], source_duration_seconds=part.billed_seconds, charge_minutes=True,
            team_id=team_id, source_metadata={"whole_video_part": part.number},
        )
        tasks.append(task)
        if session_id is None:
            session_id = await live_sessions.start_recording_session(
                db, user_id=user["id"], team_id=team_id, platform="twitch", url=VOD, recording_id="2000000002",
                title="Demo", recording_seconds=seconds, part_seconds=3600, options={}, first=part, first_task_id=task,
            )
            session = await live_sessions.load_session(db, session_id, user["id"], team_id)
        else:
            await live_sessions._record_part(
                db, session, part.number,
                {"task_id": task, "live": {"start_seconds": part.start, "end_seconds": part.end}}, part.start,
            )
    if end:
        await live_sessions.stop_session(db, session_id, "complete", status="ended")
    await db.execute(text("UPDATE tasks SET status = 'processing' WHERE user_id = :u"), {"u": user["id"]})
    await db.commit()
    return tasks, session_id, user["id"], team_id


async def credits(db, tasks):
    return [await credited_minutes(db, task) for task in tasks]


@pytest.mark.parametrize("order", [(0, 1, 2, 3), (3, 2, 1, 0), (2, 0, 3, 1)])
@pytest.mark.parametrize("team", [False, True])
async def test_a_recording_in_parts_is_credited_once_as_one_video(db_session, order, team):
    db = db_session
    tasks, session_id, user, team_id = await recording(db, team=team)
    assert len(tasks) == 4
    # Part 1 was charged in an earlier allowance window than the others.
    now = datetime.now(timezone.utc)
    await db.execute(
        text("UPDATE minute_usage_events SET created_at = :at WHERE task_id = :id"),
        {"at": now - timedelta(days=30), "id": tasks[0]},
    )
    await db.commit()
    for position in order[:-1]:
        assert await complete(db, tasks[position], 60)
        assert await credits(db, tasks) == [0, 0, 0, 0]
    # Deleting a finished part neither blocks nor changes the credit.
    await db.execute(text("DELETE FROM tasks WHERE id = :id"), {"id": tasks[order[0]]})
    await db.commit()
    assert await complete(db, tasks[order[-1]], 60)
    # 240 minutes cost 180: 60, 58, 58 and 64 minutes at one minute per 80 seconds.
    assert await credits(db, tasks) == [15, 14, 15, 16]

    billing = BillingService(db)
    before = await billing._count_usage(user, now - timedelta(days=31), now - timedelta(days=29), team_id=team_id)
    current = await billing._count_usage(user, now - timedelta(days=1), now + timedelta(days=1), team_id=team_id)
    assert before == (1, 45) and current == (3, 135)

    # Nothing that runs again changes it.
    await live_sessions.stop_session(db, session_id, "complete", status="ended")
    assert not await complete(db, tasks[order[-1]], 60)
    assert sum(await credits(db, tasks)) == 60


@pytest.mark.parametrize("seconds,outputs,credit", [
    (200 * 60, (60,) * 4, 50),  # no single part crosses the hour threshold
    (5 * 3600, (60,) * 5, 75),
    (6 * 3600, (60,) * 7, 90),
    (FOUR_HOURS, (1200, 60, 60, 60), 60),  # part 1 alone is over 10%, the video isn't
    (FOUR_HOURS, (360, 360, 360, 360), 0),  # exactly 10%
    (FOUR_HOURS, (360, 360, 360, 359.9), 60),
    (FOUR_HOURS, (60, None, 60, 60), 0),  # one part's original output is unknown
    (FOUR_HOURS + 0.5, (60, 60, 60, 60), 60),  # 241 started minutes cost 181
])
async def test_recording_credit_boundaries(db_session, seconds, outputs, credit):
    tasks, _, _, _ = await recording(db_session, seconds=seconds)
    for task, output in zip(tasks, outputs, strict=True):
        assert await complete(db_session, task, output)
    assert sum(await credits(db_session, tasks)) == credit


async def test_parts_that_finish_before_their_session_are_credited_when_it_ends(db_session):
    db = db_session
    tasks, session_id, _, _ = await recording(db, end=False)
    # The cron stopped between creating the last part and recording it.
    await db.execute(
        text("UPDATE live_sessions SET covered_until_seconds = 10680, parts_created = 3 WHERE id = :id"), {"id": session_id},
    )
    await db.execute(text("DELETE FROM live_session_parts WHERE task_id = :id"), {"id": tasks[-1]})
    await db.commit()
    for task in tasks:
        assert await complete(db, task, 60)
    # The last part bills 64 minutes, but never counts as a long video of its own.
    assert await credits(db, tasks) == [0, 0, 0, 0]
    await live_sessions._insert_part(db, session_id, 4, tasks[-1], 10560, FOUR_HOURS)
    await db.execute(
        text("UPDATE live_sessions SET covered_until_seconds = 14400, parts_created = 4 WHERE id = :id"), {"id": session_id},
    )
    await live_sessions.stop_session(db, session_id, "complete", status="ended")
    assert sum(await credits(db, tasks)) == 60


async def test_a_stopped_recording_is_not_credited(db_session):
    db = db_session
    tasks, session_id, _, _ = await recording(db, end=False)
    await db.execute(text("DELETE FROM tasks WHERE id = :id"), {"id": tasks.pop()})
    await db.execute(text("DELETE FROM live_session_parts WHERE task_id IS NULL AND session_id = :id"), {"id": session_id})
    await db.execute(
        text("UPDATE live_sessions SET covered_until_seconds = 10680, parts_created = 3 WHERE id = :id"), {"id": session_id},
    )
    await db.commit()
    await live_sessions.stop_session(db, session_id, "user")
    for task in tasks:
        assert await complete(db, task, 60)
    assert await credits(db, tasks) == [0, 0, 0]


@pytest.mark.parametrize("team", [False, True])
async def test_a_refunded_part_holds_the_credit_until_its_retry_completes(db_session, team):
    db = db_session
    tasks, _, user, team_id = await recording(db, team=team)
    await TaskRepository.update_task_status(db, tasks[1], "error")
    for position in (0, 2, 3):
        assert await complete(db, tasks[position], 60)
    assert await credits(db, tasks) == [0, 0, 0, 0]
    await reactivate_minute_usage(db, user, tasks[1], team_id=team_id)
    await TaskRepository.update_task_status(db, tasks[1], "processing")
    assert await credits(db, tasks) == [0, 0, 0, 0]
    assert await complete(db, tasks[1], 60)
    assert sum(await credits(db, tasks)) == 60


@pytest.mark.parametrize("last_step", ["part", "session"])
async def test_the_last_two_steps_at_once_credit_a_recording_once(db_session, initialized_database, last_step):
    tasks, session_id, _, _ = await recording(db_session, end=last_step == "part")
    if last_step == "session":
        # Not finished until the session says so.
        await db_session.execute(text("UPDATE live_sessions SET covered_until_seconds = 14000 WHERE id = :id"), {"id": session_id})
        await db_session.commit()
    remaining = tasks[2:] if last_step == "part" else tasks[3:]
    for task in tasks[:-len(remaining)]:
        assert await complete(db_session, task, 60)
    sessions = async_sessionmaker(initialized_database, expire_on_commit=False)
    async with sessions() as first, sessions() as second:
        async with task_edit_transaction(first, tasks[-1], processing=True):
            # Holds its commit back while the other step runs.
            assert await complete(first, tasks[-1], 60)
            other = asyncio.create_task(
                complete(second, tasks[2], 60) if last_step == "part"
                else live_sessions.stop_session(second, session_id, "complete", status="ended")
            )
            await asyncio.sleep(0.2)
            assert not other.done()
        await asyncio.wait_for(other, 5)
    assert sum(await credits(db_session, tasks)) == 60


async def test_completing_and_cancelling_parts_at_once(db_session, initialized_database):
    sessions = async_sessionmaker(initialized_database, expire_on_commit=False)
    for _ in range(5):
        tasks, _, _, _ = await recording(db_session)

        async def finish(task):
            async with sessions() as db:
                return await complete(db, task, 60)

        async def cancel(task):
            async with sessions() as db:
                return await TaskRepository.update_task_status(
                    db, task, "cancelled", expected_statuses=["queued", "processing"],
                )

        *_, finished, cancelled = await asyncio.wait_for(
            asyncio.gather(*(finish(task) for task in tasks), cancel(tasks[-1])), 10,
        )
        assert finished != cancelled
        assert sum(await credits(db_session, tasks)) == (60 if finished else 0)


async def test_every_part_the_api_and_cron_create_waits_for_the_whole_video(
    client, db_session, creator, hosted, vod_length, initialized_database, monkeypatch  # noqa: F811
):
    # Two-hour parts: each would qualify on its own.
    monkeypatch.setattr(hosted, "whole_video_part_seconds", 7200)
    vod_length.return_value = {"duration": 8 * 3600.0, "title": "Demo stream"}
    started = await client.post(
        "/tasks/", json={"source": {"url": VOD, "parts": "all"}}, headers=headers_for(creator["id"]),
    )
    assert started.status_code == 200, started.text
    first, session_id = started.json()["task_id"], started.json()["parts"]["session_id"]
    await db_session.execute(text("UPDATE tasks SET status = 'processing' WHERE id = :id"), {"id": first})
    await db_session.commit()
    assert await complete(db_session, first, 60)
    assert await credited_minutes(db_session, first) == 0

    maker = async_sessionmaker(initialized_database, expire_on_commit=False)
    while (await live_sessions.advance_live_sessions(maker))["due"]:
        await db_session.execute(text("UPDATE live_sessions SET next_check_at = NOW() WHERE id = :id"), {"id": session_id})
        await db_session.commit()
    tasks = [part["task_id"] for part in await live_sessions.session_parts(db_session, session_id)]
    assert len(tasks) > 2
    await db_session.execute(text("UPDATE tasks SET status = 'processing' WHERE status = 'queued' AND user_id = :u"), {"u": creator["id"]})
    await db_session.commit()
    marked = (await db_session.execute(text("""
        SELECT array_agg((source_metadata->>'whole_video_part')::int ORDER BY created_at) FROM tasks WHERE user_id = :u
    """), {"u": creator["id"]})).scalar_one()
    assert marked == list(range(1, len(tasks) + 1))
    for task in tasks[1:]:
        assert sum(await credits(db_session, tasks)) == 0
        assert await complete(db_session, task, 60)
    assert sum(await credits(db_session, tasks)) == 120

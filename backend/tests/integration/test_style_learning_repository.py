"""The learning run's rows: one open run, a worker that was replaced can't write, and keys that expire."""

import pytest
from sqlalchemy import text

from src.repositories.style_learning_repository import DuplicateClip, RunFull, StyleLearningRepository as Repo
from tests.fixtures.factories import create_user


async def a_run(db, user="learner-1", clips=3):
    await create_user(db, user_id=user)
    run = await Repo.create_run(db, user, None, "en")
    for index in range(clips):
        await add(db, run["id"], index)
    return run


async def add(db, run_id, index):
    return await Repo.add_clip(
        db, run_id, clip_id=f"{run_id[:20]}-clip-{index}", filename=f"clip-{index}.mp4", added_by="person",
        sha256=f"{index:064d}", reference=f"s3://media/learning/{index}.mp4", size_bytes=10, duration_seconds=20.0,
        width=1080, height=1920, poster=b"jpeg",
    )


async def test_a_person_has_one_open_run_and_a_clip_is_added_once(db_session):
    run = await a_run(db_session)
    assert (await Repo.create_run(db_session, "learner-1", None, "de"))["id"] == run["id"]
    with pytest.raises(DuplicateClip):
        await add(db_session, run["id"], 0)
    assert await Repo.get_run(db_session, run["id"], user_id="somebody-else") is None
    assert await Repo.move_run(db_session, run["id"], from_=["adding"], to="learning")
    assert not await Repo.move_run(db_session, run["id"], from_=["adding"], to="learning")
    with pytest.raises(RunFull):
        await add(db_session, run["id"], 9)
    assert await Repo.remove_clip(db_session, run["id"], f"{run['id'][:20]}-clip-0") is None


async def test_a_worker_that_was_replaced_writes_nothing(db_session):
    run = await a_run(db_session)
    clips = [clip["id"] for clip in await Repo.clips(db_session, run["id"])]
    await Repo.move_run(db_session, run["id"], from_=["adding"], to="learning")
    first = await Repo.claim_run(db_session, run["id"])
    assert first == 1 and await Repo.claim_run(db_session, run["id"]) is None
    await db_session.execute(text("UPDATE style_learning_runs SET heartbeat_at = NOW() - INTERVAL '10 minutes'"))
    await db_session.commit()
    assert [row["id"] for row in await Repo.stalled_runs(db_session)] == [run["id"]]
    second = await Repo.claim_run(db_session, run["id"])
    style = {"name": "Quiet", "settings": {"clip_length": "short"}, "limits": ["Hand-drawn arrows"], "clip_ids": clips[:2]}
    assert not await Repo.beat(db_session, run["id"], first)
    assert not await Repo.finish_run(db_session, run["id"], first, [style])
    assert await Repo.beat(db_session, run["id"], second)
    assert await Repo.finish_run(db_session, run["id"], second, [style])
    view = await Repo.run_view(db_session, await Repo.get_run(db_session, run["id"]))
    assert view["status"] == "ready" and view["styles"][0]["settings"] == {"clip_length": "short"}
    assert [clip["group"] for clip in view["clips"]] == [0, 0, None]
    assert "reference" not in view["clips"][0] and view["clips"][0]["has_poster"]


async def test_keys_expire_and_only_the_newest_are_kept(db_session):
    run = await a_run(db_session, clips=0)
    for index in range(3):
        await Repo.add_key(db_session, run["id"], f"hash-{index}", hours=24, keep=2)
    assert (await Repo.run_for_key(db_session, "hash-2"))["id"] == run["id"]
    left = (await db_session.execute(text("SELECT COUNT(*) FROM style_learning_keys"))).scalar_one()
    assert left == 2
    await db_session.execute(text("UPDATE style_learning_keys SET expires_at = NOW() - INTERVAL '1 second'"))
    await db_session.commit()
    assert await Repo.run_for_key(db_session, "hash-2") is None

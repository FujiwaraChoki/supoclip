"""Learn from your clips over its real routes: who may, what is taken, the agent's key, starting, saving and deletion."""

import asyncio
import hashlib
import hmac
import json
import re
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import uvicorn
from httpx import AsyncClient
from sqlalchemy import text
from sse_starlette.sse import AppStatus

from src.config import get_config
from src.database import AsyncSessionLocal
from src.media_replication import ReplicatedMediaClient
from src.media_storage import MediaStorage, owner_key
from src.repositories.style_learning_repository import StyleLearningRepository as Repo
from src.services.email_service import SesEmailService
from src.services.style_learning_email_service import _TEXTS, StyleLearningEmailService
from src.style_learning import events, learner, notify, upkeep
from src.style_learning.contracts import LOCALES, RUNS_PER_DAY
from src.style_learning.media import look_at
from src.workers import media_cleanup
from src.workers.job_queue import DuplicateJobError, JobQueue
from tests.fixtures.factories import create_user
from tests.unit.test_brand_logo import picture
from tests.unit.test_media_replication import Store

ME = "learner-me"


def signed(user_id=ME, team_id=None):
    stamp = str(int(time.time()))
    payload = f"{user_id}:{team_id}:{stamp}" if team_id else f"{user_id}:{stamp}"
    headers = {"x-supoclip-user-id": user_id, "x-supoclip-ts": stamp,
               "x-supoclip-signature": hmac.new(b"test-backend-auth-secret", payload.encode(), hashlib.sha256).hexdigest()}
    return {**headers, **({"x-supoclip-team-id": team_id} if team_id else {})}


@pytest.fixture(scope="session")
def films(tmp_path_factory):
    """Short synthetic clips, each a different file."""
    folder = tmp_path_factory.mktemp("films")

    def make(name, *options):
        path = folder / name
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *options, str(path)], check=True)
        return path

    picture = "testsrc2=size=180x320:rate=10"
    films = {str(tone): make(f"clip-{tone}.mp4", "-f", "lavfi", "-i", picture, "-t", "4", "-vf", f"hue=h={tone * 60}",
                             "-pix_fmt", "yuv420p") for tone in range(4)}
    films["short"] = make("short.mp4", "-f", "lavfi", "-i", picture, "-t", "1", "-pix_fmt", "yuv420p")
    films["long"] = make("long.mp4", "-f", "lavfi", "-i", "color=red:size=32x32:rate=1", "-t", "302", "-pix_fmt", "yuv420p")
    films["phone.mov"] = make("phone.mov", "-f", "lavfi", "-i", picture, "-t", "4", "-pix_fmt", "yuv420p")
    films["late"] = make("late.mp4", "-f", "lavfi", "-i", "color=black:size=180x320:rate=10:duration=3.5", "-f", "lavfi",
                         "-i", "color=white:size=180x320:rate=10:duration=6.5", "-filter_complex", "concat=n=2",
                         "-pix_fmt", "yuv420p")
    films["audio"] = make("audio.mp4", "-f", "lavfi", "-i", "sine=duration=4", "-c:a", "aac")
    cover = make("cover.png", "-f", "lavfi", "-i", picture, "-frames:v", "1")
    films["cover"] = make("cover.m4a", "-f", "lavfi", "-i", "sine=duration=4", "-i", str(cover), "-map", "0", "-map", "1",
                          "-c:a", "aac", "-c:v", "png", "-disposition:v", "attached_pic")
    films["text"] = folder / "text.mp4"
    films["text"].write_text("Not a video at all.\n" * 50)
    films["playlist"] = folder / "playlist.m3u8"
    films["playlist"].write_text(
        f"#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\nfile://{films['0']}\n#EXT-X-ENDLIST\n")
    films["concat"] = folder / "concat.mp4"
    films["concat"].write_text(f"ffconcat version 1.0\nfile {films['0'].name}\n")
    films["empty"] = folder / "empty.mp4"
    films["empty"].touch()
    return films


@pytest.fixture
async def redis(app, monkeypatch):
    """The real Redis, with nothing of this feature in it."""
    monkeypatch.setattr(JobQueue, "_pool", None)
    pool = await JobQueue.get_pool()

    async def empty():
        if keys := await pool.keys("style-learning:*"):
            await pool.delete(*keys)

    await empty()
    yield pool
    await empty()
    await JobQueue.close_pool()


@pytest.fixture
async def learning(app, client, db_session, feature_flag, monkeypatch, tmp_path, redis):
    """The feature on for ``ME``, its files in a folder of their own, and the queue a list."""
    monkeypatch.setattr("src.media.fleece.available", lambda *_: True)
    get_config().anthropic_api_key = "test"
    get_config().temp_dir = str(tmp_path)
    await feature_flag("learn_from_clips", web_enabled=True)
    await feature_flag("fleece", web_enabled=False, admins_bypass=False)
    for user in (ME, "learner-other"):
        await create_user(db_session, user_id=user, name="Test Person")
    await db_session.execute(text("UPDATE users SET fleece_enabled_at = NOW() WHERE id LIKE 'learner-%'"))
    await db_session.execute(text("DELETE FROM media_deletions"))
    await db_session.commit()
    queued = []

    async def enqueue(run_id, attempts):
        queued.append((run_id, attempts))

    monkeypatch.setattr(learner, "enqueue_learning", enqueue)
    yield SimpleNamespace(queued=queued, folder=tmp_path / "learning")
    await db_session.rollback()
    await db_session.execute(text("DELETE FROM users WHERE id LIKE 'learner-%'"))
    await db_session.execute(text("DELETE FROM media_deletions"))
    await db_session.commit()


async def new_run(client, headers=None, **body):
    response = await client.post("/style-learning/runs", headers=headers or signed(), json={"locale": "en", **body})
    assert response.status_code == 200, response.text
    return response.json()["run"]


async def send(client, run, film, headers=None, name="My clip.mp4", path=None):
    return await client.post(path or f"/style-learning/runs/{run['id']}/clips", headers=headers or signed(),
                             files={"file": (name, Path(film).read_bytes(), "video/mp4")})


async def run_with_clips(client, films, count=3):
    run = await new_run(client)
    for index in range(count):
        assert (response := await send(client, run, films[str(index)])).status_code == 201, response.text
    return run


async def ready_run(client, films, db, names=("Quiet", "Loud")):
    run = await run_with_clips(client, films)
    assert (await client.post(f"/style-learning/runs/{run['id']}/start", headers=signed())).status_code == 202
    attempt = await Repo.claim_run(db, run["id"])
    clips = [clip["id"] for clip in await Repo.clips(db, run["id"])]
    assert await Repo.finish_run(db, run["id"], attempt, [
        {"name": name, "settings": {"clip_length": "short"}, "limits": [], "clip_ids": clips if not index else []}
        for index, name in enumerate(names)])
    return (await client.get(f"/style-learning/runs/{run['id']}", headers=signed())).json()["run"]


def code(response):
    return response.status_code, response.json()["detail"]["code"]


async def presets_of(db, owner="user_id", value=ME):
    result = await db.execute(text(f"SELECT name FROM clip_presets WHERE {owner} = :v ORDER BY name"), {"v": value})
    names = list(result.scalars())
    await db.rollback()
    return names


# ------------------------------------------------------------------ who


async def test_accounts_without_it_see_nothing_and_never_an_error(client, learning, db_session, feature_flag):
    await db_session.execute(text("UPDATE users SET fleece_enabled_at = NULL WHERE id = :id"), {"id": ME})
    await db_session.commit()
    response = await client.get("/style-learning", headers=signed())
    assert (response.status_code, response.json()) == (200, {"enabled": False, "run": None, "after": "0-0"})
    assert code(await client.post("/style-learning/runs", headers=signed(), json={})) == (404, "NOT_AVAILABLE")
    assert code(await client.post("/style-learning/correct", headers=signed(), json={})) == (404, "NOT_AVAILABLE")


async def test_a_run_belongs_to_one_person(client, learning, films):
    run = await run_with_clips(client, films, 1)
    clip = (await client.get("/style-learning", headers=signed())).json()["run"]["clips"][0]["id"]
    assert (await new_run(client))["id"] == run["id"]
    other = signed("learner-other")
    base = f"/style-learning/runs/{run['id']}"
    for method, path in [("GET", ""), ("DELETE", ""), ("POST", "/key"), ("POST", "/start"), ("POST", "/save"),
                         ("GET", "/events"), ("DELETE", f"/clips/{clip}"), ("GET", f"/clips/{clip}/poster"),
                         ("GET", f"/clips/{clip}/video"), ("PATCH", f"/styles/{uuid4()}")]:
        response = await client.request(method, base + path, headers=other, **({"json": {}} if method == "PATCH" else {}))
        assert code(response) == (404, "NOT_FOUND"), (method, path)
    assert code(await send(client, run, films["1"], headers=other)) == (404, "NOT_FOUND")


async def test_keys_open_one_door_each(app, client, learning, films, db_session):
    run = await new_run(client)
    answer = await client.post(f"/style-learning/runs/{run['id']}/key", headers=signed())
    assert answer.status_code == 201 and answer.json()["key"].startswith("slk_") and len(answer.json()["key"]) == 47
    key = {"Authorization": f"Bearer {answer.json()['key']}"}
    stored = (await db_session.execute(text("SELECT key_hash FROM style_learning_keys"))).scalar_one()
    assert stored == hashlib.sha256(answer.json()["key"].encode()).hexdigest()
    await db_session.rollback()
    assert (await client.get("/learn", headers=key)).json() == {
        "status": "adding", "clips": [], "min_clips": 3, "max_clips": 20, "max_clip_bytes": 300 * 1024 * 1024}

    for method, path in [("GET", "/tasks/"), ("POST", "/tasks/"), ("GET", "/fonts"), ("POST", "/upload"),
                         ("GET", "/presets"), ("POST", "/presets"), ("GET", "/api-keys/"), ("GET", "/social/connections"),
                         ("GET", "/agent/status"), ("GET", "/style-learning"), ("GET", f"/style-learning/runs/{run['id']}"),
                         ("POST", f"/style-learning/runs/{run['id']}/start")]:
        for headers in (key, {"x-api-key": key["Authorization"][7:]}):
            response = await client.request(method, path, headers=headers, **(
                {"json": {"source": {"url": "https://example.com/video"}}} if method == "POST" else {}))
            assert response.status_code == 401, (method, path, response.text)

    # On every other page the key is worth no more than no key at all.
    checked = 0
    for route in app.routes:
        if "GET" in (getattr(route, "methods", None) or ()) and route.path != "/learn":
            path = re.sub(r"\{[^}]+\}", str(uuid4()), route.path)
            with_key = await client.get(path, headers=key)
            assert with_key.status_code >= 400 or with_key.status_code == (await client.get(path)).status_code, path
            checked += 1
    assert checked > 80

    api_key = "sk_" + "a" * 40
    await db_session.execute(text("""INSERT INTO api_keys (id, user_id, name, key_hash, key_prefix)
                                     VALUES (:id, :user, 'test', :hash, 'sk_aaaa')"""),
                             {"id": str(uuid4()), "user": ME, "hash": hashlib.sha256(api_key.encode()).hexdigest()})
    await db_session.commit()
    assert (await client.get("/tasks/", headers={"Authorization": f"Bearer {api_key}"})).status_code == 200
    for bearer in ("sda_" + "a" * 40, "slk_" + "a" * 43):
        for path in ("/style-learning", "/learn"):
            assert (await client.get(path, headers={"Authorization": f"Bearer {bearer}"})).status_code == 401
    # The person's own API key is the person, but no learn key.
    own = {"Authorization": f"Bearer {api_key}"}
    assert (await client.get("/learn", headers=own)).status_code == 401
    assert (await client.get("/style-learning", headers=own)).json()["run"]["id"] == run["id"]
    notes = f"/style-learning/runs/{run['id']}/notes"
    assert (await client.post(notes, headers=own, json={"notes": "Bigger captions"})).json() == {"ok": True}
    assert (await client.get("/style-learning", headers=signed())).json()["run"]["agent_notes"] == "Bigger captions"
    assert code(await client.post(notes, headers=own, json={"notes": " "})) == (422, "INVALID_NOTES")
    # A session is not a learn key either.
    assert (await client.get("/learn", headers=signed())).status_code == 401


async def test_a_key_dies_with_its_run_its_day_and_its_owners_rights(client, learning, films, db_session):
    run = await run_with_clips(client, films)
    key = {"Authorization": "Bearer " + (await client.post(f"/style-learning/runs/{run['id']}/key", headers=signed())).json()["key"]}

    async def with_change(there, back):
        await db_session.execute(text(there))
        await db_session.commit()
        response = await client.get("/learn", headers=key)
        await db_session.execute(text(back))
        await db_session.commit()
        return code(response)

    mine = f"WHERE id = '{ME}'"
    assert await with_change(f"UPDATE users SET suspended_at = NOW() {mine}",
                             f"UPDATE users SET suspended_at = NULL {mine}") == (403, "ACCOUNT_SUSPENDED")
    assert await with_change(f"UPDATE users SET fleece_enabled_at = NULL {mine}",
                             f"UPDATE users SET fleece_enabled_at = NOW() {mine}") == (404, "NOT_AVAILABLE")
    assert await with_change("UPDATE style_learning_keys SET expires_at = NOW()",
                             "UPDATE style_learning_keys SET expires_at = NOW() + INTERVAL '1 hour'") == (401, "KEY_NOT_VALID")
    assert (await client.get("/learn", headers=key)).status_code == 200
    await client.post(f"/style-learning/runs/{run['id']}/start", headers=signed())
    for method, path in (("GET", "/learn"), ("POST", "/learn/done"), ("POST", "/learn/clips")):
        assert code(await client.request(method, path, headers=key)) == (401, "KEY_NOT_VALID")


async def test_the_agent_adds_clips_and_notes_that_show_up_at_once(client, learning, films, redis):
    run = await new_run(client)
    key = {"Authorization": "Bearer " + (await client.post(f"/style-learning/runs/{run['id']}/key", headers=signed())).json()["key"]}
    after = (await client.get("/style-learning", headers=signed())).json()["after"]
    assert (await send(client, run, films["0"], headers=key, path="/learn/clips")).status_code == 201
    assert (await client.post("/learn/notes", headers=key, json={"notes": "The yellow ones did best."})).status_code == 200
    assert code(await client.post("/learn/notes", headers=key, json={"notes": "x" * 4001})) == (422, "INVALID_NOTES")
    assert (await client.post("/learn/done", headers=key)).status_code == 200
    entries = await redis.xrange(events.stream_key(run["id"]), f"({after}")
    seen = [(fields[b"event"].decode(), json.loads(fields[b"data"])) for _id, fields in entries]
    assert [event for event, _ in seen] == ["clip", "run", "run"]
    assert seen[0][1]["clip"]["added_by"] == "agent" and "reference" not in seen[0][1]["clip"]
    assert seen[2][1]["run"]["agent_done"] and seen[2][1]["run"]["agent_notes"] == "The yellow ones did best."
    assert (await client.get("/learn", headers=key)).json()["clips"] == [{"filename": "My clip.mp4", "status": "added"}]


# ------------------------------------------------------------------ clips


async def test_a_clip_is_kept_with_a_small_poster_and_plays_in_ranges(client, learning, films):
    run = await new_run(client)
    answer = await send(client, run, films["phone.mov"], name="../../etc/Räume.mov")
    assert answer.status_code == 201, answer.text
    clip = answer.json()["clip"]
    assert clip["filename"] == "Räume.mov"
    assert (clip["width"], clip["height"], clip["duration_seconds"]) == (180, 320, 4.0)
    assert clip["has_poster"] and clip["has_video"] and clip["added_by"] == "person"
    assert [path.name for path in learning.folder.iterdir()] == [f"{clip['id']}.mp4"]

    base = f"/style-learning/runs/{run['id']}/clips/{clip['id']}"
    poster = await client.get(f"{base}/poster", headers=signed())
    assert poster.headers["content-type"] == "image/jpeg" and poster.content[:2] == b"\xff\xd8"
    assert len(poster.content) <= 256 * 1024 and poster.headers["cache-control"].startswith("private")
    video = await client.get(f"{base}/video", headers={**signed(), "Range": "bytes=0-99"})
    assert video.status_code == 206 and video.content == films["phone.mov"].read_bytes()[:100]
    assert video.headers["x-content-type-options"] == "nosniff" and video.headers["cache-control"] == "private, no-store"
    assert video.headers["content-type"] == "video/mp4"


async def test_a_poster_is_not_the_black_beginning(client, learning, films):
    import cv2
    import numpy as np

    run = await new_run(client)
    clip = (await send(client, run, films["late"])).json()["clip"]
    poster = await client.get(f"/style-learning/runs/{run['id']}/clips/{clip['id']}/poster", headers=signed())
    assert cv2.imdecode(np.frombuffer(poster.content, np.uint8), cv2.IMREAD_COLOR).mean() > 200


@pytest.mark.parametrize("film, expected", [
    ("text", "NOT_A_VIDEO"), ("audio", "NOT_A_VIDEO"), ("cover", "NOT_A_VIDEO"), ("playlist", "NOT_A_VIDEO"),
    ("concat", "NOT_A_VIDEO"), ("empty", "NOT_A_VIDEO"), ("short", "CLIP_LENGTH"), ("long", "CLIP_LENGTH"),
])
async def test_a_bad_file_leaves_nothing_behind(client, learning, films, film, expected):
    run = await new_run(client)
    assert code(await send(client, run, films[film])) == (422, expected)
    assert not any(learning.folder.iterdir())
    assert (await client.get(f"/style-learning/runs/{run['id']}", headers=signed())).json()["run"]["clips"] == []


def test_a_playlist_is_not_opened_whatever_its_name(films):
    """ffprobe on its own opens the file the playlist names."""
    opened = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries", "format=duration",
                             str(films["playlist"])], capture_output=True)
    assert opened.returncode == 0 and b"duration=4" in opened.stdout
    assert look_at(films["playlist"]).code == "NOT_A_VIDEO"


async def test_too_large_twice_and_full(client, learning, films, monkeypatch):
    run = await new_run(client)
    assert (await send(client, run, films["0"])).status_code == 201
    assert code(await send(client, run, films["0"], name="other name.mp4")) == (409, "DUPLICATE_CLIP")
    monkeypatch.setattr("src.style_learning.media.MAX_CLIP_BYTES", 1000)
    monkeypatch.setattr("src.api.routes.style_learning.MAX_CLIP_BYTES", 1000)
    assert code(await send(client, run, films["1"])) == (413, "CLIP_TOO_LARGE")
    monkeypatch.setattr("src.media.upload_limits.MULTIPART_FRAMING_BYTES", 0)
    monkeypatch.setattr("src.api.routes.media.MULTIPART_FRAMING_BYTES", 0)
    assert code(await send(client, run, films["1"])) == (413, "CLIP_TOO_LARGE")
    monkeypatch.undo()


async def test_a_run_takes_so_many_clips_also_at_the_same_time(client, learning, films, monkeypatch):
    run = await new_run(client)
    monkeypatch.setattr("src.repositories.style_learning_repository.MAX_CLIPS", 2)
    answers = await asyncio.gather(*(send(client, run, films[str(index)]) for index in range(4)))
    assert sorted(answer.status_code for answer in answers) == [201, 201, 409, 409]
    assert {code(answer)[1] for answer in answers if answer.status_code == 409} == {"RUN_FULL"}
    assert len(list(learning.folder.iterdir())) == 2


async def test_no_connection_is_held_during_an_upload(client, learning, films, database_engine, monkeypatch):
    run = await new_run(client)
    held = []
    from src.style_learning import media

    look = media.look_at

    def counting(path):
        held.append(database_engine.pool.checkedout())
        return look(path)

    before = database_engine.pool.checkedout()
    monkeypatch.setattr(media, "look_at", counting)
    assert (await send(client, run, films["0"])).status_code == 201
    assert held == [before]


@pytest.fixture(params=["plain", "replicated"])
def bucket(request, monkeypatch, tmp_path):
    """Object storage in memory, behind the plain client and the one that writes to two stores."""
    from src.media_replication_ledger import MemoryLedger

    config = get_config()
    config.media_storage, config.media_s3_bucket = "s3", "test-media"
    stores = [Store("aws")] + ([Store("r2")] if request.param == "replicated" else [])
    client = stores[0] if request.param == "plain" else ReplicatedMediaClient(
        *stores, "test-media", "replica", tmp_path / "ledger", ledger=MemoryLedger())
    monkeypatch.setattr(MediaStorage, "client", property(lambda self: client))
    yield stores
    config.media_storage = "local"


async def test_in_a_bucket_a_clip_has_its_own_key_and_a_signed_address(client, learning, films, bucket, db_session):
    run = await new_run(client)
    answer = await send(client, run, films["0"])
    assert answer.status_code == 201, answer.text
    clip = answer.json()["clip"]
    for store in bucket:
        assert list(store.objects) == [f"media/learning/{owner_key(ME)}/{run['id']}/{clip['id']}.mp4"]
    assert not any(learning.folder.iterdir())
    video = await client.get(f"/style-learning/runs/{run['id']}/clips/{clip['id']}/video", headers=signed())
    assert video.status_code == 307 and clip["id"] in video.headers["location"]
    assert code(await send(client, run, films["text"])) == (422, "NOT_A_VIDEO")
    assert len(bucket[0].objects) == 1
    assert (await client.delete(f"/style-learning/runs/{run['id']}/clips/{clip['id']}", headers=signed())).status_code == 204
    await media_cleanup.drain_deletions(db_session, MediaStorage())
    assert all(store.objects == {} for store in bucket)


async def test_a_bucket_that_is_down_leaves_nothing_behind(client, learning, films, bucket):
    run = await new_run(client)
    for store in bucket:
        store.failure = "ServiceUnavailable"
    assert code(await send(client, run, films["0"])) == (503, "STORAGE_UNAVAILABLE")
    assert not any(learning.folder.iterdir())
    assert (await client.get(f"/style-learning/runs/{run['id']}", headers=signed())).json()["run"]["clips"] == []


# ------------------------------------------------------------------ starting


async def test_starting_needs_clips_and_happens_once(client, learning, films):
    run = await run_with_clips(client, films, 2)
    path = f"/style-learning/runs/{run['id']}/start"
    assert code(await client.post(path, headers=signed())) == (422, "NOT_ENOUGH_CLIPS")
    assert (await send(client, run, films["2"])).status_code == 201
    answers = await asyncio.gather(*(client.post(path, headers=signed()) for _ in range(4)))
    assert [answer.status_code for answer in answers] == [202] * 4
    assert {answer.json()["run"]["status"] for answer in answers} == {"learning"}
    assert learning.queued == [(run["id"], 0)]
    clip = answers[0].json()["run"]["clips"][0]["id"]
    assert code(await client.delete(f"/style-learning/runs/{run['id']}/clips/{clip}", headers=signed())) == (409, "RUN_MOVED_ON")
    assert code(await send(client, run, films["3"])) == (409, "RUN_FULL")


async def test_a_queue_that_is_down_gives_the_run_back(client, learning, films, monkeypatch):
    run = await run_with_clips(client, films)
    key = {"Authorization": "Bearer " + (await client.post(f"/style-learning/runs/{run['id']}/key", headers=signed())).json()["key"]}

    async def down(*_):
        raise ConnectionError

    monkeypatch.setattr(learner, "enqueue_learning", down)
    assert code(await client.post(f"/style-learning/runs/{run['id']}/start", headers=signed())) == (503, "LEARNER_UNAVAILABLE")
    after = (await client.get(f"/style-learning/runs/{run['id']}", headers=signed())).json()["run"]
    assert (after["status"], after["started_at"]) == ("adding", None)
    assert (await client.get("/learn", headers=key)).status_code == 200


async def test_three_learnings_a_day_and_a_failed_one_may_repeat(client, learning, films, db_session):
    for number in range(RUNS_PER_DAY):
        run = await run_with_clips(client, films)
        path = f"/style-learning/runs/{run['id']}"
        assert (await client.post(f"{path}/start", headers=signed())).status_code == 202
        if number < RUNS_PER_DAY - 1:
            assert (await client.delete(path, headers=signed())).status_code == 204
    # The third is the last one, but it failed: that isn't a fourth.
    assert await Repo.claim_run(db_session, run["id"]) == 1
    assert await Repo.move_run(db_session, run["id"], from_=["learning"], to="failed", error_code="no_styles")
    again = await client.post(f"{path}/start", headers=signed())
    assert again.status_code == 202 and again.json()["run"]["error_code"] is None
    assert learning.queued[-1] == (run["id"], 3)
    # The worker of the first start is no longer anybody.
    assert not await Repo.beat(db_session, run["id"], 1)
    await client.delete(path, headers=signed())
    run = await run_with_clips(client, films)
    assert code(await client.post(f"/style-learning/runs/{run['id']}/start", headers=signed())) == (429, "DAILY_LIMIT")


async def test_runs_that_stall_are_handed_on_and_then_given_up(client, learning, films, db_session, monkeypatch):
    run = await run_with_clips(client, films)
    await client.post(f"/style-learning/runs/{run['id']}/start", headers=signed())
    learning.queued.clear()
    finished = []

    async def told(_db, failed):
        finished.append((failed["id"], failed["status"], failed["error_code"]))

    monkeypatch.setattr(notify, "run_finished", told)

    async def a_worker_vanishes():
        assert await Repo.claim_run(db_session, run["id"])
        await db_session.execute(text("UPDATE style_learning_runs SET heartbeat_at = NOW() - INTERVAL '5 minutes'"))
        await db_session.commit()

    await upkeep.continue_learning_runs({})
    assert learning.queued == []
    await db_session.execute(text("UPDATE style_learning_runs SET started_at = NOW() - INTERVAL '5 minutes' WHERE id = :id"),
                             {"id": run["id"]})
    await db_session.commit()
    await upkeep.continue_learning_runs({})          # nobody ever picked it up
    for _ in range(3):
        await a_worker_vanishes()
        await upkeep.continue_learning_runs({})
    assert learning.queued == [(run["id"], 0), (run["id"], 1), (run["id"], 2)]
    assert finished == [(run["id"], "failed", "internal")]
    # Started again, it has three workers again, and a job still waiting is no problem.
    await client.post(f"/style-learning/runs/{run['id']}/start", headers=signed())
    await a_worker_vanishes()

    async def waiting(*_):
        raise DuplicateJobError

    monkeypatch.setattr(learner, "enqueue_learning", waiting)
    await upkeep.continue_learning_runs({})
    assert (await Repo.get_run(db_session, run["id"]))["status"] == "learning"


# ------------------------------------------------------------------ results


async def test_a_style_changes_only_through_the_presets_own_checks(client, learning, films, db_session):
    run = await ready_run(client, films, db_session)
    path = f"/style-learning/runs/{run['id']}/styles/{run['styles'][0]['id']}"
    changed = await client.patch(path, headers=signed(), json={"name": "  Calm  one ", "kept": False,
                                                              "settings": {"clip_length": "long"}})
    assert changed.status_code == 200
    assert {key: changed.json()["style"][key] for key in ("name", "kept", "settings")} == {
        "name": "Calm one", "kept": False, "settings": {"clip_length": "long"}}
    for bad in ({}, {"name": ""}, {"kept": "no"}, {"settings": None}, {"settings": {"nonsense": 1}},
                {"settings": {"edit_style": {"look": {"caption": {"font": "url(x)"}}}}}):
        assert code(await client.patch(path, headers=signed(), json=bad)) == (422, "INVALID_PRESET"), bad
    other = f"/style-learning/runs/{run['id']}/styles/{uuid4()}"
    assert code(await client.patch(other, headers=signed(), json={"kept": True})) == (404, "NOT_FOUND")


async def logo_of(client, headers):
    response = await client.post("/logos", headers=headers, files={"logo": ("logo.png", picture((400, 200)), "image/png")})
    return {"id": response.json()["logo"]["id"], "x": 0.9, "y": 0.1, "size": 0.2, "opacity": 0.8, "enabled": True}


async def test_a_logo_put_on_a_style_is_on_its_preset(client, learning, films, db_session):
    mine, theirs = await logo_of(client, signed()), await logo_of(client, signed("learner-other"))
    run = await ready_run(client, films, db_session, names=("Quiet", "Plain"))
    path = f"/style-learning/runs/{run['id']}/styles"
    first, second = (f"{path}/{style['id']}" for style in run["styles"])
    assert run["styles"][0]["logo"] is None
    assert (await client.patch(first, headers=signed(), json={"logo": mine})).json()["style"]["logo"] == mine
    assert (await client.patch(first, headers=signed(), json={"name": "Calm"})).json()["style"]["logo"] == mine
    assert (await client.patch(second, headers=signed(), json={"logo": theirs})).status_code in (404, 422)
    await client.patch(second, headers=signed(), json={"logo": mine})
    assert (await client.patch(second, headers=signed(), json={"logo": None})).json()["style"]["logo"] is None
    saved = (await client.post(f"/style-learning/runs/{run['id']}/save", headers=signed())).json()["presets"]
    assert {preset["name"]: preset["logo"] for preset in saved} == {"Calm": mine, "Plain": None}


async def test_saving_from_two_tabs_makes_the_presets_once(client, learning, films, db_session):
    await client.post("/presets", headers=signed(), json={"name": "quiet", "settings": {}})
    run = await ready_run(client, films, db_session, names=("Quiet", "Quiet", "n" * 80, "Gone"))
    await client.patch(f"/style-learning/runs/{run['id']}/styles/{run['styles'][3]['id']}", headers=signed(), json={"kept": False})
    path = f"/style-learning/runs/{run['id']}/save"
    answers = await asyncio.gather(*(client.post(path, headers=signed()) for _ in range(5)))
    assert [answer.status_code for answer in answers] == [200] * 5
    assert len({json.dumps(answer.json()) for answer in answers}) == 1
    assert [preset["name"] for preset in answers[0].json()["presets"]] == ["Quiet 2", "Quiet 3", "n" * 80]
    assert sorted(await presets_of(db_session)) == ["Quiet 2", "Quiet 3", "n" * 80, "quiet"]
    saved = (await client.get(f"/style-learning/runs/{run['id']}", headers=signed())).json()["run"]
    assert saved["status"] == "saved" and [bool(style["preset_id"]) for style in saved["styles"]] == [True, True, True, False]
    row = (await db_session.execute(text(
        "SELECT media_expires_at BETWEEN NOW() + INTERVAL '6 days' AND NOW() + INTERVAL '8 days' FROM style_learning_runs WHERE id = :id"
    ), {"id": run["id"]})).scalar_one()
    assert row
    style = f"/style-learning/runs/{run['id']}/styles/{run['styles'][0]['id']}"
    assert code(await client.patch(style, headers=signed(), json={"name": "Late"})) == (409, "RUN_MOVED_ON")
    # Free again for the next run.
    assert (await new_run(client))["id"] != run["id"]


async def test_saving_is_all_or_none(client, learning, films, db_session, monkeypatch):
    run = await ready_run(client, films, db_session)
    path = f"/style-learning/runs/{run['id']}"
    monkeypatch.setattr("src.repositories.style_learning_repository.MAX_PRESETS", 1)
    assert code(await client.post(f"{path}/save", headers=signed())) == (409, "LIMIT_REACHED")
    assert await presets_of(db_session) == []
    for style in run["styles"]:
        await client.patch(f"{path}/styles/{style['id']}", headers=signed(), json={"kept": False})
    assert code(await client.post(f"{path}/save", headers=signed())) == (422, "NOTHING_KEPT")
    assert (await client.get(path, headers=signed())).json()["run"]["status"] == "ready"


@pytest.mark.parametrize("still_in", [True, False])
async def test_presets_go_to_the_team_only_while_the_person_is_in_it(client, learning, films, db_session, still_in):
    team = str(uuid4())
    await db_session.execute(text("INSERT INTO teams (id, name, slug, owner_id) VALUES (:t, 'Team', :t, 'learner-other')"), {"t": team})
    await db_session.execute(text("INSERT INTO team_members (team_id, user_id, role) VALUES (:t, :u, 'member')"),
                             {"t": team, "u": ME})
    await db_session.commit()
    await new_run(client, headers=signed(team_id=team))
    run = await ready_run(client, films, db_session, names=("Quiet",))
    if not still_in:
        await db_session.execute(text("DELETE FROM team_members WHERE team_id = :t AND user_id = :u"), {"t": team, "u": ME})
        await db_session.commit()
    assert len((await client.post(f"/style-learning/runs/{run['id']}/save", headers=signed())).json()["presets"]) == 1
    assert await presets_of(db_session, "team_id", team) == (["Quiet"] if still_in else [])
    assert await presets_of(db_session) == ([] if still_in else ["Quiet"])


async def test_corrections_are_checked_counted_and_given_back(client, learning, monkeypatch):
    async def ask(instruction="Bigger letters", settings=None):
        return await client.post("/style-learning/correct", headers=signed(), json={
            "settings": settings if settings is not None else {"clip_length": "short"}, "instruction": instruction, "locale": "de-CH"})

    asked = []

    def answers(result):
        async def correct(settings, instruction, locale):
            asked.append((settings, instruction, locale))
            if isinstance(result, Exception):
                raise result
            return result

        monkeypatch.setattr(learner, "correct_settings", correct)

    monkeypatch.setattr("src.api.routes.style_learning.CORRECTIONS_PER_DAY", 3)
    answers(learner.LearnerError("learner_unavailable", "x"))
    for _ in range(4):
        assert code(await ask()) == (503, "LEARNER_UNAVAILABLE")
    answers(({"clip_length": "long"}, "Longer now."))
    assert (await ask()).json() == {"settings": {"clip_length": "long"}, "reply": "Longer now."}
    assert asked[-1] == ({"clip_length": "short"}, "Bigger letters", "de")
    assert code(await ask(settings={"nonsense": 1})) == (422, "INVALID_PRESET")
    assert code(await ask("x" * 501)) == (422, "INVALID_INSTRUCTION")
    answers(({"nonsense": 1}, "?"))
    assert code(await ask()) == (503, "LEARNER_UNAVAILABLE")
    answers(learner.LearnerError("not_possible", "A preset can't draw arrows."))
    assert code(await ask()) == (422, "NOT_POSSIBLE")
    assert code(await ask()) == (429, "DAILY_LIMIT")


# ------------------------------------------------------------------ deletion


async def drained(db, folder):
    await media_cleanup.drain_deletions(db, MediaStorage())
    return len(list(folder.iterdir()))


async def test_discarding_forgets_everything(client, learning, films, db_session):
    run = await run_with_clips(client, films)
    path = f"/style-learning/runs/{run['id']}"
    key = {"Authorization": "Bearer " + (await client.post(f"{path}/key", headers=signed())).json()["key"]}
    await client.post(f"{path}/start", headers=signed())
    attempt = await Repo.claim_run(db_session, run["id"])
    assert (await client.delete(path, headers=signed())).status_code == 204
    assert (await client.delete(path, headers=signed())).status_code == 204
    assert not await Repo.beat(db_session, run["id"], attempt)
    assert not await Repo.finish_run(db_session, run["id"], attempt, [])
    assert await drained(db_session, learning.folder) == 0
    assert (await client.get("/learn", headers=key)).status_code == 401
    assert (await client.get("/style-learning", headers=signed())).json()["run"] is None
    assert (await client.get(path, headers=signed())).json()["run"]["clips"] == []


async def test_deleting_the_account_deletes_its_clips(client, learning, films, db_session):
    await run_with_clips(client, films, 2)
    assert await drained(db_session, learning.folder) == 2
    await db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": ME})
    await db_session.commit()
    assert await drained(db_session, learning.folder) == 0


async def test_time_runs_out_for_the_clips_but_not_for_the_styles(client, learning, films, db_session):
    run = await ready_run(client, films, db_session)
    await upkeep.delete_expired_learning_media({})
    assert await drained(db_session, learning.folder) == 3
    await db_session.execute(text("UPDATE style_learning_runs SET media_expires_at = NOW() - INTERVAL '1 minute'"))
    await db_session.commit()
    await upkeep.delete_expired_learning_media({})
    assert await drained(db_session, learning.folder) == 0
    left = (await client.get("/style-learning", headers=signed())).json()["run"]
    assert left["status"] == "ready" and len(left["styles"]) == 2
    assert [(clip["has_video"], clip["has_poster"]) for clip in left["clips"]] == [(False, False)] * 3
    clip = f"/style-learning/runs/{run['id']}/clips/{left['clips'][0]['id']}"
    assert code(await client.get(f"{clip}/video", headers=signed())) == (404, "NOT_FOUND")
    assert code(await client.get(f"{clip}/poster", headers=signed())) == (404, "NOT_FOUND")


async def test_a_run_nobody_finished_closes_when_its_clips_go(client, learning, films, db_session):
    run = await run_with_clips(client, films, 1)
    await db_session.execute(text("UPDATE style_learning_runs SET media_expires_at = NOW() - INTERVAL '1 minute'"))
    await db_session.commit()
    await upkeep.delete_expired_learning_media({})
    assert await drained(db_session, learning.folder) == 0
    assert (await new_run(client))["id"] != run["id"]


async def test_the_sweeps_leave_a_runs_clips_alone_and_find_lost_ones(client, learning, films, db_session, bucket):
    """Old files in the bucket and on the disk: only what no run knows is swept, whoever asked for the deletion."""
    from datetime import datetime, timedelta, timezone
    import os

    run = await new_run(client)
    clip = (await send(client, run, films["0"])).json()["clip"]
    [kept] = bucket[0].objects
    lost = kept.replace(clip["id"], str(uuid4()))
    for store in bucket:
        store.objects[lost] = b"lost"
    old = datetime.now(timezone.utc) - timedelta(days=9)

    class Pages:
        def paginate(self, *, Bucket, Prefix):
            yield {"Contents": [{"Key": key, "LastModified": old} for key in list(bucket[0].objects) if key.startswith(Prefix)]}

    for store in bucket:
        store.get_paginator = lambda _name: Pages()
    storage = MediaStorage()
    if isinstance(storage.client, ReplicatedMediaClient):
        storage.client.get_paginator = lambda _name: Pages()
    here = learning.folder / f"{uuid4()}.mp4"
    here.write_bytes(b"lost")
    os.utime(here, (old.timestamp(), old.timestamp()))
    await media_cleanup.queue_orphans(db_session, storage, list(media_cleanup.orphan_candidates(storage)))
    # Even a deletion that was queued by mistake doesn't take a clip its run still has.
    from src.repositories.media_repository import queue_delete

    await queue_delete(db_session, storage.reference(kept))
    await db_session.commit()
    await media_cleanup.drain_deletions(db_session, storage)
    assert all(list(store.objects) == [kept] for store in bucket)
    assert not here.exists()


async def test_the_sweeps_leave_a_runs_local_clips_alone(client, learning, films, db_session):
    import os

    await run_with_clips(client, films, 2)
    for path in learning.folder.iterdir():
        os.utime(path, (1, 1))
    storage = MediaStorage()
    candidates = list(media_cleanup.local_orphan_candidates(storage))
    assert len(candidates) == 2
    await media_cleanup.queue_orphans(db_session, storage, candidates)
    assert await drained(db_session, learning.folder) == 2


# ------------------------------------------------------------------ live


@pytest.fixture(scope="module")
async def port(api_app):
    """The app behind a real socket: a stream is only live over one. One server for all tests, because
    sse-starlette remembers when a server stopped."""
    serving = uvicorn.Server(uvicorn.Config(api_app, host="127.0.0.1", port=0, lifespan="off", log_level="error"))
    task = asyncio.create_task(serving.serve())
    while not serving.started:
        await asyncio.sleep(0.01)
    yield serving.servers[0].sockets[0].getsockname()[1]
    serving.should_exit = True
    await task
    AppStatus.should_exit = False


@pytest.fixture
async def server(port, learning):
    async with AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=20) as live:
        yield live


async def heard(lines, count):
    """The next ``count`` events as ``(id, event, data)``."""
    found, current = [], {}
    async for line in lines:
        if line.startswith(("id:", "event:", "data:")):
            field, _, value = line.partition(":")
            current[field] = value.strip()
        elif not line and current:
            if current.get("event") != "ping":
                found.append((current.get("id"), current["event"], json.loads(current["data"])))
            current = {}
            if len(found) == count:
                return found
    return found


async def test_an_open_page_hears_everything_and_the_stream_ends_with_the_run(server, client, films, db_session, database_engine):
    run = await run_with_clips(client, films)
    path = f"/style-learning/runs/{run['id']}"
    after = (await client.get(path, headers=signed())).json()["after"]
    await db_session.rollback()
    async with server.stream("GET", f"{path}/events", params={"after": after}, headers=signed()) as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        lines = stream.aiter_lines()
        assert (await send(client, run, films["3"])).status_code == 201
        [(clip_event, event, data)] = await heard(lines, 1)
        assert event == "clip" and data["clip"]["filename"] == "My clip.mp4"
        # The stream may be open in a hidden tab: that is nobody watching.
        assert not await events.somebody_watches(run["id"])
        assert database_engine.pool.checkedout() == 0
        await client.delete(f"{path}/clips/{data['clip']['id']}", headers=signed())
        await client.post(f"{path}/start", headers=signed())
        removed, started = await heard(lines, 2)
        assert removed[2] == {"removed": data["clip"]["id"]} and started[2]["run"]["status"] == "learning"

    # Back again with the last id it saw, it misses nothing.
    async with server.stream("GET", f"{path}/events", headers={**signed(), "Last-Event-ID": clip_event}) as stream:
        lines = stream.aiter_lines()
        assert [event[1] for event in await heard(lines, 2)] == ["clip", "run"]
        attempt = await Repo.claim_run(db_session, run["id"])
        await Repo.finish_run(db_session, run["id"], attempt, [])
        await events.publish(run["id"], "run", {"run": await Repo.run_view(db_session, await Repo.get_run(db_session, run["id"]))})
        # The server ends it: this returns although two more were asked for.
        rest = await asyncio.wait_for(heard(lines, 3), 10)
        assert [event[2]["run"]["status"] for event in rest] == ["ready"]
    assert (await client.get(f"{path}/events", headers=signed())).status_code == 204


async def test_a_page_learns_the_end_even_when_its_event_was_lost(server, client, films, db_session, monkeypatch):
    run = await run_with_clips(client, films)
    path = f"/style-learning/runs/{run['id']}"
    await client.post(f"{path}/start", headers=signed())
    listen = events.listen
    monkeypatch.setattr(events, "listen", lambda run_id, after: listen(run_id, after, block_ms=100))
    async with server.stream("GET", f"{path}/events", headers=signed()) as stream:
        attempt = await Repo.claim_run(db_session, run["id"])
        await Repo.finish_run(db_session, run["id"], attempt, [])
        [(_, event, data)] = await asyncio.wait_for(heard(stream.aiter_lines(), 2), 10)
        assert event == "run" and data["run"]["status"] == "ready"


# ------------------------------------------------------------------ the email


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    async def send_email(self, recipient, content):
        sent.append((recipient, content))
        return {"MessageId": "test"}

    monkeypatch.setattr(SesEmailService, "is_configured", property(lambda self: True))
    monkeypatch.setattr(SesEmailService, "send_email", send_email)
    return sent


async def test_one_email_in_the_runs_language_unless_somebody_watches(client, learning, films, db_session, outbox):
    await new_run(client, locale="de-DE")
    run = await ready_run(client, films, db_session, names=("Ruhig <b>", "Laut"))
    row = await Repo.get_run(db_session, run["id"])
    path, page = f"/style-learning/runs/{run['id']}/watching", {"watcher": "a-page-123"}
    assert (await client.post(path, headers=signed("learner-other"), json=page)).status_code == 404
    assert (await client.post(path, headers=signed(), json={"watcher": "a page"})).status_code == 422
    assert not await events.somebody_watches(run["id"])
    # A page that shows the run, also when it has just ended.
    assert (await client.post(path, headers=signed(), json=page)).status_code == 204
    await notify.run_finished(db_session, row)
    assert outbox == []
    assert (await client.post(path, headers=signed(), json={**page, "gone": True})).status_code == 204

    async def finished():
        async with AsyncSessionLocal() as db:
            await notify.run_finished(db, row)

    await asyncio.gather(*(finished() for _ in range(4)))
    [(recipient, content)] = outbox
    assert recipient == f"{ME}@example.com" and content.subject == "Deine 2 Stile sind fertig"
    assert "Hallo Test," in content.text and "/learn" in content.html and "- Ruhig <b>" in content.text
    assert "Ruhig &lt;b&gt;" in content.html and len(content.inline_images) == 1


async def test_a_failed_run_says_why_and_starting_again_earns_a_new_email(client, learning, films, db_session, outbox):
    run = await run_with_clips(client, films)
    for error in ("no_styles", "something_new"):
        await client.post(f"/style-learning/runs/{run['id']}/start", headers=signed())
        await Repo.move_run(db_session, run["id"], from_=["learning"], to="failed", error_code=error)
        await notify.run_finished(db_session, await Repo.get_run(db_session, run["id"]))
    assert "at least 3 clips" in outbox[0][1].text and "on our side" in outbox[1][1].text
    await db_session.execute(text("UPDATE users SET notify_on_completion = false WHERE id = :id"), {"id": ME})
    await db_session.execute(text("UPDATE style_learning_runs SET emailed_at = NULL"))
    await db_session.commit()
    await notify.run_finished(db_session, await Repo.get_run(db_session, run["id"]))
    assert len(outbox) == 2


async def test_an_email_that_cannot_be_sent_never_hurts_the_learner(client, learning, films, db_session, outbox, monkeypatch):
    run = await ready_run(client, films, db_session)

    async def broken(*_):
        raise RuntimeError("no")

    monkeypatch.setattr(SesEmailService, "send_email", broken)
    await notify.run_finished(db_session, await Repo.get_run(db_session, run["id"]))


def test_every_language_has_every_text():
    service = StyleLearningEmailService(SimpleNamespace(
        app_base_url="https://example.com", aws_region="", aws_access_key_id="", aws_secret_access_key="", ses_from_email=""))
    assert set(_TEXTS) == set(LOCALES)
    for locale in LOCALES:
        for status, error, count in (("ready", None, 1), ("ready", None, 3), ("failed", "no_styles", 0),
                                     ("failed", "clips_unreadable", 0), ("failed", "learner_unavailable", 0)):
            content = service.build({"locale": locale, "status": status, "error_code": error, "name": None,
                                     "first_name": None}, [], count)
            assert content.subject and "{" not in content.subject + content.html + content.text

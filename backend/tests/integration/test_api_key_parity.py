"""What an API key can do like the website: saved defaults, feedback, and an upload ticket for somebody's own AI agent."""

import pytest
from sqlalchemy import text

from src.auth_headers import hash_api_key
from src.repositories.api_key_repository import ApiKeyRepository
from src.workers.job_queue import JobQueue
from tests.fixtures.factories import create_user
from tests.unit.test_brand_logo import picture

RAW_KEY = "sk_test_parity_key"
KEY = {"Authorization": f"Bearer {RAW_KEY}"}


@pytest.fixture
async def redis(app, monkeypatch):
    monkeypatch.setattr(JobQueue, "_pool", None)
    pool = await JobQueue.get_pool()
    yield pool
    if keys := await pool.keys("upload_ticket:*"):
        await pool.delete(*keys)
    await JobQueue.close_pool()


@pytest.fixture
async def person(app, db_session):
    # init.sql has these; the test tables come from the models, which don't.
    await db_session.execute(text("""ALTER TABLE users ADD COLUMN IF NOT EXISTS default_font_family VARCHAR(100),
        ADD COLUMN IF NOT EXISTS default_font_size INTEGER, ADD COLUMN IF NOT EXISTS default_font_color VARCHAR(7)"""))
    user = await create_user(db_session, user_id="parity-user", name="Test Person")
    await ApiKeyRepository.create_api_key(db_session, user["id"], "Agent", hash_api_key(RAW_KEY), RAW_KEY[:8])
    await db_session.commit()
    yield user["id"]
    await db_session.rollback()
    await db_session.execute(text("DELETE FROM users WHERE id = 'parity-user'"))
    await db_session.commit()


async def test_defaults_are_the_ones_the_create_screen_reads(client, person, db_session):
    saved = (await client.get("/account/defaults", headers=KEY)).json()["defaults"]
    assert (saved["clip_length"], saved["notify_on_completion"], saved["notify_on_publish"]) == ("auto", True, False)
    await db_session.execute(text(
        "UPDATE users SET create_settings = '{\"workflow\": \"recap\", \"includeBroll\": true}' WHERE id = :id"), {"id": person})
    await db_session.commit()

    changed = await client.patch("/account/defaults", headers=KEY, json={
        "caption_template": "hormozi", "clip_length": "short", "filtered_words": ["Um", "like"], "notify_on_publish": True,
        "font_options": {"font_size": 30}, "edit_style": {"intensity": "off"},
    })
    assert changed.status_code == 200, changed.text
    defaults = changed.json()["defaults"]
    assert defaults["caption_template"] == "hormozi" and defaults["clip_length"] == "short"
    assert defaults["filtered_words"] == ["um", "like"] and defaults["font_options"]["font_size"] == 30
    assert defaults["include_broll"] is True and defaults["notify_on_publish"] is True
    stored = (await db_session.execute(text("SELECT create_settings FROM users WHERE id = :id"), {"id": person})).scalar_one()
    assert stored == {"workflow": "recap", "includeBroll": True, "captionTemplate": "hormozi", "filteredWords": "Um, like",
                      "editStyle": {"intensity": "off"}}


@pytest.mark.parametrize("body", [
    {}, {"caption_template": "not a template"}, {"font_options": {"font_size": 60}}, {"notify_on_publish": "yes"},
    {"is_admin": True}, {"logo": {"id": "somebody-elses", "x": 0.5, "y": 0.5, "size": 0.1, "opacity": 1}},
])
async def test_defaults_refuse_what_they_cannot_hold(client, person, body):
    assert (await client.patch("/account/defaults", headers=KEY, json=body)).status_code == 422
    assert (await client.patch("/account/defaults", json=body)).status_code == 401


async def test_a_default_logo_comes_and_goes(client, person):
    logo = (await client.post("/logos", headers=KEY, files={"logo": ("logo.png", picture((40, 20)), "image/png")})).json()["logo"]
    placed = {"id": logo["id"], "x": 0.5, "y": 0.5, "size": 0.2, "opacity": 1}
    saved = (await client.patch("/account/defaults", headers=KEY, json={"logo": placed})).json()["defaults"]
    assert saved["logo"]["id"] == logo["id"]
    assert "logo" not in (await client.patch("/account/defaults", headers=KEY, json={"logo": None})).json()["defaults"]


async def test_feedback_takes_an_api_key(client, person, db_session):
    sent = await client.post("/feedback", headers=KEY, json={"category": "feature", "message": "A synthetic wish"})
    assert sent.status_code == 200, sent.text
    assert (await client.post("/feedback", json={"category": "bug", "message": "Nobody"})).status_code == 401


async def test_an_upload_ticket_only_uploads_and_ends_with_its_key(client, person, redis, db_session):
    made = await client.post("/upload/tickets", headers=KEY)
    assert made.status_code == 201 and made.json()["expires_in"] == 3600
    raw = made.json()["ticket"]
    ticket = {"Authorization": f"Bearer {raw}"}
    names = [name.decode() if isinstance(name, bytes) else name for name in await redis.keys("upload_ticket:*")]
    assert names and not any(raw in name for name in names)
    assert RAW_KEY not in str(await redis.get(names[0]))

    sent = await client.post("/logos", headers=ticket, files={"logo": ("logo.png", picture((40, 20)), "image/png")})
    assert sent.status_code == 201, sent.text
    for method, path in [("GET", "/tasks/"), ("GET", "/presets"), ("GET", "/fonts"), ("GET", "/account/defaults"),
                         ("POST", "/upload/tickets"), ("GET", "/style-learning"), ("GET", f"/logos/{sent.json()['logo']['id']}")]:
        assert (await client.request(method, path, headers=ticket)).status_code == 401, path
    # The upload routes get past the door: what they say now is about the file.
    assert (await client.post("/upload", headers=ticket)).status_code != 401
    assert (await client.post("/fonts/upload", headers=ticket)).status_code != 401

    await db_session.execute(text("DELETE FROM api_keys WHERE user_id = :id"), {"id": person})
    await db_session.commit()
    again = await client.post("/logos", headers=ticket, files={"logo": ("logo.png", picture((40, 20)), "image/png")})
    assert again.status_code == 401


async def test_only_an_api_key_buys_a_ticket(client, person, redis):
    assert (await client.post("/upload/tickets")).status_code == 401
    assert (await client.post("/logos", headers={"Authorization": "Bearer sut_made_up"})).status_code == 401

"""One free preview per inbox, across accounts and after deletion (src/onboarding/preview_inbox.py)."""

import pytest
from sqlalchemy import text

from src.config import get_config
from src.onboarding.preview import mark_preview_used
from src.onboarding.preview_inbox import canonical_inbox, inbox_hash
from tests.fixtures.factories import create_user
from tests.integration.test_preview_onboarding import _preview, hosted  # noqa: F401


@pytest.fixture(autouse=True)
async def clean(db_session):
    yield
    await db_session.rollback()
    await db_session.execute(text("DELETE FROM preview_inboxes"))
    await db_session.commit()


async def _reason(client, headers):
    preview = (await client.get("/onboarding/status", headers=headers)).json()["preview"]
    return "eligible" if preview["eligible"] else preview["reason"]


async def _had_a_preview(db, email):
    """Someone who made their preview through the API and got its clip."""
    other = await create_user(db, email=email, email_verified=True)
    await db.execute(text("UPDATE users SET preview_inbox = :h WHERE id = :id"), {"h": inbox_hash(email), "id": other["id"]})
    await mark_preview_used(db, other["id"])
    await db.commit()
    return other["id"]


@pytest.mark.parametrize(
    ("email", "inbox"),
    [
        ("A.b.C+clips@GoogleMail.com", "abc@gmail.com"),
        ("first.last+x@example.com", "first.last@example.com"),  # dots matter outside Gmail
        ("+tag@example.com", "+tag@example.com"),
        ("no-at-sign", None),
        (None, None),
    ],
)
def test_addresses_of_one_inbox(app, email, inbox):
    assert canonical_inbox(email) == inbox


async def test_deleting_the_account_does_not_bring_back_a_preview(client, app, auth_headers, db_session, hosted):  # noqa: F811
    owner = await _had_a_preview(db_session, "ann.smith@gmail.com")
    await db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner})
    await create_user(db_session, user_id="user-1", email="annsmith+2@gmail.com", email_verified=True)
    await db_session.commit()
    assert await _reason(client, auth_headers) == "used"
    refused = await _preview(client, auth_headers)
    assert refused.status_code == 403 and refused.json()["detail"]["reason"] == "used"

    # What stays is a keyed hash: no address, and it means nothing under another secret.
    stored = (await db_session.execute(text("SELECT * FROM preview_inboxes"))).mappings().all()
    assert len(stored) == 1 and set(stored[0]) == {"inbox_hash", "used_at"}
    assert "ann" not in stored[0]["inbox_hash"]

    # After a year it is over, and the next preview made by anyone clears the row.
    await db_session.execute(text("UPDATE preview_inboxes SET used_at = NOW() - INTERVAL '366 days'"))
    await db_session.commit()
    assert await _reason(client, auth_headers) == "eligible"
    await _had_a_preview(db_session, "someone@example.com")
    assert (await db_session.execute(text("SELECT COUNT(*) FROM preview_inboxes"))).scalar() == 1


async def test_a_preview_in_the_making_counts_for_the_inbox(client, app, auth_headers, db_session, hosted):  # noqa: F811
    await create_user(db_session, user_id="user-1", email="ann.smith@gmail.com", email_verified=True)
    assert (await _preview(client, auth_headers)).status_code == 200
    noted = (await db_session.execute(text("SELECT preview_inbox FROM users WHERE id = 'user-1'"))).scalar()
    assert noted == inbox_hash("annsmith@gmail.com")

    other = await create_user(db_session, email="a.n.n.smith@gmail.com", email_verified=True)
    await db_session.execute(text("UPDATE tasks SET user_id = :o WHERE user_id = 'user-1'"), {"o": other["id"]})
    await db_session.execute(text("UPDATE users SET preview_inbox = :h WHERE id = :o"), {"h": noted, "o": other["id"]})
    await db_session.commit()
    assert await _reason(client, auth_headers) == "running"
    # It failed without a clip, so nothing is used up.
    await db_session.execute(text("UPDATE tasks SET status = 'error' WHERE user_id = :o"), {"o": other["id"]})
    await db_session.commit()
    assert await _reason(client, auth_headers) == "eligible"


def test_nothing_is_kept_without_a_secret(app, monkeypatch):
    monkeypatch.setattr(get_config(), "backend_auth_secret", None)
    assert inbox_hash("ann@example.com") is None

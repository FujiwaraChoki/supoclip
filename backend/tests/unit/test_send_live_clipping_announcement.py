import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "send_live_clipping_announcement.py"
spec = importlib.util.spec_from_file_location("send_live_clipping_announcement", SCRIPT)
sender = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = sender
spec.loader.exec_module(sender)


class FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeConnection(FakeSession):
    async def execution_options(self, **_):
        return self

    async def execute(self, *_args, **_kwargs):
        return SimpleNamespace(scalar_one=lambda: True)


class FakeService:
    sent: list[str] = []
    error: ClientError | None = None

    def __init__(self, db):
        self.db = db

    async def send_product_update(self, user_id, content):
        if FakeService.error:
            raise FakeService.error
        FakeService.sent.append(user_id)
        return {"MessageId": f"msg-{user_id}"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    FakeService.sent = []
    FakeService.error = None
    state = SimpleNamespace(day_count=0, delivered=set(), ineligible=set())
    monkeypatch.setattr(sender, "get_engine", lambda: SimpleNamespace(connect=lambda: FakeConnection()))
    monkeypatch.setattr(sender, "get_session_maker", lambda: (lambda: FakeSession()))
    monkeypatch.setattr(sender, "ProductUpdateEmailService", FakeService)

    async def rolling(_db):
        return state.day_count

    async def delivered(_db, emails):
        return {email for email in emails if email in state.delivered}

    async def eligible(_db, user_id, _variant):
        return None if user_id in state.ineligible else {"id": user_id, "email": f"{user_id}@example.com"}

    monkeypatch.setattr(sender, "_rolling_day_count", rolling)
    monkeypatch.setattr(sender, "_delivered_recipients", delivered)
    monkeypatch.setattr(sender, "_eligible", eligible)
    state.ledger_dir = tmp_path
    return state


def audience(*ids, variant="free"):
    return [{"user_id": user_id, "variant": variant} for user_id in ids]


def run(env, users, **options):
    options = {"rate": 1000.0, "daily_cap": 3000, **options}
    return asyncio.run(sender.run(users, sender.Ledger(env.ledger_dir), stop=asyncio.Event(), **options))


def test_a_rerun_never_sends_to_anyone_twice(env):
    users = audience("a", "b", "c")
    assert run(env, users).sent == 3
    assert run(env, users).sent == 0
    assert FakeService.sent == ["a", "b", "c"]


def test_a_recipient_with_a_campaign_delivery_is_skipped_even_without_a_ledger(env):
    env.delivered.add("b@example.com")
    stats = run(env, audience("a", "b"))
    assert (stats.sent, stats.skipped) == (1, 1) and FakeService.sent == ["a"]


def test_an_attempt_that_never_finished_is_not_retried(env):
    ledger = sender.Ledger(env.ledger_dir)
    ledger.write("attempt", "a", variant="free")
    stats = run(env, audience("a", "b"))
    assert FakeService.sent == ["b"] and stats.skipped == 1
    assert sender.Ledger(env.ledger_dir).ambiguous == {"a"}


def test_users_who_stopped_qualifying_are_skipped(env):
    env.ineligible.add("a")
    assert run(env, audience("a", "b")).sent == 1 and FakeService.sent == ["b"]


def test_pause_file_stops_the_run_and_a_rerun_resumes(env):
    (env.ledger_dir / "PAUSE").write_text("bounces")
    stats = run(env, audience("a", "b"))
    assert stats.stopped == "paused" and FakeService.sent == []
    (env.ledger_dir / "PAUSE").unlink()
    assert run(env, audience("a", "b")).sent == 2


def test_the_daily_cap_counts_all_mail_and_the_run_waits(env, monkeypatch):
    env.day_count = 3000
    stop = asyncio.Event()

    async def fake_sleep(seconds):
        assert seconds == 60
        stop.set()

    monkeypatch.setattr(sender.asyncio, "sleep", fake_sleep)
    stats = asyncio.run(sender.run(audience("a"), sender.Ledger(env.ledger_dir), rate=1000.0, daily_cap=3000, stop=stop))
    assert stats.stopped == "terminated" and FakeService.sent == []


def test_an_exhausted_quota_stops_the_run_and_leaves_the_recipient_for_the_next_one(env):
    FakeService.error = ClientError({"Error": {"Code": "Throttling", "Message": "Daily message quota exceeded"}}, "SendEmail")
    stats = run(env, audience("a", "b"))
    assert stats.sent == 0 and "quota" in stats.stopped
    FakeService.error = None
    assert run(env, audience("a", "b")).sent == 2


def test_a_rejected_address_is_recorded_as_failed_and_not_retried(env):
    FakeService.error = ClientError({"Error": {"Code": "MessageRejected", "Message": "bad address"}}, "SendEmail")
    assert run(env, audience("a")).failed == 1
    FakeService.error = None
    assert run(env, audience("a")).sent == 0
    events = [json.loads(line)["event"] for line in (env.ledger_dir / "ledger.jsonl").read_text().splitlines()]
    assert events == ["attempt", "failed"]


def test_subjects_cover_every_variant_and_examples_are_marked():
    assert len(sender.SUBJECTS) == 3
    assert sender.EXAMPLE_PREFIX.strip() == "[Example]"


def test_the_campaign_start_is_a_timezone_aware_datetime_for_asyncpg():
    assert sender.CAMPAIGN_START.tzinfo is not None

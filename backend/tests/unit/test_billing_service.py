from datetime import datetime, timezone

import pytest

from src.services.billing_service import BillingLimitExceeded, BillingService, reduced_media_limits


class _FakeResult:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeSession:
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, *_args, **_kwargs):
        return _FakeResult(self.rows.pop(0))


def _billing_row(
    plan: str,
    status: str = "active",
    provider: str | None = None,
    cancel_at: datetime | None = None,
    legacy_hd: bool = False,
    custom_minutes: int | None = None,
):
    return type(
        "BillingRow",
        (),
        {
            "plan": plan,
            "subscription_status": status,
            "subscription_provider": provider,
            "billing_period_start": datetime.now(timezone.utc),
            "billing_period_end": datetime.now(timezone.utc),
            "trial_ends_at": None,
            "subscription_cancel_at": cancel_at,
            "legacy_hd": legacy_hd,
            "custom_minute_limit": custom_minutes,
        },
    )()


def _usage_row(total: int, minutes: int = 0):
    return type("UsageRow", (), {"total": total, "minutes": minutes})()


@pytest.mark.asyncio
async def test_billing_summary_requires_paid_subscription():
    service = BillingService(  # type: ignore[arg-type]
        _FakeSession([_billing_row("free", "inactive"), _usage_row(2)])
    )
    service.config.self_host = False
    service.config.monetization_enabled = True

    summary = await service.get_usage_summary("user-1")

    assert summary["can_create_task"] is False
    assert summary["upgrade_required"] is True
    assert summary["usage_limit"] == 0
    assert summary["remaining"] == 0
    assert summary["reason"] == "Choose a paid plan to process videos."


@pytest.mark.asyncio
async def test_assert_can_create_task_raises_when_minutes_used_up():
    service = BillingService(  # type: ignore[arg-type]
        _FakeSession([_billing_row("pro"), _usage_row(4, 600)])
    )
    service.config.self_host = False
    service.config.monetization_enabled = True
    service.config.pro_plan_minute_limit = 600

    with pytest.raises(BillingLimitExceeded):
        await service.assert_can_create_task("user-1")


@pytest.mark.asyncio
@pytest.mark.parametrize("plan,limit", [("pro", 600), ("scale", 1500)])
async def test_paid_plans_meter_source_minutes(plan, limit):
    service = BillingService(  # type: ignore[arg-type]
        _FakeSession([_billing_row(plan), _usage_row(3, limit - 1)])
    )
    service.config.self_host = False
    service.config.monetization_enabled = True
    service.config.pro_plan_minute_limit = 600
    service.config.scale_plan_minute_limit = 1500

    summary = await service.get_usage_summary("user-1")

    assert summary["plan"] == plan
    assert summary["usage_count"] == 3
    assert summary["usage_limit"] is None
    assert summary["usage_minutes"] == limit - 1
    assert summary["minute_limit"] == limit
    assert summary["remaining_minutes"] == 1
    assert summary["can_create_task"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "plan,legacy_hd,short_side,can_schedule",
    [
        ("pro", False, 720, False),
        ("pro", True, 1080, False),
        ("scale", False, 1080, True),
        ("scale", True, 1080, True),
    ],
)
async def test_plan_entitlements(plan, legacy_hd, short_side, can_schedule):
    service = BillingService(  # type: ignore[arg-type]
        _FakeSession([_billing_row(plan, legacy_hd=legacy_hd), _usage_row(0, 0)])
    )
    service.config.self_host = False
    service.config.monetization_enabled = True

    summary = await service.get_usage_summary("user-1")

    assert summary["output_short_side"] == short_side
    assert summary["legacy_hd"] is (plan == "pro" and legacy_hd)
    assert summary["can_schedule_posts"] is can_schedule


async def _summary(row, used: int):
    service = BillingService(_FakeSession([row, _usage_row(3, used)]))  # type: ignore[arg-type]
    service.config.self_host = False
    service.config.monetization_enabled = True
    service.config.scale_plan_minute_limit = 1500
    return service, await service.get_usage_summary("user-1")


@pytest.mark.asyncio
async def test_custom_plan_is_creator_with_its_own_minutes():
    _, creator = await _summary(_billing_row("scale", provider="stripe"), 1000)
    _, custom = await _summary(_billing_row("scale", provider="stripe", custom_minutes=12000), 1000)

    changed = {key for key in creator if creator[key] != custom[key]} - {"period_start", "period_end"}
    assert changed == {"minute_limit", "remaining_minutes", "custom_plan"}
    assert (custom["minute_limit"], custom["remaining_minutes"], custom["custom_plan"]) == (12000, 11000, True)


@pytest.mark.asyncio
async def test_custom_minutes_cap_new_videos():
    rows = [_billing_row("scale", provider="stripe", custom_minutes=900), _usage_row(3, 850)]
    service = BillingService(_FakeSession(rows * 2))  # type: ignore[arg-type]
    service.config.self_host = False
    service.config.monetization_enabled = True

    await service.assert_can_create_task("user-1", 50 * 60)
    with pytest.raises(BillingLimitExceeded):
        await service.assert_can_create_task("user-1", 50 * 60 + 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "plan,status,provider,limit",
    [("scale", "active", "apple", 1500), ("pro", "active", "stripe", 600),
     ("free", "canceled", None, 0), ("scale", "unpaid", "stripe", 0)],
)
async def test_leftover_custom_minutes_never_apply_to_another_plan(plan, status, provider, limit):
    _, summary = await _summary(_billing_row(plan, status, provider, custom_minutes=12000), 0)

    assert summary["minute_limit"] == limit
    assert not summary.get("custom_plan")


@pytest.mark.asyncio
async def test_lapsed_legacy_subscriber_loses_full_hd():
    service = BillingService(  # type: ignore[arg-type]
        _FakeSession([_billing_row("pro", "canceled", legacy_hd=True), _usage_row(0, 0)])
    )
    service.config.self_host = False
    service.config.monetization_enabled = True

    summary = await service.get_usage_summary("user-1")

    assert summary["output_short_side"] == 720
    assert summary["legacy_hd"] is False


@pytest.mark.parametrize(
    "now,expected_start,expected_end",
    [
        # Monthly anniversaries of a Jan 31 annual start clamp to short months.
        (datetime(2026, 2, 10, tzinfo=timezone.utc), datetime(2026, 1, 31, tzinfo=timezone.utc), datetime(2026, 2, 28, tzinfo=timezone.utc)),
        (datetime(2026, 3, 30, tzinfo=timezone.utc), datetime(2026, 2, 28, tzinfo=timezone.utc), datetime(2026, 3, 31, tzinfo=timezone.utc)),
        (datetime(2026, 3, 31, tzinfo=timezone.utc), datetime(2026, 3, 31, tzinfo=timezone.utc), datetime(2026, 4, 30, tzinfo=timezone.utc)),
        (datetime(2027, 1, 20, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc), datetime(2027, 1, 31, tzinfo=timezone.utc)),
    ],
)
def test_annual_period_resets_allowance_monthly(now, expected_start, expected_end):
    period_start = datetime(2026, 1, 31, tzinfo=timezone.utc)
    period_end = datetime(2027, 1, 31, tzinfo=timezone.utc)

    assert BillingService._usage_window(period_start, period_end, now) == (expected_start, expected_end)


def test_monthly_period_is_used_as_is():
    start = datetime(2026, 10, 12, tzinfo=timezone.utc)
    end = datetime(2026, 11, 12, tzinfo=timezone.utc)

    assert BillingService._usage_window(start, end, datetime(2026, 10, 20, tzinfo=timezone.utc)) == (start, end)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,provider,can_create",
    [
        ("past_due", "stripe", True),
        ("past_due", "apple", False),
        ("past_due", None, False),
        ("unpaid", "stripe", False),
        ("incomplete", "stripe", False),
    ],
)
async def test_payment_failure_access(status, provider, can_create):
    service = BillingService(  # type: ignore[arg-type]
        _FakeSession([_billing_row("scale", status, provider=provider), _usage_row(1, 10)])
    )
    service.config.self_host = False
    service.config.monetization_enabled = True
    service.config.scale_plan_minute_limit = 1500

    summary = await service.get_usage_summary("user-1")

    assert summary["plan"] == "scale"
    assert summary["subscription_status"] == status
    assert summary["can_create_task"] is can_create
    assert summary["upgrade_required"] is (not can_create)
    if can_create:
        assert summary["minute_limit"] == 1500
        assert summary["remaining_minutes"] == 1490


@pytest.mark.asyncio
async def test_billing_summary_exposes_scheduled_cancellation():
    cancel_at = datetime(2026, 10, 21, tzinfo=timezone.utc)
    service = BillingService(  # type: ignore[arg-type]
        _FakeSession([_billing_row("pro", cancel_at=cancel_at), _usage_row(1)])
    )
    service.config.self_host = False
    service.config.monetization_enabled = True

    summary = await service.get_usage_summary("user-1")

    assert summary["plan"] == "pro"
    assert summary["can_create_task"] is True
    assert summary["cancel_at"] == cancel_at


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "plan,status,provider,expected,expected_bytes",
    [
        ("pro", "active", None, 7200, 60_000_000_000),
        ("scale", "trialing", None, 10800, 90_000_000_000),
        ("scale", "inactive", None, 5400, 4_000_000_000),
        ("scale", "past_due", "stripe", 10800, 90_000_000_000),
        ("scale", "past_due", "apple", 5400, 4_000_000_000),
        ("scale", "unpaid", "stripe", 5400, 4_000_000_000),
    ],
)
async def test_billing_summary_exposes_enforced_duration_limit(plan, status, provider, expected, expected_bytes):
    service = BillingService(_FakeSession([_billing_row(plan, status, provider=provider), _usage_row(0)]))
    service.config.monetization_enabled = True
    service.config.max_video_duration = 5400
    service.config.pro_youtube_max_video_duration = 7200
    service.config.scale_youtube_max_video_duration = 10800
    service.config.max_video_upload_bytes = 4_000_000_000
    service.config.pro_max_video_upload_bytes = 60_000_000_000
    service.config.scale_max_video_upload_bytes = 90_000_000_000
    summary = await service.get_usage_summary("user-1")
    assert summary["max_youtube_duration_seconds"] == expected
    # Uploads follow the same per-video cap as links.
    assert summary["max_upload_duration_seconds"] == expected
    # The size cap follows the plan too, so the length limit is the one people meet.
    assert summary["max_upload_bytes"] == expected_bytes
    # Every plan's cap, whatever this account has: web and iOS upgrade offers quote it.
    assert summary["plan_max_duration_seconds"] == {"pro": 7200, "scale": 10800}


@pytest.mark.asyncio
async def test_billing_summary_has_no_duration_limit_when_self_hosted():
    service = BillingService(_FakeSession([]))
    service.config.self_host = True
    service.config.monetization_enabled = False
    service.config.max_video_duration = 5400
    service.config.pro_youtube_max_video_duration = 5400
    service.config.scale_youtube_max_video_duration = 10800
    service.config.max_video_upload_bytes = 4_000_000_000

    summary = await service.get_usage_summary("user-1")

    assert summary["plan"] == "self_host"
    assert summary["max_youtube_duration_seconds"] is None
    assert summary["max_upload_duration_seconds"] is None
    assert summary["max_upload_bytes"] == 4_000_000_000
    # No paid plans to compare on a self-hosted install; clients treat the field as optional.
    assert "plan_max_duration_seconds" not in summary


@pytest.mark.parametrize(
    "summary,expected",
    [
        ({"output_short_side": 720}, ("720", 720)),
        ({"output_short_side": 1080}, (None, None)),
        ({"output_short_side": None}, (None, None)),  # self-hosted
        ({}, (None, None)),
    ],
)
def test_reduced_media_limits(summary, expected):
    assert reduced_media_limits(summary) == expected


def test_reduced_quality_youtube_sources_get_their_own_cache_entry():
    import hashlib

    from src.services.task_service import TaskService
    from src.ai import TRANSCRIPT_ANALYSIS_CACHE_VERSION

    url = "https://youtu.be/abcdefghijk"
    full = TaskService._build_cache_key(url, "youtube", "fast")
    # Full-quality keys are unchanged, so existing cache entries stay valid.
    assert full == hashlib.sha256(
        f"youtube|fast|{TRANSCRIPT_ANALYSIS_CACHE_VERSION}|{url}".encode()
    ).hexdigest()
    assert TaskService._build_cache_key(url, "youtube", "fast", "720") != full
    # Uploads are the same file whatever the plan.
    assert TaskService._build_cache_key("upload://a.mp4", "video_url", "fast", "720") == (
        TaskService._build_cache_key("upload://a.mp4", "video_url", "fast")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", ["pro", "scale", "team"])
async def test_grant_uses_one_allowance_across_month_boundary(plan, monkeypatch):
    from unittest.mock import AsyncMock

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2030, 1, 1, tzinfo=tz)

    monkeypatch.setattr("src.services.billing_service.datetime", Clock)
    row = _billing_row("free", "inactive")
    row.grant_plan = plan
    row.grant_start = datetime(2029, 12, 28, tzinfo=timezone.utc)
    row.grant_end = datetime(2030, 1, 11, tzinfo=timezone.utc)
    row.name = "Studio"
    row.seat_limit = 99
    service = BillingService(_FakeSession([row, _usage_row(1, 599)]))
    monkeypatch.setattr(service.config, "self_host", False)
    monkeypatch.setattr(service.config, "monetization_enabled", True)
    monkeypatch.setattr(service.config, "pro_plan_minute_limit", 600)
    monkeypatch.setattr(service, "_load_member_limits", AsyncMock(return_value=(None, None)))
    summary = await service.get_usage_summary("user-1", team_id="team-1" if plan == "team" else None)
    assert summary["plan"] == plan
    assert summary["subscription_provider"] == "grant"
    assert summary["period_start"] == row.grant_start
    assert summary["period_end"] == summary["trial_ends_at"] == row.grant_end
    assert summary["can_create_task"]
    if plan == "pro":
        assert summary["remaining_minutes"] == 1
    if plan == "team":
        assert summary["seat_limit"] == service.config.team_included_seats
    assert row.plan == "free"


def test_grant_boundaries_and_paid_priority():
    from datetime import timedelta
    from src.services.billing_service import active_grant

    row = _billing_row("free", "inactive")
    row.grant_plan = "pro"
    row.grant_start = datetime.now(timezone.utc)
    row.grant_end = row.grant_start + timedelta(days=14)
    assert not active_grant(row, row.grant_start - timedelta(seconds=1))
    assert active_grant(row, row.grant_start)
    assert not active_grant(row, row.grant_end)
    assert not active_grant(row, row.grant_start, team=True)
    row.pending_plan = "scale"
    for status in ("inactive", "incomplete", "canceled", "incomplete_expired"):
        row.subscription_status = status
        assert active_grant(row, row.grant_start)
    row.pending_plan = None
    row.subscription_status = "past_due"
    assert not active_grant(row, row.grant_start)
    row.plan, row.subscription_status = "scale", "active"
    assert not active_grant(row, row.grant_start)


@pytest.mark.asyncio
async def test_long_grant_does_not_default_checkout_to_annual(monkeypatch):
    from datetime import timedelta

    row = _billing_row("free", "incomplete")
    row.pending_plan = "scale"
    row.grant_plan = "pro"
    row.grant_start = datetime.now(timezone.utc) - timedelta(days=1)
    row.grant_end = row.grant_start + timedelta(days=60)
    service = BillingService(_FakeSession([row, _usage_row(0)]))
    monkeypatch.setattr(service.config, "monetization_enabled", True)
    summary = await service.get_usage_summary("user-1")
    assert summary["plan"] == "pro"
    assert summary["billing_interval"] == "month"
    assert summary["period_end"] < row.grant_end

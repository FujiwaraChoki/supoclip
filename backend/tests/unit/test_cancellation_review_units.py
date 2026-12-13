"""Cancellation reviews: Stripe verification, event folding, clip selection, report wording, delivery."""

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from src.cancellation_reviews.delivery import interpret, signed_request
from src.cancellation_reviews.evidence import (
    ClipEvidence,
    expected_length,
    mask_email,
    objective_checks,
    select_representative,
)
from src.cancellation_reviews.folding import OpenReview, StoredEvent, fold_event
from src.cancellation_reviews.intake import (
    SignatureError,
    parse_cancellation_event,
    parse_webhook_secrets,
    subscription_snapshot,
    verify_stripe_signature,
)
from src.cancellation_reviews.judging import CaseAssessment, ClipJudgment
from src.cancellation_reviews.report import (
    customer_text,
    payments_lines,
    plan_hint,
    render_report,
    render_update,
)

SECRET = "whsec_test_secret"
T0 = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
SETTLE = timedelta(minutes=10)


def stripe_header(payload: bytes, secret: str = SECRET, timestamp: int | None = None) -> str:
    timestamp = timestamp or int(time.time())
    signature = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={signature}"


def subscription(**overrides):
    base = {
        "id": "sub_1", "object": "subscription", "customer": "cus_1", "status": "active",
        "cancel_at": None, "cancel_at_period_end": False, "canceled_at": None, "ended_at": None,
        "start_date": 1760000000, "created": 1760000000,
        "cancellation_details": {"reason": None, "feedback": None, "comment": None},
        "metadata": {},
        "items": {"data": [{"current_period_start": 1762000000, "current_period_end": 1764600000,
                            "price": {"id": "price_pro", "unit_amount": 999, "currency": "usd",
                                      "recurring": {"interval": "month"}}}]},
    }
    base.update(overrides)
    return base


def event(event_type="customer.subscription.updated", previous=None, created=None, **sub):
    data = {"object": subscription(**sub)}
    if previous is not None:
        data["previous_attributes"] = previous
    return json.dumps({
        "id": f"evt_{time.time_ns()}", "object": "event", "type": event_type, "livemode": True,
        "created": int((created or T0).timestamp()), "data": data,
    }).encode()


def stored(payload: bytes) -> StoredEvent:
    parsed = parse_cancellation_event(payload)
    assert parsed is not None
    return StoredEvent(parsed.event_type, parsed.created, parsed.snapshot)


# --- verification -------------------------------------------------------------------------------

def test_valid_signature_passes_and_tampering_fails():
    payload = b'{"id":"evt_1"}'
    verify_stripe_signature(payload, stripe_header(payload), [SECRET])
    with pytest.raises(SignatureError):
        verify_stripe_signature(payload + b" ", stripe_header(payload), [SECRET])
    with pytest.raises(SignatureError):
        verify_stripe_signature(payload, stripe_header(payload, "whsec_other"), [SECRET])
    with pytest.raises(SignatureError):
        verify_stripe_signature(payload, None, [SECRET])


def test_stale_signature_is_rejected_and_secret_roll_is_accepted():
    payload = b"{}"
    old = int(time.time()) - 3600
    with pytest.raises(SignatureError):
        verify_stripe_signature(payload, stripe_header(payload, timestamp=old), [SECRET])
    verify_stripe_signature(payload, stripe_header(payload, "whsec_new"), [SECRET, "whsec_new"])


def test_secrets_are_parsed_per_account_and_junk_is_ignored():
    parsed = parse_webhook_secrets("acct_A:whsec_1, acct_A:whsec_2,acct_B:whsec_3,bad:whsec_x,acct_C:nope,")
    assert parsed == {"acct_A": ["whsec_1", "whsec_2"], "acct_B": ["whsec_3"]}


# --- which events matter -------------------------------------------------------------------------

def test_unrelated_updates_are_ignored():
    assert parse_cancellation_event(event(previous={"metadata": {}})) is None
    assert parse_cancellation_event(event(previous={"status": "trialing"})) is None  # trial converted
    payload = json.dumps({"id": "evt", "object": "event", "type": "invoice.paid", "created": 1, "data": {}}).encode()
    assert parse_cancellation_event(payload) is None


def test_scheduled_cancellation_is_captured_with_survey_answer():
    parsed = parse_cancellation_event(event(
        previous={"cancel_at": None, "canceled_at": None, "cancellation_details": {"reason": None}},
        cancel_at=1764600000, canceled_at=1763200000,
        cancellation_details={"reason": "cancellation_requested", "feedback": "too_expensive", "comment": "pricey"},
    ))
    assert parsed.snapshot["cancel_at"] == 1764600000
    assert parsed.snapshot["cancellation_feedback"] == "too_expensive"
    assert parsed.snapshot["previous"]["scheduled"] is False
    assert parsed.snapshot["amount"] == 999 and parsed.snapshot["interval"] == "month"


def test_snapshot_marks_migration_and_synthetic_metadata():
    snap = subscription_snapshot(
        subscription(metadata={"billing_migration_operation": "op1", "supoclip_synthetic_test": "true"}), None)
    assert snap["migration_operation"] == "op1" and snap["synthetic_test"] is True


# --- folding -------------------------------------------------------------------------------------

def review_from(outcome, status="pending"):
    return OpenReview(id="r1", status=status, kind=outcome.create["kind"], snapshot=outcome.create["snapshot"],
                      snapshot_at=outcome.create["snapshot_at"], reported_feedback=None)


def test_portal_cancellation_and_its_later_survey_answer_are_one_review():
    first = fold_event(None, stored(event(previous={"cancel_at": None}, cancel_at=1764600000)), SETTLE)
    assert first.create["kind"] == "scheduled" and first.create["not_before"] == T0 + SETTLE
    review = review_from(first)
    second = fold_event(review, stored(event(
        previous={"cancellation_details": {"feedback": None}}, created=T0 + timedelta(seconds=4), cancel_at=1764600000,
        cancellation_details={"reason": "cancellation_requested", "feedback": "missing_features", "comment": None},
    )), SETTLE)
    assert second.create is None and not second.notices
    assert second.update["snapshot"]["cancellation_feedback"] == "missing_features"


def test_withdrawal_before_the_report_means_no_report():
    review = review_from(fold_event(None, stored(event(previous={"cancel_at": None}, cancel_at=1764600000)), SETTLE))
    outcome = fold_event(review, stored(event(previous={"cancel_at": 1764600000}, created=T0 + timedelta(minutes=3))), SETTLE)
    assert outcome.update["status"] == "withdrawn" and outcome.notices == []


def test_withdrawal_after_the_report_sends_an_update():
    review = review_from(fold_event(None, stored(event(previous={"cancel_at": None}, cancel_at=1764600000)), SETTLE),
                         status="reported")
    outcome = fold_event(review, stored(event(previous={"cancel_at": 1764600000}, created=T0 + timedelta(days=1))), SETTLE)
    assert outcome.update["status"] == "withdrawn" and outcome.notices == ["withdrawn"]


def test_period_end_deletion_closes_the_episode_without_a_new_investigation():
    review = review_from(fold_event(None, stored(event(previous={"cancel_at": None}, cancel_at=1764600000)), SETTLE),
                         status="reported")
    outcome = fold_event(review, stored(event("customer.subscription.deleted", created=T0 + timedelta(days=20),
                                              status="canceled", ended_at=1764600000)), SETTLE)
    assert outcome.create is None and outcome.notices == [] and outcome.update["ended_at"]


def test_deletion_without_a_request_is_an_immediate_review():
    outcome = fold_event(None, stored(event(
        "customer.subscription.deleted", status="canceled", canceled_at=int(T0.timestamp()),
        cancellation_details={"reason": "payment_failed", "feedback": None, "comment": None})), SETTLE)
    assert outcome.create["kind"] == "immediate"
    assert outcome.create["snapshot"]["cancellation_reason"] == "payment_failed"


def test_feedback_after_the_report_is_an_update_once():
    review = review_from(fold_event(None, stored(event(previous={"cancel_at": None}, cancel_at=1764600000)), SETTLE),
                         status="reported")
    review.reported_feedback = {"reason": "cancellation_requested", "feedback": None, "comment": None}
    late = stored(event(previous={"cancellation_details": {}}, created=T0 + timedelta(hours=1), cancel_at=1764600000,
                        cancellation_details={"reason": "cancellation_requested", "feedback": "other", "comment": "x"}))
    outcome = fold_event(review, late, SETTLE)
    assert outcome.notices == ["feedback"]
    review.reported_feedback = outcome.update["reported_feedback"]
    assert fold_event(review, late, SETTLE).notices == []


def test_an_older_event_cannot_move_a_review_backwards():
    review = review_from(fold_event(None, stored(event(previous={"cancel_at": None}, cancel_at=1764600000,
                                                        created=T0 + timedelta(minutes=5))), SETTLE))
    stale = stored(event(previous={"cancel_at": 1764600000}, created=T0))
    assert fold_event(review, stale, SETTLE).update == {}


# --- evidence ------------------------------------------------------------------------------------

def clip(clip_id, task, score, created_days_ago=0):
    return {"id": clip_id, "task_id": task, "virality_score": score, "text": "Hello there. This works.",
            "task_created_at": T0 - timedelta(days=created_days_ago)}


def test_representative_clips_cover_best_weakest_and_an_earlier_task():
    clips = [clip("a1", "A", 90), clip("a2", "A", 40), clip("b1", "B", 80, 3), clip("b2", "B", 20, 3)]
    picked = [c["id"] for _, c in select_representative(clips)]
    assert picked == ["a1", "b2", "b1"]
    assert select_representative([]) == []
    assert [c["id"] for _, c in select_representative([clip("x", "X", 50)])] == ["x"]


def test_objective_checks_compare_against_the_plan_and_settings():
    checks = objective_checks(
        {"clip_length": "short", "output_format": "vertical", "text": "and so we went"},
        {"width": 720, "height": 1280, "duration_seconds": 48.0, "has_audio": True, "loudness_lufs": -28.0,
         "true_peak_dbfs": -0.1, "silence_percent": 35.0, "black_seconds": 0, "frozen_seconds": 0},
        1080,
    )
    joined = " | ".join(checks)
    assert "below the plan's 1080px" in joined
    assert "outside the 'short' range" in joined
    assert "-28.0 LUFS" in joined and "clipping" in joined and "near-silent" in joined
    assert "opens mid-thought" in joined and "ends without sentence punctuation" in joined


def _length_check(clip, seconds):
    metrics = {"width": 1080, "height": 1920, "duration_seconds": seconds, "has_audio": True}
    return next(c for c in objective_checks({"text": "Done.", **clip}, metrics, 1080) if c.startswith(f"{seconds:.0f}s"))


def test_series_parts_are_checked_against_the_series_range_not_highlights():
    series = {"workflow": "series", "clip_length": "short"}
    # Seen in production: three valid 'short' series parts flagged against highlights' 15–30s.
    for seconds in (31.0, 47.0, 58.0, 64.0):
        check = _length_check(series, seconds)
        assert "fits the series part 'short' range 30–60s, render cap 65s" in check
    assert "outside the series part 'short' range" in _length_check(series, 71.0)
    assert "outside the series part 'short' range" in _length_check(series, 20.0)
    assert expected_length({"workflow": "series", "clip_length": None}).describe().startswith(
        "series part 'auto' range 45–150s")


def test_highlights_keep_their_own_ranges():
    for clip in ({"clip_length": "short"}, {"workflow": "highlights", "clip_length": "short"}):
        assert "outside the 'short' range 15–30s" in _length_check(clip, 47.0)
        assert "fits the 'short' range 15–30s" in _length_check(clip, 34.0)
    assert "fits the 'auto' range 15–60s" in _length_check({"workflow": "highlights", "clip_length": "bogus"}, 40.0)


def test_recap_trailer_and_topic_use_their_budgets():
    assert "fits the recap 'auto' range" in _length_check(
        {"workflow": "recap", "clip_length": "auto", "source_duration_seconds": 1200}, 60.0)
    trailer = {"workflow": "trailer", "clip_length": "auto", "target_seconds": "50"}
    assert expected_length(trailer).target == 50
    assert "fits the trailer 'auto' range" in _length_check(trailer, 50.0)
    assert "fits the topic clip 'auto' range 15–90s" in _length_check({"workflow": "topic", "clip_length": "auto"}, 80.0)


def test_unknown_lengths_are_not_judged():
    assert expected_length({"workflow": "montage", "clip_length": "short"}) is None
    assert expected_length({"workflow": "recap", "clip_length": "auto"}) is None  # source length never recorded
    check = _length_check({"workflow": "montage", "clip_length": "short"}, 47.0)
    assert "length not checked" in check and "outside" not in check


def test_judge_and_case_get_the_workflow_length():
    from src.cancellation_reviews.evidence import ClipEvidence
    from src.cancellation_reviews.judging import clip_prompt
    from src.cancellation_reviews.runner import _case

    clip = {"id": "c1", "workflow": "series", "clip_length": "short", "text": "Done."}
    item = ClipEvidence("best clip of the latest task", clip, True, metrics={"duration_seconds": 58.0})
    facts = json.loads(clip_prompt(item)[0]["text"].removeprefix("Clip facts:\n"))
    assert facts["workflow"] == "series"
    assert facts["expected length for this workflow"].startswith("series part 'short' range 30–60s")
    case = _case({"kind": "scheduled", "snapshot": {}}, None, None, [], [item], {})
    reviewed = case["clips_reviewed"][0]
    assert reviewed["workflow"] == "series" and reviewed["requested_clip_length"] == "short"
    assert reviewed["expected_length"].startswith("series part 'short' range 30–60s")


def test_masked_email_hides_the_local_part():
    assert mask_email("jane.doe@example.com") == "j***@example.com"
    assert mask_email(None) is None


# --- report --------------------------------------------------------------------------------------

def review_row(**overrides):
    row = {
        "id": "11111111-2222-3333-4444-555555555555", "account_id": "acct_src", "livemode": True,
        "subscription_id": "sub_1", "customer_id": "cus_1", "kind": "scheduled", "ended_at": None,
        "requested_at": T0, "created_at": T0,
        "snapshot": {"status": "active", "cancel_at": 1764600000, "interval": "month", "amount": 999, "currency": "usd",
                     "cancellation_reason": "cancellation_requested", "cancellation_feedback": None,
                     "cancellation_comment": None, "start_date": 1760000000},
    }
    row.update(overrides)
    return row


def context():
    return {
        "user": {"id": "user-1", "email_masked": "j***@example.com", "signed_up": T0 - timedelta(days=40),
                 "plan_now": "pro", "acquisition": {}, "affiliate_status": None, "is_admin": False, "legacy_hd": False},
        "tasks": {"total": 2, "completed": 1, "failed": 1, "cancelled": 0, "last_30_days": 2, "with_instructions": 0,
                  "first_at": T0, "last_at": T0, "median_source_minutes": 12.0, "errors": {"download_error": 1},
                  "sources": {"youtube": 2}, "workflows": {"highlights": 2}, "clip_lengths": {"auto": 2},
                  "formats": {"vertical": 2}, "caption_templates": {"default": 2}},
        "activity": {"clips": 0, "mean_virality": None, "editor_sessions": 0, "exports": 0, "social_posts": 0,
                     "social_published": 0},
    }


def render(**kwargs):
    defaults = dict(review=review_row(), context=context(), usage=None, notes=[], clips=[], judgments={},
                    assessment="not attempted", total_clips=0, plan="Pro", flags=[], now=T0)
    defaults.update(kwargs)
    return render_report(**defaults)


def test_report_is_honest_about_no_clips_and_no_reason():
    text = render()
    assert "End-of-period cancellation" in text
    assert "none to review" in text
    assert "No reason given" in text
    assert "Pro monthly" in text


def test_unavailable_clips_are_never_judged():
    missing = ClipEvidence("best clip of the latest task", {"id": "c1", "hook_title": "Hook", "virality_score": 70},
                           False, "the file is no longer in storage (deleted or expired)")
    text = render(clips=[missing], total_clips=1)
    assert "NOT REVIEWED: the file is no longer in storage" in text
    assert "Judged" not in text


def test_judged_clip_and_assessment_are_rendered_with_measurements():
    item = ClipEvidence("best clip of the latest task", {"id": "c1", "hook_title": "Hook", "virality_score": 70,
                                                         "source_type": "youtube", "task_created_at": T0},
                        True, metrics={"width": 1080, "height": 1920, "fps": 30.0, "duration_seconds": 31.0,
                                       "has_audio": True, "loudness_lufs": -14.0, "true_peak_dbfs": -1.0,
                                       "silence_percent": 2.0},
                        checks=["31s fits the 'auto' range 15–60s"])
    judgment = ClipJudgment(hook="Strong question", framing="Centered", captions="Readable", story="Complete",
                            problems=[], strengths=["clear speaker"], score=4, verdict="good", confidence="high")
    assessment = CaseAssessment(clip_quality="good", quality_explains_cancellation="unlikely",
                                likely_drivers=["price — survey answer"], summary="Fine clips.", follow_up="None.",
                                evidence_gaps=[])
    text = render(clips=[item], judgments={"c1": judgment}, assessment=assessment, total_clips=5)
    assert "Clips reviewed: 1 of 5" in text and "Judged 4/5" in text
    assert "1080×1920" in text and "-14.0 LUFS" in text
    assert "quality explains the cancellation: unlikely" in text


def test_customer_text_is_redacted_capped_and_quoted():
    text = render(review=review_row(snapshot={**review_row()["snapshot"], "cancellation_feedback": "other",
                                              "cancellation_comment": "see https://evil.example/x or mail me@x.com " + "a" * 900}))
    assert "https://" not in text and "me@x.com" not in text
    assert "[link removed]" in text and "[email removed]" in text
    assert "Customer's comment (quoted)" in text
    assert len(customer_text("b" * 2000)) <= 601


def test_synthetic_and_billing_risk_cases_are_labelled():
    synthetic = render(review=review_row(snapshot={**review_row()["snapshot"], "synthetic_test": True}))
    assert synthetic.startswith("🧪 SYNTHETIC END-TO-END TEST")
    risk = render(review=review_row(kind="immediate", ended_at=T0,
                                    snapshot={**review_row()["snapshot"], "cancellation_comment": "billing_risk:evt_9"}))
    assert "billing-risk guard" in risk and "evt_9" not in risk


@pytest.mark.parametrize("comment, expected, unexpected", [
    ("refunded:evt_1", "Refunded:", "billing-risk"),
    ("dispute:evt_2", "payment dispute", "Refunded"),
    ("fraud_warning:evt_3", "fraud warning", "Refunded"),
    ("billing_risk:evt_4", "older record", "Refunded"),
])
def test_guard_cancellations_are_labelled_by_cause(comment, expected, unexpected):
    text = render(review=review_row(kind="immediate", ended_at=T0,
                                    snapshot={**review_row()["snapshot"], "cancellation_comment": comment}))
    assert expected in text and unexpected not in text and "evt_" not in text
    assert "Customer's comment" not in text


def test_a_customer_comment_with_a_colon_is_still_quoted():
    text = render(review=review_row(snapshot={**review_row()["snapshot"], "cancellation_comment": "refunded: too pricey"}))
    assert "Customer's comment (quoted)" in text


def test_involuntary_and_unlinked_customer():
    text = render(review=review_row(kind="immediate", ended_at=T0, snapshot={
        **review_row()["snapshot"], "cancellation_reason": "payment_failed"}), context=None)
    assert "Involuntary cancellation" in text and "no SupoClip account matches" in text


def test_updates_and_plan_names():
    assert "withdrawn" in render_update("withdrawn", review_row(), "j***@example.com")
    assert plan_hint("scale", {}) == "Creator"
    assert plan_hint("free", {"amount": 2499, "interval": "month"}) == "Creator"
    assert plan_hint("free", {"amount": 9990, "interval": "year"}) == "Pro"


# --- delivery ------------------------------------------------------------------------------------

def test_delivery_is_signed_like_the_gateway_expects():
    body, headers = signed_request("route-secret", "d1", "hello", "report", now=1700000000)
    expected = hmac.new(b"route-secret", b"1700000000." + body, hashlib.sha256).hexdigest()
    assert headers["X-Webhook-Signature-V2"] == expected
    assert headers["X-Request-ID"] == "d1"
    assert json.loads(body)["text"] == "hello"


def test_only_a_proven_handoff_counts_as_delivered():
    assert interpret(202, {"status": "accepted"}).delivered
    assert interpret(200, {"status": "duplicate"}).delivered
    assert not interpret(200, {"status": "ignored", "reason": "script"}).delivered
    assert not interpret(401, {"error": "Invalid signature"}).delivered
    assert not interpret(502, None).delivered


def test_a_baseline_is_reopened_only_by_a_fresh_schedule():
    baseline = OpenReview(id="b", status="baseline", kind="scheduled", snapshot={}, snapshot_at=None,
                          reported_feedback=None)
    survey_only = fold_event(baseline, stored(event(previous={"cancellation_details": {}}, cancel_at=1764600000)), SETTLE)
    assert "status" not in survey_only.update
    period_end = fold_event(baseline, stored(event("customer.subscription.deleted", status="canceled")), SETTLE)
    assert "status" not in period_end.update and period_end.create is None
    fresh = fold_event(baseline, stored(event(previous={"cancel_at": None}, cancel_at=1764600000)), SETTLE)
    assert fresh.update["status"] == "pending" and fresh.update["not_before"] == T0 + SETTLE


def test_empty_assessment_fields_are_not_rendered_as_blank_lines():
    assessment = CaseAssessment(clip_quality="not_assessed", quality_explains_cancellation="unknown",
                                likely_drivers=["never ran a task"], summary="", follow_up=" ", evidence_gaps=[])
    text = render(assessment=assessment)
    assert "Next step:" not in text and "\n  \n" not in text
    assert "• never ran a task" in text


async def test_an_empty_assessment_is_asked_for_again(monkeypatch):
    from src.cancellation_reviews import judging

    answers = [
        CaseAssessment(clip_quality="not_assessed", quality_explains_cancellation="unknown", likely_drivers=[],
                       summary="", follow_up="", evidence_gaps=[]),
        CaseAssessment(clip_quality="not_assessed", quality_explains_cancellation="unknown", likely_drivers=[],
                       summary="Never used it.", follow_up="Ask why.", evidence_gaps=[]),
    ]
    prompts = []

    async def parse(system, content, output_format):
        prompts.append(content[0]["text"])
        return answers.pop(0)

    monkeypatch.setattr(judging, "_parse", parse)
    result = await judging.assess_case({"x": 1})
    assert result.summary == "Never used it." and len(prompts) == 2 and "non-empty summary" in prompts[1]


# --- payments, customers moved between accounts, deleted accounts, recent activity -----------

def _invoice(paid_at, amount, currency="usd", *, refunded=0, discount=0, tax=0, subtotal=None, start=None):
    return {
        "id": f"in_{paid_at}", "status": "paid", "amount_paid": amount, "currency": currency,
        "subtotal": subtotal if subtotal is not None else amount + discount - tax,
        "status_transitions": {"paid_at": paid_at}, "created": paid_at, "tax": tax,
        "total_discount_amounts": [{"amount": discount}] if discount else [],
        "charge": {"amount_refunded": refunded},
        "lines": {"data": [{"period": {"start": start or paid_at, "end": (start or paid_at) + 30 * 86400}}]},
    }


def test_paid_tenure_and_amounts_come_from_invoices_on_both_accounts():
    from src.cancellation_reviews.payments import summarize_invoices

    first = int(datetime(2026, 6, 1, tzinfo=timezone.utc).timestamp())
    moved = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())
    history = summarize_invoices([
        ("acct_dest", _invoice(moved, 958, "eur", discount=250, tax=160)),
        ("acct_src", _invoice(first, 799, "usd", discount=200)),
        ("acct_src", {"status": "paid", "amount_paid": 0, "currency": "usd", "created": first - 86400}),  # trial
    ])
    assert history.first_paid_at == datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert history.accounts == 2 and len(history.invoices) == 2
    assert history.collected() == {"usd": 799, "eur": 958}
    lines = "\n".join(payments_lines(history, T0))
    assert "Paying since 1 Jun 2026" in lines and "across 2 Stripe accounts" in lines
    assert "7.99 USD" in lines and "9.58 EUR" in lines
    assert "discount 2.50 EUR" in lines and "incl. tax 1.60 EUR" in lines


def test_a_fully_refunded_period_is_not_counted_as_collected_or_as_tenure():
    from src.cancellation_reviews.payments import summarize_invoices

    paid = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
    history = summarize_invoices([("acct_src", _invoice(paid, 2499, refunded=2499))])
    assert history.collected() == {"usd": 0}
    assert history.first_paid_at is None
    assert history.last.fully_refunded
    assert "every paid invoice was fully refunded" in history.gaps[0]
    assert "fully refunded: nothing was kept" in "\n".join(payments_lines(history, T0))


def test_report_tenure_is_not_the_cancelling_subscriptions_start():
    from src.cancellation_reviews.payments import summarize_invoices

    first = int(datetime(2026, 6, 1, tzinfo=timezone.utc).timestamp())
    review = review_row(snapshot={**review_row()["snapshot"], "start_date": int((T0 - timedelta(days=3)).timestamp())})
    text = render(review=review, extra={"payments": summarize_invoices([("acct_src", _invoice(first, 999))])})
    assert "paying 3 days" not in text
    assert "Paying since 1 Jun 2026 (167 days" in text


def test_without_invoices_the_report_shows_the_list_price_and_coupon_as_such():
    from src.cancellation_reviews.payments import fallback_history

    source = {"start_date": int(datetime(2026, 5, 1, tzinfo=timezone.utc).timestamp()), "amount": 999,
              "currency": "usd", "interval": "month"}
    destination = {"start_date": int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()), "amount": 999,
                   "currency": "eur", "interval": "month",
                   "coupon": {"percent_off": 20, "duration": "repeating", "duration_in_months": 3}}
    history = fallback_history([destination, source], "no Stripe read key is configured")
    lines = "\n".join(payments_lines(history, T0))
    assert "Paying since about 1 May 2026" in lines
    assert "List price 9.99 EUR per month, coupon 20% off for 3 months; amount collected unknown" in lines
    assert "list prices, not what was collected" in history.gaps[0]


def test_coupons_are_kept_in_the_snapshot():
    snap = subscription_snapshot(subscription(discount={"coupon": {"percent_off": 20, "duration": "repeating",
                                                                   "duration_in_months": 3}},
                                              metadata={"userId": "user-9"}), None)
    assert snap["coupon"]["percent_off"] == 20
    assert snap["metadata_user_id"] == "user-9"


def test_only_restricted_read_keys_are_accepted():
    from src.cancellation_reviews.payments import parse_read_keys

    assert parse_read_keys("acct_A:rk_live_1, acct_B:sk_live_2,junk,acct_C:rk_test_3") == {
        "acct_A": "rk_live_1", "acct_C": "rk_test_3"}


async def test_invoices_are_read_from_every_account_with_its_own_key():
    import httpx

    from src.cancellation_reviews.payments import PaymentsUnavailable, read_invoices

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers["authorization"], request.url.params.get("customer"),
                     request.url.params.get("starting_after")))
        if request.url.params.get("customer") == "cus_src" and not request.url.params.get("starting_after"):
            return httpx.Response(200, json={"data": [{"id": "in_1"}], "has_more": True})
        return httpx.Response(200, json={"data": [{"id": "in_2"}], "has_more": False})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        found, complete = await read_invoices({"acct_A": "rk_a", "acct_B": "rk_b"},
                                    [("acct_A", "cus_src"), ("acct_B", "cus_dest")], client)
    assert [account for account, _ in found] == ["acct_A", "acct_A", "acct_B"] and complete
    assert seen == [("Bearer rk_a", "cus_src", None), ("Bearer rk_a", "cus_src", "in_1"),
                    ("Bearer rk_b", "cus_dest", None)]
    with pytest.raises(PaymentsUnavailable):
        await read_invoices({"acct_A": "rk_a"}, [("acct_A", "cus_src"), ("acct_B", "cus_dest")])


def _migration(**overrides):
    row = {"user_id": "user-1", "stage": "destination_staged", "cancellation_requested": True, "review_reason": None,
           "cancellation_requested_at": None, "is_source": True,
           "source_account": "acct_src", "source_customer": "cus_src", "source_subscription": "sub_src",
           "destination_account": "acct_dest", "destination_customer": "cus_dest", "destination_subscription": "sub_dest"}
    row.update(overrides)
    return row


def test_the_customers_cancel_time_is_never_the_migration_source_stop():
    from src.cancellation_reviews.runner import customer_cancel_time

    stop = T0 - timedelta(days=20)
    source = review_row(subscription_id="sub_src", requested_at=stop,
                        snapshot={"migration_operation": "op-1", "cancellation_reason": "cancellation_requested"})
    in_app = T0 - timedelta(days=2)
    assert customer_cancel_time(source, _migration(cancellation_requested_at=in_app), []) == in_app
    destination = review_row(id="dest", subscription_id="sub_dest", requested_at=T0 - timedelta(days=1),
                             snapshot={"cancellation_reason": "cancellation_requested"})
    assert customer_cancel_time(source, _migration(), [destination]) == T0 - timedelta(days=1)
    assert customer_cancel_time(source, _migration(), []) is None


def test_one_report_per_customer_across_stripe_accounts():
    from src.cancellation_reviews.runner import duplicate_of

    source = review_row(id="src", subscription_id="sub_src", status="reported", user_id="user-1",
                        created_at=T0 - timedelta(days=40))
    destination = review_row(id="dest", subscription_id="sub_dest", user_id="user-1", status="processing")
    # The source stop was reported weeks ago: still the same customer's cancellation.
    assert duplicate_of(destination, _migration(is_source=False), [source]) == "src"
    # Mid-move: the replacement SupoClip ended merges into the source's pending review.
    assert duplicate_of(destination, _migration(is_source=False), [{**source, "status": "pending"}]) == "src"
    # Another user, or nothing linked: reported on its own.
    assert duplicate_of(destination, None, []) is None
    other = review_row(id="x", subscription_id="sub_x", status="reported", user_id="user-2", created_at=T0)
    assert duplicate_of(destination, None, [other]) is None


def test_access_until_reads_the_live_subscription():
    from src.cancellation_reviews.runner import access_until

    stop = int((T0 + timedelta(days=5)).timestamp())
    live_end = datetime(2027, 1, 20, tzinfo=timezone.utc)
    source = review_row(subscription_id="sub_src", snapshot={"cancel_at": stop})
    user = context()
    user["user"].update(current_subscription_id="sub_dest", subscription_cancel_at=live_end)
    assert access_until(source, user, _migration(), []) == live_end
    destination = review_row(id="dest", subscription_id="sub_dest",
                             snapshot={"cancel_at": int(live_end.timestamp())})
    assert access_until(source, None, _migration(), [destination]) == int(live_end.timestamp())
    text = render(review={**source, "access_until": live_end, "requested_at": T0 - timedelta(days=1)})
    assert "requested 14 Nov 2026: access continues until 20 Jan 2027" in text


def test_measured_frame_count_is_reported(tmp_path):
    frames = [(float(i), tmp_path / f"f{i}.jpg") for i in range(5)]
    item = ClipEvidence("best clip of the latest task", {"id": "c1", "hook_title": "Hook", "virality_score": 70},
                        True, metrics={"duration_seconds": 3.0, "has_audio": False}, frames=frames)
    text = render(clips=[item], judgments={}, total_clips=1)
    assert "5 still frames" in text and "8 still frames" not in text
    assert "5 frames reviewed" in text


def test_studio_exports_are_counted_with_preset_exports():
    ctx = context()
    ctx["activity"].update(exports=1, studio_exports=3)
    text = render(context=ctx)
    assert "3 Studio exports · 1 preset exports" in text


def test_rejected_sources_and_feedback_are_in_the_report():
    attempts = [{"created_at": T0 - timedelta(days=3), "domain": "youtube.com", "code": "VIDEO_TOO_LONG",
                 "source_seconds": 10920.0, "limit_seconds": 7200.0, "plan": "pro",
                 "reason": "422: This video is 182.0 minutes long. See https://example.com/x"}]
    feedback = [{"id": "f1", "category": "bug", "status": "open", "created_at": T0 - timedelta(days=5),
                 "message": "Captions drift after a minute"}]
    text = render(extra={"attempts": attempts, "feedback": feedback})
    assert "Last 30 days before cancelling" in text
    assert "VIDEO_TOO_LONG · source 182 min · limit 120 min · plan then: Pro" in text
    assert "https://" not in text
    assert "Feedback (bug, open) 10 Nov 2026 (quoted): “Captions drift after a minute”" in text


def test_a_deleted_account_is_reported_from_what_survives():
    ledger = {"tasks_charged": 4, "minutes": 95, "refunded": 1, "last_30_days": 2, "first_at": T0 - timedelta(days=60),
              "last_at": T0 - timedelta(days=2)}
    text = render(context=None, extra={"deleted": True, "user_id": "user-gone", "ledger": ledger})
    assert "account deleted after cancelling · user user-gone" in text
    assert "Minute ledger: 4 tasks charged, 95 minutes kept, 1 refunded" in text
    assert "never linked" not in text


# --- review follow-ups: lineage-only dedupe, full invoice history, worker configuration ---------

def test_a_new_subscriptions_cancellation_is_never_merged_into_an_old_report():
    from src.cancellation_reviews.runner import duplicate_of

    first = review_row(id="first", subscription_id="sub_old", status="reported", user_id="user-1",
                       created_at=T0 - timedelta(days=6))
    again = review_row(id="again", subscription_id="sub_new", user_id="user-1", created_at=T0)
    assert duplicate_of(again, None, [first]) is None


def test_the_move_link_kept_on_a_review_still_dedupes_after_the_migration_row_is_gone():
    from src.cancellation_reviews.runner import duplicate_of

    destination = review_row(id="dest", subscription_id="sub_dest", status="reported", moved_subscription_id="sub_src")
    source = review_row(id="src", subscription_id="sub_src", moved_subscription_id="sub_dest")
    assert duplicate_of(source, None, [destination]) == "dest"


def _paged_stripe(pages_for_customer: int, seen: list):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params.get("starting_after"))
        page = len(seen)
        data = [{"id": f"in_{page}_{i}", "status": "paid", "amount_paid": 999, "currency": "usd",
                 "status_transitions": {"paid_at": 1760000000 - page * 86400 * 30}} for i in range(2)]
        return httpx.Response(200, json={"data": data, "has_more": page < pages_for_customer})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_invoice_history_is_read_past_five_pages():
    from src.cancellation_reviews.payments import read_invoices

    seen = []
    async with _paged_stripe(7, seen) as client:
        found, complete = await read_invoices({"acct_A": "rk_a"}, [("acct_A", "cus_1")], client)
    assert len(seen) == 7 and len(found) == 14 and complete


async def test_invoice_history_cut_at_the_bound_is_marked_incomplete():
    from src.cancellation_reviews.payments import MAX_PAGES, read_invoices, summarize_invoices

    seen = []
    async with _paged_stripe(10_000, seen) as client:
        found, complete = await read_invoices({"acct_A": "rk_a"}, [("acct_A", "cus_1")], client)
    assert len(seen) == MAX_PAGES and not complete
    history = summarize_invoices(found, complete)
    assert not history.complete and "invoice history is incomplete" in history.gaps[-1]
    lines = "\n".join(payments_lines(history, T0))
    assert "or earlier (invoice history incomplete" in lines and "in the invoices read" in lines


def test_all_recent_feedback_is_listed_with_each_message_shortened():
    feedback = [{"id": f"f{i}", "category": "bug", "status": "open", "created_at": T0 - timedelta(days=1),
                 "message": f"message {i} " + "more words " * 60} for i in range(14)]
    text = render(extra={"feedback": feedback})
    assert all(f"message {i} " in text for i in range(14))
    assert "more words " * 30 not in text  # each message is shortened, the list is not


def test_activity_after_the_cancel_is_kept_apart():
    after = [{"id": "f1", "category": "general", "status": "open", "created_at": T0 + timedelta(days=1),
              "message": "Thanks anyway"}]
    text = render(extra={"feedback_after": after})
    assert "After cancelling" in text and "Last 30 days before cancelling" not in text
    assert text.index("After cancelling") < text.index("Thanks anyway")


def test_the_cron_and_ai_workers_receive_the_stripe_read_keys_setting():
    from pathlib import Path

    import yaml

    root = Path(__file__).parents[3]
    compose = yaml.safe_load((root / "docker-compose.yml").read_text())
    for service in ("cron-worker", "ai-worker", "worker"):
        names = [entry.split("=", 1)[0] for entry in compose["services"][service]["environment"]]
        assert "CANCELLATION_REVIEW_STRIPE_READ_KEYS" in names, service
    example = (root / ".env.example").read_text().splitlines()
    assert "CANCELLATION_REVIEW_STRIPE_READ_KEYS=" in example  # a name, never a value


async def test_without_read_keys_reports_use_the_labelled_list_price(monkeypatch):
    from src.cancellation_reviews.payments import payment_history
    from src.config import Config

    monkeypatch.delenv("CANCELLATION_REVIEW_STRIPE_READ_KEYS", raising=False)
    assert Config().cancellation_review_stripe_read_keys in (None, "")
    history = await payment_history({}, [("acct_A", "cus_1")], [{"amount": 999, "currency": "usd"}])
    assert history.read_from == "subscriptions"
    assert "no Stripe read key is configured" in history.gaps[0]


def test_a_later_cancel_or_one_after_a_resume_is_a_new_cancellation():
    from src.cancellation_reviews.runner import duplicate_of

    first = review_row(id="first", subscription_id="sub_src", status="reported", moved_subscription_id="sub_dest",
                       requested_at=T0 - timedelta(days=10))
    again = review_row(id="again", subscription_id="sub_dest", requested_at=T0)
    assert duplicate_of(again, None, [first]) is None
    # The replacement SupoClip ended seconds after the in-app cancel: the same cancellation.
    same = review_row(id="same", subscription_id="sub_dest", requested_at=T0 - timedelta(days=10) + timedelta(seconds=20))
    assert duplicate_of(same, None, [first]) == "first"
    # Resumed after the first cancel, then cancelled again: new, whatever the times say.
    assert duplicate_of(same, None, [first], resumed_at=T0 - timedelta(days=5)) is None


def test_a_long_report_keeps_every_feedback_message_within_one_chat_message():
    from src.cancellation_reviews.delivery import MAX_MESSAGE_CHARS, signed_request

    feedback = [{"id": f"f{i}", "category": "bug", "status": "open", "created_at": T0 - timedelta(days=1),
                 "message": f"Feedback number {i}: " + "the captions drift out of sync " * 20} for i in range(80)]
    judgment = ClipJudgment(hook="h " * 200, framing="f " * 200, captions="c " * 200, story="s " * 200,
                            problems=["p " * 100] * 4, strengths=["g " * 100] * 2, score=3, verdict="acceptable",
                            confidence="medium")
    clips = [ClipEvidence(f"role {i}", {"id": f"c{i}", "hook_title": "Hook", "virality_score": 60}, True,
                          metrics={"duration_seconds": 30.0, "has_audio": False}) for i in range(3)]
    text = render(clips=clips, judgments={c.clip["id"]: judgment for c in clips}, total_clips=3,
                  extra={"feedback": feedback})
    body, _headers = signed_request("secret", "delivery-1", text, "report")
    delivered = json.loads(body)["text"]
    assert len(text) <= MAX_MESSAGE_CHARS
    assert all(f"Feedback number {i}:" in delivered for i in range(80))
    assert "80 feedback messages, each shortened" in delivered


def test_feedback_that_still_does_not_fit_is_counted_never_dropped_silently():
    import re

    from src.cancellation_reviews.delivery import MAX_MESSAGE_CHARS, signed_request

    feedback = [{"id": f"f{i}", "category": "bug", "status": "open", "created_at": T0 - timedelta(minutes=i),
                 "message": f"Feedback number {i}: " + "the captions drift out of sync " * 20} for i in range(160)]
    text = render(extra={"feedback": feedback})
    delivered = json.loads(signed_request("secret", "delivery-1", text, "report")[0])["text"]
    assert len(text) <= MAX_MESSAGE_CHARS and delivered == text
    shown = {int(n) for n in re.findall(r"Feedback number (\d+):", delivered)}
    more = re.search(r"\+(\d+) more feedback messages not shown \(see /admin/feedback\)", delivered)
    assert more is not None and 0 < len(shown) < 160
    assert len(shown) + int(more.group(1)) == 160
    assert shown == set(range(len(shown)))  # the newest ones

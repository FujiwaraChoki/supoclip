"""The cron job: fold new Stripe events, investigate due reviews, deliver reports.

Runs every minute on the cron worker (``supoclip_cron`` queue, one copy at a
time), never on the render queue. Each step is idempotent and resumable:

- events are folded once (``folded_at``); a fold error is stored and retried
- a review is claimed with a lease; a worker that dies mid-investigation leaves
  an expired lease, and the next run claims it again
- the model being unavailable retries the investigation with backoff; the last
  attempt reports with what could be checked, saying what could not
- reports go to an outbox; delivery retries until the chat side confirms
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text

from ..config import get_config
from . import store
from .delivery import deliver
from .evidence import (
    candidate_clips,
    feedback_submissions,
    fetch_and_measure,
    mask_email,
    migration_for_subscription,
    rejected_attempts,
    resolve_user,
    select_representative,
    surviving_usage,
    user_context,
    user_exists,
)
from .folding import feedback_of, fold_event
from .judging import (
    ClipJudgment,
    JudgeUnavailable,
    assess_case,
    judge_clip,
    length_context,
    model_name,
)
from .payments import parse_read_keys, payment_history
from .report import customer_text, plan_hint, render_report, render_update
from .schema import account_column, has_column, has_table

logger = logging.getLogger(__name__)

LEASE = timedelta(minutes=25)
REVIEWS_PER_RUN = 3
# The cron job times out after 30 minutes; a review can take up to ~10 with a slow model.
RUN_BUDGET_SECONDS = 15 * 60
MAX_ATTEMPTS = 4
RETRY_DELAYS = (timedelta(minutes=5), timedelta(minutes=20), timedelta(hours=1))
DELIVERY_DELAYS = (60, 300, 900, 3600, 3 * 3600, 6 * 3600)
NOTE_WINDOW = timedelta(days=45)
RECONCILE_GRACE = timedelta(hours=2)
TRANSFER_STAGES = ("source_stopped", "destination_staged", "destination_active")
# An excluded transfer whose account was deleted since is reported, if it is this recent.
DELETED_ACCOUNT_WINDOW = timedelta(days=45)
# Rejected sources and feedback shown in a report: this long before the cancellation.
ACTIVITY_WINDOW = timedelta(days=30)
# How far apart the two sides of one cancellation may be: SupoClip ends the replacement subscription
# seconds after the customer's in-app cancel. A cancel later than this is a new cancellation.
SAME_CANCELLATION = timedelta(minutes=10)
NOT_RECORDED_FLAG = ("the moment the customer cancelled was not recorded: the request time shown is when "
                     "SupoClip noticed the cancellation, not when the customer cancelled")


class RetryLater(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _context_label(db, user_id: str | None) -> str:
    if not user_id:
        return "an unlinked Stripe customer"
    row = (await db.execute(text("SELECT email FROM users WHERE id = :id"), {"id": user_id})).first()
    return f"{mask_email(row.email) if row else 'deleted account'} (user {user_id})"


async def fold_pending_events(db, settle: timedelta, source_account: str | None) -> int:
    folded = 0
    for row in await store.unfolded_events(db):
        try:
            review = await store.lock_open_review(db, row["subscription_id"])
            outcome = fold_event(review, store.stored_event(row), settle)
            if outcome.create is not None:
                user_id = await resolve_user(db, row["account_id"], row["customer_id"], source_account)
                await store.create_review(
                    db, account_id=row["account_id"], livemode=row["livemode"], subscription_id=row["subscription_id"],
                    customer_id=row["customer_id"], user_id=user_id, **outcome.create,
                )
            elif review is not None and outcome.update:
                if review.status == "baseline" and outcome.update.get("status") == "pending":
                    # Baselines were taken from `users`, without the event's account and mode.
                    outcome.update.update(account_id=row["account_id"], customer_id=row["customer_id"],
                                          livemode=row["livemode"])
                await store.update_review(db, review.id, **outcome.update)
            if (review is not None and review.status == "merged" and review.merged_into
                    and outcome.update.get("snapshot")
                    and feedback_of(outcome.update["snapshot"]) != feedback_of(review.snapshot)):
                # Feedback that arrives on a merged subscription belongs to the surviving report.
                await carry_feedback(db, review.merged_into, outcome.update["snapshot"])
            if review is not None and outcome.notices:
                current = await store.get_review(db, review.id)
                label = await _context_label(db, current.get("user_id"))
                for kind in outcome.notices:
                    await store.enqueue_delivery(db, review.id, "update", render_update(kind, current, label))
            await store.mark_event_folded(db, row["id"])
            await db.commit()
            folded += 1
        except Exception as exc:
            await db.rollback()
            last = row["fold_attempts"] + 1 >= store.MAX_FOLD_ATTEMPTS
            (logger.exception if last else logger.warning)(
                "Could not fold Stripe cancellation event %s (attempt %d)", row["id"], row["fold_attempts"] + 1,
                exc_info=True)
            await store.mark_event_folded(db, row["id"], error=f"{type(exc).__name__}: {exc}"[:500])
            await db.commit()
    return folded


async def reconcile(db, now: datetime, source_account: str | None) -> int:
    """Catch cancellations no webhook told us about (missed delivery, an account without an endpoint)."""
    created = 0
    account = await account_column(db)
    rows = await db.execute(
        text(
            f"""
            SELECT u.id, u.stripe_subscription_id, u.stripe_customer_id, {account} AS stripe_account_id,
                   u.subscription_cancel_at
            FROM users u
            WHERE u.subscription_provider = 'stripe' AND u.subscription_cancel_at IS NOT NULL
              AND u.stripe_subscription_id IS NOT NULL AND u."updatedAt" < :settled
              AND NOT EXISTS (SELECT 1 FROM cancellation_reviews r
                              WHERE r.subscription_id = u.stripe_subscription_id AND r.status <> 'withdrawn')
              AND NOT EXISTS (SELECT 1 FROM stripe_cancellation_events e
                              WHERE e.subscription_id = u.stripe_subscription_id AND e.folded_at IS NULL
                                AND e.fold_attempts < :max_fold_attempts)
            LIMIT 20
            """
        ),
        {"settled": now - RECONCILE_GRACE, "max_fold_attempts": store.MAX_FOLD_ATTEMPTS},
    )
    for row in rows.all():
        await store.create_review(
            db, account_id=row.stripe_account_id or source_account or "", livemode=True,
            subscription_id=row.stripe_subscription_id, customer_id=row.stripe_customer_id, user_id=row.id,
            origin="reconciliation", kind="scheduled", not_before=now,
            snapshot={"status": "active", "cancel_at": int(row.subscription_cancel_at.timestamp()), "reconciled": True},
            snapshot_at=now,
        )
        created += 1
    if not await has_table(db, "stripe_account_migrations"):
        await db.commit()
        return created
    # A customer who cancels mid-transfer: their source subscription was stopped by the transfer
    # (excluded), and the cancellation itself only shows up in the migration row.
    # The review keeps the migration's source stop as its request time unless it is replaced: the
    # customer's own cancellation time when the ledger recorded it, else now (classify says so).
    cancelled_at = (
        "COALESCE(m.cancellation_requested_at, CAST(:now AS TIMESTAMPTZ))"
        if await has_column(db, "stripe_account_migrations", "cancellation_requested_at")
        else "CAST(:now AS TIMESTAMPTZ)"
    )
    reopened = await db.execute(
        text(
            f"""
            UPDATE cancellation_reviews r SET status = 'pending', exclusion_reason = NULL, not_before = :now,
                   requested_at = {cancelled_at}, attempts = 0, updated_at = NOW()
            FROM stripe_account_migrations m
            WHERE r.status = 'excluded' AND r.exclusion_reason = 'account_migration_transfer'
              AND m.cancellation_requested AND m.source_subscription = r.subscription_id
            """
        ),
        {"now": now},
    )
    # A transfer whose customer deleted their account afterwards: the migration row went with the
    # account, so nothing above can reopen it. Deleting an account needs the subscription cancelled,
    # so it is a cancellation; its stored request time is the migration's source stop, so it is cleared.
    orphaned = await db.execute(
        text(
            """
            UPDATE cancellation_reviews r SET status = 'pending', exclusion_reason = NULL, not_before = :now,
                   requested_at = NULL, attempts = 0, updated_at = NOW()
            WHERE r.status = 'excluded' AND r.exclusion_reason = 'account_migration_transfer'
              AND r.user_id IS NOT NULL AND r.created_at >= :since
              AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = r.user_id)
              AND NOT EXISTS (SELECT 1 FROM stripe_account_migrations m WHERE m.source_subscription = r.subscription_id)
            """
        ),
        {"now": now, "since": now - DELETED_ACCOUNT_WINDOW},
    )
    await db.commit()
    return created + (reopened.rowcount or 0) + (orphaned.rowcount or 0)


async def attach_late_notes(db, now: datetime) -> int:
    count = 0
    for note in await store.late_notes(db, NOTE_WINDOW, now):
        if note["review_status"] == "reported":
            review = await store.get_review(db, note["review_id"])
            label = await _context_label(db, review.get("user_id"))
            await store.enqueue_delivery(db, review["id"], "update", render_update("note", review, label, note["message"]))
            await store.attach_notes(db, [note["id"]], review["id"])
            count += 1
        # Pending or processing reviews pick the note up when they are investigated.
    await db.commit()
    return count


def moved_subscriptions(review: dict[str, Any], migration: dict[str, Any] | None) -> set[str]:
    """Both sides of the customer's move between Stripe accounts: one subscription lineage."""
    migration = migration or {}
    found = {migration.get("source_subscription"), migration.get("destination_subscription"),
             review.get("moved_subscription_id"), review["subscription_id"]}
    return {x for x in found if x}


def other_side(review: dict[str, Any], migration: dict[str, Any] | None) -> str | None:
    if not migration:
        return None
    if migration["is_source"]:
        return migration.get("destination_subscription")
    return migration.get("source_subscription")


async def linked_reviews(db, review: dict[str, Any], migration: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Reviews of the same cancellation on the other Stripe account (source stop and destination).

    Linked by the move between accounts only, never by user: a customer who subscribes
    again and cancels again has made a new cancellation.
    """
    subscriptions = sorted(moved_subscriptions(review, migration) - {review["subscription_id"]})
    rows = await db.execute(
        text(
            f"""
            SELECT {store.REVIEW_COLUMNS} FROM cancellation_reviews
            WHERE id <> :id AND status NOT IN ('withdrawn', 'baseline')
              AND (subscription_id = ANY(CAST(:subscriptions AS VARCHAR[])) OR moved_subscription_id = :subscription)
            ORDER BY created_at
            """
        ),
        {"id": review["id"], "subscriptions": subscriptions, "subscription": review["subscription_id"]},
    )
    return [dict(row._mapping) for row in rows]


def _new_cancellation(review: dict[str, Any], earlier: Any, resumed_at: datetime | None) -> bool:
    """A cancel after the customer resumed, or requested well after ``earlier``, is not that cancellation."""
    if earlier is None:
        return False
    if resumed_at is not None and resumed_at > earlier:
        return True
    requested = review.get("requested_at")
    return requested is not None and requested - earlier > SAME_CANCELLATION


async def last_resume(db, subscriptions: set[str]) -> datetime | None:
    """When the customer last resumed any subscription of this lineage (a withdrawn cancellation)."""
    return (
        await db.execute(
            text("SELECT max(withdrawn_at) FROM cancellation_reviews "
                 "WHERE subscription_id = ANY(CAST(:subscriptions AS VARCHAR[])) AND status = 'withdrawn'"),
            {"subscriptions": sorted(subscriptions)},
        )
    ).scalar()


def duplicate_of(review: dict[str, Any], migration: dict[str, Any] | None, linked: list[dict[str, Any]],
                 resumed_at: datetime | None = None) -> str | None:
    """The review this one repeats: the same cancellation seen on the other side of a move between accounts.

    Resumed and cancelled again, or cancelled again later, is a new cancellation with its own report.
    """
    moved = moved_subscriptions(review, migration)
    if migration and migration["is_source"] and migration["cancellation_requested"] \
            and not migration.get("cancellation_requested_at"):
        review = {**review, "requested_at": None}  # the reopen time, not the customer's: no time to compare
    for other in sorted(linked, key=lambda o: (o["status"] != "reported", o["created_at"])):
        if other["status"] not in ("reported", "processing"):
            continue
        if other["subscription_id"] in moved or other.get("moved_subscription_id") == review["subscription_id"]:
            if _new_cancellation(review, other.get("requested_at"), resumed_at):
                continue
            return other["id"]
    if migration and migration["cancellation_requested"] and not migration["is_source"]:
        # The customer cancelled mid-move: the source subscription carries their request and words,
        # and SupoClip ended the replacement. The source's review is the report.
        source = next((o for o in linked if o["subscription_id"] == migration.get("source_subscription")
                       and o["status"] in ("pending", "excluded")), None)
        if source is not None and not _new_cancellation(
            review, migration.get("cancellation_requested_at") or source.get("requested_at"), resumed_at
        ):
            return source["id"]
    return None


def customer_cancel_time(review: dict[str, Any], migration: dict[str, Any] | None,
                         linked: list[dict[str, Any]]) -> datetime | None:
    """When the customer asked to cancel. Never the migration's source stop.

    The in-app cancellation recorded on the migration first, then the destination
    subscription's own cancellation request. None when neither is known.
    """
    if migration is None:
        return review.get("requested_at")
    if migration.get("cancellation_requested_at"):
        return migration["cancellation_requested_at"]
    destination = migration.get("destination_subscription")
    for candidate in [review, *linked]:
        snapshot = candidate.get("snapshot") or {}
        if (candidate["subscription_id"] == destination and candidate.get("requested_at")
                and snapshot.get("cancellation_reason") == "cancellation_requested"
                and not snapshot.get("migration_operation")):
            return candidate["requested_at"]
    return None if migration["is_source"] else review.get("requested_at")


def access_until(review: dict[str, Any], context: dict[str, Any] | None, migration: dict[str, Any] | None,
                 linked: list[dict[str, Any]]) -> Any:
    """When paid access ends: read from the subscription that is live, not from a stopped one."""
    snapshot = review.get("snapshot") or {}
    own = snapshot.get("cancel_at") or snapshot.get("current_period_end")
    user = (context or {}).get("user") or {}
    live = user.get("current_subscription_id") or (migration or {}).get("destination_subscription")
    related = {o["subscription_id"] for o in linked} | moved_subscriptions(review, migration)
    if not live or live == review["subscription_id"] or live not in related:
        return own
    if user.get("current_subscription_id") == live and user.get("subscription_cancel_at"):
        return user["subscription_cancel_at"]
    for other in linked:
        if other["subscription_id"] == live:
            other_snapshot = other.get("snapshot") or {}
            value = other_snapshot.get("cancel_at") or other_snapshot.get("current_period_end")
            if value:
                return value
    if user.get("current_subscription_id") == live and user.get("billing_period_end"):
        return user["billing_period_end"]
    return own


async def classify(db, review: dict[str, Any], migration: dict[str, Any] | None,
                   linked: list[dict[str, Any]]) -> tuple[str, str | None, list[str]]:
    """("exclude", reason) for transfers, ("merge", other id) for duplicates, else ("report", None, flags)."""
    snapshot = review.get("snapshot") or {}
    flags: list[str] = []
    if migration and not migration["cancellation_requested"]:
        if migration["is_source"] and (snapshot.get("migration_operation") or migration["stage"] in TRANSFER_STAGES):
            return "exclude", "account_migration_transfer", flags
        if not migration["is_source"] and migration["review_reason"]:
            return "exclude", "account_migration_rollback", flags
    if migration and migration["cancellation_requested"]:
        flags.append("cancelled during the move between Stripe accounts")
    elif migration:
        flags.append("moved between Stripe accounts: tenure and payments cover both")
    other = duplicate_of(review, migration, linked, await last_resume(db, moved_subscriptions(review, migration)))
    if other:
        return "merge", other, flags
    if snapshot.get("reconciled"):
        flags.append("found from SupoClip's account state, not a Stripe event: the survey answer and comment "
                     "are not available")
    return "report", None, flags


async def _merge(db, review: dict[str, Any], into: str) -> None:
    """Fold a repeat into the customer's report; words it carries that the report lacks become an update."""
    await store.update_review(db, review["id"], status="merged", exclusion_reason=f"merged into {into}",
                              merged_into=into, lease_expires_at=None)
    await carry_feedback(db, into, review.get("snapshot") or {})


async def surviving_review(db, review_id: str) -> dict[str, Any] | None:
    """The review a merged one ended up in, following merges of merges."""
    current = await store.get_review(db, review_id)
    for _ in range(5):
        if current is None or current["status"] != "merged" or not current.get("merged_into"):
            return current
        current = await store.get_review(db, current["merged_into"])
    return current


async def carry_feedback(db, into: str, snapshot: dict[str, Any]) -> bool:
    """Survey words from a merged subscription reach the surviving report, as an update once it is out.

    A pending survivor reads them from its linked reviews when it is investigated.
    """
    words = feedback_of(snapshot)
    if not (words["feedback"] or words["comment"]):
        return False
    survivor = await surviving_review(db, into)
    if survivor is None or survivor["status"] != "reported":
        return False
    reported = survivor.get("reported_feedback") or {}
    if (words["feedback"], words["comment"]) == (reported.get("feedback"), reported.get("comment")):
        return False
    label = await _context_label(db, survivor.get("user_id"))
    await store.enqueue_delivery(db, survivor["id"], "update",
                                 render_update("feedback", {**survivor, "snapshot": snapshot}, label))
    await store.update_review(db, survivor["id"], reported_feedback=words)
    return True


def _customer_words(review: dict[str, Any], linked: list[dict[str, Any]]) -> dict[str, Any]:
    """The cancellation's survey answer and comment, from this subscription or, failing that, a linked one."""
    for candidate in [review, *linked]:
        snapshot = candidate.get("snapshot") or {}
        if snapshot.get("cancellation_feedback") or snapshot.get("cancellation_comment"):
            return {"cancellation_feedback": snapshot.get("cancellation_feedback"),
                    "cancellation_comment": snapshot.get("cancellation_comment")}
    return {}


def _case(review, context, usage, notes, evidence, judgments, extra=None) -> dict[str, Any]:
    snapshot = review.get("snapshot") or {}
    extra = {"payments": None, "attempts": [], "feedback": [], "ledger": None, "deleted": False, **(extra or {})}
    return {
        "cancellation": {
            "kind": review["kind"], "stripe_reason": snapshot.get("cancellation_reason"),
            "requested_at": review.get("requested_at"), "ended_at": review.get("ended_at"),
            "access_until": review.get("access_until"), "interval": snapshot.get("interval"),
            "account_deleted": extra["deleted"],
        },
        "payments": extra["payments"].for_model() if extra["payments"] else None,
        "customer_words": {
            "survey_answer": snapshot.get("cancellation_feedback"),
            "comment": customer_text(snapshot.get("cancellation_comment")),
            "in_app_notes": [customer_text(n["message"]) for n in notes],
            "feedback_last_30_days": [
                {"category": f["category"], "at": f["created_at"], "message": customer_text(f["message"])}
                for f in extra["feedback"]
            ],
            "feedback_after_cancelling": [
                {"category": f["category"], "at": f["created_at"], "message": customer_text(f["message"])}
                for f in extra.get("feedback_after") or []
            ],
        },
        "rejected_sources_last_30_days": [
            {"at": a["created_at"], "code": a.get("code"), "reason": customer_text(a.get("reason")),
             "source_seconds": a.get("source_seconds"), "limit_seconds": a.get("limit_seconds"), "plan": a.get("plan")}
            for a in extra["attempts"]
        ],
        "account": None if context is None else {
            "signed_up": context["user"]["signed_up"], "plan_now": context["user"]["plan_now"],
            "acquisition": context["user"]["acquisition"], "tasks": context["tasks"], "activity": context["activity"],
            "usage_this_period": None if not usage else {
                k: usage.get(k) for k in ("usage_minutes", "minute_limit", "output_short_side", "period_start", "period_end")
            },
        },
        "deleted_account_minute_ledger": extra["ledger"],
        "clips_reviewed": [
            {
                "picked_because": item.role, "virality_score": item.clip.get("virality_score"),
                "workflow": item.clip.get("workflow") or "highlights",
                "requested_clip_length": item.clip.get("clip_length") or "auto",
                "expected_length": length_context(item.clip),
                "available": item.available, "unavailable_reason": item.unavailable_reason,
                "frames_reviewed": item.frame_count,
                "measurements": item.metrics, "automatic_checks": item.checks,
                "judgment": (judgments[item.clip["id"]].model_dump()
                             if isinstance(judgments.get(item.clip["id"]), ClipJudgment)
                             else judgments.get(item.clip["id"])),
            }
            for item in evidence
        ],
    }


def _customers(review: dict[str, Any], migration: dict[str, Any] | None, linked: list[dict[str, Any]],
               source_account: str | None) -> list[tuple[str, str]]:
    """Every (Stripe account, customer) that billed this customer, for their invoices."""
    pairs = [(review["account_id"], review.get("customer_id"))]
    if migration:
        pairs += [(migration.get("source_account"), migration.get("source_customer")),
                  (migration.get("destination_account"), migration.get("destination_customer"))]
    pairs += [(o["account_id"], o.get("customer_id")) for o in linked]
    found: list[tuple[str, str]] = []
    for account, customer in pairs:
        account = account or source_account
        if account and customer and (account, customer) not in found:
            found.append((account, customer))
    return found


async def investigate(review: dict[str, Any], storage_factory, temp_root: str, source_account: str | None,
                      read_keys: dict[str, str] | None = None) -> str:
    """Investigate one claimed review and file its report. Returns the outcome."""
    from ..database import AsyncSessionLocal
    from ..runtime_settings import load_runtime_settings_cache
    from ..services.billing_service import BillingService

    final_attempt = review["attempts"] >= MAX_ATTEMPTS
    Path(temp_root).mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="cancellation-review-", dir=temp_root))
    try:
        async with AsyncSessionLocal() as db:
            await load_runtime_settings_cache(db)  # the Anthropic key is an admin setting
            migration = await migration_for_subscription(db, review["account_id"], review["subscription_id"])
            moved = other_side(review, migration)
            if moved and review.get("moved_subscription_id") != moved:
                # Kept on the review: the migration row is deleted with the account.
                await store.update_review(db, review["id"], moved_subscription_id=moved)
                review = {**review, "moved_subscription_id": moved}
            linked = await linked_reviews(db, review, migration)
            decision, detail, flags = await classify(db, review, migration, linked)
            if decision == "exclude":
                await store.update_review(db, review["id"], status="excluded", exclusion_reason=detail,
                                          lease_expires_at=None)
                await db.commit()
                return f"excluded ({detail})"
            if decision == "merge":
                await _merge(db, review, detail)
                await db.commit()
                return "merged"

            snapshot = review.get("snapshot") or {}
            if not (snapshot.get("cancellation_feedback") or snapshot.get("cancellation_comment")):
                snapshot = {**snapshot, **_customer_words(review, linked)}
            requested_at = customer_cancel_time(review, migration, linked)
            if migration and migration["is_source"] and requested_at is None:
                requested_at = review.get("requested_at")  # the reopen time (reconcile), flagged
                flags.append(NOT_RECORDED_FLAG)
            review = {**review, "snapshot": snapshot, "requested_at": requested_at}

            user_id = (review.get("user_id") or (migration or {}).get("user_id")
                       or await resolve_user(db, review["account_id"], review.get("customer_id"), source_account)
                       or snapshot.get("metadata_user_id"))
            deleted = bool(user_id) and not await user_exists(db, user_id)
            context = await user_context(db, user_id) if user_id and not deleted else None
            usage = None
            if context:
                try:
                    usage = await BillingService(db).get_usage_summary(user_id)
                except Exception:
                    logger.warning("Cancellation review %s: usage summary failed", review["id"], exc_info=True)
                    flags.append("this period's minute usage could not be computed")
            ledger = await surviving_usage(db, user_id) if deleted else None
            if deleted:
                flags.append("the account was deleted after cancelling: tasks, clips and settings are gone; this "
                             "report uses what survives (Stripe, the minute ledger, rejected sources, notes)")
                if review.get("requested_at") is None:
                    flags.append("the moment the customer cancelled is not known (the source stop of the "
                                 "move between Stripe accounts is not it)")
            cancelled_at = review.get("requested_at") or review["created_at"]
            since = cancelled_at - timedelta(days=2)
            notes = await store.notes_for_user(db, user_id, since) if user_id else []
            seen_notes = {n["id"] for n in notes}
            attempts = (await rejected_attempts(db, user_id, cancelled_at - ACTIVITY_WINDOW, cancelled_at)
                        if user_id else [])
            feedback = (await feedback_submissions(db, user_id, cancelled_at - ACTIVITY_WINDOW, cancelled_at,
                                                   skip_ids=seen_notes) if user_id else [])
            # After the cancellation: kept apart, so it never reads as a reason for leaving.
            attempts_after = await rejected_attempts(db, user_id, cancelled_at) if user_id else []
            feedback_after = (await feedback_submissions(db, user_id, cancelled_at, skip_ids=seen_notes)
                              if user_id else [])
            all_clips = await candidate_clips(db, user_id) if user_id and not deleted else []
            review["access_until"] = access_until(review, context, migration, linked)
            await db.commit()

        payments = await payment_history(read_keys or {}, _customers(review, migration, linked, source_account),
                                         [review.get("snapshot") or {}, *[o.get("snapshot") or {} for o in linked]])
        flags.extend(payments.gaps)
        selected = select_representative(all_clips)
        storage = storage_factory()
        expected = (usage or {}).get("output_short_side")
        import asyncio

        evidence = [
            await asyncio.to_thread(fetch_and_measure, storage, role, clip, work_dir, expected)
            for role, clip in selected
        ]
        judgments: dict[str, ClipJudgment | str] = {}
        failures: list[str] = []
        for item in evidence:
            if not item.available:
                continue
            try:
                judgments[item.clip["id"]] = await judge_clip(item)
            except JudgeUnavailable as exc:
                judgments[item.clip["id"]] = str(exc)
                failures.append(str(exc))
        extra = {"payments": payments, "attempts": attempts, "feedback": feedback, "ledger": ledger,
                 "attempts_after": attempts_after, "feedback_after": feedback_after,
                 "deleted": deleted, "user_id": user_id}
        case = _case(review, context, usage, notes, evidence, judgments, extra)
        try:
            assessment: Any = await assess_case(case)
        except JudgeUnavailable as exc:
            assessment = str(exc)
            failures.append(str(exc))
        if failures and not final_attempt:
            raise RetryLater("; ".join(dict.fromkeys(failures)))
        if failures:
            flags.append(f"the review model ({model_name()}) failed after {review['attempts']} attempts")

        message = render_report(
            review, context, usage, notes, evidence, judgments, assessment, len(all_clips),
            plan_hint((context or {}).get("user", {}).get("plan_now"), review.get("snapshot") or {}), flags, _now(),
            extra=extra,
        )
        stored_evidence = {
            "case": case,
            "assessment": assessment.model_dump() if hasattr(assessment, "model_dump") else assessment,
            "model": model_name(), "flags": flags,
        }
        async with AsyncSessionLocal() as db:
            current = await store.get_review(db, review["id"])
            if current is None or current["status"] != "processing":
                return f"skipped (now {current and current['status']})"
            await store.update_review(
                db, review["id"], status="reported", report_text=message, reported_at=_now(), user_id=user_id,
                requested_at=review.get("requested_at"),
                reported_feedback=feedback_of(review.get("snapshot") or {}), evidence=stored_evidence,
                lease_expires_at=None, last_error=None,
            )
            await store.attach_notes(db, [n["id"] for n in notes], review["id"])
            await store.enqueue_delivery(db, review["id"], "report", message)
            await db.commit()
        return "reported"
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


async def _postpone(review: dict[str, Any], error: str) -> None:
    from ..database import AsyncSessionLocal

    delay = RETRY_DELAYS[min(review["attempts"], len(RETRY_DELAYS)) - 1]
    async with AsyncSessionLocal() as db:
        await store.update_review(db, review["id"], status="pending", not_before=_now() + delay,
                                  last_error=error[:500], lease_expires_at=None)
        await db.commit()


async def _report_failure(review: dict[str, Any], error: str) -> None:
    """Last resort after every attempt failed: the cancellation is still reported, with why it wasn't investigated."""
    from ..database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        label = await _context_label(db, review.get("user_id"))
        snapshot = review.get("snapshot") or {}
        feedback = snapshot.get("cancellation_feedback")
        comment = customer_text(snapshot.get("cancellation_comment"))
        message = "\n".join(x for x in (
            f"🔻 SupoClip cancellation ({review['kind']}) — {label}",
            f"The investigation failed {review['attempts']} times ({error[:200]}), so no clips were judged.",
            f"Survey answer: {feedback}" if feedback else "No survey answer.",
            f"Customer's comment (quoted): “{comment}”" if comment else "No comment.",
            f"Refs: {review['subscription_id']} · review {review['id'][:8]}",
        ) if x)
        await store.update_review(db, review["id"], status="reported", report_text=message, reported_at=_now(),
                                  reported_feedback=feedback_of(snapshot), lease_expires_at=None, last_error=error[:500])
        await store.enqueue_delivery(db, review["id"], "report", message)
        await db.commit()


async def deliver_due(db, url: str, secret: str, now: datetime) -> int:
    sent = 0
    for item in await store.due_deliveries(db, now):
        result = await deliver(url, secret, item["id"], item["message"], item["kind"])
        if result.delivered:
            await store.mark_delivery(db, item["id"], sent=True)
            sent += 1
            continue
        attempts = item["attempts"] + 1
        delay = DELIVERY_DELAYS[min(attempts, len(DELIVERY_DELAYS)) - 1]
        await store.mark_delivery(db, item["id"], sent=False, error=result.detail, retry_at=now + timedelta(seconds=delay))
        log = logger.error if attempts >= 3 else logger.warning
        log("Cancellation report %s not delivered (attempt %d): %s", item["id"], attempts, result.detail)
    return sent


async def process_cancellation_reviews(ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    from ..database import AsyncSessionLocal
    from ..media_storage import MediaStorage

    config = get_config()
    if not config.cancellation_reviews_enabled:
        return {"enabled": False}
    settle = timedelta(seconds=config.cancellation_review_settle_seconds)
    source_account = config.stripe_source_account_id
    now = _now()
    async with AsyncSessionLocal() as db:
        if not await has_table(db, "cancellation_reviews") or not await has_column(
            db, "cancellation_reviews", "merged_into"
        ):
            return {"enabled": True, "waiting_for": "the API to apply the migration"}
        folded = await fold_pending_events(db, settle, source_account)
        reconciled = await reconcile(db, now, source_account)
        notes = await attach_late_notes(db, now)
    outcomes = []
    started = time.monotonic()
    # One review at a time, so a slow model never holds claimed reviews past the job timeout.
    while len(outcomes) < REVIEWS_PER_RUN and time.monotonic() - started < RUN_BUDGET_SECONDS:
        async with AsyncSessionLocal() as db:
            claimed = await store.claim_due_reviews(db, _now(), LEASE, 1)
        if not claimed:
            break
        review = claimed[0]
        try:
            outcomes.append(await investigate(review, MediaStorage, config.temp_dir, source_account,
                                              parse_read_keys(config.cancellation_review_stripe_read_keys)))
        except RetryLater as exc:
            await _postpone(review, str(exc))
            outcomes.append("retry later")
        except Exception as exc:
            logger.exception("Cancellation review %s failed (attempt %d)", review["id"], review["attempts"])
            error = f"{type(exc).__name__}: {exc}"
            if review["attempts"] >= MAX_ATTEMPTS:
                await _report_failure(review, error)
                outcomes.append("reported failure")
            else:
                await _postpone(review, error)
                outcomes.append("retry later")
    sent = 0
    if config.cancellation_report_webhook_url and config.cancellation_report_webhook_secret:
        async with AsyncSessionLocal() as db:
            sent = await deliver_due(db, config.cancellation_report_webhook_url,
                                     config.cancellation_report_webhook_secret, _now())
    return {"folded": folded, "reconciled": reconciled, "late_notes": notes, "reviews": outcomes, "delivered": sent}

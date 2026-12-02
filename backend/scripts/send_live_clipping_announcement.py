"""Send the live clipping announcement to a list of users, one at a time, safely.

    python scripts/send_live_clipping_announcement.py --audience audience.jsonl --ledger-dir /ledger
    python scripts/send_live_clipping_announcement.py --examples <user-id>

``audience.jsonl`` holds one ``{"user_id": ..., "variant": ...}`` per line, in the order to send
(variants in ``live_clipping_email.VARIANTS``). Everything goes through
``ProductUpdateEmailService.send_product_update``, which re-reads the opt-out and adds the
one-click unsubscribe headers.

Safety, in the order it matters:

* **Never twice.** A recipient who has a ``email_deliveries`` row with one of the campaign's
  subjects since ``CAMPAIGN_START`` is skipped. The ledger (``<ledger-dir>/ledger.jsonl``) writes an
  ``attempt`` line before each send and a ``sent`` line after it; an attempt with neither a ``sent``
  line nor a delivery row is "ambiguous" (the process died mid-send) and is never retried.
  One process at a time (a Postgres advisory lock).
* **Never more than the quota allows.** ``--rate`` caps sends per second, and ``--daily-cap`` caps
  *all* SES mail (transactional included, counted from ``email_deliveries``) in any rolling 24 hours:
  the run waits instead of sending when the cap is reached, so verification and password-reset
  mail always has room.
* **Pause on trouble.** The run stops cleanly when ``<ledger-dir>/PAUSE`` exists (whoever monitors
  bounces and complaints creates it), when SES says the account's quota is used up or sending is
  paused, or on SIGTERM. Rerunning resumes where it stopped. Throttling is retried with a back-off.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from botocore.exceptions import ClientError  # noqa: E402
from sqlalchemy import text  # noqa: E402

from src.database import get_engine, get_session_maker  # noqa: E402
from src.services.live_clipping_email import VARIANTS, build_live_clipping_email  # noqa: E402
from src.services.product_update_email_service import ProductUpdateEmailService  # noqa: E402

logger = logging.getLogger("live-clipping-announcement")

CAMPAIGN_START = datetime(2026, 12, 2, tzinfo=timezone.utc)  # a datetime: asyncpg rejects a string for timestamptz
LOCK_KEY = "live-clipping-announcement-2026-12"
SUBJECTS = sorted({build_live_clipping_email(variant).subject for variant in VARIANTS})
EXAMPLE_PREFIX = "[Example] "

# What a recipient's plan has to look like for each variant, re-checked just before the send.
_PLAN_CHECKS = {
    "creator": "plan IN ('scale', 'team') AND subscription_status = 'active'",
    "pro": "plan = 'pro' AND subscription_provider = 'stripe' AND subscription_status = 'active'",
    "pro_ios": "plan = 'pro' AND subscription_provider = 'apple' AND subscription_status = 'active'",
    "free": "plan = 'free'",
}
_THROTTLE_CODES = {"Throttling", "ThrottlingException", "TooManyRequestsException"}
# Quota used up, account paused or under review: nothing else should be sent today.
_STOP_CODES = {"LimitExceededException", "AccountSuspendedException", "SendingPausedException"}


@dataclass
class Stats:
    sent: int = 0
    skipped: int = 0
    failed: int = 0
    stopped: str = ""


class Ledger:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.path = directory / "ledger.jsonl"
        # attempted: a send was started; done: it has an outcome. An attempt without one is
        # "ambiguous" and never retried. "unsent" (SES refused it while throttling) clears both.
        self.attempted: set[str] = set()
        self.done: set[str] = set()
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                entry = json.loads(line)
                user_id, event = entry["user_id"], entry["event"]
                if event == "attempt":
                    self.attempted.add(user_id)
                elif event == "unsent":
                    self.attempted.discard(user_id)
                    self.done.discard(user_id)
                else:
                    self.done.add(user_id)

    @property
    def ambiguous(self) -> set[str]:
        return self.attempted - self.done

    @property
    def paused(self) -> bool:
        return (self.directory / "PAUSE").exists()

    def write(self, event: str, user_id: str, **extra) -> None:
        with self.path.open("a") as handle:
            handle.write(json.dumps({"ts": time.time(), "event": event, "user_id": user_id, **extra}) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


async def _delivered_recipients(db, emails: list[str]) -> set[str]:
    result = await db.execute(
        text(
            "SELECT DISTINCT lower(recipient) FROM email_deliveries "
            "WHERE sent_at >= :since AND subject = ANY(:subjects) AND lower(recipient) = ANY(:emails)"
        ),
        {"since": CAMPAIGN_START, "subjects": SUBJECTS, "emails": emails},
    )
    return {row[0] for row in result}


async def _rolling_day_count(db) -> int:
    result = await db.execute(text("SELECT count(*) FROM email_deliveries WHERE sent_at > now() - interval '24 hours'"))
    return int(result.scalar_one())


async def _eligible(db, user_id: str, variant: str):
    result = await db.execute(
        text(
            'SELECT id, email FROM users WHERE id = :id AND "emailVerified" '
            f"AND product_updates_unsubscribed_at IS NULL AND {_PLAN_CHECKS[variant]}"
        ),
        {"id": user_id},
    )
    return result.mappings().first()


async def send_examples(user_id: str) -> None:
    """One copy of every variant to one user, subject marked so it is never counted as a campaign send."""
    async with get_session_maker()() as db:
        service = ProductUpdateEmailService(db)
        for variant in VARIANTS:
            content = build_live_clipping_email(variant)
            response = await service.send_product_update(user_id, replace(content, subject=EXAMPLE_PREFIX + content.subject))
            print(variant, response.get("MessageId") or response)


def _quota_exhausted(code: str, message: str) -> bool:
    return code in _STOP_CODES or "quota" in message.lower()


async def run(audience: list[dict], ledger: Ledger, *, rate: float, daily_cap: int, stop: asyncio.Event) -> Stats:
    stats = Stats()
    interval = 1.0 / rate
    # The advisory lock lives on its own autocommit connection for the whole run; the work itself
    # uses short sessions so nothing sits idle in a transaction for hours.
    async with get_engine().connect() as lock_connection:
        await lock_connection.execution_options(isolation_level="AUTOCOMMIT")
        locked = (
            await lock_connection.execute(text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": LOCK_KEY})
        ).scalar_one()
        if not locked:
            stats.stopped = "another run holds the lock"
            return stats
        contents = {variant: build_live_clipping_email(variant) for variant in VARIANTS}
        service = ProductUpdateEmailService(None)  # one SES client for the run; the session is set per send
        for entry in audience:
            user_id, variant = entry["user_id"], entry["variant"]
            if user_id in ledger.done or user_id in ledger.attempted:
                stats.skipped += 1
                continue
            while True:
                if stop.is_set() or ledger.paused:
                    stats.stopped = "paused" if ledger.paused else "terminated"
                    return stats
                async with get_session_maker()() as db:
                    if await _rolling_day_count(db) < daily_cap:
                        break
                await asyncio.sleep(60)  # the 24-hour window rolls; the run resumes by itself
            started = time.monotonic()
            async with get_session_maker()() as db:
                service.db = db
                user = await _eligible(db, user_id, variant)
                if not user:
                    ledger.write("skip", user_id, variant=variant, reason="no longer eligible")
                    ledger.done.add(user_id)
                    stats.skipped += 1
                    continue
                if user["email"].lower() in await _delivered_recipients(db, [user["email"].lower()]):
                    ledger.write("skip", user_id, variant=variant, reason="already delivered")
                    ledger.done.add(user_id)
                    stats.skipped += 1
                    continue
                ledger.write("attempt", user_id, variant=variant)
                ledger.attempted.add(user_id)
                for retry in range(6):
                    try:
                        response = await service.send_product_update(user_id, contents[variant])
                    except ClientError as error:
                        code = error.response.get("Error", {}).get("Code", "")
                        message = error.response.get("Error", {}).get("Message", "")
                        if _quota_exhausted(code, message):
                            # Refused, so not sent: leave it for the next run.
                            ledger.write("unsent", user_id, variant=variant, code=code)
                            ledger.attempted.discard(user_id)
                            stats.stopped = f"SES {code}: {message[:80]}"
                            return stats
                        if code in _THROTTLE_CODES and retry < 5:
                            await asyncio.sleep(min(60, 5 * 2**retry))
                            continue
                        ledger.write("failed", user_id, variant=variant, code=code)
                        ledger.done.add(user_id)
                        stats.failed += 1
                        break
                    except Exception as error:  # noqa: BLE001 - recorded, never retried: the send may have gone out
                        ledger.write("failed", user_id, variant=variant, code=type(error).__name__)
                        ledger.done.add(user_id)
                        stats.failed += 1
                        break
                    else:
                        if response.get("skipped"):
                            ledger.write("skip", user_id, variant=variant, reason=response.get("reason"))
                            stats.skipped += 1
                        else:
                            ledger.write("sent", user_id, variant=variant, message_id=response.get("MessageId"))
                            stats.sent += 1
                            if stats.sent % 50 == 0:
                                logger.info("sent=%d skipped=%d failed=%d", stats.sent, stats.skipped, stats.failed)
                        ledger.done.add(user_id)
                        break
            await asyncio.sleep(max(0.0, interval - (time.monotonic() - started)))
        await lock_connection.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": LOCK_KEY})
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--audience", type=Path, help="JSON lines of {user_id, variant}")
    parser.add_argument("--ledger-dir", type=Path, default=Path("/ledger"))
    parser.add_argument("--rate", type=float, default=1.0, help="sends per second (default 1)")
    parser.add_argument("--daily-cap", type=int, default=3000, help="most SES mail of any kind in a rolling 24 hours")
    parser.add_argument("--examples", metavar="USER_ID", help="send one [Example] copy of each variant to this user and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    if args.examples:
        asyncio.run(send_examples(args.examples))
        return
    if not args.audience:
        parser.error("--audience or --examples is required")
    audience = [json.loads(line) for line in args.audience.read_text().splitlines() if line.strip()]
    unknown = {entry["variant"] for entry in audience} - set(VARIANTS)
    if unknown:
        parser.error(f"unknown variants: {sorted(unknown)}")

    async def main_async() -> Stats:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        return await run(audience, Ledger(args.ledger_dir), rate=args.rate, daily_cap=args.daily_cap, stop=stop)

    stats = asyncio.run(main_async())
    ambiguous = sorted(Ledger(args.ledger_dir).ambiguous)
    print(json.dumps({
        "sent": stats.sent, "skipped": stats.skipped, "failed": stats.failed,
        "stopped": stats.stopped or "finished", "ambiguous": len(ambiguous),
    }))


if __name__ == "__main__":
    main()

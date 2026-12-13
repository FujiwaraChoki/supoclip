"""What the customer actually paid, across every Stripe account that billed them.

Tenure counts from the first paid invoice, not from the subscription that happens
to be cancelling: a customer moved between Stripe accounts has a new subscription
on the destination account, but has been paying since their first invoice on the
source account. Amounts are what Stripe collected (after coupons, with tax, in the
invoice's currency) less refunds, never the list price.

Invoices are read with optional restricted keys, one per account and read-only
(``CANCELLATION_REVIEW_STRIPE_READ_KEYS``, cron worker only). Without a key, or when
Stripe can't be read, the review falls back to the subscriptions it has seen and
says that the amounts are list prices.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

logger = logging.getLogger(__name__)

STRIPE_API = "https://api.stripe.com/v1"
# Invoices still carry `charge` and `tax` in this version, which the summary reads.
STRIPE_VERSION = "2024-06-20"
# 100 invoices a page: 50 pages are over eight years of monthly invoices per account. A history
# longer than that is marked incomplete instead of being shown as the whole story.
MAX_PAGES = 50
REQUEST_TIMEOUT_SECONDS = 20
ACCOUNT_ID = re.compile(r"^acct_[A-Za-z0-9]+$")
# Currencies Stripe counts in whole units (no cents).
ZERO_DECIMAL = frozenset({
    "bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf",
})


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)


class PaymentsUnavailable(Exception):
    """Stripe could not be read; the review falls back to what the subscriptions say."""


def parse_read_keys(raw: str | None) -> dict[str, str]:
    """``acct_A:rk_...,acct_B:rk_...`` -> {account: key}. Only restricted keys are accepted."""
    keys: dict[str, str] = {}
    for part in (raw or "").split(","):
        account, _, key = part.strip().partition(":")
        account, key = account.strip(), key.strip()
        if ACCOUNT_ID.match(account) and key.startswith("rk_"):
            keys[account] = key
    return keys


def money(amount: int | None, currency: str | None) -> str:
    if amount is None or not currency:
        return "unknown"
    currency = currency.lower()
    value = amount if currency in ZERO_DECIMAL else amount / 100
    return f"{value:.0f} {currency.upper()}" if currency in ZERO_DECIMAL else f"{value:.2f} {currency.upper()}"


def _when(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value, timezone.utc)
    return value if isinstance(value, datetime) else None


@dataclass
class Invoice:
    paid_at: datetime
    amount_paid: int
    currency: str
    subtotal: int | None
    discount: int
    tax: int
    refunded: int
    period_start: datetime | None
    period_end: datetime | None
    account: str | None = None

    @property
    def fully_refunded(self) -> bool:
        return self.amount_paid > 0 and self.refunded >= self.amount_paid

    @property
    def kept(self) -> int:
        return max(0, self.amount_paid - self.refunded)


@dataclass
class PaymentHistory:
    """Paid tenure and amounts. ``read_from`` says how much of it is measured."""

    read_from: str  # "invoices" (Stripe, measured) or "subscriptions" (list prices only)
    invoices: list[Invoice] = field(default_factory=list)
    accounts: int = 0
    first_paid_at: datetime | None = None
    list_price: dict[str, Any] | None = None
    gaps: list[str] = field(default_factory=list)
    complete: bool = True

    @property
    def last(self) -> Invoice | None:
        return self.invoices[-1] if self.invoices else None

    def collected(self) -> dict[str, int]:
        """Net amount kept, per currency."""
        totals: dict[str, int] = {}
        for invoice in self.invoices:
            totals[invoice.currency] = totals.get(invoice.currency, 0) + invoice.kept
        return totals

    def for_model(self) -> dict[str, Any]:
        last = self.last
        return {
            "read_from": self.read_from,
            "first_paid_at": self.first_paid_at,
            "paid_invoices": len(self.invoices),
            "fully_refunded_invoices": sum(1 for i in self.invoices if i.fully_refunded),
            "stripe_accounts": self.accounts,
            "collected_net": {c: money(v, c) for c, v in self.collected().items()},
            "last_invoice": None if last is None else {
                "paid": money(last.amount_paid, last.currency), "discount": money(last.discount, last.currency),
                "tax": money(last.tax, last.currency), "refunded": money(last.refunded, last.currency),
                "period": [last.period_start, last.period_end],
            },
            "list_price": self.list_price,
            "history_complete": self.complete,
            "gaps": self.gaps,
        }


def _invoice(raw: dict[str, Any], account: str | None) -> Invoice | None:
    amount = raw.get("amount_paid")
    currency = raw.get("currency")
    if raw.get("status") != "paid" or not isinstance(amount, int) or amount <= 0 or not currency:
        return None
    transitions = raw.get("status_transitions") or {}
    paid_at = _when(transitions.get("paid_at")) or _when(raw.get("created"))
    if paid_at is None:
        return None
    charge = raw.get("charge") if isinstance(raw.get("charge"), dict) else {}
    refunded = max(int(charge.get("amount_refunded") or 0), int(raw.get("post_payment_credit_notes_amount") or 0))
    tax = raw.get("tax")
    if not isinstance(tax, int):
        tax = sum(int(t.get("amount") or 0) for t in raw.get("total_tax_amounts") or [] if isinstance(t, dict))
    discount = sum(int(d.get("amount") or 0) for d in raw.get("total_discount_amounts") or [] if isinstance(d, dict))
    lines = ((raw.get("lines") or {}).get("data") or [])
    period = (lines[0].get("period") if lines and isinstance(lines[0], dict) else None) or {}
    return Invoice(
        paid_at=paid_at, amount_paid=amount, currency=str(currency).lower(),
        subtotal=raw.get("subtotal") if isinstance(raw.get("subtotal"), int) else None,
        discount=discount, tax=tax, refunded=min(refunded, amount),
        period_start=_when(period.get("start") or raw.get("period_start")),
        period_end=_when(period.get("end") or raw.get("period_end")),
        account=account,
    )


def summarize_invoices(invoices: list[tuple[str | None, dict[str, Any]]], complete: bool = True) -> PaymentHistory:
    """Paid invoices from every account, oldest first. Tenure starts at the first one that was kept.

    ``complete`` is False when the listing stopped at its page bound: Stripe lists newest
    first, so the oldest invoices (and the true start of the tenure) may be missing.
    """
    parsed = sorted((i for i in (_invoice(raw, account) for account, raw in invoices) if i), key=lambda i: i.paid_at)
    history = PaymentHistory(read_from="invoices", invoices=parsed,
                             accounts=len({i.account for i in parsed if i.account}))
    kept = [i for i in parsed if not i.fully_refunded]
    history.first_paid_at = kept[0].paid_at if kept else None
    if parsed and not kept:
        history.gaps.append("every paid invoice was fully refunded: no paid tenure")
    if not parsed and complete:
        history.gaps.append("Stripe has no paid invoice for this customer (trial, 100% coupon or never charged)")
    if not complete:
        history.complete = False
        history.gaps.append(f"invoice history is incomplete: listing stopped after {MAX_PAGES} pages on an account, "
                            "so the paying-since date and totals cover only the newest invoices")
    return history


def fallback_history(snapshots: list[dict[str, Any]], reason: str) -> PaymentHistory:
    """From the subscriptions seen in webhooks: when paying started, and the list price with any coupon."""
    starts = []
    for snapshot in snapshots:
        start = _when(snapshot.get("start_date"))
        trial_end = _when(snapshot.get("trial_end"))
        if start is not None:
            starts.append(max(start, trial_end) if trial_end else start)
    latest = next((s for s in snapshots if isinstance(s.get("amount"), int)), None)
    history = PaymentHistory(read_from="subscriptions", first_paid_at=min(starts) if starts else None)
    if latest is not None:
        history.list_price = {
            "amount": latest["amount"], "currency": latest.get("currency"), "interval": latest.get("interval"),
            "coupon": latest.get("coupon"),
        }
    history.gaps.append(f"amounts are list prices, not what was collected: {reason}")
    return history


async def read_invoices(keys: dict[str, str], customers: list[tuple[str, str]],
                        client: httpx.AsyncClient | None = None) -> tuple[list[tuple[str, dict[str, Any]]], bool]:
    """Every paid invoice of these (account, customer) pairs, and whether the listing finished.

    Raises when an account can't be read.
    """
    missing = sorted({account for account, _ in customers if account not in keys})
    if missing:
        raise PaymentsUnavailable(f"no Stripe read key for {len(missing)} of the customer's accounts")
    owned = client is None
    client = client or http_client()
    found: list[tuple[str, dict[str, Any]]] = []
    complete = True
    try:
        for account, customer in customers:
            params: dict[str, Any] = {"customer": customer, "status": "paid", "limit": 100,
                                      "expand[]": "data.charge"}
            for page_number in range(MAX_PAGES):
                try:
                    response = await client.get(f"{STRIPE_API}/invoices", params=params, headers={
                        "Authorization": f"Bearer {keys[account]}", "Stripe-Version": STRIPE_VERSION,
                    })
                except httpx.HTTPError as exc:
                    raise PaymentsUnavailable(f"Stripe could not be reached ({type(exc).__name__})") from None
                if response.status_code != 200:
                    raise PaymentsUnavailable(f"Stripe answered HTTP {response.status_code}")
                page = response.json()
                data = [item for item in page.get("data") or [] if isinstance(item, dict)]
                found.extend((account, item) for item in data)
                if not page.get("has_more") or not data:
                    break
                if page_number == MAX_PAGES - 1:
                    complete = False  # more pages exist past the bound
                    break
                params["starting_after"] = data[-1].get("id")
    finally:
        if owned:
            await client.aclose()
    return found, complete


async def payment_history(keys: dict[str, str], customers: list[tuple[str, str]],
                          snapshots: list[dict[str, Any]]) -> PaymentHistory:
    if not keys:
        return fallback_history(snapshots, "no Stripe read key is configured")
    if not customers:
        return fallback_history(snapshots, "no Stripe customer is linked")
    try:
        found, complete = await read_invoices(keys, customers)
        return summarize_invoices(found, complete)
    except PaymentsUnavailable as exc:
        logger.warning("Cancellation review could not read invoices: %s", exc)
        return fallback_history(snapshots, str(exc))

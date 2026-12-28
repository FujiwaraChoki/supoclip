"""One free preview per inbox, remembered after the account is gone.

``users.preview_used_at`` goes with a deleted account, and Gmail delivers ``a.b@``, ``ab@`` and
``ab+1@`` to the same person, so neither alone stops someone collecting free previews. When a
preview starts, the API puts a keyed hash of the inbox on the account; saving its clip copies the
hash to ``preview_inboxes``. The worker only copies it, so it needs no secret.

No address is stored there and nothing points back at an account. The privacy policy promises rows
are gone within a year: they stop counting after ``KEEP`` and a daily cron deletes them.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_config

KEEP = "INTERVAL '360 days'"
GMAIL = frozenset({"gmail.com", "googlemail.com"})


def canonical_inbox(email: Optional[str]) -> Optional[str]:
    """The inbox an address delivers to: no ``+tag`` anywhere, and no dots on Gmail."""
    local, _, domain = (email or "").strip().lower().rpartition("@")
    domain = domain.rstrip(".")
    if not local or not domain:
        return None
    local = local.split("+", 1)[0] or local
    if domain in GMAIL:
        domain = "gmail.com"
        local = local.replace(".", "") or local
    return f"{local}@{domain}"


def inbox_hash(email: Optional[str]) -> Optional[str]:
    """None without a secret: an unkeyed hash of an address can be guessed back."""
    inbox = canonical_inbox(email)
    secret = get_config().backend_auth_secret
    if not inbox or not secret:
        return None
    return hmac.new(secret.encode(), b"preview-inbox:" + inbox.encode(), hashlib.sha256).hexdigest()


async def inbox_refusal(db: AsyncSession, user_id: str, email: Optional[str]) -> Optional[str]:
    """``used`` or ``running`` when this inbox had, or is getting, a preview on any account."""
    inbox = inbox_hash(email)
    if inbox is None:
        return None
    row = (
        await db.execute(
            text(
                f"""
                SELECT EXISTS (
                         SELECT 1 FROM preview_inboxes WHERE inbox_hash = :inbox AND used_at > NOW() - {KEEP}
                       ) AS used,
                       EXISTS (
                         SELECT 1 FROM tasks JOIN users ON users.id = tasks.user_id
                         WHERE tasks.preview IS NOT NULL AND tasks.status IN ('queued', 'processing')
                           AND users.preview_inbox = :inbox AND users.id <> :id
                       ) AS running
                """
            ),
            {"inbox": inbox, "id": user_id},
        )
    ).one()
    return "used" if row.used else "running" if row.running else None


async def account_inbox(db: AsyncSession, user_id: str) -> Optional[str]:
    return inbox_hash((await db.execute(text("SELECT email FROM users WHERE id = :id"), {"id": user_id})).scalar())


async def note_inbox(db: AsyncSession, user_id: str, inbox: Optional[str]) -> None:
    """Put the inbox's hash on the account as its preview starts. The caller commits."""
    await db.execute(text("UPDATE users SET preview_inbox = :inbox WHERE id = :id"), {"inbox": inbox, "id": user_id})


async def remember_inbox(db: AsyncSession, user_id: str) -> None:
    """Record that the account's inbox had its preview."""
    await db.execute(
        text(
            """
            INSERT INTO preview_inboxes (inbox_hash)
            SELECT preview_inbox FROM users WHERE id = :id AND preview_inbox IS NOT NULL
            ON CONFLICT (inbox_hash) DO UPDATE SET used_at = NOW()
            """
        ),
        {"id": user_id},
    )


async def forget_old_inboxes(db: AsyncSession) -> int:
    result = await db.execute(text(f"DELETE FROM preview_inboxes WHERE used_at <= NOW() - {KEEP}"))
    await db.commit()
    return result.rowcount

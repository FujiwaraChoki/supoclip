"""Who gets the agent (the Chat tab), and who still has to be told it moved there.

- **Full:** Creator ("scale") and Team plans while paid, admins, and every self-hosted install.
- **Trial:** Pro, while paid: a few messages to try it (``AGENT_TRIAL_MESSAGES``, default 5), counted
  over the account's lifetime. Follow-ups and approvals don't count.
- **None:** free accounts, and Pro once the trial is used. Someone with chats from before keeps the tab,
  so those stay readable; everyone else doesn't see it.

Checked on every message, not only when a page loads, so a plan that lapses mid-chat stops new turns.
The ``creator_agent`` feature flag switches the whole thing off per platform from /admin.
"""

from __future__ import annotations

import os
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import feature_flags
from ..services.billing_service import BillingService, grants_paid_access
from .loop import agent_configured

DEFAULT_DAILY_TURNS = 150
DEFAULT_TRIAL_MESSAGES = 5
FULL_PLANS = {"scale", "team"}
# Rows in ``user_feature_tours``, written by the web app (``frontend/src/lib/chat-move.ts``).
CHAT_MOVED = "chat-moved"
CHAT_OPENED = "chat-opened"


def daily_turn_limit() -> int:
    try:
        return max(1, int(os.getenv("AGENT_DAILY_TURN_LIMIT", str(DEFAULT_DAILY_TURNS))))
    except ValueError:
        return DEFAULT_DAILY_TURNS


def trial_message_limit() -> int:
    try:
        return max(0, int(os.getenv("AGENT_TRIAL_MESSAGES", str(DEFAULT_TRIAL_MESSAGES))))
    except ValueError:
        return DEFAULT_TRIAL_MESSAGES


async def trial_messages_used(db: AsyncSession, user_id: str) -> int:
    row = (
        await db.execute(
            text("SELECT COUNT(*) AS n FROM agent_runs WHERE user_id = :id AND trigger = 'user'"),
            {"id": user_id},
        )
    ).fetchone()
    return int(row.n if row else 0)


async def agent_access(
    db: AsyncSession, user_id: str, team_id: Optional[str], platform: feature_flags.Platform
) -> dict:
    """``{"available", "reason", "access", "trial", "plan"}``.

    ``access`` is ``full`` or ``trial`` when available. ``reason`` when not: ``disabled``,
    ``not_configured``, ``plan`` (Free, or a plan without the agent) or ``trial_used`` (Pro after
    its free messages). ``trial`` is ``{"limit", "used"}`` for Pro accounts.
    """
    if not await feature_flags.is_enabled(db, feature_flags.CREATOR_AGENT, platform=platform, user_id=user_id):
        return {"available": False, "reason": "disabled", "access": None, "trial": None, "plan": None}
    if not agent_configured():
        return {"available": False, "reason": "not_configured", "access": None, "trial": None, "plan": None}
    row = (await db.execute(text("SELECT is_admin FROM users WHERE id = :id"), {"id": user_id})).fetchone()
    summary = await BillingService(db).get_usage_summary(user_id, **({"team_id": team_id} if team_id else {}))
    plan = summary.get("plan")
    if row and row.is_admin:
        return {"available": True, "reason": None, "access": "full", "trial": None, "plan": plan}
    if not summary.get("monetization_enabled", True):
        return {"available": True, "reason": None, "access": "full", "trial": None, "plan": plan}
    # Creator ("scale") and Team, while paid: the same plans that may schedule posts.
    if summary.get("can_schedule_posts") or (plan in FULL_PLANS and not summary.get("upgrade_required")):
        return {"available": True, "reason": None, "access": "full", "trial": None, "plan": plan}
    paid_pro = (
        plan == "pro"
        and not team_id
        and grants_paid_access(plan, summary.get("subscription_status"), summary.get("subscription_provider"))
    )
    if paid_pro:
        limit = trial_message_limit()
        used = await trial_messages_used(db, user_id)
        trial = {"limit": limit, "used": min(used, limit)}
        if used < limit:
            return {"available": True, "reason": None, "access": "trial", "trial": trial, "plan": plan}
        return {"available": False, "reason": "trial_used", "access": None, "trial": trial, "plan": plan}
    return {"available": False, "reason": "plan", "access": None, "trial": None, "plan": plan}


async def chat_state(db: AsyncSession, user_id: str, team_id: Optional[str]) -> dict:
    """``{"has_chats", "chat_opened", "chat_move"}`` for the Chat tab.

    The agent used to be the home screen for people who chose it; it is the Chat tab now. ``chat_move`` is
    for the people who knew it there: ``new`` until they've been shown where it went, ``seen`` until they
    open Chat, then ``None``. ``users.home_mode`` is what they chose back then; nothing writes it anymore.
    ``has_chats`` is about this workspace, like the list of chats.
    """
    scope = "team_id = :team_id" if team_id else "team_id IS NULL"
    row = (
        await db.execute(
            text(
                f"""
                SELECT u.home_mode = 'agent' AS was_home,
                       EXISTS (SELECT 1 FROM agent_conversations c WHERE c.user_id = u.id) AS any_chats,
                       EXISTS (SELECT 1 FROM agent_conversations c WHERE c.user_id = u.id AND c.{scope}) AS has_chats,
                       EXISTS (SELECT 1 FROM user_feature_tours f WHERE f.user_id = u.id AND f.tour_id = :opened) AS opened,
                       EXISTS (SELECT 1 FROM user_feature_tours f WHERE f.user_id = u.id AND f.tour_id = :moved) AS moved
                FROM users u WHERE u.id = :id
                """
            ),
            {"id": user_id, "opened": CHAT_OPENED, "moved": CHAT_MOVED, **({"team_id": team_id} if team_id else {})},
        )
    ).fetchone()
    if not row:
        return {"has_chats": False, "chat_opened": False, "chat_move": None}
    knew_it = bool(row.was_home or row.any_chats)
    move = None if row.opened or not knew_it else "seen" if row.moved else "new"
    return {"has_chats": bool(row.has_chats), "chat_opened": bool(row.opened), "chat_move": move}


async def first_name(db: AsyncSession, user_id: str) -> Optional[str]:
    row = (await db.execute(text("SELECT name FROM users WHERE id = :id"), {"id": user_id})).fetchone()
    name = (getattr(row, "name", None) or "").strip()
    return name.split()[0][:40] if name else None

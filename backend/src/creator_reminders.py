"""An optional series of four personal project emails, once per account."""

import hashlib
import logging
import os
from html import escape

from sqlalchemy import text

from .config import get_config
from .database import get_session_maker
from .services.email_service import EmailContent, PRODUCT_UPDATE
from .services.product_update_email_service import ProductUpdateEmailService

logger = logging.getLogger(__name__)


def offer_reminders(user_id: str) -> bool:
    value = os.getenv("CREATOR_REMINDER_PERCENT", "0")
    if not value.isascii() or not value.isdigit() or len(value) > 3:
        return False
    bucket = int(hashlib.sha256(f"creator-mail:{user_id}".encode()).hexdigest()[:8], 16) % 100
    return bucket < int(value) <= 100


def message(base: str, task: str, step: int, clips: int) -> EmailContent:
    noun = "clip" if clips == 1 else "clips"
    title, body, link, label = {
        2: ("Your clips are ready to share", f"Your latest video has {clips} {noun} left to share. Pick a favorite for your next post.", f"/tasks/{task}", "Review clips"),
        4: ("Use the same look on your next video", "Start with the captions, framing and timing from your last project. Just bring the next link.", f"/?mode=manual&style={task}", "Reuse this style"),
        7: ("Your week in SupoClip", f"You have {clips} unposted {noun} in your latest project. Choose one for the coming week.", f"/tasks/{task}", "Review this week"),
        14: ("A new idea for your next upload", "Try following a YouTube channel from your last project. Review new videos before using any minutes.", f"/tasks/{task}", "Set up a channel"),
    }[step]
    url = base.rstrip("/") + link
    return EmailContent(subject=title, category=PRODUCT_UPDATE,
                        html=f'<p>{escape(body)}</p><p><a href="{escape(url)}">{label}</a></p>',
                        text=f"{body}\n\n{label}: {url}")


async def send_creator_reminders(ctx):
    if os.getenv("CREATOR_REMINDER_PERCENT", "0") == "0":
        return
    async with get_session_maker()() as db:
        rows = (await db.execute(text("""
            WITH due AS (
                SELECT p.user_id, p.channel, d.step, latest.id AS task
                FROM creator_preferences p JOIN users u ON u.id=p.user_id
                CROSS JOIN (VALUES (2),(4),(7),(14)) AS d(step)
                CROSS JOIN LATERAL (
                    SELECT id,completed_at FROM tasks WHERE user_id=p.user_id AND team_id IS NULL
                    AND status='completed' AND coalesce(preview->>'status','')<>'pending'
                    ORDER BY completed_at DESC LIMIT 1
                ) latest
                WHERE p.reminders_since IS NOT NULL AND u.product_updates_unsubscribed_at IS NULL
                  AND u.subscription_cancel_at IS NULL AND u.subscription_status='active'
                  AND now()-greatest(p.reminders_since,latest.completed_at)
                      BETWEEN d.step*interval '1 day' AND d.step*interval '1 day'+interval '23 hours'
                  AND (d.step<>14 OR channel IS NULL)
                  AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.user_id=p.user_id
                      AND (t.created_at>latest.completed_at OR t.status IN ('processing','queued')))
                  AND NOT EXISTS (SELECT 1 FROM creator_reminders r WHERE r.user_id=p.user_id
                      AND (r.step>=d.step OR r.claimed_at>now()-interval '36 hours'))
            )
            SELECT due.*, count(g.id) AS clips FROM due JOIN generated_clips g ON g.task_id=due.task
            WHERE NOT EXISTS (SELECT 1 FROM social_posts s WHERE s.clip_id=g.id
                AND s.status IN ('scheduled','published','queued','publishing'))
            GROUP BY due.user_id,due.channel,due.step,due.task ORDER BY due.user_id
        """))).all()
        service = ProductUpdateEmailService(db)
        sent = 0
        for row in rows:
            if not offer_reminders(row.user_id):
                continue
            try:
                # Claim before delivery. A timeout after provider acceptance must never send twice.
                claimed = await db.scalar(text("""
                    INSERT INTO creator_reminders(user_id,step)
                    SELECT user_id,:step FROM creator_preferences
                    WHERE user_id=:uid AND reminders_since IS NOT NULL
                    ON CONFLICT DO NOTHING RETURNING step
                """), dict(uid=row.user_id, step=row.step))
                await db.commit()
                if claimed:
                    await service.send_product_update(row.user_id, message(
                        get_config().app_base_url, row.task, row.step, row.clips
                    ))
                    sent += 1
                    if sent >= 40:
                        break
            except Exception as exc:
                await db.rollback()
                logger.warning("Project email failed (%s)", type(exc).__name__)

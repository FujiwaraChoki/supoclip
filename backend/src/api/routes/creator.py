"""Personal creator workspace. Never inherit another member's sources or publishing data."""
import hashlib
import json
import os
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...auth_headers import resolve_auth_context
from ...config import get_config
from ...creator_channels import MONTH, feed, make_clips, resolve_channel
from ...creator_reminders import offer_reminders
from ...database import get_db
from ...services.social_service import SocialService

router = APIRouter(prefix="/creator", tags=["creator"])


async def personal(request: Request, db: AsyncSession = Depends(get_db)) -> str:
    ctx = await resolve_auth_context(request, db, get_config())
    if ctx.team_id or ctx.via_api_key:
        raise HTTPException(403, "Personal workspace required")
    return ctx.user_id


class ChannelLimits(BaseModel):
    channel: str = Field(min_length=1, max_length=180)
    automatic: bool = False
    budget: int = Field(ge=1, le=10000)
    clips: int = Field(ge=1, le=10)


class Watch(ChannelLimits):
    style: str | None = Field(default=None, max_length=36)


class Action(BaseModel):
    action: Literal["download", "discard", "approve", "skip", "stop", "enable", "disable"]
    id: str = Field(default="", max_length=36)


async def style_for(db, uid, task_id):
    row = (await db.execute(text("""
        SELECT caption_template,include_broll,font_family,font_size,font_color,
               source_metadata AS meta,edit_style FROM tasks
        WHERE id=:id AND user_id=:uid AND team_id IS NULL AND status='completed'
    """), dict(id=task_id, uid=uid))).first()
    if not row:
        raise HTTPException(404, "Video unavailable")
    meta = row.meta or {}
    return {
        **{k: meta[k] for k in ("output_format", "clip_length", "add_subtitles", "cut_long_pauses",
                                 "pause_threshold_ms", "remove_filler_words") if k in meta},
        "caption_template": row.caption_template or "default",
        "include_broll": bool(row.include_broll),
        "font_options": {k: row._mapping[k] for k in ("font_family", "font_size", "font_color")},
        **({"edit_style": row.edit_style} if row.edit_style else {}),
    }


def rollout(uid: str) -> bool:
    percent = os.getenv("CREATOR_TOOLS_PERCENT", "100")
    if not percent.isascii() or not percent.isdigit() or len(percent) > 3:
        return False
    bucket = int(hashlib.sha256(f"creator-tools:{uid}".encode()).hexdigest()[:8], 16) % 100
    return bucket < int(percent) <= 100


async def can_offer_mail(db: AsyncSession, uid: str) -> bool:
    return offer_reminders(uid) and bool(await db.scalar(text("""
        SELECT product_updates_unsubscribed_at IS NULL AND subscription_cancel_at IS NULL
               AND subscription_status='active' FROM users WHERE id=:uid
    """), {"uid": uid}))


@router.get("/home")
async def home(uid: str = Depends(personal), db: AsyncSession = Depends(get_db)):
    args = {"uid": uid}
    prefs = (await db.execute(text(f"""
        SELECT channel, channel_name, automatic, budget, clip_limit, feed_error, reminders_since IS NOT NULL AS reminders,
          (SELECT coalesce(sum(minutes),0) FROM creator_uploads
           WHERE user_id=:uid AND charged_at >= {MONTH}) AS spent
        FROM creator_preferences WHERE user_id=:uid
    """), args)).mappings().first()
    # Existing subscriptions must always have a way to stop.
    if not rollout(uid) and not (prefs and (prefs["channel"] or prefs["reminders"])):
        return {"variant": "control"}
    uploads = (await db.execute(text("""
        SELECT id,title,video FROM creator_uploads WHERE user_id=:uid AND state='review'
        ORDER BY discovered_at DESC LIMIT 15
    """), args)).mappings().all()
    latest = (await db.execute(text("""
        SELECT t.id,s.title,count(*) AS clips FROM tasks t JOIN sources s ON s.id=t.source_id
        JOIN generated_clips g ON g.task_id=t.id
        WHERE t.user_id=:uid AND t.team_id IS NULL AND t.status='completed'
          AND coalesce(t.preview->>'status','') <> 'pending'
        GROUP BY t.id,s.title,t.completed_at ORDER BY t.completed_at DESC LIMIT 1
    """), args)).mappings().first()
    # One vote per action per video. A repeated download never increases its weight.
    preferred = await db.scalar(text("""
        WITH recent AS (
          SELECT id,completed_at,caption_template,source_metadata->>'output_format' AS format,
                 source_metadata->>'clip_length' AS length
          FROM tasks WHERE user_id=:uid AND team_id IS NULL AND status='completed'
          ORDER BY completed_at DESC LIMIT 40
        ), scored AS (
          SELECT r.*,
            (CASE WHEN EXISTS (SELECT 1 FROM social_posts WHERE task_id=r.id AND user_id=:uid
                  AND status='published') THEN 3 ELSE 0 END
            + CASE WHEN EXISTS (SELECT 1 FROM editor_sessions WHERE task_id=r.id) THEN 1 ELSE 0 END
            + coalesce((SELECT sum(CASE WHEN action='download' THEN 2 ELSE -1 END)
                        FROM creator_actions WHERE task_id=r.id AND user_id=:uid),0)) AS votes
          FROM recent r
        )
        SELECT id FROM scored WHERE votes>0
        ORDER BY sum(votes) OVER (PARTITION BY caption_template,format,length) DESC, votes DESC,completed_at DESC LIMIT 1
    """), args)
    social = SocialService(db)
    allowed = await social.has_access(uid)
    top = (await db.execute(text("""
        WITH measured AS (
          SELECT p.task_id,coalesce(p.hook_title,p.title) AS title,p.hook_type,
                 (p.metrics->>'views')::bigint AS views
          FROM social_posts p JOIN tasks t ON t.id=p.task_id AND t.user_id=:uid AND t.team_id IS NULL
          WHERE p.user_id=:uid AND p.team_id IS NULL AND p.status='published'
            AND p.metrics->>'views' ~ '^[0-9]{1,18}$'
        )
        SELECT *,sum(views) OVER () AS total FROM measured ORDER BY views DESC LIMIT 1
    """), args)).mappings().first() if allowed else None
    if top:
        hooks = await social.repo.get_performance_by_hook_type(db, uid)
        best = next((h for h in hooks if h["posts"] >= 2 and h["hook_type"] != "none"), None)
        top = {**top, "hook_type": best["hook_type"] if best else None}
    can_mail = await can_offer_mail(db, uid)
    return dict(variant="tools", prefs=prefs, latest=latest, preferred=preferred, top=top, uploads=uploads, can_mail=can_mail)


@router.get("/style/{task_id}")
async def get_style(task_id: str, uid: str = Depends(personal), db: AsyncSession = Depends(get_db)):
    return await style_for(db, uid, task_id)


@router.post("/channel")
async def watch(body: Watch, uid: str = Depends(personal), db: AsyncSession = Depends(get_db)):
    from ...services.billing_service import BillingService, BillingLimitExceeded

    if not rollout(uid):
        raise HTTPException(403, "Unavailable")
    try:
        await BillingService(db).assert_can_create_task(uid)
    except BillingLimitExceeded:
        raise HTTPException(402, "Check your plan") from None
    style = await style_for(db, uid, body.style) if body.style else {}
    try:
        channel = await resolve_channel(body.channel)
        name, _ = await feed(channel)
    except (httpx.HTTPError, ValueError, SyntaxError, AttributeError):
        raise HTTPException(422, "Channel unavailable") from None
    await db.execute(text("""
        INSERT INTO creator_preferences AS p(user_id,channel,channel_name,automatic,budget,clip_limit,style,following_since,next_poll)
        VALUES (:uid,:channel,:name,:auto,:budget,:clips,CAST(:style AS jsonb),now(),now())
        ON CONFLICT (user_id) DO UPDATE SET channel=:channel,channel_name=:name,automatic=:auto,budget=:budget,clip_limit=:clips,
          style=excluded.style,following_since=now(),next_poll=now(),feed_error=false
    """), dict(uid=uid, channel=channel, name=name, auto=body.automatic, budget=body.budget,
               clips=body.clips, style=json.dumps(style)))
    await clear_pending(db, uid)
    await db.commit()
    return {"ok": True}


@router.post("/limits")
async def update_limits(body: ChannelLimits, uid: str = Depends(personal), db: AsyncSession = Depends(get_db)):
    # Change future uploads without resetting the feed cursor or approving pending videos.
    result = await db.execute(text("""
        UPDATE creator_preferences SET automatic=:auto, budget=:budget, clip_limit=:clips
        WHERE user_id=:uid AND channel=:channel
    """), dict(uid=uid, channel=body.channel, auto=body.automatic, budget=body.budget, clips=body.clips))
    if not result.rowcount:
        raise HTTPException(409, "Channel changed")
    if not body.automatic:
        await db.execute(text("""
            UPDATE creator_uploads SET state='review' WHERE user_id=:uid AND state='auto'
        """), {"uid": uid})
    await db.commit()
    return {"ok": True}


async def clear_pending(db, uid):
    await db.execute(text("""
        UPDATE creator_uploads SET state='skipped' WHERE user_id=:uid AND state IN ('auto','review')
    """), {"uid": uid})


@router.post("/action")
async def action(body: Action, uid: str = Depends(personal), db: AsyncSession = Depends(get_db)):
    params = dict(uid=uid, id=body.id, action=body.action)
    if body.action == "approve":
        return await make_clips(db, uid, body.id)
    if body.action == "skip":
        await db.execute(text("""
            UPDATE creator_uploads SET state='skipped' WHERE user_id=:uid AND id=:id AND state='review'
        """), params)
    elif body.action == "stop":
        await db.execute(text("""
            UPDATE creator_preferences SET channel=NULL,channel_name=NULL,style='{}',automatic=false,next_poll=NULL,feed_error=false
            WHERE user_id=:uid
        """), params)
        await clear_pending(db, uid)
    elif body.action in ("enable", "disable"):
        if body.action == "enable" and not (rollout(uid) and await can_offer_mail(db, uid)):
            raise HTTPException(403, "Unavailable")
        await db.execute(text("""
            INSERT INTO creator_preferences(user_id,reminders_since)
            VALUES (:uid, CASE WHEN :action='enable' THEN now() END)
            ON CONFLICT(user_id) DO UPDATE SET reminders_since=excluded.reminders_since
        """), params)
    else:
        await db.execute(text("""
            INSERT INTO creator_actions(user_id,task_id,action)
            SELECT user_id,id,:action FROM tasks WHERE user_id=:uid AND team_id IS NULL AND id=:id
            ON CONFLICT DO NOTHING
        """), params)
    await db.commit()
    return {"ok": True}

"""Discover public uploads and admit approved videos through the normal task pipeline."""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from xml.etree import ElementTree

import httpx
from fastapi import HTTPException
from sqlalchemy import text

from .config import get_config
from .database import get_session_maker

logger = logging.getLogger(__name__)
CHANNEL = re.compile(r"UC[\w-]{22}", re.ASCII)
VIDEO = re.compile(r"[\w-]{11}", re.ASCII)
MONTH = "date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"


async def _youtube(path: str) -> str:
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        async with client.stream("GET", "https://www.youtube.com/" + path) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > 4_000_000:
                    raise ValueError("Oversized response")
                body.extend(chunk)
            return body.decode("utf-8")


async def resolve_channel(value: str) -> str:
    token = re.sub(r"^(?:https://)?(?:www\.)?youtube\.com/(?:channel/)?", "", value.strip().rstrip("/"))
    if CHANNEL.fullmatch(token):
        return token
    if re.fullmatch(r"@[a-zA-Z0-9._-]{1,100}", token):
        key = get_config().resolve_youtube_data_api_key()
        if key:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(
                    "https://www.googleapis.com/youtube/v3/channels",
                    params={"part": "id", "forHandle": token}, headers={"X-Goog-Api-Key": key},
                )
                if response.is_success:
                    for item in response.json().get("items", []):
                        if CHANNEL.fullmatch(item.get("id", "")):
                            return item["id"]
        page = await _youtube(token)
        match = re.search(r'"externalId":"(UC[\w-]{22})"', page, re.ASCII)
        if match:
            return match[1]
    raise ValueError("Invalid channel")


def parse_feed(xml: str, channel: str) -> tuple[str, list]:
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        raise ValueError("Unsupported XML declaration")
    root = ElementTree.fromstring(xml)
    # Feed headers sometimes omit the UC prefix. Entries always include it.
    if root.findtext("{*}channelId") not in {channel, channel[2:]}:
        raise ValueError("Wrong channel")
    items = []
    for entry in root.findall("{*}entry"):
        video = entry.findtext("{*}videoId") or ""
        if VIDEO.fullmatch(video) and entry.findtext("{*}channelId") == channel:
            published = datetime.fromisoformat(entry.findtext("{*}published").replace("Z", "+00:00"))
            if published.tzinfo is None:
                raise ValueError("Missing time zone")
            items.append((video, (entry.findtext("{*}title") or "YouTube")[:200], published))
    name = (root.findtext("{*}title") or "").strip()[:160]
    return name, sorted(items, key=lambda item: item[2])


async def feed(channel: str) -> tuple[str, list]:
    if not CHANNEL.fullmatch(channel):
        raise ValueError("Invalid channel")
    return parse_feed(await _youtube("feeds/videos.xml?channel_id=" + channel), channel)


async def bind_upload(db, user_id: str, upload: str, task_id: str, seconds: int, *, automatic: bool):
    """In the task INSERT transaction. Serialize budget checks even on unmetered installs."""
    owner = (await db.execute(text("""
        SELECT budget, automatic FROM creator_preferences
        WHERE user_id=:uid AND channel IS NOT NULL FOR UPDATE
    """), {"uid": user_id})).first()
    if not owner:
        raise HTTPException(409, "Channel removed")
    if automatic and not owner.automatic:
        raise HTTPException(409, "Review required")
    minutes = math.ceil(seconds / 60)
    spent = await db.scalar(text(f"""
        SELECT coalesce(sum(minutes),0) FROM creator_uploads
        WHERE user_id=:uid AND charged_at >= {MONTH}
    """), {"uid": user_id})
    if spent + minutes > owner.budget:
        raise HTTPException(409, "Monthly channel budget exceeded")
    result = await db.execute(text("""
        UPDATE creator_uploads SET state='created', task_id=:task, charged_at=now(), minutes=:minutes
        WHERE id=:upload AND user_id=:uid AND state=:state
    """), dict(upload=upload, uid=user_id, task=task_id, minutes=minutes, state="auto" if automatic else "review"))
    if not result.rowcount:
        raise HTTPException(409, "Upload no longer pending")


async def make_clips(db, uid: str, upload: str, *, automatic=False):
    from .api.routes.tasks import _create_task
    from .auth_headers import AuthContext
    from .live_sessions import _InternalRequest, _NoAttempt

    row = (await db.execute(text("""
        SELECT video,title,style,clip_limit FROM creator_uploads u
        JOIN creator_preferences p USING(user_id)
        WHERE u.id=:id AND user_id=:uid AND state=:state AND channel IS NOT NULL
    """), dict(id=upload, uid=uid, state="auto" if automatic else "review"))).first()
    if not row:
        raise HTTPException(409, "Upload no longer available")
    body = {**row.style, "source": {"url": f"https://www.youtube.com/watch?v={row.video}", "title": row.title}}
    result = await _create_task(
        _InternalRequest(body, f"channel:{upload}"), db, _NoAttempt(),
        auth_ctx=AuthContext(user_id=uid), channel_upload=upload, channel_limit=row.clip_limit,
        channel_automatic=automatic,
    )
    # A manually started task may already be processing this source. Reuse it without a second charge.
    await db.execute(text("""
        UPDATE creator_uploads SET state='created',task_id=:task
        WHERE id=:id AND user_id=:uid AND state IN ('auto','review')
    """), dict(id=upload, uid=uid, task=result["task_id"]))
    await db.commit()
    return {"task_id": result["task_id"]}


async def poll_channels(ctx):
    async with get_session_maker()() as db:
        due = (await db.execute(text("""
            UPDATE creator_preferences SET next_poll=now()+interval '30 minutes'
            WHERE user_id IN (SELECT user_id FROM creator_preferences
                WHERE channel IS NOT NULL AND next_poll<=now()
                ORDER BY next_poll LIMIT 10 FOR UPDATE SKIP LOCKED)
            RETURNING user_id, channel, following_since
        """))).all()
        await db.execute(text("""
            DELETE FROM creator_uploads WHERE greatest(discovered_at,charged_at) < now()-interval '32 days'
        """))
        await db.commit()
        for row in due:
            try:
                name, entries = await feed(row.channel)
                now = datetime.now(timezone.utc)
                # Never rediscover a dormant channel's old entries after inbox cleanup.
                after = max(row.following_since, now - timedelta(days=28))
                for video, title, published in entries:
                    if after < published <= now:
                        await db.execute(text("""
                            INSERT INTO creator_uploads(id,user_id,video,title,state)
                            SELECT :id,user_id,:video,:title,CASE WHEN automatic THEN 'auto' ELSE 'review' END
                            FROM creator_preferences WHERE user_id=:uid AND channel IS NOT NULL AND following_since=:since
                            FOR UPDATE ON CONFLICT DO NOTHING
                        """), dict(id=str(uuid4()), uid=row.user_id, video=video, title=title, since=row.following_since))
                failed = False
            except Exception as exc:
                await db.rollback()
                name, failed = "", True
                logger.warning("Channel refresh failed (%s)", type(exc).__name__)
            await db.execute(text("""
                UPDATE creator_preferences SET feed_error=:failed, channel_name=coalesce(nullif(:name,''),channel_name)
                WHERE user_id=:uid AND channel IS NOT NULL AND following_since=:since
            """), dict(uid=row.user_id, since=row.following_since, failed=failed, name=name))
            await db.commit()

        pending = (await db.execute(text("""
            SELECT id,user_id FROM creator_uploads WHERE state='auto' ORDER BY discovered_at LIMIT 8
        """))).all()
        for item in pending:
            try:
                await make_clips(db, item.user_id, item.id, automatic=True)
            except Exception as exc:
                await db.rollback()
                logger.warning("Channel upload needs review (%s)", type(exc).__name__)
                await db.execute(text("UPDATE creator_uploads SET state='review' WHERE id=:id AND state='auto'"),
                                 {"id": item.id})
                await db.commit()

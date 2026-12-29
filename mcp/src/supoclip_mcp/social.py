"""Tools for posting clips to YouTube, TikTok and Instagram, the calendar, and how posts did."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import Field

from . import core
from .client import SupoClipError
from .clips import ClipId, TaskId
from .core import destructive_tool, given, ident, read_tool, to_json, write_tool

PostId = Annotated[str, Field(description="The post id, from supoclip_list_posts.", min_length=1)]
When = Annotated[Optional[str], Field(description="ISO 8601 with the person's UTC offset, e.g. 2027-01-15T18:00:00+01:00.", max_length=40)]


def _with_offset(when: Optional[str]) -> Optional[str]:
    """A time without an offset would be read as UTC and post hours early or late."""
    if when is None:
        return None
    try:
        parsed = datetime.fromisoformat(when.strip().replace("Z", "+00:00"))
    except ValueError:
        raise SupoClipError("scheduled_for must look like 2027-01-15T18:00:00+01:00.") from None
    if parsed.tzinfo is None:
        raise SupoClipError("Add the person's UTC offset to scheduled_for, e.g. 2027-01-15T18:00:00+01:00. Ask for their time zone if you don't know it.")
    return parsed.isoformat()


@read_tool("List Social Accounts")
async def supoclip_list_social_accounts() -> str:
    """The connected YouTube, TikTok and Instagram accounts, and which platforms can be used.

    Returns:
        str: JSON ``{"enabled", "can_schedule", "providers": [...], "connections": [{"id", "provider",
        "display_name", "status"}]}``. Accounts are connected on the website (supoclip_website_links).
    """
    providers = await core.client().request("GET", "/social/providers")
    if providers.get("enabled") is not True:
        return to_json({**providers, "connections": []})
    return to_json({**providers, "connections": (await core.client().request("GET", "/social/connections")).get("connections")})


@read_tool("Publishing Options")
async def supoclip_publishing_options(
    social_account_id: Annotated[str, Field(description="From supoclip_list_social_accounts.", min_length=1)],
) -> str:
    """What an account allows right now: privacy levels, length limits and what must be chosen (TikTok needs a privacy level)."""
    return to_json(await core.client().request(
        "GET", f"/social/connections/{ident(social_account_id, 'social_account_id')}/publishing-options"))


@read_tool("Draft a Post Text")
async def supoclip_draft_caption(
    task_id: TaskId, clip_id: ClipId,
    provider: Annotated[Literal["youtube", "tiktok", "instagram"], Field(description="Where it will be posted.")],
) -> str:
    """Have SupoClip write a title, caption and hashtags for a clip, in its language. Nothing is posted."""
    return to_json(await core.client().request("POST", "/social/captions", timeout=120, json_body={
        "task_id": ident(task_id, "task_id"), "clip_id": ident(clip_id, "clip_id"), "provider": provider}))


@write_tool("Publish or Schedule a Clip")
async def supoclip_publish_clip(
    task_id: TaskId, clip_id: ClipId,
    social_account_id: Annotated[str, Field(description="From supoclip_list_social_accounts.", min_length=1)],
    caption: Annotated[Optional[str], Field(description="The post's text.")] = None,
    title: Annotated[Optional[str], Field(description="Title (YouTube).")] = None,
    hashtags: Annotated[Optional[list[str]], Field(description="Hashtags without #.")] = None,
    privacy_level: Annotated[Optional[str], Field(description="One of the account's options (supoclip_publishing_options).")] = None,
    scheduled_for: When = None,
) -> str:
    """Post a clip to a connected account, now or at ``scheduled_for`` (Creator plan).

    This is public. Show the person the clip, the account, the text and the time, and call this only after they say yes.
    Posting takes a moment: supoclip_get_post tells when it is up. If this fails with a timeout, look at
    supoclip_list_posts before trying again, so nothing is posted twice.
    """
    return to_json(await core.client().request("POST", "/social/posts", timeout=120, json_body={
        "task_id": ident(task_id, "task_id"), "clip_id": ident(clip_id, "clip_id"),
        "social_account_id": ident(social_account_id, "social_account_id"),
        **given(caption=caption, title=title, hashtags=hashtags, privacy_level=privacy_level, scheduled_for=_with_offset(scheduled_for)),
    }))


@read_tool("List Posts")
async def supoclip_list_posts(
    task_id: Annotated[str, Field(description="Only posts of this task.")] = "",
    status: Annotated[
        Optional[Literal["scheduled", "queued", "publishing", "published", "failed", "cancelled"]], Field(description="Only these.")
    ] = None,
    starts_at: Annotated[Optional[str], Field(description="Calendar window start, ISO 8601.")] = None,
    ends_at: Annotated[Optional[str], Field(description="Calendar window end, ISO 8601.")] = None,
    limit: Annotated[int, Field(description="Most posts to return.", ge=1, le=300)] = 50,
) -> str:
    """Scheduled and published posts with their numbers, newest first; with a window, the calendar in time order."""
    params = given(task_id=ident(task_id, "task_id") if task_id else None, status=status, starts_at=starts_at, ends_at=ends_at)
    return to_json(await core.client().request("GET", "/social/posts", params={**params, "limit": limit}))


@read_tool("Get Post")
async def supoclip_get_post(
    post_id: PostId, refresh: Annotated[bool, Field(description="Fetch the latest views and likes first.")] = False,
) -> str:
    """One post: its status, link, error if it failed, and its numbers."""
    path = f"/social/posts/{ident(post_id, 'post_id')}"
    if refresh:
        return to_json(await core.client().request("POST", f"{path}/refresh-metrics", timeout=120))
    return to_json(await core.client().request("GET", path))


@write_tool("Change a Scheduled Post")
async def supoclip_update_post(
    post_id: PostId,
    scheduled_for: When = None,
    title: Annotated[Optional[str], Field(description="New title.")] = None,
    caption: Annotated[Optional[str], Field(description="New text.")] = None,
    hashtags: Annotated[Optional[list[str]], Field(description="New hashtags; replaces them.")] = None,
) -> str:
    """Move or reword a post that is still scheduled. Published posts are changed on the platform itself."""
    body = given(scheduled_for=_with_offset(scheduled_for), title=title, caption=caption, hashtags=hashtags)
    if not body:
        raise SupoClipError("Say what to change.")
    return to_json(await core.client().request("PATCH", f"/social/posts/{ident(post_id, 'post_id')}", json_body=body))


@destructive_tool("Cancel Scheduled Post")
async def supoclip_cancel_post(post_id: PostId) -> str:
    """Stop a scheduled post from going out."""
    return to_json(await core.client().request("POST", f"/social/posts/{ident(post_id, 'post_id')}/cancel"))


@write_tool("Retry Failed Post")
async def supoclip_retry_post(post_id: PostId) -> str:
    """Post again after a failure. This publishes right away, so the person has to want it."""
    return to_json(await core.client().request("POST", f"/social/posts/{ident(post_id, 'post_id')}/retry"))


@destructive_tool("Delete Post Record")
async def supoclip_delete_post(post_id: PostId) -> str:
    """Remove a post from SupoClip's list. A video that is already online stays online."""
    return to_json(await core.client().request("DELETE", f"/social/posts/{ident(post_id, 'post_id')}"))


@read_tool("Post Performance")
async def supoclip_get_performance(
    days: Annotated[int, Field(description="Days of daily views to include.", ge=1, le=365)] = 30,
) -> str:
    """How published clips did: totals, best clips, results by hook, platform and length, and views per day."""
    summary = await core.client().request("GET", "/social/performance")
    daily = await core.client().request("GET", "/social/performance/timeseries", params={"days": days})
    return to_json({"summary": summary, "daily_views": daily})

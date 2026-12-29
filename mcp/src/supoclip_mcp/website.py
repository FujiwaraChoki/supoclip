"""What stays in the browser, and a line to the people who make SupoClip."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from . import core
from .core import SETTINGS, read_tool, to_json, write_tool

_PAGES = {
    "projects": ("/list", "Every project with its clips, to watch and download."),
    "studio": ("/tasks/{task_id}/edit", "The editor, for changes by hand."),
    "plan": ("/settings#plan", "Choose, change or cancel a plan, and invoices."),
    "account": ("/settings", "Name, email, password, language, deleting the account."),
    "social_accounts": ("/settings/social", "Connect or disconnect YouTube, TikTok and Instagram."),
    "team": ("/settings/team", "Create a team, invite or remove people."),
    "api_keys": ("/settings/api-keys", "Make or revoke API keys and disconnect AI apps."),
    "creator_program": ("/settings/creator-program", "Apply to the creator program, and payouts."),
    "calendar": ("/calendar", "The posting calendar."),
    "analytics": ("/analytics", "Charts of views and posts."),
}


@read_tool("Website Links")
async def supoclip_website_links() -> str:
    """Pages for what needs the person themselves: payment, sign-in and password, connecting social accounts, inviting
    people, API keys. Give them the link; you can't do these for them."""
    return to_json({name: {"url": f"{SETTINGS.app_url}{path}", "for": use} for name, (path, use) in _PAGES.items()})


@write_tool("Send Feedback to SupoClip")
async def supoclip_send_feedback(
    message: Annotated[str, Field(description="What the person wants to tell SupoClip, in their words.", min_length=1, max_length=2000)],
    category: Annotated[Literal["bug", "feature", "general"], Field(description="What it is about.")] = "general",
) -> str:
    """Send a message to the SupoClip team. Only when the person asks for it, and after they saw the text."""
    return to_json(await core.client().request("POST", "/feedback", json_body={"category": category, "message": message}))

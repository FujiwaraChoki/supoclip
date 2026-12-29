"""What every tool module shares: the FastMCP instance, the API client of the current caller, and how tools answer."""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import re
import shlex
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.fastmcp import FastMCP

from .client import AuthNotConfiguredError, SupoClipClient, SupoClipError
from .config import load_settings

# httpx logs every address it asks for, and the signed links to clips are as good as the files.
logging.getLogger("httpx").setLevel(logging.WARNING)

SETTINGS = load_settings()
CLIENT = SupoClipClient(SETTINGS)
# Clips without dynamic edits are cut again inside the request.
SLOW_SECONDS = 280.0

INSTRUCTIONS = """\
SupoClip turns long videos into short captioned clips, and these tools can do what its website does for an account.

- Make clips: supoclip_create_clip_task, then supoclip_wait_for_task. Leave `intensity` alone unless the person says how \
hard to edit; the account's best editing is used by itself. Use a saved preset (supoclip_list_presets) when the video belongs to that show.
- Change a clip: supoclip_ai_edit_clip takes plain words and is the first choice. supoclip_edit_draft sets exact values. \
Both change a draft; supoclip_render_clip makes the video.
- Post: ask before anything goes public. Show the clip, the account and the text, and wait for a yes.
- Making clips uses the plan's minutes. Never start a video, delete or publish anything the person didn't ask for.
- Long work returns an id. When a tool says it is still working, call it again with that id instead of starting over.
- What only the website can do (sign-in, payment, connecting accounts, invites): supoclip_website_links.
"""


def build_mcp() -> FastMCP:
    # Authentication is applied by the HTTP app (see http_app.py), identically
    # on every transport, rather than by FastMCP's own per-transport apps.
    return FastMCP("supoclip_mcp", instructions=INSTRUCTIONS, host=SETTINGS.mcp_host, port=SETTINGS.mcp_port)


mcp = build_mcp()


def client() -> SupoClipClient:
    """The API as the caller: their own key on a hosted server, the configured one otherwise."""
    access_token = get_access_token()
    if access_token and access_token.token:
        return SupoClipClient(replace(SETTINGS, api_key=access_token.token, user_id=None, auth_secret=None))
    return CLIENT


def hosted() -> bool:
    """Served over HTTP: this process' disk is not the person's, so files go out as links and come in with ``curl``."""
    return SETTINGS.mcp_transport == "http"


def to_json(data: object) -> str:
    return json.dumps(data, indent=2, default=str, ensure_ascii=False)


def tool_errors(func: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Wrap a tool so backend/auth errors come back as readable text, not stack traces."""

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except (AuthNotConfiguredError, SupoClipError) as exc:
            return f"Error: {exc}"
        except Exception as exc:  # pragma: no cover - defensive
            return f"Error: unexpected {type(exc).__name__}: {exc}"

    return wrapper


def _tool(title: str, *, read_only: bool, idempotent: bool, destructive: bool = False, **options: Any):
    """Register under the function name and keep error handling consistent for all tools."""
    register = mcp.tool(annotations={
        "title": title,
        "readOnlyHint": read_only,
        "destructiveHint": destructive,
        "idempotentHint": idempotent,
        "openWorldHint": True,
    }, **options)

    def decorate(func):
        return register(tool_errors(func))

    return decorate


read_tool = functools.partial(_tool, read_only=True, idempotent=True)
write_tool = functools.partial(_tool, read_only=False, idempotent=False)
destructive_tool = functools.partial(_tool, read_only=False, idempotent=True, destructive=True)


def safe_filename(name: str, default: str, extension: str = ".mp4") -> str:
    """Reduce an arbitrary string to a safe basename with ``extension`` (no path traversal)."""
    base = os.path.basename((name or "").strip()) or default
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    if not base.lower().endswith(extension):
        base = f"{base}{extension}"
    return base


def ident(value: str, name: str) -> str:
    """An id for a path. Anything that could reach another route is refused."""
    cleaned = (value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cleaned):
        raise SupoClipError(f"{name} is not an id. Pass it exactly as SupoClip returned it.")
    return cleaned


def given(**fields: Any) -> dict[str, Any]:
    """The arguments somebody passed."""
    return {name: value for name, value in fields.items() if value is not None}


async def fetch_file(path: str, filename: str) -> dict[str, Any]:
    """A file of the API for the person: a link they can open on a hosted server, else saved to the download folder."""
    if hosted():
        link = await client().link(path)
        if link:
            return {"download_url": link, "filename": filename, "note": "The link works for a short time. Give it to the person."}
        return {"filename": filename, "message": f"This server has no direct links. Download it at {SETTINGS.app_url}/list."}
    return await client().download(path, SETTINGS.download_dir, filename)


async def poll(path: str, done: set[str], wait_seconds: float, every: float = 3.0) -> dict[str, Any]:
    """Read ``path`` until its ``status`` is in ``done`` or the time is up; the last answer either way."""
    deadline = time.monotonic() + wait_seconds
    while True:
        state = await client().request("GET", path)
        if state.get("status") in done or time.monotonic() >= deadline:
            return state
        await asyncio.sleep(every)


def curl(url: str, token: str, field: str, extension: str) -> str:
    """One command that sends a file from the person's computer."""
    return (f"curl -sS --fail-with-body -H {shlex.quote(f'Authorization: Bearer {token}')} "
            f"-F '{field}=@/path/to/file.{extension}' {shlex.quote(url)}")


def local_file(path: str, max_bytes: Optional[int] = None) -> Path:
    file = Path(path).expanduser()
    if not file.is_file():
        raise SupoClipError(f"There is no file at {path}.")
    if max_bytes and file.stat().st_size > max_bytes:
        raise SupoClipError(f"{file.name} is larger than {max_bytes // (1024 * 1024)} MB.")
    return file

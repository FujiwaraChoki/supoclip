#!/usr/bin/env python3
"""
MCP server for SupoClip — an AI tool that turns long-form videos into short,
vertical, subtitled viral clips.

The server talks to the SupoClip REST API. By default it targets the official
hosted instance at ``https://api.supoclip.com``; set ``SUPOCLIP_API_URL`` to
use a self-hosted backend. Authenticate by creating an API key in your SupoClip
account and exposing it as ``SUPOCLIP_API_KEY``.

Typical workflow:
    1. ``supoclip_create_clip_task`` with a YouTube URL  -> returns a task_id
       (``workflow`` picks highlights, a series, topic clips, a recap or a trailer)
    2. ``supoclip_wait_for_task`` (or poll ``supoclip_get_task``) until done
    3. ``supoclip_list_clips`` / ``supoclip_download_clip`` to retrieve results
"""

from __future__ import annotations

import asyncio
import base64
import functools
import json
import os
import re
import time
import unicodedata
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Awaitable, Callable, Optional

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.auth.middleware.auth_context import get_access_token
from pydantic import Field

try:  # Python 3.10 lacks typing.Literal niceties only in edge cases; import is fine.
    from typing import Literal
except ImportError:  # pragma: no cover
    from typing_extensions import Literal  # type: ignore

from .auth import AuthHelp, SupoClipApiKeyVerifier
from .client import AuthNotConfiguredError, SupoClipClient, SupoClipError
from .config import load_settings
from .http_app import build_http_app
from .oauth import build_oauth_routes

SETTINGS = load_settings()
CLIENT = SupoClipClient(SETTINGS)


def _build_mcp() -> FastMCP:
    # Authentication is applied by the HTTP app (see http_app.py), identically
    # on every transport, rather than by FastMCP's own per-transport apps.
    return FastMCP(
        "supoclip_mcp",
        host=SETTINGS.mcp_host,
        port=SETTINGS.mcp_port,
    )


def _public_url() -> str:
    return SETTINGS.mcp_public_url or f"http://{SETTINGS.mcp_host}:{SETTINGS.mcp_port}"


def build_app(server: Optional[FastMCP] = None):
    """The ASGI app for ``SUPOCLIP_MCP_TRANSPORT=http`` (both transports)."""
    verifier = (
        SupoClipApiKeyVerifier(SETTINGS.api_url, SETTINGS.timeout)
        if SETTINGS.mcp_require_bearer_auth
        else None
    )
    oauth_routes = None
    if verifier is not None and SETTINGS.oauth_enabled:
        oauth_routes = build_oauth_routes(
            public_url=_public_url(),
            app_url=SETTINGS.app_url,
            api_url=SETTINGS.api_url,
            secret=SETTINGS.mcp_oauth_secret or "",
            verifier=verifier,
            docs_url=AuthHelp.docs_url,
        )
    return build_http_app(
        server or mcp,
        public_url=_public_url(),
        app_url=SETTINGS.app_url,
        verifier=verifier,
        mount_path=SETTINGS.mcp_mount_path,
        oauth_routes=oauth_routes,
    )


mcp = _build_mcp()

ProcessingMode = Literal["fast", "balanced", "quality"]
OutputFormat = Literal["vertical", "vertical_fit", "vertical_pan", "vertical_split", "original"]
ExportPreset = Literal["tiktok", "reels", "shorts"]
TERMINAL_STATES = {"completed", "error", "cancelled"}
VALID_OUTPUT_FORMATS = {"vertical", "vertical_fit", "vertical_pan", "vertical_split", "original"}

# Mirrors backend/src/workflows/options.py so bad requests fail here with a clear
# message instead of a 422 round trip. The backend stays the authority.
WORKFLOWS = ("highlights", "series", "topic", "recap", "trailer")
TOPIC_MIN_CHARS, TOPIC_MAX_CHARS = 2, 120
INSTRUCTIONS_MAX_CHARS = 500
SERIES_MIN_PARTS, SERIES_MAX_PARTS = 2, 10
# Invisible characters the backend strips before measuring (ZWJ/ZWNJ are kept).
_INVISIBLE = re.compile("[\u00ad\u180e\u200b\u2060\ufeff\u202a-\u202e\u2066-\u2069]")
_LINE_BREAKS = re.compile("\r\n|[\r\u2028\u2029\u0085\u000b\u000c]")
_INLINE_SPACE = re.compile(r"[^\S\n]+")
_SPACE_AROUND_NEWLINES = re.compile(r" ?\n ?")
_EXTRA_NEWLINES = re.compile(r"\n{3,}")
# One Han, kana or Hangul character is already a searchable word.
_ONE_CHARACTER_WORD = re.compile(
    "^[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af\U00020000-\U0003134f]$"
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _json(data: object) -> str:
    return json.dumps(data, indent=2, default=str, ensure_ascii=False)


def _client() -> SupoClipClient:
    access_token = get_access_token()
    if access_token and access_token.token:
        return SupoClipClient(
            replace(
                SETTINGS,
                api_key=access_token.token,
                user_id=None,
                auth_secret=None,
            )
        )
    return CLIENT


def tool_errors(func: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[str]]:
    """Wrap a tool so backend/auth errors come back as readable text, not stack traces."""

    @functools.wraps(func)
    async def wrapper(*args, **kwargs) -> str:
        try:
            return await func(*args, **kwargs)
        except AuthNotConfiguredError as exc:
            return f"Error: {exc}"
        except SupoClipError as exc:
            return f"Error: {exc}"
        except Exception as exc:  # pragma: no cover - defensive
            return f"Error: unexpected {type(exc).__name__}: {exc}"

    return wrapper


def _normalize_text(value: str, *, keep_newlines: bool) -> str:
    """Normalize like the API (``normalize_text`` in workflows/options.py): NFC,
    one kind of line break, no control or invisible characters, single spaces,
    at most one blank line (newlines only when ``keep_newlines``)."""
    text = unicodedata.normalize("NFC", value or "")
    text = _LINE_BREAKS.sub("\n", text).replace("\t", " ")
    if not keep_newlines:
        text = text.replace("\n", " ")
    text = "".join(
        ch for ch in text if ch == "\n" or unicodedata.category(ch) not in ("Cc", "Cs")
    )
    text = _INVISIBLE.sub("", text)
    text = _INLINE_SPACE.sub(" ", text)
    if keep_newlines:
        text = _SPACE_AROUND_NEWLINES.sub("\n", text)
        text = _EXTRA_NEWLINES.sub("\n\n", text)
    return text.strip()


def _workflow_fields(workflow: str, topic: str, part_count: int, instructions: str) -> dict:
    """Validate the workflow arguments and return the request fields they add.

    Plain highlights add nothing, so the request is exactly what it was before
    workflows existed.
    """
    workflow = (workflow or "highlights").strip().lower()
    if workflow not in WORKFLOWS:
        raise SupoClipError("workflow must be highlights, series, topic, recap or trailer.")

    fields: dict = {} if workflow == "highlights" else {"workflow": workflow}
    cleaned_topic = _normalize_text(topic, keep_newlines=False)
    if workflow == "topic":
        searchable = any(ch.isalnum() for ch in cleaned_topic) and (
            len(cleaned_topic) >= TOPIC_MIN_CHARS or _ONE_CHARACTER_WORD.match(cleaned_topic)
        )
        if not searchable:
            raise SupoClipError("topic is required for workflow='topic': name the subject to look for, e.g. 'pricing'.")
        if len(cleaned_topic) > TOPIC_MAX_CHARS:
            raise SupoClipError(f"topic must be at most {TOPIC_MAX_CHARS} characters.")
        fields["workflow_options"] = {"topic": cleaned_topic}
    elif cleaned_topic:
        raise SupoClipError("topic is only used with workflow='topic'.")

    if part_count:
        if workflow != "series":
            raise SupoClipError("part_count is only used with workflow='series'.")
        if not SERIES_MIN_PARTS <= part_count <= SERIES_MAX_PARTS:
            raise SupoClipError("part_count must be 0 (auto) or 2 to 10.")
        fields["workflow_options"] = {"part_count": int(part_count)}

    cleaned_instructions = _normalize_text(instructions, keep_newlines=True)
    if len(cleaned_instructions) > INSTRUCTIONS_MAX_CHARS:
        raise SupoClipError(f"instructions must be at most {INSTRUCTIONS_MAX_CHARS} characters.")
    if cleaned_instructions:
        fields["instructions"] = cleaned_instructions
    return fields


def _safe_filename(name: str, default: str) -> str:
    """Reduce an arbitrary string to a safe ``.mp4`` basename (no path traversal)."""
    base = os.path.basename((name or "").strip()) or default
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    if not base.lower().endswith(".mp4"):
        base = f"{base}.mp4"
    return base


# --------------------------------------------------------------------------- #
# Public, unauthenticated tools
# --------------------------------------------------------------------------- #
@mcp.tool(
    name="supoclip_health",
    annotations={
        "title": "SupoClip Health & Config",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_health() -> str:
    """Report SupoClip API status and how this MCP server is configured.

    Use this first to confirm connectivity and that credentials are set up. It
    requires no authentication and reveals no secrets.

    Returns:
        str: JSON with the configured ``api_url``, ``auth_mode``
        (one of ``api_key``/``signed_headers``/``unsigned_user_id``/``none``),
        whether the server is ``authenticated``, the download directory, and the
        backend's reported version/status.
    """
    root = await _client().request("GET", "/", authenticated=False)
    health = await _client().request("GET", "/health", authenticated=False)
    return _json(
        {
            "configured": {
                "api_url": SETTINGS.api_url,
                "auth_mode": "bearer_token" if get_access_token() else SETTINGS.auth_mode,
                "authenticated": bool(get_access_token()) or SETTINGS.is_authenticated,
                "download_dir": SETTINGS.download_dir,
                "mcp_transport": SETTINGS.mcp_transport,
            },
            "backend": root,
            "health": health,
        }
    )


@mcp.tool(
    name="supoclip_list_caption_templates",
    annotations={
        "title": "List Caption Templates",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_list_caption_templates() -> str:
    """List the caption/subtitle templates available for clip generation.

    Each template id (e.g. ``default``, ``hormozi``, ``mrbeast``) can be passed
    as ``caption_template`` to ``supoclip_create_clip_task``. No auth required.

    Returns:
        str: JSON ``{"templates": [{"id", "name", "description", "animation",
        "font_family", "font_size", "font_color", ...}]}``.
    """
    data = await _client().request("GET", "/caption-templates", authenticated=False)
    return _json(data)


@mcp.tool(
    name="supoclip_list_transitions",
    annotations={
        "title": "List Transition Effects",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_list_transitions() -> str:
    """List available video transition effects. No auth required.

    Returns:
        str: JSON ``{"transitions": [{"name", "display_name", "file_path"}]}``.
    """
    data = await _client().request("GET", "/transitions", authenticated=False)
    return _json(data)


@mcp.tool(
    name="supoclip_broll_status",
    annotations={
        "title": "B-roll Availability",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_broll_status() -> str:
    """Report whether automatic B-roll overlays are configured on the backend.

    If ``configured`` is false, passing ``include_broll=true`` when creating a
    task has no effect. No auth required.

    Returns:
        str: JSON ``{"configured": bool, "provider": str | null}``.
    """
    data = await _client().request("GET", "/broll/status", authenticated=False)
    return _json(data)


# --------------------------------------------------------------------------- #
# Authenticated tools — discovery & account
# --------------------------------------------------------------------------- #
@mcp.tool(
    name="supoclip_list_fonts",
    annotations={
        "title": "List Fonts",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_list_fonts() -> str:
    """List subtitle fonts available to the authenticated account.

    Any returned ``name`` can be used as ``font_family`` in
    ``supoclip_create_clip_task``. Requires authentication.

    Returns:
        str: JSON ``{"fonts": [{"name", "display_name", ...}]}``.
    """
    data = await _client().request("GET", "/fonts")
    return _json(data)


@mcp.tool(
    name="supoclip_list_watermarks",
    annotations={
        "title": "List Watermarks",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_list_watermarks() -> str:
    """List the account's watermark library.

    Watermarks are images burned into clip downloads. Each entry has an
    ``id`` that can be passed to ``supoclip_export_clip`` as
    ``watermark_ids``. Requires authentication.

    Returns:
        str: JSON ``{"count": int, "watermarks": [...]}``.
    """
    document = await _client().request("GET", "/appearance")
    settings = document.get("settings") if isinstance(document, dict) else {}
    overlays = settings.get("overlays") if isinstance(settings, dict) else []
    overlays = overlays if isinstance(overlays, list) else []
    return _json({"count": len(overlays), "watermarks": overlays})


@mcp.tool(
    name="supoclip_upload_watermark",
    annotations={
        "title": "Upload Watermark",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_upload_watermark(
    path: Annotated[
        str,
        Field(
            description="Local PNG, JPEG, or WebP file to add to the watermark library.",
            min_length=1,
        ),
    ],
    name: Annotated[
        str,
        Field(default="", description="Display name. Defaults to the file name.", max_length=80),
    ] = "",
    x_percent: Annotated[
        float,
        Field(default=50.0, description="Centre X, 0-100% of the frame width.", ge=0, le=100),
    ] = 50.0,
    y_percent: Annotated[
        float,
        Field(default=50.0, description="Centre Y, 0-100% of the frame height.", ge=0, le=100),
    ] = 50.0,
    width_percent: Annotated[
        float,
        Field(default=25.0, description="Image width, 2-100% of the frame width.", ge=2, le=100),
    ] = 25.0,
    opacity: Annotated[
        float,
        Field(default=1.0, description="Opacity, 0.1-1.0.", ge=0.1, le=1.0),
    ] = 1.0,
    rotation: Annotated[
        float,
        Field(default=0.0, description="Clockwise rotation in degrees, -180 to 180.", ge=-180, le=180),
    ] = 0.0,
) -> str:
    """Add an image to the watermark library.

    The watermark is stored once and can be reused on every download. Pass its
    ``id`` to ``supoclip_export_clip`` to burn it into a clip. Requires
    authentication.

    Args:
        path: Local PNG, JPEG, or WebP file, up to 3 MB.
        name: Display name; defaults to the file name.
        x_percent: Centre X as a percentage of the frame width.
        y_percent: Centre Y as a percentage of the frame height.
        width_percent: Image width as a percentage of the frame width.
        opacity: 0.1-1.0.
        rotation: Clockwise rotation in degrees.

    Returns:
        str: JSON ``{"watermark": {...}, "count": int}``.
    """
    source = Path(path).expanduser()
    if not source.is_file():
        raise SupoClipError(f"Watermark image not found: {source}")
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(source.suffix.lower())
    if mime is None:
        raise SupoClipError("Watermark must be a PNG, JPEG, or WebP image.")
    payload = source.read_bytes()
    if not payload:
        raise SupoClipError("Watermark image is empty.")
    if len(payload) > 3 * 1024 * 1024:
        raise SupoClipError("Watermark image is larger than 3 MB.")

    document = await _client().request("GET", "/appearance")
    settings = document.get("settings") if isinstance(document, dict) else None
    if not isinstance(settings, dict):
        raise SupoClipError("The API returned an unexpected appearance document.")
    overlays = list(settings.get("overlays") or [])
    overlays.append(
        {
            "name": name.strip() or source.stem,
            "data_url": f"data:{mime};base64,{base64.b64encode(payload).decode('ascii')}",
            "position": "center",
            "x_percent": x_percent,
            "y_percent": y_percent,
            "width_percent": width_percent,
            "opacity": opacity,
            "rotation": rotation,
        }
    )
    settings["overlays"] = overlays
    saved = await _client().request("PUT", "/appearance", json_body=settings)
    stored = (saved.get("settings") or {}).get("overlays") or []
    return _json({"watermark": stored[-1] if stored else None, "count": len(stored)})


@mcp.tool(
    name="supoclip_delete_watermark",
    annotations={
        "title": "Delete Watermark",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_delete_watermark(
    watermark_id: Annotated[
        str, Field(description="The watermark id from supoclip_list_watermarks.", min_length=1)
    ],
) -> str:
    """Remove a watermark from the library and delete its image.

    Downloads that already used it are not changed. Requires authentication.

    Args:
        watermark_id: The watermark id to remove.

    Returns:
        str: JSON ``{"removed": str, "count": int}``.
    """
    saved = await _client().request("DELETE", f"/appearance/overlays/{watermark_id}")
    stored = (saved.get("settings") or {}).get("overlays") or []
    return _json({"removed": watermark_id, "count": len(stored)})


@mcp.tool(
    name="supoclip_billing_summary",
    annotations={
        "title": "Billing & Usage Summary",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_billing_summary() -> str:
    """Get the authenticated account's plan, usage and remaining minutes.

    Plans are metered in minutes of source video per month; a video uses its
    full length (rounded up to the minute). Useful before creating tasks to
    check whether the remaining minutes cover the next video. Requires
    authentication.

    Returns:
        str: JSON with ``plan`` (``pro`` or ``scale``, shown as Creator),
        ``subscription_status``, ``usage_minutes``, ``minute_limit``,
        ``remaining_minutes``, ``output_short_side`` (720 or 1080),
        ``can_schedule_posts``, ``upgrade_required`` and ``monetization_enabled``.
    """
    data = await _client().request("GET", "/tasks/billing/summary")
    return _json(data)


# --------------------------------------------------------------------------- #
# Authenticated tools — task lifecycle
# --------------------------------------------------------------------------- #
@mcp.tool(
    name="supoclip_create_clip_task",
    annotations={
        "title": "Create Clipping Task",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_create_clip_task(
    url: str = "",
    title: str = "",
    processing_mode: str = "fast",
    output_format: str = "vertical",
    add_subtitles: bool = True,
    caption_template: str = "default",
    include_broll: bool = False,
    font_family: str = "",
    font_size: int = 0,
    font_color: str = "",
    cut_long_pauses: bool = True,
    remove_filler_words: bool = True,
    clip_length: str = "auto",
    workflow: str = "highlights",
    topic: str = "",
    part_count: int = 0,
    instructions: str = "",
) -> str:
    """Create a SupoClip task that downloads a video and generates viral short clips.

    Processing is asynchronous: this returns immediately with a ``task_id``.
    Track progress with ``supoclip_wait_for_task`` or ``supoclip_get_task``, then
    fetch results with ``supoclip_list_clips`` / ``supoclip_download_clip``.

    Requires authentication. On the hosted service a paid plan / available quota
    may be required (a 402 error indicates this — see ``supoclip_billing_summary``).

    workflow: what to make. "highlights" (default) = the best standalone clips.
    "series" = one story split into ordered, numbered parts (Part 1..N) cut on
    clean shared boundaries; clip_length sets part length; part_count 0 = auto
    or 2-10. "topic" = every strong standalone moment about `topic` (required);
    fails with code topic_not_found and suggested topics when the video barely
    covers it. "recap" = ONE short video covering the main points in order;
    clip_length sets total length. "trailer" = ONE short teaser that never
    reveals the payoff; clip_length sets total length. Series/recap/trailer need
    videos of at least 2/3/3 minutes. instructions: optional free-text editorial
    guidance for any workflow (max 500 characters), e.g. "skip the sponsor read"
    or "focus on the hiring story".

    Workflows other than plain highlights may not be enabled for every account
    (403 WORKFLOW_NOT_AVAILABLE); ``supoclip_list_workflows`` tells you first.
    A failed workflow task ends with ``status: error`` and an ``error_code``
    (e.g. ``topic_not_found``, with ``workflow_plan.error.details.suggested_topics``),
    and its minutes are refunded.

    Args:
        url: YouTube or direct video URL to clip.
        title: Optional task title.
        processing_mode: 'fast' | 'balanced' | 'quality'.
        output_format: 'vertical' | 'vertical_fit' (full frame on 9:16) | 'vertical_pan' | 'vertical_split' | 'original'.
        add_subtitles: Whether to burn in subtitles.
        caption_template: Caption template id.
        include_broll: Whether to add B-roll overlays.
        font_family / font_size / font_color: Optional subtitle styling overrides.
        cut_long_pauses: Shorten long silences to a natural breath (default on).
        remove_filler_words: Cut disfluencies like "um" and "uh" (default on).
        clip_length: auto, short, medium or long. Highlights and topic clips: per
            clip, auto (15-60s), short (15-30s), medium (30-60s), long (60-120s).
            Series: per part, auto (45-150s), short (30-60s), medium (45-90s),
            long (90-175s). Recap: total, auto (scales with the video), short
            (~45s), medium (~75s), long (~2 min). Trailer: total, auto (~30s),
            short (~20s), medium (~40s), long (~60s).
        workflow: 'highlights' | 'series' | 'topic' | 'recap' | 'trailer'.
        topic: The subject to find (workflow='topic' only), max 120 characters.
        part_count: Series parts, 0 = auto or 2-10 (workflow='series' only).
        instructions: Optional editorial guidance for any workflow, max 500 characters.

    Returns:
        str: JSON ``{"task_id": str, "job_id": str, "message": str}`` on success.
    """
    cleaned_url = (url or "").strip()
    if len(cleaned_url) < 4:
        raise SupoClipError("url is required. Pass a YouTube URL or direct video URL.")

    if clip_length not in {"auto", "short", "medium", "long"}:
        raise SupoClipError("clip_length must be auto, short, medium, or long")

    workflow_fields = _workflow_fields(workflow, topic, part_count, instructions)

    normalized_mode = processing_mode if processing_mode in {"fast", "balanced", "quality"} else "fast"
    normalized_format = output_format if output_format in VALID_OUTPUT_FORMATS else "vertical"

    source: dict = {"url": cleaned_url[:2000]}
    cleaned_title = title.strip()
    if cleaned_title:
        source["title"] = cleaned_title[:300]

    body: dict = {
        "source": source,
        "processing_mode": normalized_mode,
        "clip_length": clip_length,
        "output_format": normalized_format,
        "add_subtitles": add_subtitles,
        "caption_template": (caption_template or "default").strip()[:50] or "default",
        "include_broll": include_broll,
    }

    font_options: dict = {}
    cleaned_font_family = font_family.strip()
    if cleaned_font_family:
        font_options["font_family"] = cleaned_font_family[:100]
    if font_size:
        font_options["font_size"] = max(12, min(72, int(font_size)))
    cleaned_font_color = font_color.strip()
    if re.match(r"^#[0-9A-Fa-f]{6}$", cleaned_font_color):
        font_options["font_color"] = cleaned_font_color
    if font_options:
        body["font_options"] = font_options

    body["cut_long_pauses"] = bool(cut_long_pauses)
    body["remove_filler_words"] = bool(remove_filler_words)
    body.update(workflow_fields)

    data = await _client().request("POST", "/tasks/", json_body=body)
    return _json(data)


@mcp.tool(
    name="supoclip_create_clip",
    annotations={
        "title": "Create Clip",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_create_clip(url: str = "") -> str:
    """Create a SupoClip highlights task from a YouTube or direct video URL.

    This is a compatibility alias for clients that fail to pass arguments to
    the richer ``supoclip_create_clip_task`` tool. Pass the video URL in the
    ``url`` argument. For a series, topic clips, a recap or a trailer, use
    ``supoclip_create_clip_task`` with ``workflow``.
    """
    return await supoclip_create_clip_task(url=url)


@mcp.tool(
    name="supoclip_list_workflows",
    annotations={
        "title": "List Workflows",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_list_workflows() -> str:
    """List what this account can make and each workflow's limits.

    Call this before passing a ``workflow`` other than ``highlights`` (or any
    ``instructions``) to ``supoclip_create_clip_task``. When ``enabled`` is
    false, only plain highlights without instructions are available. Requires
    authentication.

    Returns:
        str: JSON ``{"enabled": bool, "workflows": [{"id", "available",
        "min_source_seconds", "part_count"?: {"min", "max"}, "lengths"?: {...}}],
        "topic_max_chars": 120, "instructions_max_chars": 500}``. Series
        ``lengths`` are part [min, max] seconds per clip_length; recap and
        trailer ``lengths`` are total target seconds (recap auto: null, it
        scales with the video).
    """
    data = await _client().request("GET", "/tasks/workflows")
    return _json(data)


@mcp.tool(
    name="supoclip_list_tasks",
    annotations={
        "title": "List Tasks",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_list_tasks(
    limit: Annotated[
        int,
        Field(default=50, description="Maximum number of tasks to return.", ge=1, le=200),
    ] = 50,
) -> str:
    """List the authenticated user's clipping tasks, newest first.

    Requires authentication.

    Args:
        limit: Maximum tasks to return (1-200, default 50).

    Returns:
        str: JSON ``{"tasks": [{"id", "status", "progress", "title", ...}], "total": int}``.
    """
    data = await _client().request("GET", "/tasks/", params={"limit": limit})
    return _json(data)


@mcp.tool(
    name="supoclip_get_task",
    annotations={
        "title": "Get Task",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_get_task(
    task_id: Annotated[str, Field(description="The task id returned by create_clip_task.", min_length=1)],
) -> str:
    """Get a task's status, progress and generated clips.

    Requires authentication and ownership of the task.

    Args:
        task_id: The task id.

    Returns:
        str: JSON of the task including ``status`` (queued/processing/completed/
        error/cancelled), ``progress`` (0-100), ``progress_message`` and a
        ``clips`` array (each with ``id``, ``filename``, timing and scores).
        Workflow tasks add ``workflow``, ``workflow_options``, ``workflow_plan``
        (title, parts, points, beats, topic coverage, notes) and, on failure,
        ``error_code``; their clips carry ``workflow_role`` (part/topic/recap/
        trailer), ``part_number`` (series) and ``workflow_meta``.
    """
    data = await _client().request("GET", f"/tasks/{task_id}")
    return _json(data)


@mcp.tool(
    name="supoclip_wait_for_task",
    annotations={
        "title": "Wait For Task",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_wait_for_task(
    task_id: Annotated[str, Field(description="The task id to wait on.", min_length=1)],
    timeout_seconds: Annotated[
        int,
        Field(default=600, description="Give up after this many seconds.", ge=5, le=3600),
    ] = 600,
    poll_interval_seconds: Annotated[
        int,
        Field(default=5, description="Seconds between status checks.", ge=2, le=60),
    ] = 5,
    ctx: Optional[Context] = None,
) -> str:
    """Poll a task until it finishes (completed/error/cancelled) or times out.

    Convenience wrapper around ``supoclip_get_task`` for the asynchronous
    pipeline. Reports progress while waiting. Requires authentication.

    Args:
        task_id: The task id to wait on.
        timeout_seconds: Max seconds to wait (5-3600, default 600).
        poll_interval_seconds: Seconds between polls (2-60, default 5).

    Returns:
        str: JSON ``{"status", "progress", "timed_out": bool, "task": {...}}``.
        When ``status`` is ``completed`` the ``task.clips`` array holds results.
    """
    last: dict = {}

    async def poll_until_finished() -> None:
        nonlocal last
        while True:
            last = await _client().request("GET", f"/tasks/{task_id}")
            status = str(last.get("status", "unknown"))
            if ctx is not None:
                try:
                    await ctx.report_progress(
                        progress=float(last.get("progress") or 0) / 100.0,
                        message=f"{status}: {last.get('progress_message', '')}",
                    )
                except Exception:
                    pass
            if status in TERMINAL_STATES:
                return
            await asyncio.sleep(poll_interval_seconds)

    try:
        await asyncio.wait_for(poll_until_finished(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        # A progress notification can stall after the final status arrives.
        pass

    status = str(last.get("status", "unknown"))
    timed_out = status not in TERMINAL_STATES
    result = {
        "status": status,
        "progress": last.get("progress", 0),
        "timed_out": timed_out,
        "task": last,
    }
    if timed_out:
        result["message"] = f"Still '{status}' after {timeout_seconds}s; poll again later."
    return _json(result)


@mcp.tool(
    name="supoclip_list_clips",
    annotations={
        "title": "List Clips",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_list_clips(
    task_id: Annotated[str, Field(description="The task id whose clips to list.", min_length=1)],
) -> str:
    """List the generated clips for a task. Requires authentication.

    Args:
        task_id: The task id.

    Returns:
        str: JSON ``{"task_id", "clips": [{"id", "filename", "start_time",
        "end_time", "virality_score", ...}], "total_clips": int}``.
    """
    data = await _client().request("GET", f"/tasks/{task_id}/clips")
    return _json(data)


# --------------------------------------------------------------------------- #
# Authenticated tools — retrieval (download to disk)
# --------------------------------------------------------------------------- #
@mcp.tool(
    name="supoclip_download_clip",
    annotations={
        "title": "Download Clip",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_download_clip(
    task_id: Annotated[str, Field(description="The task id that owns the clip.", min_length=1)],
    clip_id: Annotated[str, Field(description="The clip id (from supoclip_list_clips).", min_length=1)],
    filename: Annotated[
        Optional[str],
        Field(default=None, description="Optional output filename; '.mp4' is enforced.", max_length=200),
    ] = None,
) -> str:
    """Download a generated clip's MP4 to the local download directory.

    The file is saved under ``SUPOCLIP_DOWNLOAD_DIR`` (default
    ``./supoclip-downloads``). Requires authentication and task ownership.

    Args:
        task_id: The owning task id.
        clip_id: The clip id to download.
        filename: Optional output filename.

    Returns:
        str: JSON ``{"path": str, "filename": str, "bytes": int}`` — the absolute
        local path of the saved MP4.
    """
    out_name = _safe_filename(filename or "", default=f"clip_{clip_id}.mp4")
    result = await _client().download(
        f"/tasks/{task_id}/clips/{clip_id}/file", SETTINGS.download_dir, out_name
    )
    return _json(result)


@mcp.tool(
    name="supoclip_export_clip",
    annotations={
        "title": "Export Clip (Platform Preset)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_export_clip(
    task_id: Annotated[str, Field(description="The task id that owns the clip.", min_length=1)],
    clip_id: Annotated[str, Field(description="The clip id to export.", min_length=1)],
    preset: Annotated[
        ExportPreset,
        Field(default="tiktok", description="Export preset: 'tiktok', 'reels' or 'shorts'."),
    ] = "tiktok",
    watermark_ids: Annotated[
        Optional[list[str]],
        Field(
            default=None,
            description="Watermark ids from supoclip_list_watermarks to burn into the download.",
            max_length=100,
        ),
    ] = None,
    filename: Annotated[
        Optional[str],
        Field(default=None, description="Optional output filename; '.mp4' is enforced.", max_length=200),
    ] = None,
) -> str:
    """Export a clip re-encoded for a social platform and save the MP4 locally.

    Presets (tiktok/reels/shorts) produce 1080x1920 H.264 with platform-tuned
    bitrates. Selected watermarks are burned in for the whole video. Saved
    under ``SUPOCLIP_DOWNLOAD_DIR``. Requires authentication.

    Args:
        task_id: The owning task id.
        clip_id: The clip id to export.
        preset: 'tiktok' | 'reels' | 'shorts'.
        watermark_ids: Watermark ids to burn in, from supoclip_list_watermarks.
        filename: Optional output filename.

    Returns:
        str: JSON ``{"path": str, "filename": str, "bytes": int}``.
    """
    out_name = _safe_filename(filename or "", default=f"clip_{clip_id}_{preset}.mp4")
    params: dict[str, str] = {"preset": preset}
    if watermark_ids:
        params["overlay_ids"] = ",".join(watermark_ids[:100])
    result = await _client().download(
        f"/tasks/{task_id}/clips/{clip_id}/export",
        SETTINGS.download_dir,
        out_name,
        params=params,
    )
    return _json(result)


# --------------------------------------------------------------------------- #
# Authenticated tools — management
# --------------------------------------------------------------------------- #
@mcp.tool(
    name="supoclip_cancel_task",
    annotations={
        "title": "Cancel Task",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_cancel_task(
    task_id: Annotated[str, Field(description="The task id to cancel.", min_length=1)],
) -> str:
    """Cancel a queued or processing task. Requires authentication.

    Args:
        task_id: The task id to cancel.

    Returns:
        str: JSON ``{"message": str}``.
    """
    data = await _client().request("POST", f"/tasks/{task_id}/cancel")
    return _json(data)


@mcp.tool(
    name="supoclip_resume_task",
    annotations={
        "title": "Retry Generation",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_resume_task(
    task_id: Annotated[str, Field(description="The task id to retry.", min_length=1)],
) -> str:
    """Re-queue a cancelled or errored task for processing. Requires authentication.

    Args:
        task_id: The task id to retry.

    Returns:
        str: JSON ``{"message": str, "job_id": str}``.
    """
    data = await _client().request("POST", f"/tasks/{task_id}/resume")
    return _json(data)


@mcp.tool(
    name="supoclip_delete_task",
    annotations={
        "title": "Delete Task",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@tool_errors
async def supoclip_delete_task(
    task_id: Annotated[str, Field(description="The task id to delete.", min_length=1)],
) -> str:
    """Permanently delete a task and all of its generated clips.

    This cannot be undone. Requires authentication and task ownership.

    Args:
        task_id: The task id to delete.

    Returns:
        str: JSON ``{"message": str}``.
    """
    data = await _client().request("DELETE", f"/tasks/{task_id}")
    return _json(data)


def main() -> None:
    """Console-script entry point."""
    if SETTINGS.mcp_transport == "stdio":
        mcp.run(transport="stdio")
        return

    import uvicorn

    uvicorn.run(
        build_app(),
        host=SETTINGS.mcp_host,
        port=SETTINGS.mcp_port,
        log_level=mcp.settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()

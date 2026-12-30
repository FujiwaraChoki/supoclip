#!/usr/bin/env python3
"""
MCP server for SupoClip — an AI tool that turns long-form videos into short,
vertical, subtitled viral clips.

The server talks to the SupoClip REST API. By default it targets the official
hosted instance at ``https://api.supoclip.com``; set ``SUPOCLIP_API_URL`` to
use a self-hosted backend. Authenticate by creating an API key in your SupoClip
account and exposing it as ``SUPOCLIP_API_KEY``.

The tools here find, make and fetch clips. Editing, the studio, posting, presets, learning and account links are in
``clips``, ``studio``, ``social``, ``library``, ``learning`` and ``website``; ``core`` holds what they share.

Typical workflow:
    1. ``supoclip_create_clip_task`` with a YouTube URL  -> returns a task_id
       (``workflow`` picks highlights, a series, topic clips, a recap or a trailer)
    2. ``supoclip_wait_for_task`` (or poll ``supoclip_get_task``) until done
    3. ``supoclip_list_clips`` / ``supoclip_download_clip`` to retrieve results
"""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from typing import Annotated, Any, Literal, Optional

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from . import core
from .auth import AuthHelp, SupoClipApiKeyVerifier
from .client import SupoClipError
from .core import SETTINGS, destructive_tool, mcp, read_tool, write_tool
from .http_app import build_http_app
from .oauth import build_oauth_routes

_build_mcp = core.build_mcp
_client = core.client
_json = core.to_json
_safe_filename = core.safe_filename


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


ExportPreset = Literal["tiktok", "reels", "shorts"]
TERMINAL_STATES = {"completed", "error", "cancelled"}
VALID_OUTPUT_FORMATS = {"vertical", "vertical_fit", "vertical_pan", "vertical_split", "original"}

# Mirrors backend/src/workflows/options.py so bad requests fail here with a clear
# message instead of a 422 round trip. The backend stays the authority.
WORKFLOWS = ("highlights", "series", "topic", "recap", "trailer")
TOPIC_MIN_CHARS, TOPIC_MAX_CHARS = 2, 120
INSTRUCTIONS_MAX_CHARS = 500
SERIES_MIN_PARTS, SERIES_MAX_PARTS = 2, 10
# Dynamic edits: mirrors EditStyle in backend/src/edit_fx/contracts.py (defaults included) so a bad value fails
# here with a clear message. The backend validates again and stays the authority.
INTENSITIES = ("off", "subtle", "bold", "max")
MUSIC_MOODS = ("auto", "hype", "chill", "dramatic", "funny", "inspiring", "dark", "aggressive")
GRADES = ("auto", "none", "punchy", "warm", "teal_orange", "noir", "vhs", "dream")
CENSORS = ("off", "bleep", "bleep_bar", "bleep_pixelate")
EDIT_STYLE_DEFAULTS: dict = {
    "intensity": "off", "sfx": True, "music": True, "music_mood": "auto", "zooms": True, "shake": True,
    "transitions": True, "speed": True, "censor": "bleep_bar", "grade": "auto", "grain": False,
    "progress_bar": False, "loop_ending": False, "wait_for_it": True, "reactions": False,
}
_EDIT_STYLE_CHOICES = {"intensity": INTENSITIES, "music_mood": MUSIC_MOODS, "grade": GRADES, "censor": CENSORS}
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


async def _own_edits(client: Any, preset_id: str) -> str:
    """What "auto" means for this account: "bold" when its clips are made with SupoClip's own engine and the preset
    doesn't say how hard to edit, else "". The website starts these accounts the same way."""
    try:
        info = await client.request("GET", "/tasks/edit-styles")
        if not (isinstance(info, dict) and info.get("enabled") is True and info.get("graphics_available") is True):
            return ""
        if preset_id:
            presets = (await client.request("GET", "/presets")).get("presets") or []
            preset = next((preset for preset in presets if preset.get("id") == preset_id), None)
            if preset is None or "edit_style" in (preset.get("settings") or {}):
                return ""
    except SupoClipError:
        return ""
    return "bold"


def _edit_style_field(intensity: str, edit_style: Optional[dict]) -> dict:
    """The ``edit_style`` request field, or nothing.

    ``edit_style`` passes the API's keys through (validated here and again by the server); ``intensity`` is a
    shortcut for ``edit_style["intensity"]`` and wins when both are given. The body carries ``edit_style`` only when
    the resulting intensity is not "off", so a plain request is exactly what it was before dynamic edits. Sent in the
    API's canonical form: sorted, only the keys that differ from the defaults, ``intensity`` always present.
    """
    if edit_style is not None and not isinstance(edit_style, dict):
        raise SupoClipError("edit_style must be an object, e.g. {\"intensity\": \"bold\", \"music\": false}.")
    style = dict(EDIT_STYLE_DEFAULTS)
    for key, value in (edit_style or {}).items():
        if key not in EDIT_STYLE_DEFAULTS:
            known = ", ".join(sorted(EDIT_STYLE_DEFAULTS))
            raise SupoClipError(f"edit_style has no key '{key}'. Known keys: {known}.")
        choices = _EDIT_STYLE_CHOICES.get(key)
        if choices is not None:
            if value not in choices:
                raise SupoClipError(f"edit_style.{key} must be one of: {', '.join(choices)}.")
        elif not isinstance(value, bool):
            raise SupoClipError(f"edit_style.{key} must be true or false.")
        style[key] = value
    shortcut = (intensity or "").strip().lower()
    if shortcut and shortcut not in ("off", "auto"):
        if shortcut not in INTENSITIES:
            raise SupoClipError("intensity must be auto, off, subtle, bold or max.")
        style["intensity"] = shortcut
    if style["intensity"] == "off":
        return {}
    return {
        "edit_style": {
            key: style[key] for key in sorted(style)
            if key == "intensity" or style[key] != EDIT_STYLE_DEFAULTS[key]
        }
    }


async def _edit_styles_enabled(client: Any) -> bool:
    """Whether dynamic edits are on for this account (``GET /tasks/edit-styles``). Unauthenticated or any error: no."""
    try:
        info = await client.request("GET", "/tasks/edit-styles")
    except SupoClipError:
        return False
    return isinstance(info, dict) and info.get("enabled") is True


# --------------------------------------------------------------------------- #
# Public, unauthenticated tools
# --------------------------------------------------------------------------- #
@read_tool("SupoClip Health & Config")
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


@read_tool("List Caption Templates")
async def supoclip_list_caption_templates() -> str:
    """List the caption/subtitle templates available for clip generation.

    Each template id (e.g. ``default``, ``hormozi``, ``mrbeast``) can be passed
    as ``caption_template`` to ``supoclip_create_clip_task``. No auth required.
    When the configured account has dynamic edits (``supoclip_list_edit_styles``),
    the list also holds the animated templates (``fx: true``: ``highlighter_swipe``,
    ``emoji_drop``, ``behind_head``; ``requires`` says if one needs a face or a person matte).

    Returns:
        str: JSON ``{"templates": [{"id", "name", "description", "animation",
        "font_family", "font_size", "font_color", ...}]}``.
    """
    client = _client()
    # Animated (dynamic edits) templates are listed only for accounts that may use them.
    if await _edit_styles_enabled(client):
        data = await client.request("GET", "/caption-templates", params={"include": "fx"}, authenticated=False)
    else:
        data = await client.request("GET", "/caption-templates", authenticated=False)
    return _json(data)


@read_tool("List Transition Effects")
async def supoclip_list_transitions() -> str:
    """List available video transition effects. No auth required.

    Returns:
        str: JSON ``{"transitions": [{"name", "display_name", "file_path"}]}``.
    """
    data = await _client().request("GET", "/transitions", authenticated=False)
    return _json(data)


@read_tool("B-roll Availability")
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
@read_tool("List Fonts")
async def supoclip_list_fonts() -> str:
    """List subtitle fonts available to the authenticated account.

    Any returned ``name`` can be used as ``font_family`` in
    ``supoclip_create_clip_task``. Requires authentication.

    Returns:
        str: JSON ``{"fonts": [{"name", "display_name", ...}]}``.
    """
    data = await _client().request("GET", "/fonts")
    return _json(data)


@read_tool("Billing & Usage Summary")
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
# What supoclip_create_clip_task sends for arguments nobody passed.
CREATE_DEFAULTS = {
    "processing_mode": "fast", "clip_length": "auto", "output_format": "vertical", "add_subtitles": True,
    "caption_template": "default", "include_broll": False, "cut_long_pauses": True, "remove_filler_words": True,
}


@write_tool("Create Clipping Task")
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
    intensity: str = "auto",
    edit_style: Optional[dict] = None,
    start_seconds: Optional[float] = None,
    end_seconds: Optional[float] = None,
    live_minutes: int = 0,
    keep_clipping: bool = False,
    preset_id: str = "",
    use_logo: bool = True,
    logo: Optional[dict] = None,
    filtered_words: Optional[list[str]] = None,
    pause_threshold_ms: int = 0,
    whole_video: bool = False,
    workflow_settings: Optional[dict] = None,
    free_preview: bool = False,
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

    Dynamic edits: leave ``intensity`` at "auto" unless the person says how hard to
    edit: accounts with SupoClip's own engine always get their full edits ("off" changes
    nothing there), others none, and a preset's own choice is kept. "off", "subtle", "bold" and "max" edit like
    short-form editors do (subtle ≈ podcast clips, bold ≈ Hormozi, max ≈ MrBeast):
    hard reframes that hold, short pushes, hits on cuts and graphics, a steady
    music bed and the odd flash at a cut; ``edit_style`` fine-tunes them with the
    API's keys (sfx, music, music_mood, zooms, transitions, censor, grade, grain,
    progress_bar, loop_ending, reactions; shake, speed and wait_for_it are accepted
    but never placed automatically). Animated caption templates
    (``highlighter_swipe``, ``emoji_drop``, ``behind_head``) work with intensity off too.
    Both need dynamic edits on for the account (403 DYNAMIC_EDITS_NOT_AVAILABLE);
    ``supoclip_list_edit_styles`` tells you first.

    Part of a video: pass ``start_seconds``/``end_seconds`` to clip one part of
    any video (highlights only). The part may be up to the plan's per-video
    limit and at least 60 s, only the part is downloaded and processed, and only
    its minutes are charged. A whole video longer than that limit fails with 422
    VIDEO_TOO_LONG (``detail.duration_seconds``, ``max_duration_seconds``,
    ``range_allowed``); clip a part of it, or pass ``whole_video`` (Creator plan) to
    clip all of it in parts of about an hour, one task each. ``supoclip_check_source``
    tells the length and the options before anything is charged. Clip timestamps stay on the full video's timeline.
    An invalid part fails with 422 INVALID_SOURCE_RANGE.

    Live streams (Creator plan): a link to a stream that is live right now (a
    Twitch or Kick channel, a YouTube live or ``youtube.com/@channel/live``) fails
    with 422 LIVE_STREAM_DETECTED (``detail.live.elapsed_seconds``,
    ``detail.can_clip_live``) unless you say what to clip: ``live_minutes`` clips
    its newest N minutes, ``keep_clipping`` keeps clipping until the stream ends
    (a new task every 30 minutes, ``live_session_id`` in the result). Without the
    Creator plan this fails with 402 LIVE_REQUIRES_CREATOR. Only the minutes of
    stream clipped are charged.

    Presets: ``preset_id`` makes the clips with a preset the user saved on
    SupoClip: its captions, format, edits and the show's logo, drawn on every
    clip. ``supoclip_list_presets`` lists them. An argument you pass wins over the
    preset; one left at its default follows it. ``use_logo=False`` leaves the
    preset's logo off for this task.

    Workflows other than plain highlights may not be enabled for every account
    (403 WORKFLOW_NOT_AVAILABLE); ``supoclip_list_workflows`` tells you first.
    A failed workflow task ends with ``status: error`` and an ``error_code``
    (e.g. ``topic_not_found``, with ``workflow_plan.error.details.suggested_topics``),
    and its minutes are refunded.

    Args:
        url: YouTube, Twitch, Kick or direct video URL, or the ``upload://`` path of a
            file sent with ``supoclip_upload_file``.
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
        intensity: Dynamic edits: 'auto' (default) | 'off' | 'subtle' | 'bold' | 'max'.
        edit_style: Optional dynamic-edits settings, e.g. {"music": false, "censor": "bleep"};
            "intensity" may be set here too (subtle, bold or max as the argument wins).
        start_seconds: Optional start of the part to clip, in seconds into the video
            (default 0 when only end_seconds is given).
        end_seconds: Optional end of the part to clip, in seconds into the video
            (default: the video's end when only start_seconds is given).
        live_minutes: Live streams only: clip the newest N minutes (1-360; 0 = not live,
            or 30 with keep_clipping).
        keep_clipping: Live streams only: keep clipping every 30 minutes until the stream ends.
        preset_id: Optional id of a saved preset, from supoclip_list_presets.
        use_logo: Set to false to make this task without the preset's logo.
        logo: Optional logo of its own for this task: {"id": from supoclip_upload_file, "x", "y",
            "size", "opacity"}, all 0-1 (x 1 = right edge, y 0 = top; size of the frame's short side).
        filtered_words: Words to cut out of the clips, e.g. ["basically"].
        pause_threshold_ms: Shorten silences longer than this (250-3000; 0 = default).
        whole_video: Clip a video or upload over the plan's per-video limit whole, in parts (Creator plan).
        workflow_settings: Advanced settings of the workflow; ``settings`` in
            supoclip_list_workflows says which exist.
        free_preview: Accounts without a plan: make the best clip for free and list the rest as
            locked moments. ``supoclip_unlock_task`` makes the rest once there is a plan.

    Returns:
        str: JSON ``{"task_id": str, "job_id": str, "message": str}`` on success.
    """
    cleaned_url = (url or "").strip()
    if len(cleaned_url) < 4:
        raise SupoClipError("url is required. Pass a YouTube, Twitch or Kick URL, or a direct video URL.")

    if clip_length not in {"auto", "short", "medium", "long"}:
        raise SupoClipError("clip_length must be auto, short, medium, or long")

    workflow_fields = _workflow_fields(workflow, topic, part_count, instructions)
    edit_fields = _edit_style_field(intensity, edit_style)

    normalized_mode = processing_mode if processing_mode in {"fast", "balanced", "quality"} else "fast"
    normalized_format = output_format if output_format in VALID_OUTPUT_FORMATS else "vertical"

    source: dict = {"url": cleaned_url[:2000]}
    cleaned_title = title.strip()
    if cleaned_title:
        source["title"] = cleaned_title[:300]
    for name, value in (("start_seconds", start_seconds), ("end_seconds", end_seconds)):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise SupoClipError(f"{name} must be zero or more seconds")
        source[name] = value
    if start_seconds is not None and end_seconds is not None and end_seconds <= start_seconds:
        raise SupoClipError("end_seconds must be after start_seconds")
    if whole_video:
        if start_seconds is not None or end_seconds is not None or live_minutes or keep_clipping:
            raise SupoClipError("whole_video can't be combined with start/end seconds or live options")
        source["parts"] = "all"
    if live_minutes or keep_clipping:
        if start_seconds is not None or end_seconds is not None:
            raise SupoClipError("Use live_minutes/keep_clipping for a live stream, or start/end seconds, not both")
        if isinstance(live_minutes, bool) or not isinstance(live_minutes, int) or not 0 <= live_minutes <= 360:
            raise SupoClipError("live_minutes must be 1-360")
        source["live"] = {"window_seconds": (live_minutes or 30) * 60, "follow": bool(keep_clipping)}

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
    if filtered_words:
        body["filtered_words"] = [str(word).strip() for word in filtered_words if str(word).strip()][:200]
    if pause_threshold_ms:
        if not 250 <= pause_threshold_ms <= 3000:
            raise SupoClipError("pause_threshold_ms must be 250-3000")
        body["pause_threshold_ms"] = int(pause_threshold_ms)
    if workflow_settings:
        workflow_fields["workflow_options"] = {**workflow_fields.get("workflow_options", {}), "advanced": workflow_settings}
    asked_off = "off" in ((intensity or "").strip().lower(), str((edit_style or {}).get("intensity")))
    client = _client()
    if not edit_fields and not asked_off and (own := await _own_edits(client, preset_id.strip())):
        edit_fields = _edit_style_field(own, edit_style)
    if cleaned_preset := preset_id.strip():
        # A default is not a choice: sent along, it would overrule what the preset says.
        body = {key: value for key, value in body.items() if CREATE_DEFAULTS.get(key) != value}
        body["preset_id"] = cleaned_preset[:36]
        if not use_logo:
            body["logo"] = None
        if asked_off and not edit_fields:
            edit_fields = {"edit_style": {"intensity": "off"}}
    if logo is not None:
        body["logo"] = logo
    if free_preview:
        body["preview"] = True
    body.update(workflow_fields)
    body.update(edit_fields)

    # The server looks the video up before it answers.
    data = await client.request("POST", "/tasks/", json_body=body, timeout=core.SLOW_SECONDS)
    if edit_fields and isinstance(data, dict):
        data = {**data, "edits": edit_fields["edit_style"]["intensity"]}
    return _json(data)


@write_tool("Create Clip")
async def supoclip_create_clip(url: str = "") -> str:
    """Create a SupoClip highlights task from a YouTube or direct video URL.

    This is a compatibility alias for clients that fail to pass arguments to
    the richer ``supoclip_create_clip_task`` tool. Pass the video URL in the
    ``url`` argument. For a series, topic clips, a recap or a trailer, use
    ``supoclip_create_clip_task`` with ``workflow``.
    """
    return await supoclip_create_clip_task(url=url)


@read_tool("List Workflows")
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


@read_tool("List Presets")
async def supoclip_list_presets() -> str:
    """List the clip presets saved in this account's workspace, one per show for many users.

    Pass a preset's ``id`` as ``preset_id`` to ``supoclip_create_clip_task``.
    ``supoclip_save_preset`` makes or changes one. Requires authentication.

    Returns:
        str: JSON ``{"presets": [{"id", "name", "settings": {...}, "logo":
        {"id", "x", "y", "size", "opacity", "enabled"} | null}]}``.
        ``settings`` are fields of the create-task request.
    """
    data = await _client().request("GET", "/presets")
    return _json(data)


@read_tool("List Edit Styles")
async def supoclip_list_edit_styles() -> str:
    """Whether this account has dynamic edits, and what they offer.

    Call this before passing ``intensity``, ``edit_style`` or an animated
    caption template to ``supoclip_create_clip_task``. When ``enabled`` is
    false, leave intensity at "auto" and use a classic caption template. Requires
    authentication.

    Returns:
        str: JSON ``{"enabled": bool, "intensities": [...], "defaults": {...},
        "settings": [{"key", "type", "default", "choices"?}], "music_moods": [...],
        "grades": [...], "templates": [animated caption template ids],
        "reactions_available": bool, "graphics_available": bool}``.
        ``graphics_available`` says whether this account's clips are made with
        Fleece, SupoClip's own engine. There is nothing to set for it.
    """
    data = await _client().request("GET", "/tasks/edit-styles")
    return _json(data)


@read_tool("List Tasks")
async def supoclip_list_tasks(
    limit: Annotated[
        int,
        Field(default=50, description="Maximum number of tasks to return.", ge=1, le=200),
    ] = 50,
    offset: Annotated[
        int,
        Field(default=0, description="Tasks to skip; pass the previous page's next_offset.", ge=0),
    ] = 0,
) -> str:
    """List the authenticated user's clipping tasks, newest first.

    Requires authentication.

    Args:
        limit: Maximum tasks to return (1-200, default 50).
        offset: Tasks to skip (default 0). Use ``next_offset`` from the previous page.

    Returns:
        str: JSON ``{"tasks": [{"id", "status", "progress", "title", ...}], "total": int,
        "total_count": int, "has_more": bool, "next_offset": int | null}``. ``total`` counts
        this page; ``total_count`` every task.
    """
    params = {"limit": limit, **({"offset": offset} if offset else {})}
    data = await _client().request("GET", "/tasks/", params=params)
    return _json(data)


@read_tool("Get Task")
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


@read_tool("Wait For Task")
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
    clip_job_id: Annotated[
        str,
        Field(default="", description="A clip edit's job_id (from a 202 response) to wait on instead of the task."),
    ] = "",
    ctx: Optional[Context] = None,
) -> str:
    """Poll a task until it finishes (completed/error/cancelled) or times out.

    Convenience wrapper around ``supoclip_get_task`` for the asynchronous
    pipeline. Reports progress while waiting. Requires authentication.

    Edits to clips with dynamic edits (new task settings, captions, trim, split,
    merge) run on the video worker: the API answers 202 with
    ``{"status": "queued", "job_id", "kind"}``. Pass that ``job_id`` as
    ``clip_job_id`` to wait for it; the task is fetched again once it is done.

    Args:
        task_id: The task id to wait on.
        timeout_seconds: Max seconds to wait (5-3600, default 600).
        poll_interval_seconds: Seconds between polls (2-60, default 5).
        clip_job_id: Optional pending clip job to wait on.

    Returns:
        str: JSON ``{"status", "progress", "timed_out": bool, "task": {...}}``.
        When ``status`` is ``completed`` the ``task.clips`` array holds results.
        With ``clip_job_id``: ``{"status": "done"|"failed"|..., "progress",
        "timed_out", "job": {...}, "task"?: {...}}``.
    """
    deadline = time.monotonic() + timeout_seconds
    job_id = (clip_job_id or "").strip().lower()
    if job_id:
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise SupoClipError("clip_job_id must be the 32-character job_id from a 202 response.")
        return await _wait_for_clip_job(task_id, job_id, deadline, timeout_seconds, poll_interval_seconds, ctx)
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


async def _wait_for_clip_job(
    task_id: str, job_id: str, deadline: float, timeout_seconds: int, poll_interval_seconds: int, ctx: Optional[Context]
) -> str:
    """Poll ``GET /tasks/{id}/clip-jobs/{job_id}`` until the job is done or failed (the API polls every 2 s too)."""
    path = f"/tasks/{task_id}/clip-jobs/{job_id}"
    while True:
        job = await _client().request("GET", path)
        status = str(job.get("status", "unknown"))
        progress = job.get("progress", 0)
        if ctx is not None:
            try:
                await ctx.report_progress(progress=float(progress or 0), message=f"clip job {status}")
            except Exception:
                pass
        if status == "done":
            task = await _client().request("GET", f"/tasks/{task_id}")
            return _json({"status": status, "progress": 1.0, "timed_out": False, "job": job, "task": task})
        if status == "failed":
            return _json({"status": status, "progress": progress, "timed_out": False, "job": job})
        if time.monotonic() >= deadline:
            return _json(
                {
                    "status": status,
                    "progress": progress,
                    "timed_out": True,
                    "message": f"Clip job still '{status}' after {timeout_seconds}s; poll again later.",
                    "job": job,
                }
            )
        await asyncio.sleep(poll_interval_seconds)


@read_tool("List Clips")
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
@read_tool("Download Clip")
async def supoclip_download_clip(
    task_id: Annotated[str, Field(description="The task id that owns the clip.", min_length=1)],
    clip_id: Annotated[str, Field(description="The clip id (from supoclip_list_clips).", min_length=1)],
    filename: Annotated[
        Optional[str],
        Field(default=None, description="Optional output filename; '.mp4' is enforced.", max_length=200),
    ] = None,
) -> str:
    """Get a generated clip's MP4.

    On the hosted server this returns a download link for the person. Run
    locally, it saves the file under ``SUPOCLIP_DOWNLOAD_DIR`` (default
    ``./supoclip-downloads``). Requires authentication and task ownership.

    Args:
        task_id: The owning task id.
        clip_id: The clip id to download.
        filename: Optional output filename.

    Returns:
        str: JSON ``{"download_url", "filename"}`` on the hosted server, else
        ``{"path": str, "filename": str, "bytes": int}`` with the absolute local path.
    """
    out_name = _safe_filename(filename or "", default=f"clip_{clip_id}.mp4")
    return _json(await core.fetch_file(
        f"/tasks/{core.ident(task_id, 'task_id')}/clips/{core.ident(clip_id, 'clip_id')}/file", out_name
    ))


@read_tool("Export Clip (Platform Preset)")
async def supoclip_export_clip(
    task_id: Annotated[str, Field(description="The task id that owns the clip.", min_length=1)],
    clip_id: Annotated[str, Field(description="The clip id to export.", min_length=1)],
    preset: Annotated[
        ExportPreset,
        Field(default="tiktok", description="Export preset: 'tiktok', 'reels' or 'shorts'."),
    ] = "tiktok",
    filename: Annotated[
        Optional[str],
        Field(default=None, description="Optional output filename; '.mp4' is enforced.", max_length=200),
    ] = None,
) -> str:
    """Export a clip re-encoded for a social platform.

    Presets (tiktok/reels/shorts) produce 1080x1920 H.264 with platform-tuned
    bitrates. Like ``supoclip_download_clip``, this returns a download link on the
    hosted server and saves the file when run locally. If it answers
    ``status: "running"``, call it again with the same arguments: the same export
    goes on. Posting with ``supoclip_publish_clip`` needs no export. Requires authentication.

    Args:
        task_id: The owning task id.
        clip_id: The clip id to export.
        preset: 'tiktok' | 'reels' | 'shorts'.
        filename: Optional output filename.

    Returns:
        str: JSON ``{"download_url", "filename"}`` or ``{"path", "filename", "bytes"}``.
    """
    out_name = _safe_filename(filename or "", default=f"clip_{clip_id}_{preset}.mp4")
    base = f"/tasks/{core.ident(task_id, 'task_id')}/clips/{core.ident(clip_id, 'clip_id')}/exports"
    export = await _client().request("POST", base, json_body={"preset": preset})
    if export.get("status") not in {"succeeded", "failed"}:
        export = await core.poll(f"{base}/{export['id']}", {"succeeded", "failed"}, 60)
    if export.get("status") == "succeeded":
        return _json(await core.fetch_file(f"{base}/{export['id']}/file", out_name))
    return _json(export)


# --------------------------------------------------------------------------- #
# Authenticated tools — management
# --------------------------------------------------------------------------- #
@destructive_tool("Cancel Task")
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


@write_tool("Retry Generation")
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


@destructive_tool("Delete Task")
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


# The rest of the website: these modules register their tools on the same server.
from . import clips, learning, library, social, studio, website  # noqa: E402,F401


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

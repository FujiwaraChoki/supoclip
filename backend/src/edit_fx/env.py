"""Every environment read for dynamic edits. Nothing else reads these variables (§5.7).

Each reader is evaluated on call (no import-time caching), so tests and the admin runtime settings see changes.
Unknown values fall back to the default rather than raising: a typo in a deploy must not stop clips rendering.
"""

from __future__ import annotations

import math
import os
import shlex
import shutil
from contextvars import ContextVar
from pathlib import Path

DEFAULT_EDIT_PLAN_TIMEOUT_SECONDS = 45.0
DEFAULT_EDIT_PLAN_DAILY_LIMIT = 100
MIN_FX_RENDER_TIMEOUT_SECONDS = 900.0
FX_RENDER_SECONDS_PER_CLIP_SECOND = 6.0
# backend/fx_library in a checkout, /app/fx_library in the image (this file is /app/src/edit_fx/env.py there).
_DEFAULT_FX_LIBRARY_DIR = Path(__file__).resolve().parents[2] / "fx_library"
# The engine's source in a checkout. The image puts a built ``fleece`` on PATH instead.
_FLEECE_SOURCE_CLI = Path(__file__).resolve().parents[3] / "fleece" / "src" / "cli" / "main.ts"
DEFAULT_FLEECE_MODEL = "gpt-6-luna"
DEFAULT_FLEECE_PLAN_TIMEOUT_SECONDS = 240.0
DEFAULT_FLEECE_RENDER_TIMEOUT_SECONDS = 420.0


# Whether the clips rendered now are Fleece's. Set per job (``start_job``), so one worker makes both kinds side by side.
# Threads see it when their pool passes the context on: ``context_pool.ContextPool``, ``asyncio.to_thread``.
_fleece_job: ContextVar[bool] = ContextVar("fleece_job", default=False)


def _text(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _choice(name: str, choices: tuple[str, ...], default: str) -> str:
    value = _text(name).lower()
    return value if value in choices else default


def _positive_float(name: str, default: float) -> float:
    try:
        value = float(_text(name))
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(_text(name))
    except ValueError:
        return default
    return value if value > 0 else default


def edit_plan_model() -> str:
    """``EDIT_PLAN_LLM``, else the configured ``LLM`` (``provider:model``)."""
    explicit = _text("EDIT_PLAN_LLM")
    if explicit:
        return explicit
    from ..config import get_config

    return get_config().llm


def edit_plan_timeout() -> float:
    return _positive_float("EDIT_PLAN_TIMEOUT_SECONDS", DEFAULT_EDIT_PLAN_TIMEOUT_SECONDS)


def edit_plan_daily_limit() -> int:
    return _positive_int("EDIT_PLAN_DAILY_LIMIT", DEFAULT_EDIT_PLAN_DAILY_LIMIT)


def fx_runtime() -> str:
    """``deno`` (default), ``off`` (the kill switch for the P2 drawing stage: renders at level safe) or
    ``legacy`` (the operator brake: no FX chain at all, every FX render takes the legacy render, level none)."""
    return _choice("FX_RUNTIME", ("deno", "off", "legacy"), "deno")


def fx_deno_bin() -> str:
    return _text("FX_DENO_BIN") or "deno"


def fx_warp_enabled() -> bool:
    return _choice("FX_WARP", ("on", "off"), "on") == "on"


def fx_render_timeout(duration: float) -> float:
    """``FX_RENDER_TIMEOUT_SECONDS``, else ``max(900, 6 * duration)``."""
    try:
        clip_seconds = max(0.0, float(duration))
    except (TypeError, ValueError):
        clip_seconds = 0.0
    if not math.isfinite(clip_seconds):
        clip_seconds = 0.0
    default = max(MIN_FX_RENDER_TIMEOUT_SECONDS, FX_RENDER_SECONDS_PER_CLIP_SECOND * clip_seconds)
    return _positive_float("FX_RENDER_TIMEOUT_SECONDS", default)


def fx_library_dir() -> Path:
    """Drop-in SFX and music (``FX_LIBRARY_DIR``). Every render machine must mount the same library."""
    explicit = _text("FX_LIBRARY_DIR")
    return Path(explicit) if explicit else _DEFAULT_FX_LIBRARY_DIR


def fx_loudnorm_mode() -> str:
    """``static`` (default, §9) or ``dynamic`` (the legacy one-pass loudnorm escape hatch)."""
    return _choice("FX_LOUDNORM", ("static", "dynamic"), "static")


def reactions_provider() -> str:
    return _choice("REACTIONS_PROVIDER", ("off", "giphy"), "off")


def giphy_api_key() -> str:
    return _text("GIPHY_API_KEY")


def fx_chain_mode() -> str:
    """``pipe`` (default) or ``file`` (P2 writes a qtrle .mov that P3 reads)."""
    return _choice("FX_CHAIN_MODE", ("pipe", "file"), "pipe")


def fleece_enabled() -> bool:
    """``FLEECE_RUNTIME=off`` is the operator brake for Fleece graphics: every clip takes the ladder below them."""
    return _choice("FLEECE_RUNTIME", ("on", "off"), "on") == "on"


def fleece_everywhere() -> bool:
    """``FLEECE_DEFAULT=on``: every clip with dynamic edits gets the graphics, whoever asked for it. For the canary worker, whose
    queue only holds the accounts Fleece is on for: the API it works with does not know the setting ``graphics``."""
    return _choice("FLEECE_DEFAULT", ("on", "off"), "off") == "on" and fleece_enabled()


def fleece_command() -> list[str]:
    """How to start the Fleece engine (``FLEECE_BIN``, else ``fleece`` on PATH, else the checkout's source), or []."""
    explicit = _text("FLEECE_BIN")
    if explicit:
        return shlex.split(explicit)
    installed = shutil.which("fleece")
    if installed:
        return [installed]
    node = shutil.which("node")
    if node and _FLEECE_SOURCE_CLI.is_file() and (_FLEECE_SOURCE_CLI.parents[2] / "node_modules").is_dir():
        return [node, str(_FLEECE_SOURCE_CLI)]
    return []


def start_job(graphics: bool) -> None:
    """From here on, in this task or thread: whether the clips have Fleece's graphics (``edit_style.graphics``)."""
    _fleece_job.set(bool(graphics))


def fleece_job() -> bool:
    """Whether the clip at hand is one of Fleece's. Everything it does to the framing, the cut and the titles asks here, so a
    clip without it renders exactly as it did before there was a Fleece."""
    return _fleece_job.get() and fleece_enabled()


def _for_fleece(name: str) -> bool:
    """``auto`` (default): on for Fleece's clips. ``on`` and ``off`` hold for every clip."""
    chosen = _choice(name, ("auto", "on", "off"), "auto")
    return fleece_job() if chosen == "auto" else chosen == "on"


def story_enabled() -> bool:
    """``STORY_CUT``: a model that sees the pictures cuts each clip with graphics into a story (``media.story``)."""
    return _for_fleece("STORY_CUT")


def final_look_enabled() -> bool:
    """``FINAL_LOOK=off``: finished clips with a story cut are delivered as they are (``media.final_look``)."""
    return story_enabled() and _choice("FINAL_LOOK", ("on", "off"), "on") == "on"


def _openai_model(setting: str) -> str:
    """An OpenAI model. ``openai/<model>``, the name it has at a router, means the same one."""
    return _text(setting).removeprefix("openai/") or DEFAULT_FLEECE_MODEL


def story_model() -> str:
    return _openai_model("STORY_MODEL")


def story_critic() -> str:
    """The OpenRouter model (``maker/model``) that watches a cut as a film, with its sound, before it is rendered. "": pictures and words
    are enough, which is the default. OpenAI's models take no films, so this is the one question that would go to OpenRouter."""
    named = _text("STORY_CRITIC_MODEL")
    return "" if named.lower() == "off" else named


def story_effort() -> str:
    return _choice("STORY_EFFORT", ("none", "minimal", "low", "medium", "high"), "medium")


def aim_enabled() -> bool:
    """``AIM_FRAMING``: a vision model says what each shot without a close face is about (``media.aim``), and the picture is
    read more closely: news bars, subtitles of the video's own, dark cameras, charts."""
    return _for_fleece("AIM_FRAMING")


def aim_model() -> str:
    """The OpenAI model that looks at the shots."""
    return _openai_model("AIM_MODEL")


def aim_effort() -> str:
    """How long it looks (``AIM_EFFORT``). On ``low`` it repeats the last box while people walk on."""
    return _choice("AIM_EFFORT", ("low", "medium", "high"), "medium")


def fleece_plan_model() -> str:
    """The OpenAI model that picks and times the graphics."""
    return _openai_model("FLEECE_PLAN_MODEL")


def fleece_plan_effort() -> str:
    return _choice("FLEECE_PLAN_EFFORT", ("none", "minimal", "low", "medium", "high"), "medium")


def fleece_plan_timeout() -> float:
    """Seconds for the whole plan: one call, and one repair where the first answer has mistakes."""
    return _positive_float("FLEECE_PLAN_TIMEOUT_SECONDS", DEFAULT_FLEECE_PLAN_TIMEOUT_SECONDS)


def fleece_render_timeout() -> float:
    return _positive_float("FLEECE_RENDER_TIMEOUT_SECONDS", DEFAULT_FLEECE_RENDER_TIMEOUT_SECONDS)


def fleece_concurrency() -> int:
    """Chrome processes per clip."""
    return _positive_int("FLEECE_CONCURRENCY", 2)


def fleece_max_renders() -> int:
    """Layers one worker process draws at the same time, over all its clips. Each takes about 1.5 GB."""
    return _positive_int("FLEECE_MAX_RENDERS", 2)


def fleece_threads() -> int:
    """FFmpeg thread budget, shared by decoding, filtering and encoding up to 1080p by default."""
    return _positive_int("FLEECE_THREADS", 4)


PICTURE_LIBRARIES = ("pexels", "wikimedia", "openverse")


def picture_libraries() -> list[str]:
    """Where Fleece looks for photos (``FLEECE_PICTURES``: a list of libraries, or ``off``)."""
    wanted = [name.strip() for name in (_text("FLEECE_PICTURES").lower() or ",".join(PICTURE_LIBRARIES)).split(",")]
    return [name for name in PICTURE_LIBRARIES if name in wanted]


def pictures_user_agent() -> str:
    """Wikimedia asks automated clients to say who they are; an operator puts a name and a contact here."""
    return _text("PICTURES_USER_AGENT") or "video-editor/1.0"


def pictures_identified() -> bool:
    return bool(_text("PICTURES_USER_AGENT"))


def openverse_client() -> tuple[str, str]:
    return _text("OPENVERSE_CLIENT_ID"), _text("OPENVERSE_CLIENT_SECRET")

"""
Task API routes using refactored architecture.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from ...media_storage import MediaStorage, STORAGE_ERRORS, is_s3, media_work
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse
from pathlib import Path
from contextlib import aclosing
import json
import logging
from typing import Dict, Any, Optional
import inspect
import re
import secrets
import subprocess
import math
import asyncio
from datetime import datetime, timezone
import hashlib
import time
from ...utils.async_helpers import run_in_thread
from ... import clip_archive

from ...repositories.generation_allowance_guard import generation_allowance_guard, GenerationAllowanceBusy
from ...repositories.task_run_guard import task_run_guard, TaskRunBusy
from ...repositories.branding_repository import Workspace
from ...repositories.task_repository import TaskRepository
from ...repositories.task_idempotency_repository import (
    TaskIdempotencyConflict,
    TaskIdempotencyReplay,
    find_task_for_key,
    claim_key,
)
from ...database import get_db
from ...database import AsyncSessionLocal
from ...services.task_service import TaskService
from ...services.fx_clip_jobs import stale_job_error
from ...services.video_service import VideoService
from ...media.upload_ingest import foreign_upload
from ...repositories.upload_repository import get_stored_upload
from ...services.billing_service import BillingService, BillingLimitExceeded, grants_paid_access, reduced_media_limits
from ...auth_headers import AuthContext, resolve_auth_context, resolve_authenticated_user_id
from ...repositories.team_repository import TeamRepository
from ...analytics import capture_clip_export, capture_event, client_properties, source_kind
from ...feature_flags import DYNAMIC_EDITS, FLEECE, client_platform, is_enabled as feature_enabled
from ...edit_fx.contracts import EditStyle, GRADES, INTENSITIES, LISTED_FX_CAPTION_TEMPLATES, MOODS, is_fx_template
from ...edit_fx.jobs import fx_active
from ...edit_fx.settings import EditStyleError, edit_style_schema, keep_look, parse_edit_style, read_edit_style
from ...services.clip_service import (
    FX_CLIP_JOB_STATUSES,
    FxClipJobInProgress,
    FxClipJobQueueError,
    FxClipJobRequest,
    QueuedClipJob,
    clip_has_fx,
    FX_CLIP_JOB_CLOSED,
    FX_CLIP_JOB_QUEUE_TIMEOUT_SECONDS,
    claim_fx_clip_job,
    enqueue_fx_clip_job,
    release_fx_clip_job_marker,
    write_fx_clip_job_state,
    read_fx_clip_job_state,
)
from ...source_identity import (
    duplicate_source_response,
    source_admission_lock,
    source_key_for_url,
)
from ...workers.job_queue import JobQueue
from ..http_cache import json_response_with_etag
from ..pool_timeout import pool_busy
from ...workers.progress import ProgressTracker
from ..clip_thumbnails import (
    ClipThumbnailGenerationError,
    ClipThumbnailNotFoundError,
    clip_thumbnail_url,
    etag_matches as _thumb_etag_matches,
    normalize_thumbnail_width,
    resolve_or_generate_clip_thumbnail,
    thumbnail_etag,
)
from ...config import get_config
from ...youtube_utils import async_get_youtube_video_info, canonical_youtube_url, has_verified_duration
from ...youtube_proxy import YouTubeAgeRestrictedError, YouTubeGeoRestrictedError
from ...stream_source import (
    PREFLIGHT_DEADLINE_SECONDS as STREAM_PREFLIGHT_DEADLINE_SECONDS,
    LiveChannelError,
    StreamDurationUnavailableError,
    StreamLiveError,
    StreamSourceError,
    detect_stream_source,
    fetch_stream_info,
)
from ...source_status import POST_LIVE, detail_for_state, live_source_detail, live_state
from ...font_registry import is_font_accessible
from ...clip_duration import normalize_clip_length, validate_clip_length
from ...clip_presets import PresetError, apply_preset
from ...clip_cleanup import (
    new_task_cleanup_settings,
    normalize_clip_cleanup_settings,
    updated_cleanup_settings,
)
from ...video_utils import VALID_OUTPUT_FORMATS
from ...admin_auth import require_admin_user, user_is_admin
from ...onboarding.preview_inbox import account_inbox, note_inbox
from ...onboarding.preview_ip_limit import client_network, take_place
from ...onboarding.preview import PREVIEW_REFUSALS, is_locked_preview, is_preview, preview_eligibility, preview_state
from ...source_submission import SourceAttempt
from ...workflows.contracts import workflow_spec_from_task
from ...workflows.errors import WorkflowRequestError
from ...workflows.options import (
    check_source_duration,
    parse_workflow_request,
    workflow_not_available,
    allowed_workflows,
    workflow_allowed_for,
    workflows_info,
)
import redis.asyncio as redis
from ...clip_editor import export_with_preset, EXPORT_PRESETS

from ...source_range import (
    METADATA_KEY as SOURCE_RANGE_KEY,
    MIN_SOURCE_RANGE_SECONDS,
    RequestedRange,
    SourceRangeError,
    parse_requested_range,
    resolve_source_range,
    video_too_long_detail,
    workflow_supports_range,
)
from dataclasses import dataclass, replace as dataclass_replace
from ...feature_flags import LIVE_CLIPPING, WHOLE_VIDEO_PARTS
from ...live_source import (
    LiveSourceError, LiveStream, LiveWindow, live_channel_url, measure_recording_edge, resolve_live_stream, window_for,
)
from ...live_sessions import (
    ENDED, LivePart, find_active_session, live_clipping_allowed, part_options, session_for_task, session_parts,
    start_recording_session, start_session,
)
from ...recording_parts import (
    KIND_RECORDING, MAX_PARTS, PARTS_ALL, RECORDING_PLATFORMS, UPLOAD_PLATFORM, RecordingPart, part_length,
    plan_recording, recording_offer,
)
logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tasks", tags=["tasks"])


DYNAMIC_EDITS_NOT_AVAILABLE_MESSAGE = "Dynamic edits aren't available on your account yet."


def _invalid_edit_style(exc: EditStyleError) -> HTTPException:
    """422 ``INVALID_EDIT_STYLE``, raised before any charge (same envelope as ``WORKFLOW_NOT_AVAILABLE``)."""
    return HTTPException(status_code=422, detail={"code": "INVALID_EDIT_STYLE", "message": str(exc)})


def _dynamic_edits_not_available() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={"code": "DYNAMIC_EDITS_NOT_AVAILABLE", "message": DYNAMIC_EDITS_NOT_AVAILABLE_MESSAGE},
    )


async def _dynamic_edits_enabled(db, request: Request, user_id: str) -> bool:
    return await feature_enabled(db, DYNAMIC_EDITS, platform=client_platform(request), user_id=user_id)


async def _graphics_enabled(db, request: Request, user_id: str) -> bool:
    """Whether this account's clips are made with Fleece: this image has the engine and the account the ``fleece`` flag.

    The engine follows the account. No client chooses it: a ``graphics`` in a request is accepted and ignored.
    """
    from ...media.fleece import available

    return available() and await feature_enabled(db, FLEECE, platform=client_platform(request), user_id=user_id)


async def _fleece_makes_clips(db, request: Request, user_id: str) -> bool:
    return await _graphics_enabled(db, request, user_id) and await _dynamic_edits_enabled(db, request, user_id)


def _with_engine(style: EditStyle, fleece: bool) -> EditStyle:
    """The style with the account's engine. Fleece replaces the older one, so there is no "off" with it: that means Bold."""
    return style.model_copy(update={"graphics": fleece, **({"intensity": "bold"} if fleece and not style.active else {})})


def _reactions_available() -> bool:
    """GIF/meme inserts can be offered: a provider and its key are configured."""
    from ...edit_fx.reactions import reactions_available

    return reactions_available()


class _DurationUnavailable(Exception):
    """Metadata came back, but with no positive length."""


class _NotARecording(Exception):
    """Metadata says the stream is live, upcoming or still being processed."""

    def __init__(self, state: str):
        super().__init__(state)
        self.state = state


def _source_type_error(exc: ValueError) -> HTTPException:
    """422 for a link that isn't a clippable video; channel links say where the recordings are."""
    if isinstance(exc, LiveChannelError):
        return HTTPException(status_code=422, detail=live_source_detail(
            exc.source.title(), channel=exc.channel, videos_url=exc.videos_url,
        ))
    return HTTPException(status_code=422, detail=str(exc))


def _duration_unavailable_error(platform: str) -> HTTPException:
    # Zero/missing length is what an in-progress livestream reports, but a
    # provider glitch can too, so this says "may be", never "is".
    return HTTPException(
        status_code=422,
        detail={
            "code": "VIDEO_DURATION_UNAVAILABLE",
            "message": (
                f"We couldn't verify this {platform} video's length. It may be a "
                "livestream that's still in progress, which isn't supported yet. "
                "If it's a finished video, try again shortly; otherwise wait until "
                "the stream ends and use the completed recording. No minutes were used."
            ),
        },
    )


LIVE_WINDOW_DEFAULT_SECONDS = 1800
LIVE_WINDOW_MAX_SECONDS = 6 * 3600
LIVE_REQUIRES_CREATOR_MESSAGE = (
    "Clipping live streams is part of the Creator plan. Upgrade to clip the stream while it's live, "
    "or clip the recording once it ends."
)


@dataclass
class _LiveCapture:
    """A live stream turned into a part of its recording (live_source.py)."""

    stream: LiveStream
    window: LiveWindow
    follow: bool
    part: Optional[LivePart] = None

    def public(self) -> Dict[str, Any]:
        return {
            **self.stream.public(),
            "start_seconds": self.window.start,
            "end_seconds": self.window.end,
            **({"session_id": self.part.session_id, "part_number": self.part.part_number} if self.part else {}),
        }

    def metadata(self) -> Dict[str, Any]:
        return {
            "platform": self.stream.platform,
            "channel": self.stream.channel,
            "channel_url": self.stream.channel_url,
            "recording_id": self.stream.recording_id,
            "started_at": self.stream.started_at,
            "captured_at": self.stream.checked_at,
            "final": self.stream.final,
            **({"session_id": self.part.session_id, "part_number": self.part.part_number} if self.part else {}),
        }


def _parse_live_request(raw_source: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """``source.live``: ``true`` or ``{"window_seconds": 1800, "follow": false}``."""
    live = raw_source.get("live")
    if live is None or live is False:
        return None
    if live is True:
        live = {}
    if not isinstance(live, dict):
        raise HTTPException(status_code=422, detail="source.live must be true or an object")
    if raw_source.get("start_seconds") is not None or raw_source.get("end_seconds") is not None:
        raise HTTPException(
            status_code=422,
            detail="Pick either a part of a video (start_seconds/end_seconds) or source.live, not both.",
        )
    window = live.get("window_seconds", LIVE_WINDOW_DEFAULT_SECONDS)
    if isinstance(window, bool) or not isinstance(window, (int, float)) or not math.isfinite(window):
        raise HTTPException(status_code=422, detail="source.live.window_seconds must be a number of seconds")
    if not 60 <= window <= LIVE_WINDOW_MAX_SECONDS:
        raise HTTPException(
            status_code=422,
            detail=f"source.live.window_seconds must be between 60 and {LIVE_WINDOW_MAX_SECONDS}",
        )
    return {"window_seconds": float(window), "follow": live.get("follow") is True}


def _live_error(exc: LiveSourceError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.to_detail())


async def _live_enabled(db, request: Request, user_id: str) -> bool:
    if db is None:
        return False
    try:
        return await feature_enabled(db, LIVE_CLIPPING, platform=client_platform(request), user_id=user_id)
    except Exception:  # noqa: BLE001 - an unreadable flag keeps live sources off, as before
        logger.warning("Could not read the live_clipping flag", exc_info=True)
        return False


def _live_detected(stream: LiveStream, allowed: bool, max_seconds: Optional[float]) -> HTTPException:
    """The source is live and the request didn't say what to clip: the client asks."""
    return HTTPException(
        status_code=422,
        detail={
            "code": "LIVE_STREAM_DETECTED",
            "message": (
                f"{stream.channel or 'This stream'} is live right now. Choose how much of it to clip"
                + ("." if allowed else ". Clipping live streams is part of the Creator plan.")
            ),
            "live": stream.public(),
            "can_clip_live": allowed,
            "max_window_seconds": int(min(max_seconds or LIVE_WINDOW_MAX_SECONDS, LIVE_WINDOW_MAX_SECONDS)),
            "default_window_seconds": LIVE_WINDOW_DEFAULT_SECONDS,
            "follow_interval_seconds": get_config().live_follow_interval_seconds,
        },
    )


async def _recording_channel_url(url: str) -> Optional[str]:
    """The live channel behind a Twitch or Kick VOD that is still being recorded, else None.

    ``LIVE_STREAM_DETECTED`` is offered for such a VOD link (``_offer_live_instead``), so
    the request that answers it arrives with ``source.live`` on that same link.
    """
    try:
        _source, kind, _source_id = detect_stream_source(url)
    except ValueError:
        return None
    if kind != "vod":
        return None
    try:
        await asyncio.wait_for(
            run_in_thread(fetch_stream_info, url, deadline_seconds=STREAM_PREFLIGHT_DEADLINE_SECONDS),
            timeout=STREAM_PREFLIGHT_DEADLINE_SECONDS + 5,
        )
    except StreamLiveError as exc:
        return exc.channel_url
    except Exception:  # noqa: BLE001 - an unreadable VOD is refused below, like any link that isn't live
        return None
    return None


async def _capture_live(
    request: Request, db, *, user_id: str, team_id: Optional[str], url: str,
    live_request: Optional[Dict[str, Any]], live_part: Optional[LivePart], workflow: str, preview: bool,
) -> Optional[_LiveCapture]:
    """Resolve a live source into a part of its recording, or None for a normal source.

    None when live clipping is off for this platform (a live URL then fails as it
    always did) or a YouTube watch URL turned out not to be live.
    """
    if live_part is None and not await _live_enabled(db, request, user_id):
        return None
    if preview:
        raise HTTPException(status_code=422, detail="A free preview makes highlights from a whole video, not a live stream.")
    if not workflow_supports_range(workflow):
        raise HTTPException(status_code=422, detail=SourceRangeError(
            "Live clipping makes highlights. Choose highlights to clip a live stream."
        ).to_detail())
    if live_part is not None:
        stream = live_part.stream
    else:
        live_url = url
        if live_request is not None and live_channel_url(url) is None:
            # The VOD of a stream that is still running stands for its channel.
            live_url = await _recording_channel_url(url) or url
        try:
            stream = await run_in_thread(resolve_live_stream, live_url)
        except LiveSourceError as exc:
            if exc.code == "STREAM_NOT_LIVE" and live_request is None and live_channel_url(url) is None:
                return None
            raise _live_error(exc) from None
    allowed, summary = await live_clipping_allowed(db, user_id, team_id)
    max_seconds = summary.get("max_youtube_duration_seconds") or None
    if live_part is None and live_request is None:
        raise _live_detected(stream, allowed, max_seconds)
    if not allowed:
        raise HTTPException(
            status_code=402,
            detail={"code": "LIVE_REQUIRES_CREATOR", "message": LIVE_REQUIRES_CREATOR_MESSAGE},
        )
    if live_part is None:
        # The part is cut from where the recording really ends (YouTube; the cron measures its own).
        stream = await run_in_thread(measure_recording_edge, stream)
    try:
        if live_part is not None:
            window = window_for(stream, from_seconds=live_part.from_seconds, max_seconds=max_seconds)
        else:
            window = window_for(stream, window_seconds=live_request["window_seconds"], max_seconds=max_seconds)
    except LiveSourceError as exc:
        raise _live_error(exc) from None
    return _LiveCapture(
        stream=stream, window=window,
        follow=bool(live_request and live_request.get("follow")) and live_part is None,
        part=live_part,
    )


# Preflight answers that may mean "this is live": with live clipping on, offer to clip it instead.
_MAYBE_LIVE_CODES = frozenset({"VIDEO_DURATION_UNAVAILABLE", "SOURCE_IS_LIVE", "SOURCE_PROCESSING"})


async def _offer_live_instead(
    request: Request, db, user_id: str, team_id: Optional[str], url: str, exc: HTTPException,
) -> None:
    """Raise ``LIVE_STREAM_DETECTED`` when a refused source is a live stream this caller may see offered.

    A YouTube video with no length (or one its metadata calls live) is checked as
    itself; a Twitch or Kick VOD that is still recording is checked through its channel.
    Returns quietly when it isn't live, live clipping is off, or the stream can't be read,
    so the caller re-raises the original refusal.
    """
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    if detail.get("code") not in _MAYBE_LIVE_CODES:
        return
    await _detected_if_live(request, db, user_id, team_id, detail.get("channel_url") or url)


async def _detected_if_live(request: Request, db, user_id: str, team_id: Optional[str], url: str) -> None:
    """A YouTube video with no length may be live: say so instead of "couldn't verify"."""
    if not await _live_enabled(db, request, user_id):
        return
    try:
        stream = await run_in_thread(resolve_live_stream, url)
    except LiveSourceError:
        return
    allowed, summary = await live_clipping_allowed(db, user_id, team_id)
    raise _live_detected(stream, allowed, summary.get("max_youtube_duration_seconds") or None)


async def _preflight_youtube_source(url: str, duration_limit: Optional[int]) -> Dict[str, Any]:
    """Check duration before creating a task or consuming a generation.

    ``duration_limit`` None skips the whole-video check (either self-hosted with
    no cap, or a part was picked and its length is checked once known).
    """
    # wait_for cancels the awaiting task when this elapses. A yt-dlp call already
    # running inside asyncio.to_thread can finish in the background.
    timeout_seconds = get_config().youtube_preflight_timeout_seconds
    try:
        metadata = await asyncio.wait_for(
            async_get_youtube_video_info(url, deadline=time.monotonic() + timeout_seconds),
            timeout=timeout_seconds,
        )
        if metadata is None:
            raise ValueError("No metadata provider answered")
        if metadata.get("age_restricted"):
            raise YouTubeAgeRestrictedError()
        state = live_state(metadata)
        # An ended stream YouTube is still processing downloads through its DVR once
        # it has a length (youtube_proxy.live_dvr_fragments); without one there is
        # nothing to measure or charge yet.
        if state and not (state == POST_LIVE and has_verified_duration(metadata)):
            raise _NotARecording(state)
        if not has_verified_duration(metadata):
            raise _DurationUnavailable()
        duration = metadata["duration"]
    except _NotARecording as exc:
        raise HTTPException(status_code=422, detail=detail_for_state("YouTube", exc.state)) from None
    except _DurationUnavailable:
        raise _duration_unavailable_error("YouTube") from None
    except YouTubeGeoRestrictedError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "YOUTUBE_GEO_RESTRICTED",
                "message": f"{exc} No minutes were used.",
            },
        ) from None
    except YouTubeAgeRestrictedError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "YOUTUBE_AGE_RESTRICTED",
                "message": f"{exc} No minutes were used.",
            },
        ) from None
    except TimeoutError:
        logger.warning(
            "YouTube metadata preflight timed out after %s seconds",
            timeout_seconds,
        )
        raise HTTPException(
            status_code=503,
            detail={
                "code": "VIDEO_METADATA_TIMEOUT",
                "message": (
                    "Checking this YouTube video's length timed out. Please try again "
                    "shortly or upload the video file. No minutes were used."
                ),
            },
        ) from None
    except Exception:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "VIDEO_METADATA_UNAVAILABLE",
                "message": (
                    "We couldn't verify this video's length. Please try again shortly "
                    "or upload the video file. No minutes were used."
                ),
            },
        ) from None

    if duration_limit is not None and duration_limit > 0 and duration > duration_limit:
        raise HTTPException(status_code=422, detail=video_too_long_detail(duration, duration_limit))
    return metadata

async def _preflight_stream_source(url: str, source: str, duration_limit: Optional[int]) -> Dict[str, Any]:
    try:
        # One overall deadline: yt-dlp (proxy, direct) metadata, then the cheap
        # metadata actor only when both fail. The full-video actor never runs
        # here; the worker owns the rest of the fallback chain.
        metadata = await asyncio.wait_for(
            run_in_thread(fetch_stream_info, url, deadline_seconds=STREAM_PREFLIGHT_DEADLINE_SECONDS),
            timeout=STREAM_PREFLIGHT_DEADLINE_SECONDS + 5,
        )
        if not has_verified_duration(metadata):
            raise _DurationUnavailable()
        duration = metadata["duration"]
    except (StreamDurationUnavailableError, _DurationUnavailable):
        raise _duration_unavailable_error(source.title()) from None
    except StreamLiveError as exc:
        detail = live_source_detail(source.title())
        if exc.channel_url:
            # Not shown to people: lets a caller with live clipping on offer the live stream.
            detail["channel_url"] = exc.channel_url
        raise HTTPException(status_code=422, detail=detail) from None
    except StreamSourceError as exc:
        raise HTTPException(status_code=422, detail={"code": "VIDEO_UNAVAILABLE", "message": str(exc)}) from None
    except Exception:
        raise HTTPException(status_code=503, detail={"code": "VIDEO_METADATA_UNAVAILABLE", "message": "We couldn't fetch this video, try again later. No minutes were used."}) from None
    if duration_limit is not None and duration_limit > 0 and duration > duration_limit:
        raise HTTPException(status_code=422, detail=video_too_long_detail(duration, duration_limit, platform=source.title()))
    return metadata


def _stream_resolution_metadata(metadata: Dict[str, Any] | None) -> Dict[str, Any]:
    """Persist a preflight actor result so the worker does not pay for it again."""
    if not metadata or not metadata.get("media_url") or not str(metadata.get("provider", "")).startswith("apify_"):
        return {}
    return {
        "stream_resolution": {
            key: metadata.get(key)
            for key in ("provider", "id", "title", "duration", "media_url")
        }
        | {"resolved_at": time.time()}
    }


async def _preflight_upload_source(url: str, user_id: str, duration_limit: Optional[int], db=None) -> float:
    """Read an uploaded video's length so its minutes are charged up front."""
    reference = None
    if db is not None and isinstance(url, str) and url.startswith("upload://") and not url.startswith("upload://s3/"):
        row = await get_stored_upload(db, url)
        reference = row.storage_reference if row is not None else None
    try:
        if reference:
            duration = await run_in_thread(VideoService.probe_upload_duration, url, user_id, reference)
        else:
            duration = await run_in_thread(VideoService.probe_upload_duration, url, user_id)
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Invalid video duration")
    except subprocess.TimeoutExpired:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VIDEO_PROBE_TIMEOUT",
                "message": (
                    "This video took too long to read. Re-export it with fast start "
                    "(\"optimize for web\") turned on, or upload a shorter or smaller "
                    "file. No minutes were used."
                ),
            },
        ) from None
    except Exception:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VIDEO_METADATA_UNAVAILABLE",
                "message": (
                    "We couldn't read this video's length. Check that the file is a "
                    "playable video and upload it again. No minutes were used."
                ),
            },
        ) from None

    if duration_limit is not None and duration_limit > 0 and duration > duration_limit:
        raise HTTPException(status_code=422, detail=video_too_long_detail(duration, duration_limit, upload=True))
    return duration


def _normalize_font_size(value: Any, default: int = 24) -> Optional[int]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(12, min(72, parsed))


def _normalize_font_color(value: Any, default: str = "#FFFFFF") -> Optional[str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str) and re.match(r"^#[0-9A-Fa-f]{6}$", value):
        return value.upper()
    return default


def _normalize_font_family(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


async def _read_json_object(request: Request) -> Dict[str, Any]:
    try:
        payload = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request body must be an object")
    return payload


def _finite_number(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} must be a finite number")
    if isinstance(value, bool) or not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


async def _default_get_user_id_from_headers(request: Request, db: AsyncSession) -> str:
    """Resolve the authenticated user ID from an API key or signed frontend headers."""
    config = get_config()
    return await resolve_authenticated_user_id(request, db, config)


_get_user_id_from_headers = _default_get_user_id_from_headers


async def _get_auth_context(request: Request, db: AsyncSession) -> AuthContext:
    """Resolve authenticated user + verified team membership (if team header/key present)."""
    # Preserve test monkeypatching of `_get_user_id_from_headers`.
    if _get_user_id_from_headers is not _default_get_user_id_from_headers:
        user_id = await _get_user_id_from_headers(request, db)
        return AuthContext(user_id=user_id, team_id=None)
    config = get_config()
    return await resolve_auth_context(request, db, config)


async def _load_task_source_metadata(task_id: str, db: AsyncSession | None = None) -> Dict[str, Any]:
    if db is not None:
        metadata = await TaskRepository.load_source_metadata(db, task_id)
        if metadata:
            return metadata
    runtime_config = get_config()
    redis_client = redis.Redis(
        host=runtime_config.redis_host,
        port=runtime_config.redis_port,
        password=runtime_config.redis_password,
        decode_responses=True,
    )
    try:
        payload = await redis_client.get(f"task_source:{task_id}")
    except Exception as exc:
        logger.warning("Unable to load task source metadata for %s: %s", task_id, exc)
        return {}
    finally:
        await redis_client.aclose()

    if not payload:
        return {}

    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return {}


async def _save_task_source_metadata(
    task_id: str, payload: Dict[str, Any], db: AsyncSession | None = None
) -> None:
    if db is not None:
        await TaskRepository.save_source_metadata(db, task_id, payload)
    runtime_config = get_config()
    redis_client = redis.Redis(
        host=runtime_config.redis_host,
        port=runtime_config.redis_port,
        password=runtime_config.redis_password,
        decode_responses=True,
    )
    try:
        await redis_client.set(
            f"task_source:{task_id}",
            json.dumps(payload),
            ex=60 * 60 * 24 * 7,
        )
    except Exception as exc:
        logger.warning("Unable to save task source metadata for %s: %s", task_id, exc)
    finally:
        await redis_client.aclose()


def _merge_task_source_metadata(
    existing: Dict[str, Any] | None,
    *,
    source_url: Any = None,
    source_type: Any = None,
    output_format: Any = None,
    add_subtitles: Any = None,
    cleanup_settings: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    merged = dict(existing or {})

    if isinstance(source_url, str) and source_url:
        merged["url"] = source_url
    if isinstance(source_type, str) and source_type:
        merged["source_type"] = source_type
    if output_format in VALID_OUTPUT_FORMATS:
        merged["output_format"] = output_format
    if isinstance(add_subtitles, bool):
        merged["add_subtitles"] = add_subtitles
    if cleanup_settings:
        merged.update(cleanup_settings)

    return merged


# Matches the admin dashboard's live queue: queued, processing, and the
# pre-queue pending default. Finished tasks stay visible only to their owner.
ADMIN_READABLE_TASK_STATUSES = {"queued", "processing", "pending"}


async def _load_task_for_user(
    request: Request, task_service: TaskService, db: AsyncSession, task_id: str
):
    auth_ctx = await _get_auth_context(request, db)
    task = await task_service.task_repo.get_task_by_id(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return auth_ctx, task


async def _can_access_task(
    auth_ctx: AuthContext, db: AsyncSession, task: Dict[str, Any]
) -> bool:
    """Strict tenant isolation for personal and team-scoped tasks."""
    task_team_id = task.get("team_id")
    if task_team_id:
        # A team-scoped API key may only access tasks in its own team.
        if auth_ctx.via_api_key and auth_ctx.team_id != task_team_id:
            return False
        if auth_ctx.team_id == task_team_id:
            return True
        return await TeamRepository.is_member(db, task_team_id, auth_ctx.user_id)

    # Personal task: never accessible via a team-scoped API key, and only by owner.
    if auth_ctx.via_api_key and auth_ctx.team_id is not None:
        return False
    return task.get("user_id") == auth_ctx.user_id


async def _require_task_access(
    request: Request, task_service: TaskService, db: AsyncSession, task_id: str
) -> tuple[AuthContext, Dict[str, Any]]:
    """The caller and a task they own or reach through its team. Returns (caller, task).

    In a team the caller is not always the task's creator; whatever is metered
    per member is charged to the caller.
    """
    auth_ctx, task = await _load_task_for_user(request, task_service, db, task_id)

    if not await _can_access_task(auth_ctx, db, task):
        raise HTTPException(status_code=403, detail="Not authorized for this task")
    await _refuse_locked_preview(request, db, auth_ctx.user_id, task)

    return auth_ctx, task


async def _require_task_owner(
    request: Request, task_service: TaskService, db: AsyncSession, task_id: str
):
    """Ensure authenticated user owns the task or actively belongs to its team."""
    _auth_ctx, task = await _require_task_access(request, task_service, db, task_id)
    return task


# What a locked free preview still allows without a plan: delete it, cancel it, or unlock it.
_PREVIEW_ALLOWED = re.compile(r"^/tasks/[^/]+/?(cancel|unlock)?/?$")


async def _refuse_locked_preview(request: Request, db: AsyncSession, user_id: str, task: dict) -> None:
    """A free preview's clip can be watched, downloaded and posted; editing and re-rendering
    it need a plan (onboarding/preview.py). Unlocked previews are ordinary projects."""
    if not is_locked_preview(task):
        return
    path = request.url.path
    if request.method == "DELETE" and _PREVIEW_ALLOWED.match(path):
        return
    if request.method == "POST" and path.rstrip("/").endswith(("/cancel", "/unlock")):
        return
    summary = await BillingService(db).get_usage_summary(user_id)
    if grants_paid_access(summary.get("plan"), summary.get("subscription_status"), summary.get("subscription_provider")):
        return
    raise HTTPException(
        status_code=402,
        detail={
            "code": "PREVIEW_LOCKED",
            "message": "Editing this clip comes with a plan. Pick one to unlock every clip in this video.",
            "billing": jsonable_encoder(summary),
        },
    )


async def _authorize_task_reader(
    request: Request, task_service: TaskService, db: AsyncSession, task_id: str
):
    """Owner/teammate, or an admin reading a task that is still active. Returns (user_id, task)."""
    auth_ctx, task = await _load_task_for_user(request, task_service, db, task_id)

    if await _can_access_task(auth_ctx, db, task):
        return auth_ctx.user_id, task
    if task.get("status") in ADMIN_READABLE_TASK_STATUSES and await user_is_admin(
        db, auth_ctx.user_id
    ):
        return auth_ctx.user_id, task

    raise HTTPException(status_code=403, detail="Not authorized for this task")


async def _require_task_reader(
    request: Request, task_service: TaskService, db: AsyncSession, task_id: str
):
    """Owner, or an admin reading a task that is still active."""
    _user_id, task = await _authorize_task_reader(request, task_service, db, task_id)
    return task


PUBLIC_TASK_FIELDS = {
    "source_title",
    "source_type",
    "status",
    "clips_count",
    "workflow",
    "created_at",
    "updated_at",
}
PUBLIC_CLIP_FIELDS = {
    "id",
    "filename",
    "start_time",
    "end_time",
    "duration",
    "text",
    "relevance_score",
    "reasoning",
    "clip_order",
    "created_at",
    "virality_score",
    "hook_score",
    "engagement_score",
    "value_score",
    "shareability_score",
    "hook_type",
    "hook_title",
    "part_number",
    "workflow_role",
}


def _pick(value: Any, keys: tuple[str, ...]) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in keys if key in value}


def _picked_list(value: Any, keys: tuple[str, ...]) -> list[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [_pick(item, keys) for item in value if isinstance(item, dict)]


def _public_workflow_plan(plan: Any) -> Optional[Dict[str, Any]]:
    """The share-safe subset of ``tasks.workflow_plan``: titles and labels, no
    unit ids, ranges, summaries, captions or errors."""
    if not isinstance(plan, dict):
        return None
    public = _pick(plan, ("version", "workflow", "title"))
    if "notes" in plan:
        public["notes"] = _picked_list(plan["notes"], ("code", "params"))
    if "parts" in plan:
        public["parts"] = _picked_list(plan["parts"], ("part_number", "title"))
    if "points" in plan:
        public["points"] = _picked_list(plan["points"], ("label",))
    if "beats" in plan:
        public["beats"] = _picked_list(plan["beats"], ("role",))
    if "topic" in plan:
        public["topic"] = _pick(plan["topic"], ("query", "canonical", "coverage", "found"))
    return public


def _public_workflow_meta(meta: Any) -> Dict[str, Any]:
    """The share-safe subset of ``generated_clips.workflow_meta``."""
    public = _pick(meta, ("title", "ends_on", "part_count"))
    if isinstance(meta, dict) and "points" in meta:
        public["points"] = _picked_list(meta["points"], ("label", "kind", "range_index", "output_start"))
    if isinstance(meta, dict) and "beats" in meta:
        public["beats"] = _picked_list(meta["beats"], ("role", "range_index", "output_start"))
    return public


def _build_public_task(task: Dict[str, Any], share_token: str) -> Dict[str, Any]:
    """Return only fields intended for anyone holding the share URL."""
    public_task = {key: task.get(key) for key in PUBLIC_TASK_FIELDS}
    public_task["workflow_plan"] = _public_workflow_plan(task.get("workflow_plan"))
    public_task["clips"] = []
    for clip in task.get("clips", []):
        public_clip = {key: clip.get(key) for key in PUBLIC_CLIP_FIELDS}
        public_clip["workflow_meta"] = _public_workflow_meta(clip.get("workflow_meta"))
        public_clip["video_url"] = (
            f"/tasks/shared/{share_token}/clips/{clip['id']}/file"
        )
        public_clip["thumbnail_url"] = clip_thumbnail_url(
            str(task.get("id") or ""),
            str(clip["id"]),
            clip.get("filename"),
            share_token=share_token,
        )
        public_task["clips"].append(public_clip)
    return public_task


@router.get("/")
async def list_tasks(
    request: Request,
    db: AsyncSession = Depends(get_db),
    limit: int = Query(50, ge=0),
    offset: int = Query(0, ge=0),
):
    """
    One page of the authenticated user's active workspace (personal or team), newest first.

    ``total`` is the number of tasks in this response, as it always was; ``total_count``
    is every task in the workspace and ``next_offset`` the next page (null on the last).
    """
    auth_ctx = await _get_auth_context(request, db)

    try:
        task_service = TaskService(db)
        tasks = await task_service.get_user_tasks(
            auth_ctx.user_id, limit, team_id=auth_ctx.team_id, offset=offset
        )
        # The count only adds paging metadata; the list must not fail without it.
        try:
            total_count: Optional[int] = await task_service.count_user_tasks(
                auth_ctx.user_id, team_id=auth_ctx.team_id
            )
        except Exception as e:
            logger.warning(f"Could not count user tasks: {e}")
            total_count = None
        has_more = (
            offset + len(tasks) < total_count
            if total_count is not None
            else 0 < limit == len(tasks)
        )

        return json_response_with_etag(
            request,
            {
                "tasks": tasks,
                "total": len(tasks),
                "team_id": auth_ctx.team_id,
                "total_count": total_count,
                "limit": limit,
                "offset": offset,
                "has_more": has_more,
                "next_offset": offset + len(tasks) if has_more and tasks else None,
            },
            cache_control="private, no-cache",
        )

    except Exception as e:
        logger.error(f"Error retrieving user tasks: {e}")
        raise HTTPException(status_code=500, detail=f"Error retrieving tasks: {str(e)}")


def _request_idempotency_key(request: Request) -> str:
    headers = getattr(request, "headers", None)
    getter = getattr(headers, "get", None)
    if getter is None:
        return ""
    raw = getter("idempotency-key")
    if raw is None or not str(raw).strip():
        return ""
    key = str(raw).strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,200}", key):
        raise HTTPException(status_code=400, detail="Invalid idempotency key")
    return key


def _upload_request_key(request: Request, url: str, options: Dict[str, Any]) -> str | None:
    """Stable id for one upload plus the options that change the job.

    A missing header still matches an identical retry. YouTube and other
    links are not deduped here.
    """
    header = _request_idempotency_key(request)
    if not isinstance(url, str) or not url.startswith("upload://"):
        return None
    payload = json.dumps(options, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{header}\n{payload}".encode()).hexdigest()


def _queued_upload_task(task_id: str, job_id: str | None) -> Dict[str, Any]:
    return {
        "task_id": task_id,
        "job_id": job_id or task_id,
        "message": "Task already queued",
    }


def _task_idempotency(request: Request, options: Dict[str, Any], title: Any) -> tuple[str, str] | None:
    """``(key, request_hash)`` when the client sent an Idempotency-Key.

    The hash covers the normalized options and title, so a retry that only
    spells an option differently is still the same request.
    """
    key = _request_idempotency_key(request)
    if not key:
        return None
    payload = json.dumps({"options": options, "title": title}, sort_keys=True, separators=(",", ":"), default=str)
    return key, hashlib.sha256(payload.encode()).hexdigest()


async def _replay_task(db, user_id: str, idempotency: tuple[str, str]) -> Dict[str, Any] | None:
    """The response for a task this key already created, if any."""
    try:
        row = await find_task_for_key(db, user_id, *idempotency)
    except TaskIdempotencyConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "IDEMPOTENCY_KEY_REUSED", "message": str(exc)},
        ) from None
    return None if row is None else _queued_upload_task(row.id, row.job_id)


async def _bind_existing_task(db, user_id, idempotency, response):
    """Remember a successful deduplication even after the active task finishes."""
    if not idempotency:
        return response
    if await claim_key(db, user_id, *idempotency, response["task_id"]):
        await db.commit()
        return response
    # Another request already bound this key. Its hash must match.
    return await _replay_task(db, user_id, idempotency) or response


class _BodyRequest:
    """The caller's request with another JSON body (and its own idempotency key), for ``_create_task``."""

    def __init__(self, request: Request, body: Dict[str, Any], idempotency_key: Optional[str]):
        headers = {str(key).lower(): value for key, value in request.headers.items()}
        headers.pop("idempotency-key", None)
        if idempotency_key:
            headers["idempotency-key"] = idempotency_key
        self.headers = headers
        self.app = request.app
        self._body = body

    async def json(self) -> Dict[str, Any]:
        return self._body


WHOLE_VIDEO_REQUIRES_CREATOR_MESSAGE = (
    "Clipping a whole long video in parts is part of the Creator plan. Pick a part of the video instead, "
    "or upgrade to clip all of it."
)


async def _whole_video_enabled(db, request: Request, user_id: str) -> bool:
    if db is None:
        return False
    try:
        return await feature_enabled(db, WHOLE_VIDEO_PARTS, platform=client_platform(request), user_id=user_id)
    except Exception:  # noqa: BLE001 - an unreadable flag keeps the option off
        logger.warning("Could not read the whole_video_parts flag", exc_info=True)
        return False


def _recording_id(url: str, source_type: str) -> str:
    """What identifies one video across links to it, for the one-session-per-video rule.

    Prefixed so it never matches a live session's recording id (one active session per id).
    """
    if source_type == "youtube":
        from ...youtube_utils import get_youtube_video_id

        video_id = get_youtube_video_id(url)
    else:
        try:
            _source, kind, platform_id = detect_stream_source(url)
            video_id = f"{kind}:{platform_id}"
        except ValueError:
            video_id = None
    return f"parts:{video_id or hashlib.sha256(url.encode()).hexdigest()[:64]}"[:100]


async def _source_facts(request: Request, db, user_id: str, team_id: Optional[str], url: str,
                        source_type: str, *, admit: bool) -> Dict[str, Any]:
    """Title and length of a link, from a short-lived cache or a metadata preflight (nothing charged)."""
    facts = await _cached_source_facts(url)
    if facts is not None:
        return facts
    if admit:
        await _admit_source_check(user_id)
    try:
        if source_type == "youtube":
            metadata = await _preflight_youtube_source(url, None)
        else:
            metadata = await _preflight_stream_source(url, source_type, None)
    except HTTPException as exc:
        # A live video or a VOD still recording: offer the live stream when that's on.
        await _offer_live_instead(request, db, user_id, team_id, url, exc)
        raise
    facts = {
        "source_type": source_type,
        "title": metadata.get("title"),
        "duration_seconds": float(metadata["duration"]),
    }
    await _cache_source_facts(url, facts)
    return facts


def _is_upload(url: Any) -> bool:
    return isinstance(url, str) and url.startswith("upload://")


async def _upload_facts(db, user_id: str, url: str) -> Dict[str, Any]:
    """Length of a file this account uploaded, read from its headers (nothing charged)."""
    if await foreign_upload(db, url, user_id):
        raise HTTPException(status_code=404, detail="Video file not found")
    return {
        "source_type": UPLOAD_PLATFORM,
        "title": None,
        "duration_seconds": float(await _preflight_upload_source(url, user_id, None, db)),
    }


def _whole_video_parts_info(session_id: str, planned, part_seconds: float, duration: float) -> Dict[str, Any]:
    return {
        "session_id": session_id,
        "count": len(planned),
        "part_seconds": int(part_seconds),
        "minutes": int(math.ceil(duration / 60.0)),
    }


async def _create_whole_video(
    request: Request, db: AsyncSession, attempt: SourceAttempt, data: Dict[str, Any], auth_ctx: AuthContext,
) -> Dict[str, Any]:
    """``source.parts = "all"``: clip a video over the plan's per-video limit whole, in parts.

    Part 1 is created here through ``_create_task`` like any picked part, and a
    recording session (live_sessions.py, ``kind = 'recording'``) lets the cron
    add the other parts within a minute. The whole video's minutes are checked
    up front so it doesn't stop halfway; each part is charged when it is created.
    """
    raw_source = dict(data["source"])
    user_id, team_id = auth_ctx.user_id, auth_ctx.team_id
    if any(raw_source.get(key) not in (None, False) for key in ("start_seconds", "end_seconds", "live")):
        raise HTTPException(
            status_code=422,
            detail="Clip the whole video in parts, or pick one part of it (start_seconds/end_seconds), not both.",
        )
    if data.get("preview") is True:
        raise HTTPException(status_code=422, detail="A free preview makes highlights from a whole video.")
    if data.get("workflow") not in (None, "highlights") or data.get("instructions"):
        raise HTTPException(status_code=422, detail=SourceRangeError(
            "Clipping a whole video in parts works with highlights. Choose highlights, or pick one part."
        ).to_detail())
    if not await _whole_video_enabled(db, request, user_id):
        raise HTTPException(status_code=403, detail={
            "code": "WHOLE_VIDEO_NOT_AVAILABLE",
            "message": "Clipping a whole long video in parts isn't available on your account yet. Pick a part instead.",
        })
    allowed, summary = await live_clipping_allowed(db, user_id, team_id)
    if not allowed:
        raise HTTPException(status_code=403, detail={
            "code": "WHOLE_VIDEO_REQUIRES_CREATOR",
            "message": WHOLE_VIDEO_REQUIRES_CREATOR_MESSAGE,
        })

    url = raw_source["url"].strip()
    try:
        source_type = VideoService.determine_source_type(url)
    except ValueError as exc:
        raise _source_type_error(exc) from None
    uploaded = _is_upload(url)
    if source_type not in RECORDING_PLATFORMS and not uploaded:
        raise HTTPException(
            status_code=422,
            detail="Clipping a whole video in parts works with YouTube, Twitch and Kick links, and uploaded videos.",
        )
    if source_type == "youtube":
        url = canonical_youtube_url(url) or url
    if uploaded:
        facts = await _upload_facts(db, user_id, url)
    else:
        facts = await _source_facts(request, db, user_id, team_id, url, source_type, admit=False)
    duration = float(facts["duration_seconds"])
    title = raw_source.get("title") or facts.get("title")
    limit = summary.get("max_upload_duration_seconds" if uploaded else "max_youtube_duration_seconds")
    body = {key: value for key, value in data.items() if key != "source"}
    source = {key: value for key, value in raw_source.items() if key != "parts"}
    source["url"] = url
    idempotency_key = _request_idempotency_key(request)

    if not limit or duration <= limit:
        # The plan takes this video whole: an ordinary task.
        return await _create_task(
            _BodyRequest(request, {**body, "source": source}, idempotency_key), db, attempt, auth_ctx=auth_ctx,
            upload_seconds=duration if uploaded else None,
        )

    config = get_config()
    part_seconds = part_length(limit, config.whole_video_part_seconds)
    planned = plan_recording(duration, part_seconds, config.live_follow_overlap_seconds)
    if not planned or len(planned) > MAX_PARTS:
        raise HTTPException(status_code=422, detail={
            **video_too_long_detail(duration, limit, **(
                {"upload": True} if uploaded else {"platform": source_type.title()}
            )),
            "message": f"This video is too long to clip whole (at most {MAX_PARTS} parts). Pick a part of it.",
        })

    platform = UPLOAD_PLATFORM if uploaded else source_type
    recording_id = _recording_id(url, source_type)

    async def already_clipping(session) -> Dict[str, Any]:
        parts = [part for part in await session_parts(db, str(session.id)) if part["task_id"]]
        return {
            "task_id": parts[0]["task_id"] if parts else None,
            "parts": _whole_video_parts_info(str(session.id), planned, part_seconds, duration),
            "already_clipping": True,
            "message": "Already clipping this video in parts",
        }

    existing = await find_active_session(db, user_id, team_id, platform, recording_id)
    if existing is not None and getattr(existing, "kind", None) == KIND_RECORDING:
        return await already_clipping(existing)

    # Every minute of the video up front: a whole video that runs out halfway helps nobody.
    billing_service = BillingService(db)
    try:
        if team_id:
            await billing_service.assert_can_create_task(user_id, duration, team_id=team_id)
        else:
            await billing_service.assert_can_create_task(user_id, duration)
    except BillingLimitExceeded as exc:
        raise HTTPException(status_code=402, detail={
            "code": "SUBSCRIPTION_REQUIRED",
            "message": exc.summary.get("reason") or "Choose a paid plan to process videos.",
            "billing": jsonable_encoder(exc.summary),
        }) from None

    first = planned[0]
    first_source = {
        **source,
        "start_seconds": first.start,
        "end_seconds": first.end,
        **({"title": f"{title} · Part 1"} if title else {}),
    }
    response = await _create_task(
        _BodyRequest(request, {**body, "source": first_source}, f"{idempotency_key}:part-1" if idempotency_key else None),
        db, attempt, auth_ctx=auth_ctx, whole_video_part=first.number,
        upload_seconds=duration if uploaded else None,
    )
    # A repeated request gets the part 1 it already made. When every other part exists too, its session has
    # ended; a second session over the same part 1 would make, and charge, those parts again.
    earlier = await session_for_task(db, response["task_id"])
    if earlier is not None and earlier.kind == KIND_RECORDING and earlier.status == ENDED:
        return await already_clipping(earlier)
    session_id = await start_recording_session(
        db, user_id=user_id, team_id=team_id, platform=platform, url=url, recording_id=recording_id,
        title=title, recording_seconds=duration, part_seconds=part_seconds, options=part_options(data),
        first=first, first_task_id=response["task_id"],
    )
    capture_event("whole_video_parts_started", user_id, {
        "task_id": response["task_id"],
        "source_kind": source_kind(source_type, url),
        "duration_minutes": int(math.ceil(duration / 60.0)),
        "parts": len(planned),
        "plan": summary.get("plan"),
        **client_properties(request),
    })
    return {**response, "parts": _whole_video_parts_info(session_id, planned, part_seconds, duration)}


@router.post("/")
async def create_task(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Create a new task and enqueue it for processing.
    Returns task_id immediately.
    """
    attempt = SourceAttempt(request, db)
    try:
        response = await _create_task(request, db, attempt)
    except HTTPException as exc:
        await attempt.rejected(exc.status_code, exc.detail)
        raise
    await attempt.accepted()
    return response


async def _create_task(
    request: Request, db: AsyncSession, attempt: SourceAttempt, *,
    auth_ctx: Optional[AuthContext] = None, live_part: Optional[LivePart] = None,
    recording_part: Optional[RecordingPart] = None, whole_video_part: Optional[int] = None,
    upload_seconds: Optional[float] = None,
):
    """The keyword arguments are only passed internally.

    The live-session cron (live_sessions.py) passes them for the parts it adds;
    ``_create_whole_video`` passes ``auth_ctx`` and ``whole_video_part`` for a whole
    video's first part, whose session doesn't exist yet. ``upload_seconds`` is the
    length of an uploaded file that was already measured.
    """
    if recording_part is not None:
        whole_video_part = recording_part.part.number
        upload_seconds = recording_part.upload_seconds
    data = await _read_json_object(request)

    raw_source = data.get("source")
    if isinstance(raw_source, dict):
        attempt.note_url(raw_source.get("url"))
    if not isinstance(raw_source, dict) or not isinstance(raw_source.get("url"), str) or not raw_source["url"].strip():
        raise HTTPException(status_code=400, detail="Source URL is required")
    try:
        requested_range = parse_requested_range(raw_source)
    except SourceRangeError as exc:
        raise HTTPException(status_code=422, detail=exc.to_detail()) from None
    live_request = _parse_live_request(raw_source)
    if auth_ctx is None:
        auth_ctx = await _get_auth_context(request, db)
    try:
        # Filled in once here, so a whole video's or a stream's later parts repeat this branding.
        data = await apply_preset(db, Workspace(auth_ctx.user_id, auth_ctx.team_id), data)
    except PresetError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.to_detail()) from None
    logo: Optional[Dict[str, Any]] = data.get("logo")
    logo_kwargs = {"logo": logo} if logo else {}
    if raw_source.get("parts") is not None:
        if raw_source.get("parts") != PARTS_ALL:
            raise HTTPException(status_code=422, detail='source.parts must be "all"')
        return await _create_whole_video(request, db, attempt, data, auth_ctx)
    if recording_part is not None:
        # A part of a whole video the cron is adding: the range comes from the session's plan.
        requested_range = RequestedRange(float(recording_part.part.start), float(recording_part.part.end))
    user_id = auth_ctx.user_id
    team_id = auth_ctx.team_id
    attempt.note_user(user_id)
    attempt.note_workflow(data.get("workflow"))
    # A free preview (onboarding/preview.py): plain highlights of one whole video, never charged.
    preview = data.get("preview") is True
    preview_access: Dict[str, Any] | None = None
    if preview:
        preview_access = await preview_eligibility(
            db, user_id, team_id, client_platform(request), network=client_network(request)
        )
        if not preview_access["eligible"]:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PREVIEW_UNAVAILABLE",
                    "reason": preview_access["reason"],
                    "message": PREVIEW_REFUSALS.get(preview_access["reason"], "A free preview isn't available."),
                },
            )
        if requested_range is not None or data.get("workflow") not in (None, "highlights") or data.get("instructions"):
            raise HTTPException(status_code=422, detail="A free preview makes highlights from a whole video.")

    # Get font options
    font_options = data.get("font_options", {})
    if not isinstance(font_options, dict):
        raise HTTPException(status_code=400, detail="font_options must be an object")
    font_family = _normalize_font_family(font_options.get("font_family"))
    font_size = _normalize_font_size(font_options.get("font_size"))
    font_color = _normalize_font_color(font_options.get("font_color"))
    caption_template = data.get("caption_template", "default")
    include_broll = data.get("include_broll") is True
    runtime_config = get_config()
    processing_mode = data.get(
        "processing_mode", runtime_config.default_processing_mode
    )
    if processing_mode not in {"fast", "balanced", "quality"}:
        processing_mode = runtime_config.default_processing_mode
    output_format = data.get("output_format", "vertical")
    if output_format not in VALID_OUTPUT_FORMATS:
        output_format = "vertical"
    add_subtitles = data.get("add_subtitles", True)
    if not isinstance(add_subtitles, bool):
        add_subtitles = True
    try:
        clip_length = validate_clip_length(data.get("clip_length", "auto"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        workflow_spec = parse_workflow_request(data, clip_length)
    except WorkflowRequestError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.to_detail()) from None
    if requested_range is not None and not workflow_supports_range(workflow_spec.workflow):
        raise HTTPException(status_code=422, detail=SourceRangeError(
            "Picking a part of a video works with highlights. Choose highlights, or a shorter video."
        ).to_detail())
    if not workflow_spec.legacy and not await workflow_allowed_for(
        db, user_id, workflow_spec.workflow, platform=client_platform(request)
    ):
        error = workflow_not_available()
        raise HTTPException(status_code=error.status, detail=error.to_detail())
    # Dynamic edits are render-side, so any workflow takes them. A bad value is a
    # 422 and a locked feature a 403, both before any charge. The stored form is
    # to_json(): {} (stored as NULL) when the intensity is off.
    try:
        edit_style = parse_edit_style(data.get("edit_style"))
    except EditStyleError as exc:
        raise _invalid_edit_style(exc) from None
    fleece = await _fleece_makes_clips(db, request, user_id)
    edit_style = _with_engine(edit_style, fleece)
    edit_style_json = edit_style.to_json()
    fx_requested = fx_active(edit_style, caption_template)
    if fx_requested and not fleece and not await _dynamic_edits_enabled(db, request, user_id):
        raise _dynamic_edits_not_available()
    if fx_requested and preview and not fleece:
        raise HTTPException(status_code=422, detail="A free preview doesn't include dynamic edits.")
    # With dynamic edits, an in-flight task for the same video is the same job only
    # if it was made with the same style and caption template. Without them, an
    # in-flight task that renders dynamic edits is never the same job (the lookup skips it).
    edit_identity = {"edit_identity": (edit_style_json, caption_template or "default")} if fx_requested else {}
    live_capture: Optional[_LiveCapture] = None
    if live_part is not None or live_request is not None or live_channel_url(raw_source["url"]) is not None:
        live_capture = await _capture_live(
            request, db, user_id=user_id, team_id=team_id, url=raw_source["url"].strip(),
            live_request=live_request, live_part=live_part, workflow=workflow_spec.workflow, preview=preview,
        )
    if live_capture is not None:
        if live_capture.follow:
            existing_session = await find_active_session(
                db, user_id, team_id, live_capture.stream.platform, live_capture.stream.recording_id,
            )
            if existing_session is not None:
                from ...live_sessions import session_parts

                parts = [part for part in await session_parts(db, str(existing_session.id)) if part["task_id"]]
                return {
                    "task_id": parts[-1]["task_id"] if parts else None,
                    "live_session_id": str(existing_session.id),
                    "already_following": True,
                    "message": "Already clipping this stream",
                }
        # From here on this is a part of the recording, like any picked part of a VOD.
        raw_source["url"] = live_capture.stream.recording_url
        raw_source["title"] = raw_source.get("title") or live_capture.stream.title or (
            f"{live_capture.stream.channel} live" if live_capture.stream.channel else None
        )
        requested_range = RequestedRange(float(live_capture.window.start), float(live_capture.window.end))
    workflow_options = workflow_spec.options.to_json()
    cleanup_settings = new_task_cleanup_settings(data)
    if not raw_source or not raw_source.get("url"):
        raise HTTPException(status_code=400, detail="Source URL is required")

    upload_options = {
        "url": raw_source["url"],
        "font_family": font_family,
        "font_size": font_size,
        "font_color": font_color,
        "caption_template": caption_template,
        "include_broll": include_broll,
        "processing_mode": processing_mode,
        "output_format": output_format,
        "add_subtitles": add_subtitles,
        "clip_length": clip_length,
        "cleanup_settings": cleanup_settings,
    }
    if not workflow_spec.legacy:
        # Plain highlights keep their existing key. The key is a hash, so topic
        # and instructions never leave the process.
        upload_options["workflow"] = workflow_spec.workflow
        upload_options["workflow_options"] = workflow_options
    if edit_style_json:
        upload_options["edit_style"] = edit_style_json
    if logo:
        upload_options["logo"] = logo
    if requested_range is not None:
        # Two parts of one upload are two jobs. Whole-video keys are unchanged.
        upload_options["source_range"] = requested_range.key()
    upload_request_key = _upload_request_key(request, raw_source["url"], upload_options)
    # A keyed request answers with the task the key made, however long ago
    # within retention. Unkeyed upload retries keep the short-window dedupe.
    idempotency = _task_idempotency(request, upload_options, raw_source.get("title"))
    if idempotency and db is not None:
        replay = await _replay_task(db, user_id, idempotency)
        if replay is not None:
            return replay
    if upload_request_key and db is not None:
        existing = await TaskRepository.find_recent_upload_task(
            db, user_id, upload_request_key, team_id=team_id
        )
        if existing is not None:
            return await _bind_existing_task(
                db, user_id, idempotency,
                _queued_upload_task(existing.id, existing.job_id),
            )

    # Same video already queued or rendering: hand back that task. This is
    # before preflight and before any minute charge. Callers that unit-test
    # the route without a database skip the lookup.
    source_key = None
    if db is not None:
        source_key = await source_key_for_url(db, user_id, raw_source["url"].strip())
        if source_key and requested_range is not None:
            source_key = f"{source_key}|range:{requested_range.key()}"
        if source_key:
            existing = await TaskRepository.find_active_source_task(
                db, user_id, source_key, team_id=team_id,
                output_format=output_format, **edit_identity, **logo_kwargs,
            )
            if existing is not None:
                return await _bind_existing_task(
                    db, user_id, idempotency,
                    duplicate_source_response(str(existing.id), existing.job_id),
                )

    try:
        billing_service = BillingService(db)
        if preview:
            preview_seconds = preview_access["max_minutes"] * 60
            billing = {
                "plan": "preview",
                "max_youtube_duration_seconds": preview_seconds,
                "max_upload_duration_seconds": preview_seconds,
            }
        else:
            billing = (
                await billing_service.assert_can_create_task(user_id, team_id=team_id)
                if team_id
                else await billing_service.assert_can_create_task(user_id)
            )

        task_service = TaskService(db)

        try:
            source_type = task_service.video_service.determine_source_type(raw_source["url"])
        except ValueError as exc:
            # Only rejected http(s) stream URLs are a 422 validation error.
            # Local paths and other non-URL sources keep the historic 404.
            if not str(raw_source["url"]).strip().lower().startswith(("http://", "https://")):
                raise
            raise _source_type_error(exc) from None
        if source_type == "youtube":
            # Shorts, live, share and embed links all become watch?v=ID, so the
            # stored source, downloads and caches see one form per video.
            raw_source["url"] = canonical_youtube_url(raw_source["url"]) or raw_source["url"]
        source_title = raw_source.get("title")
        stream_metadata: Dict[str, Any] | None = None
        duration_limit = (
            billing["max_youtube_duration_seconds"]
            if source_type in {"youtube", "twitch", "kick"}
            else billing["max_upload_duration_seconds"]
        )
        # With a picked part the whole video may be longer than the plan allows.
        whole_video_limit = None if requested_range is not None else duration_limit
        if live_capture is not None:
            # The recording is still growing; what exists so far was measured just now.
            source_title = source_title or f"{source_type.title()} live stream"
            duration_seconds = float(live_capture.stream.recorded_seconds)
        elif source_type == "youtube":
            try:
                metadata = await _preflight_youtube_source(raw_source["url"], whole_video_limit)
            except HTTPException as exc:
                await _offer_live_instead(request, db, user_id, team_id, raw_source["url"], exc)
                raise
            source_title = source_title or metadata.get("title") or "YouTube Video"
            duration_seconds = float(metadata["duration"])
        elif source_type in {"twitch", "kick"}:
            try:
                stream_metadata = await _preflight_stream_source(raw_source["url"], source_type, whole_video_limit)
            except HTTPException as exc:
                await _offer_live_instead(request, db, user_id, team_id, raw_source["url"], exc)
                raise
            source_title = source_title or stream_metadata.get("title") or f"{source_type.title()} Video"
            duration_seconds = float(stream_metadata["duration"])
        else:
            if await foreign_upload(db, raw_source["url"], user_id):
                raise HTTPException(status_code=404, detail="Video file not found")
            duration_seconds = upload_seconds if upload_seconds is not None else await _preflight_upload_source(
                raw_source["url"], user_id, whole_video_limit, db
            )

        try:
            source_range = resolve_source_range(
                requested_range, duration_seconds, duration_limit, keep_whole=live_capture is not None,
            )
        except SourceRangeError as exc:
            raise HTTPException(status_code=422, detail=exc.to_detail()) from None
        # Minutes are charged for the part that is processed, and refunded the same.
        if source_range is not None:
            duration_seconds = source_range.length
        if live_capture is not None and source_range is not None:
            source_range = dataclass_replace(source_range, live=True, fresh_after=live_capture.window.fresh_after)
            # A continuous part overlaps the previous one; only new stream is billed.
            duration_seconds = max(1.0, min(source_range.length, live_capture.window.billed_seconds))
        if recording_part is not None and source_range is not None:
            # Same for a whole video's parts: the overlap was billed with the previous part.
            source_range = dataclass_replace(source_range, fresh_after=recording_part.part.fresh_after)
            duration_seconds = max(1.0, min(source_range.length, recording_part.part.billed_seconds))

        try:
            check_source_duration(workflow_spec, duration_seconds)
        except WorkflowRequestError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.to_detail()) from None

        # Accounts sharing an inbox wait for each other, or two starting at once would both get a preview.
        inbox = await account_inbox(db, user_id) if preview else None
        async with generation_allowance_guard(
            db, f"preview-inbox:{inbox}", enabled=inbox is not None
        ), generation_allowance_guard(
            db, user_id, enabled=runtime_config.monetization_enabled, team_id=team_id
        ):
            if idempotency:
                # Admissions are serialized here. A retry that waited on the
                # original must get its task, not a limit error after its charge.
                replay = await _replay_task(db, user_id, idempotency)
                if replay is not None:
                    return replay
            if preview:
                # Free: no minutes are checked or charged. Checked again under the account's lock: two
                # requests at once would otherwise both pass the check above and make two free previews.
                preview_access = await preview_eligibility(
            db, user_id, team_id, client_platform(request), network=client_network(request)
        )
                if preview_access["eligible"] and not await take_place(client_network(request), user_id):
                    # Another account on this network took the last place since the check.
                    preview_access = {**preview_access, "eligible": False, "reason": "network_limit"}
                if not preview_access["eligible"]:
                    raise HTTPException(
                        status_code=403,
                        detail={
                            "code": "PREVIEW_UNAVAILABLE",
                            "reason": preview_access["reason"],
                            "message": PREVIEW_REFUSALS.get(preview_access["reason"], "A free preview isn't available."),
                        },
                    )
                await note_inbox(db, user_id, inbox)
            elif team_id:
                await billing_service.assert_can_create_task(
                    user_id, duration_seconds, team_id=team_id
                )
            else:
                await billing_service.assert_can_create_task(user_id, duration_seconds)
            async with source_admission_lock(db, f"team:{team_id}" if team_id else user_id, source_key):
                if source_key:
                    existing = await TaskRepository.find_active_source_task(
                        db, user_id, source_key, team_id=team_id,
                        output_format=output_format, **edit_identity, **logo_kwargs,
                    )
                    if existing is not None:
                        return await _bind_existing_task(
                            db, user_id, idempotency,
                            duplicate_source_response(str(existing.id), existing.job_id),
                        )
                try:
                    task_id = await task_service.create_task_with_source(
                        user_id=user_id,
                        url=raw_source["url"],
                        title=source_title,
                        font_family=font_family,
                        font_size=font_size,
                        font_color=font_color,
                        caption_template=caption_template,
                        include_broll=include_broll,
                        processing_mode=processing_mode,
                        source_duration_seconds=math.ceil(duration_seconds),
                        upload_request_key=upload_request_key,
                        workflow=workflow_spec.workflow,
                        workflow_options=workflow_options,
                        **({"edit_style": edit_style_json} if edit_style_json else {}),
                        **({"idempotency": idempotency} if idempotency else {}),
                        **({"team_id": team_id} if team_id else {}),
                        **({"preview": True} if preview else {}),
                        # Make the render settings visible with the queued row, before releasing the source lock.
                        **({"source_metadata": {
                            "source_key": source_key,
                            "output_format": output_format,
                            "clip_length": clip_length,
                            **logo_kwargs,
                        }} if source_key else {}),
                    )
                except TaskIdempotencyReplay:
                    # A concurrent request with this key committed its task first
                    # (self-hosted creates aren't serialized). Ours rolled back.
                    replay = await _replay_task(db, user_id, idempotency)
                    if replay is None:
                        raise
                    return replay
            if getattr(task_service, "reused_upload_task", False):
                return await _bind_existing_task(db, user_id, idempotency, _queued_upload_task(
                    task_id, getattr(task_service, "reused_upload_job_id", None)
                ))

            try:
                # Persist retry options before submitting the job; Redis remains a legacy cache.
                processing_job_id = f"{task_id}:{secrets.token_hex(16)}"
                await _save_task_source_metadata(
                    task_id,
                    _merge_task_source_metadata(
                        {
                            "processing_job_id": processing_job_id,
                            "clip_length": clip_length,
                            "enqueued_at": datetime.now(timezone.utc).isoformat(),
                            **({"source_key": source_key} if source_key else {}),
                            **logo_kwargs,
                            **_stream_resolution_metadata(stream_metadata),
                            **({SOURCE_RANGE_KEY: source_range.to_metadata()} if source_range else {}),
                            **({"live": live_capture.metadata()} if live_capture is not None else {}),
                            # Its minutes are credited with the whole video's, never on its own.
                            **({"whole_video_part": whole_video_part} if whole_video_part is not None else {}),
                        },
                        source_url=raw_source["url"],
                        source_type=source_type,
                        output_format=output_format,
                        add_subtitles=add_subtitles,
                        cleanup_settings=cleanup_settings,
                    ),
                    db=db,
                )

                # Enqueue job for worker
                queue_adapter = getattr(request.app.state, "queue_adapter", JobQueue)
                job_id = await queue_adapter.enqueue_processing_job(
                    "process_video_task",
                    processing_mode,
                    task_id,
                    raw_source["url"],
                    source_type,
                    user_id,
                    font_family,
                    font_size,
                    font_color,
                    caption_template,
                    processing_mode,
                    output_format,
                    add_subtitles,
                    cleanup_settings,
                    clip_length,
                    _job_id=processing_job_id,
                )

            except Exception:
                await task_service.task_repo.update_task_status(
                    db, task_id, "error", progress=0,
                    progress_message="Unable to queue processing. Please retry this generation.",
                    expected_statuses=["queued"],
                )
                raise

            logger.info(f"Task {task_id} created and job {job_id} enqueued")
            capture_event(
                "task_created",
                user_id,
                {
                    "task_id": task_id,
                    "workflow": workflow_spec.workflow,
                    "source_kind": source_kind(source_type, raw_source["url"]),
                    "source_duration_seconds": math.ceil(duration_seconds),
                    **({"source_range": True} if source_range else {}),
                    **({"whole_video_part": recording_part.part.number} if recording_part is not None else {}),
                    **({"live": "part" if live_capture.part else ("follow" if live_capture.follow else "snapshot"),
                        "live_platform": live_capture.stream.platform} if live_capture is not None else {}),
                    "has_instructions": bool(workflow_spec.options.instructions),
                    "plan": billing.get("plan") if isinstance(billing, dict) else None,
                    **client_properties(request),
                    "processing_mode": processing_mode,
                    "output_format": output_format,
                    "clip_length": clip_length,
                    **({"edit_intensity": edit_style.intensity} if edit_style.active else {}),
                    **({"fleece": True} if edit_style_json.get("graphics") else {}),
                    **({"logo": True} if logo else {}),
                    **({"preview": True} if preview else {}),
                },
            )

            response = {
                "task_id": task_id,
                "job_id": job_id,
                "message": "Task created and queued for processing",
            }
            if live_capture is not None:
                response["live"] = live_capture.public()
                if live_capture.follow:
                    response["live_session_id"] = await start_session(
                        db, user_id=user_id, team_id=team_id, stream=live_capture.stream,
                        covered_until=live_capture.window.end, options=part_options(data),
                        first_task_id=task_id, first_start=live_capture.window.start,
                    )
            return response

    except GenerationAllowanceBusy as e:
        raise HTTPException(status_code=409, detail=str(e), headers={"Retry-After": "1"})
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BillingLimitExceeded as e:
        if idempotency and db is not None:
            replay = await _replay_task(db, user_id, idempotency)
            if replay is not None:
                return replay
        raise HTTPException(
            status_code=402,
            detail={
                "code": "SUBSCRIPTION_REQUIRED",
                "message": e.summary.get("reason") or "Choose a paid plan to process videos.",
                "billing": jsonable_encoder(e.summary),
            },
        )
    except Exception as e:
        logger.error(f"Error creating task: {e}")
        raise HTTPException(status_code=500, detail=f"Error creating task: {str(e)}")


SOURCE_CHECKS_PER_MINUTE = 30
SOURCE_CHECK_CACHE_SECONDS = 600
SOURCE_CHECK_URL_MAX_CHARS = 2048


def _source_check_redis():
    runtime_config = get_config()
    return redis.Redis(
        host=runtime_config.redis_host,
        port=runtime_config.redis_port,
        password=runtime_config.redis_password,
        decode_responses=True,
    )


async def _admit_source_check(user_id: str) -> None:
    """At most a few dozen checks a minute per account; Redis trouble never blocks the form."""
    client = _source_check_redis()
    try:
        key = f"source_check:rate:{user_id}:{int(time.time() // 60)}"
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, 90)
    except Exception as exc:
        logger.debug("Source check rate limit unavailable: %s", exc)
        return
    finally:
        await client.aclose()
    if count > SOURCE_CHECKS_PER_MINUTE:
        raise HTTPException(status_code=429, detail={
            "code": "TOO_MANY_SOURCE_CHECKS",
            "message": "Too many links checked in a minute. Wait a moment, or press Generate.",
        })


def _source_check_cache_key(url: str) -> str:
    return f"source_check:meta:{hashlib.sha256(url.encode()).hexdigest()}"


async def _cached_source_facts(url: str) -> Optional[Dict[str, Any]]:
    client = _source_check_redis()
    try:
        payload = await client.get(_source_check_cache_key(url))
        return json.loads(payload) if payload else None
    except Exception:
        return None
    finally:
        await client.aclose()


async def _cache_source_facts(url: str, facts: Dict[str, Any]) -> None:
    client = _source_check_redis()
    try:
        await client.set(_source_check_cache_key(url), json.dumps(facts), ex=SOURCE_CHECK_CACHE_SECONDS)
    except Exception:
        pass
    finally:
        await client.aclose()


@router.post("/source-check")
async def check_source(request: Request, db: AsyncSession = Depends(get_db)):
    """Length of a pasted link and whether the plan takes it whole, before anything is charged.

    The home form asks as soon as a link is pasted, so a video over the plan's
    per-video limit offers a part to clip (or the plan that takes it) before
    the rest of the form is set up, and a livestream says so up front. These
    are the same checks task creation runs; nothing is stored or charged, and
    creating the task checks again.

    A file is measured in the browser before it is sent: ``{"duration_seconds": n}``
    without a link answers for an upload that long. A file already uploaded
    (``upload://``) is measured here.
    """
    data = await _read_json_object(request)
    url = data.get("url")
    if url is None and data.get("duration_seconds") is not None:
        seconds = data["duration_seconds"]
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
            raise HTTPException(status_code=400, detail="duration_seconds must be the video's length in seconds")
        auth_ctx = await _get_auth_context(request, db)
        return await _source_check_answer(request, db, auth_ctx, {
            "source_type": UPLOAD_PLATFORM, "title": None, "duration_seconds": float(seconds),
        })
    if not isinstance(url, str) or not url.strip() or len(url) > SOURCE_CHECK_URL_MAX_CHARS:
        raise HTTPException(status_code=400, detail="A video link is required")
    url = url.strip()
    if _is_upload(url):
        auth_ctx = await _get_auth_context(request, db)
        await _admit_source_check(auth_ctx.user_id)
        return await _source_check_answer(request, db, auth_ctx, await _upload_facts(db, auth_ctx.user_id, url))
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="Only video links and uploaded videos can be checked")
    auth_ctx = await _get_auth_context(request, db)
    user_id, team_id = auth_ctx.user_id, auth_ctx.team_id
    # A channel page or a YouTube /live page can only be live. With live clipping on it
    # gets the same LIVE_STREAM_DETECTED offer task creation gives, before Generate.
    if live_channel_url(url) is not None and await _live_enabled(db, request, user_id):
        await _admit_source_check(user_id)
        try:
            stream = await run_in_thread(resolve_live_stream, url)
        except LiveSourceError as exc:
            raise _live_error(exc) from None
        allowed, live_summary = await live_clipping_allowed(db, user_id, team_id)
        raise _live_detected(stream, allowed, live_summary.get("max_youtube_duration_seconds") or None)
    try:
        source_type = VideoService.determine_source_type(url)
    except ValueError as exc:
        raise _source_type_error(exc) from None
    if source_type not in {"youtube", "twitch", "kick"}:
        raise HTTPException(status_code=422, detail="Only video links can be checked")
    if source_type == "youtube":
        url = canonical_youtube_url(url) or url

    facts = await _source_facts(request, db, user_id, team_id, url, source_type, admit=True)
    return await _source_check_answer(request, db, auth_ctx, facts)


async def _source_check_answer(request: Request, db, auth_ctx: AuthContext, facts: Dict[str, Any]) -> Dict[str, Any]:
    """Whether the plan takes a measured video whole and, when it doesn't, the offer to clip it in parts."""
    user_id, team_id = auth_ctx.user_id, auth_ctx.team_id
    summary = await BillingService(db).get_usage_summary(user_id, team_id=team_id)
    limit = summary.get(
        "max_upload_duration_seconds" if facts["source_type"] == UPLOAD_PLATFORM else "max_youtube_duration_seconds"
    )
    duration = float(facts["duration_seconds"])
    fits = not limit or duration <= limit
    response = {
        **facts,
        "max_duration_seconds": limit,
        "fits": fits,
        "min_range_seconds": MIN_SOURCE_RANGE_SECONDS,
    }
    if not fits and await _whole_video_enabled(db, request, user_id):
        # Creator can clip all of it in parts; other plans are told that Creator can.
        config = get_config()
        offer = recording_offer(duration, limit, config.whole_video_part_seconds, config.live_follow_overlap_seconds)
        if offer is not None:
            allowed, _summary = await live_clipping_allowed(db, user_id, team_id)
            response["parts_offer"] = {**offer, "allowed": allowed}
    return response


@router.get("/billing/summary")
async def get_billing_summary(request: Request, db: AsyncSession = Depends(get_db)):
    """Get monetization status and current usage for authenticated workspace."""
    auth_ctx = await _get_auth_context(request, db)

    try:
        billing_service = BillingService(db)
        summary = await billing_service.get_usage_summary(
            auth_ctx.user_id, team_id=auth_ctx.team_id
        )
        return summary
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error retrieving billing summary: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Error retrieving billing summary: {str(e)}",
        )


@router.get("/workflows")
async def get_workflows(request: Request, db: AsyncSession = Depends(get_db)):
    """What the authenticated user can make on this platform, with each workflow's limits."""
    user_id = await _get_user_id_from_headers(request, db)
    payload = workflows_info(await allowed_workflows(db, user_id, platform=client_platform(request)))
    return json_response_with_etag(request, payload, cache_control="private, no-cache")


# Declared before "/{task_id}", which would otherwise capture "edit-styles" as a task id.
@router.get("/edit-styles")
async def get_edit_styles(request: Request, db: AsyncSession = Depends(get_db)):
    """Dynamic edits for the authenticated user on this platform: whether they are on, and the choices.

    Clients show intensity, the edit toggles and the animated caption styles only when ``enabled`` is true, and
    ask ``/caption-templates?include=fx`` only then.
    """
    user_id = await _get_user_id_from_headers(request, db)
    defaults = EditStyle().model_dump()
    defaults.pop("intensity")
    enabled = await _dynamic_edits_enabled(db, request, user_id)
    graphics = enabled and await _graphics_enabled(db, request, user_id)
    # Clients build their menu from this answer. The engine is not a choice, so it is not on it.
    settings = [setting for setting in edit_style_schema() if setting["key"] != "graphics"]
    payload = {
        "enabled": enabled,
        # With Fleece there is no "off": every clip is made with it.
        "intensities": [level for level in INTENSITIES if not (graphics and level == "off")],
        "defaults": defaults,
        "settings": settings,
        "graphics_available": graphics,
        "music_moods": list(MOODS),
        "grades": list(GRADES),
        # Only the listed animated styles are offered; unlisted ids stay valid for stored tasks and API callers.
        "templates": list(LISTED_FX_CAPTION_TEMPLATES),
        "reactions_available": _reactions_available(),
    }
    return json_response_with_etag(request, payload, cache_control="private, no-cache")


@router.get("/shared/{share_token}")
async def get_shared_task(
    share_token: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Get the read-only generation result associated with an opaque share token."""
    task_service = TaskService(db)
    task_id = await task_service.task_repo.get_shared_task_id(db, share_token)
    if not task_id:
        raise HTTPException(status_code=404, detail="Shared result not found")

    task = await task_service.get_task_with_clips(task_id)
    if not task or task.get("status") != "completed":
        raise HTTPException(status_code=404, detail="Shared result not found")

    return json_response_with_etag(
        request,
        _build_public_task(task, share_token),
        cache_control="public, max-age=60, stale-while-revalidate=300",
    )


@router.get("/shared/{share_token}/clips/{clip_id}/file")
async def get_shared_clip_file(
    share_token: str,
    clip_id: str,
    download: bool = False,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Serve one shared clip only when the bearer share token is enabled."""
    task_service = TaskService(db)
    task_id = await task_service.task_repo.get_shared_task_id(db, share_token)
    if not task_id:
        raise HTTPException(status_code=404, detail="Shared result not found")

    clip = await task_service.clip_repo.get_clip_by_id(db, clip_id)
    if not clip or clip.get("task_id") != task_id:
        raise HTTPException(status_code=404, detail="Clip not found")

    if is_s3(clip["file_path"]):
        await db.close()
        url = await run_in_thread(MediaStorage().signed_url, clip["file_path"], clip["filename"], attachment=download)
        return RedirectResponse(url, status_code=307, headers={"Cache-Control": "private, no-store"})
    clip_path = Path(clip["file_path"])
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="Clip file not found")

    return FileResponse(
        path=str(clip_path),
        media_type="video/mp4",
        filename=clip["filename"],
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "private, no-store"},
    )


_SUMMARY_TASK_OMIT = frozenset({"stage_timings_json", "generated_clips_ids"})
_SUMMARY_CLIP_OMIT = frozenset({"reasoning", "caption_settings"})


def _summarize_clip(clip: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in clip.items() if key not in _SUMMARY_CLIP_OMIT}


def _summarize_task(task: Dict[str, Any]) -> Dict[str, Any]:
    summarized = {key: value for key, value in task.items() if key not in _SUMMARY_TASK_OMIT}
    if isinstance(summarized.get("clips"), list):
        summarized["clips"] = [_summarize_clip(clip) for clip in summarized["clips"]]
    return summarized


async def _attach_unapplied_edits(
    task_id: str, clips: list[Dict[str, Any]], db: Optional[AsyncSession]
) -> list[Dict[str, Any]]:
    if not clips:
        return clips
    try:
        from ...editor_state import get_store

        if db is not None:
            await db.close()
        unapplied = await get_store().unapplied_clip_ids(
            task_id,
            {c["id"]: c["filename"] for c in clips if c.get("id") and c.get("filename")},
        )
        if unapplied:
            return [
                {**c, "has_unapplied_edits": True} if c.get("id") in unapplied else c
                for c in clips
            ]
    except Exception:
        logger.debug("Could not check unapplied editor edits for task %s", task_id, exc_info=True)
    return clips


@router.get("/{task_id}")
async def get_task(
    task_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    include_clips: bool = Query(True),
    include_unapplied_edits: bool = Query(False),
    view: Optional[str] = Query(None),
):
    """Get task details.

    Optional query parameters reduce wire transfer for polling and task-page loads:
    - ``include_clips=0`` omits the embedded ``clips`` list (keeps ``clips_count``).
    - ``include_unapplied_edits=1`` annotates embedded clips with ``has_unapplied_edits``
      so clients do not need a second ``GET /tasks/{id}/clips`` request.
    - ``view=summary`` omits bulky diagnostic and per-clip metadata fields.
    """
    try:
        task_service = TaskService(db)
        authorized_task = await _require_task_reader(request, task_service, db, task_id)
        task = await task_service.get_task_with_clips(
            task_id, include_clips=include_clips, task=authorized_task
        )

        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        if (task.get("live") or task.get("source_start_seconds") is not None) and db is not None:
            # A live part, or a part of a whole video clipped in parts (recording_parts.py).
            task["live_session"] = await _live_session_for_task(db, task_id)

        if include_clips and include_unapplied_edits and task.get("clips"):
            task["clips"] = await _attach_unapplied_edits(task_id, task["clips"], db)

        if view == "summary":
            task = _summarize_task(task)

        return json_response_with_etag(request, task, cache_control="private, no-cache")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving task: {e}")
        raise HTTPException(status_code=500, detail=f"Error retrieving task: {str(e)}")


async def _live_session_for_task(db, task_id: str) -> Optional[Dict[str, Any]]:
    """The session (live, or a whole video in parts) this task is a part of, with every part so far."""
    from ...live_sessions import session_public

    try:
        row = await session_for_task(db, task_id)
        if row is None:
            return None
        return {**session_public(row, await session_parts(db, str(row.id))), "part_number": row.part_number}
    except Exception:  # noqa: BLE001 - the task page must load without it
        logger.warning("Could not load the live session of task %s", task_id, exc_info=True)
        return None


@router.get("/{task_id}/clips")
async def get_task_clips(
    task_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    view: Optional[str] = Query(None),
):
    """Get all clips for a task."""
    try:
        task_service = TaskService(db)
        await _require_task_reader(request, task_service, db, task_id)
        clips = await task_service.get_task_clips(task_id)
        clips = await _attach_unapplied_edits(task_id, clips, db)
        if view == "summary":
            clips = [_summarize_clip(clip) for clip in clips]

        return json_response_with_etag(
            request,
            {
                "task_id": task_id,
                "clips": clips,
                "total_clips": len(clips),
            },
            cache_control="private, no-cache",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving clips: {e}")
        raise HTTPException(status_code=500, detail=f"Error retrieving clips: {str(e)}")


@router.post("/{task_id}/share")
async def share_task(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Create or re-enable a stable, read-only share URL for a completed task."""
    task_service = TaskService(db)
    task = await _require_task_owner(request, task_service, db, task_id)
    if task.get("status") != "completed":
        raise HTTPException(
            status_code=409, detail="Only completed generations can be shared"
        )

    share_token = await task_service.task_repo.enable_sharing(
        db, task_id, secrets.token_urlsafe(32)
    )
    if not share_token:
        raise HTTPException(status_code=404, detail="Task not found")

    return {
        "share_token": share_token,
        "share_path": f"/share/{share_token}",
    }


@router.delete("/{task_id}/share")
async def unshare_task(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Disable the public URL while preserving the private generation result."""
    task_service = TaskService(db)
    await _require_task_owner(request, task_service, db, task_id)
    await task_service.task_repo.disable_sharing(db, task_id)
    return {"message": "Share link disabled"}


_SSE_CLIP_OMIT_FIELDS = frozenset({"file_path", "reasoning", "caption_settings"})


def _sse_json(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)


def _compact_sse_event(task_id: str, progress_data: Dict[str, Any]) -> Dict[str, Any]:
    event_type = progress_data.get("event_type", "progress")
    if event_type == "clip_ready" and isinstance(progress_data.get("clip"), dict):
        raw_clip = progress_data["clip"]
        slim_clip = {
            key: value
            for key, value in raw_clip.items()
            if key not in _SSE_CLIP_OMIT_FIELDS and value is not None
        }
        if slim_clip.get("id") and "thumbnail_url" not in slim_clip:
            slim_clip["thumbnail_url"] = clip_thumbnail_url(
                task_id, str(slim_clip["id"]), slim_clip.get("filename")
            )
        return {
            **{key: value for key, value in progress_data.items() if key != "clip" and value is not None},
            "clip": slim_clip,
        }
    return {key: value for key, value in progress_data.items() if value is not None}


@router.get("/{task_id}/progress")
async def get_task_progress_sse(task_id: str, request: Request):
    """
    SSE endpoint for real-time progress updates.
    Streams compact, deduplicated progress updates as Server-Sent Events.
    """

    async with AsyncSessionLocal() as local_db:
        task_service = TaskService(local_db)
        task = await _require_task_reader(request, task_service, local_db, task_id)

    async def event_generator():
        """Generate SSE events for task progress."""
        initial = {
            "task_id": task_id,
            "status": task.get("status"),
            "progress": task.get("progress", 0),
            "message": task.get("progress_message", ""),
        }
        yield {"event": "status", "data": _sse_json(initial)}
        last_progress_sig = (initial["status"], initial["progress"], initial["message"])

        # If task is already completed or error, close connection
        if task.get("status") in ["completed", "error", "cancelled"]:
            yield {"event": "close", "data": _sse_json({"status": task.get("status")})}
            return

        # Connect to Redis for real-time updates
        runtime_config = get_config()
        redis_client = redis.Redis(
            host=runtime_config.redis_host,
            port=runtime_config.redis_port,
            password=runtime_config.redis_password,
            decode_responses=True,
        )

        try:
            # Subscribe to progress updates
            async with aclosing(ProgressTracker.subscribe_to_progress(redis_client, task_id)) as updates:
                async for progress_data in updates:
                    event_type = progress_data.get("event_type", "progress")
                    if event_type == "progress":
                        sig = (
                            progress_data.get("status"),
                            progress_data.get("progress"),
                            progress_data.get("message", ""),
                        )
                        if sig == last_progress_sig and progress_data.get("status") not in [
                            "completed",
                            "error",
                            "cancelled",
                        ]:
                            continue
                        last_progress_sig = sig

                    compact = _compact_sse_event(task_id, progress_data)
                    yield {"event": event_type, "data": _sse_json(compact)}

                    # Close connection if task is done
                    if progress_data.get("status") in ["completed", "error", "cancelled"]:
                        yield {
                            "event": "close",
                            "data": _sse_json({"status": progress_data.get("status")}),
                        }
                        break
        finally:
            await redis_client.aclose()

    return EventSourceResponse(
        event_generator(),
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@router.patch("/{task_id}")
async def update_task(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Update task details (title)."""
    try:
        data = await _read_json_object(request)
        title = data.get("title")

        if not isinstance(title, str) or not title.strip():
            raise HTTPException(status_code=400, detail="Title is required")

        task_service = TaskService(db)

        task = await _require_task_owner(request, task_service, db, task_id)

        # Update source title
        await task_service.source_repo.update_source_title(db, task["source_id"], title)

        return {"message": "Task updated successfully", "task_id": task_id}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating task: {e}")
        raise HTTPException(status_code=500, detail=f"Error updating task: {str(e)}")


@router.delete("/{task_id}")
async def delete_task(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Delete a task and all its associated clips."""
    try:
        task_service = TaskService(db)

        # The owner, or a current member of the task's team. A member removed
        # from the team, or an API key bound to another workspace, is refused.
        await _require_task_owner(request, task_service, db, task_id)

        # Delete clips and task
        await task_service.delete_task(task_id)

        return {"message": "Task deleted successfully"}

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error deleting task: {e}")
        raise HTTPException(status_code=500, detail=f"Error deleting task: {str(e)}")


@router.delete("/{task_id}/clips/{clip_id}")
async def delete_clip(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Delete a specific clip."""
    try:
        task_service = TaskService(db)

        await _require_task_owner(request, task_service, db, task_id)

        clip = await task_service.clip_repo.get_clip_by_id(db, clip_id)
        if not clip or clip["task_id"] != task_id:
            raise HTTPException(status_code=404, detail="Clip not found")

        await task_service.delete_clip(task_id, clip_id)

        return {"message": "Clip deleted successfully"}

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error deleting clip: {e}")
        raise HTTPException(status_code=500, detail=f"Error deleting clip: {str(e)}")


@router.get("/{task_id}/clips/{clip_id}/file")
async def get_clip_file(
    task_id: str,
    clip_id: str,
    request: Request,
    download: bool = False,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Serve a clip file after verifying task ownership."""
    try:
        task_service = TaskService(db)
        task = await _require_task_reader(request, task_service, db, task_id)
        clip = await task_service.clip_repo.get_clip_by_id(db, clip_id)
        if not clip or clip.get("task_id") != task_id:
            raise HTTPException(status_code=404, detail="Clip not found")

        if is_s3(clip["file_path"]):
            await db.close()
            url = await run_in_thread(MediaStorage().signed_url, clip["file_path"], clip["filename"], attachment=download)
            if download:
                capture_clip_export(request, task, surface="original", format="original")
            return RedirectResponse(url, status_code=307, headers={"Cache-Control": "private, no-store"})
        clip_path = Path(clip["file_path"])
        if not clip_path.exists():
            raise HTTPException(status_code=404, detail="Clip file not found")
        if download:
            capture_clip_export(request, task, surface="original", format="original")

        # Release the DB connection before streaming: FastAPI keeps a
        # `Depends(get_db)` session open for the full response lifetime, and a
        # FileResponse can take many seconds (large file, slow client, range
        # scrubbing). Holding it leaves the read-only transaction above as
        # "idle in transaction" in Postgres for the whole transfer, which
        # exhausts the connection pool under concurrent playback.
        await db.close()

        return FileResponse(
            path=str(clip_path),
            media_type="video/mp4",
            filename=clip["filename"],
            content_disposition_type="attachment" if download else "inline",
            headers={"Cache-Control": "private, no-store"},
        )
    except HTTPException:
        raise
    except PoolTimeout:
        raise pool_busy(request) from None
    except Exception as e:
        logger.error(f"Error serving clip file: {e}")
        raise HTTPException(status_code=500, detail=f"Error serving clip file: {str(e)}")


async def _serve_clip_thumbnail(
    request: Request,
    clip: Dict[str, Any],
    *,
    width: Optional[int],
    public: bool,
) -> Response:
    bucket_width = normalize_thumbnail_width(width)
    etag = thumbnail_etag(str(clip["id"]), clip.get("filename"), bucket_width)
    versioned = bool(request.query_params.get("v"))
    visibility = "public" if public else "private"
    cache_control = (
        f"{visibility}, max-age=86400, immutable"
        if versioned
        else f"{visibility}, max-age=3600, stale-while-revalidate=86400"
    )
    headers = {"ETag": etag, "Cache-Control": cache_control}
    if _thumb_etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)

    try:
        image_bytes, media_type = await run_in_thread(
            resolve_or_generate_clip_thumbnail, clip, width=bucket_width
        )
    except ClipThumbnailNotFoundError:
        raise HTTPException(status_code=404, detail="Clip file not found") from None
    except ClipThumbnailGenerationError as exc:
        logger.warning("Could not generate thumbnail for clip %s: %s", clip.get("id"), exc)
        raise HTTPException(status_code=404, detail="Clip thumbnail unavailable") from None

    return Response(content=image_bytes, media_type=media_type, headers=headers)


@router.get("/shared/{share_token}/clips/{clip_id}/thumbnail")
async def get_shared_clip_thumbnail(
    share_token: str,
    clip_id: str,
    request: Request,
    w: Optional[int] = Query(None, ge=160, le=720),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Serve a compact cached WebP poster thumbnail for a shared clip."""
    task_service = TaskService(db)
    task_id = await task_service.task_repo.get_shared_task_id(db, share_token)
    if not task_id:
        raise HTTPException(status_code=404, detail="Shared result not found")

    clip = await task_service.clip_repo.get_clip_by_id(db, clip_id)
    if not clip or clip.get("task_id") != task_id:
        raise HTTPException(status_code=404, detail="Clip not found")

    await db.close()
    return await _serve_clip_thumbnail(request, clip, width=w, public=True)


@router.get("/{task_id}/clips/{clip_id}/thumbnail")
async def get_clip_thumbnail(
    task_id: str,
    clip_id: str,
    request: Request,
    w: Optional[int] = Query(None, ge=160, le=720),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Serve a compact cached WebP poster thumbnail for an authenticated clip."""
    try:
        task_service = TaskService(db)
        await _require_task_reader(request, task_service, db, task_id)
        clip = await task_service.clip_repo.get_clip_by_id(db, clip_id)
        if not clip or clip.get("task_id") != task_id:
            raise HTTPException(status_code=404, detail="Clip not found")

        await db.close()
        return await _serve_clip_thumbnail(request, clip, width=w, public=False)
    except HTTPException:
        raise
    except PoolTimeout:
        raise pool_busy(request) from None
    except Exception as e:
        logger.error(f"Error serving clip thumbnail: {e}")
        raise HTTPException(status_code=500, detail=f"Error serving clip thumbnail: {str(e)}")


async def _prepare_clip_archive(request: Request, db: AsyncSession, task_id: str):
    """Authorize like a single-clip download and list the clip files that exist."""
    task_service = TaskService(db)
    user_id, task = await _authorize_task_reader(request, task_service, db, task_id)
    clips = await task_service.clip_repo.get_clips_by_task(db, task_id)
    # Release the DB connection before storage lookups and the long stream;
    # see get_clip_file.
    await db.close()
    try:
        entries = await run_in_thread(
            clip_archive.resolve_entries, clips, MediaStorage(), task.get("workflow")
        )
    except STORAGE_ERRORS:
        logger.exception("Could not list clip files for task %s", task_id)
        raise HTTPException(
            status_code=503,
            detail="Clip storage is unavailable right now. Please try again shortly.",
        ) from None
    if not entries:
        raise HTTPException(
            status_code=404,
            detail="This generation has no clip files to download.",
        )
    return user_id, task, entries


@router.get("/{task_id}/clips/zip/preflight")
async def preflight_clip_archive(
    task_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Check a ZIP download would start, so a browser can surface errors first."""
    user_id, task, entries = await _prepare_clip_archive(request, db, task_id)
    if await clip_archive.archive_in_progress(user_id):
        raise HTTPException(
            status_code=429,
            detail="A ZIP download of your clips is already in progress. Wait for it to finish, then try again.",
        )
    return {
        "filename": clip_archive.archive_filename(task.get("source_title")),
        "clip_count": len(entries),
        "total_bytes": sum(entry.size for entry in entries),
    }


@router.get("/{task_id}/clips/zip")
async def download_clip_archive(
    task_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Stream every existing clip of the task as one ZIP, built on the fly."""
    user_id, task, entries = await _prepare_clip_archive(request, db, task_id)
    try:
        slot = await clip_archive.ArchiveSlot(user_id).acquire()
    except clip_archive.ClipArchiveBusy as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    filename = clip_archive.archive_filename(task.get("source_title"))
    capture_clip_export(request, task, surface="zip", format="zip", clip_count=len(entries))
    return StreamingResponse(
        clip_archive.stream_with_slot(entries, MediaStorage(), slot),
        media_type="application/zip",
        headers={
            "Content-Disposition": clip_archive.content_disposition(filename),
            "Cache-Control": "private, no-store",
            # Let nginx pass chunks through instead of buffering the archive.
            "X-Accel-Buffering": "no",
        },
    )


async def _fx_clip_edit(
    request: Request,
    task_service: TaskService,
    db: AsyncSession,
    task: Dict[str, Any],
    task_id: str,
    clip_ids: list[str],
) -> Optional[FxClipJobRequest]:
    """The go-ahead to queue an edit on the video worker when any of ``clip_ids`` has dynamic edits (§13.0).

    Legacy clips get None and keep the synchronous path byte for byte. Route unit tests without a database skip the
    lookup.
    """
    if db is None:
        return None
    for clip_id in clip_ids:
        clip = await task_service.clip_repo.get_clip_by_id(db, clip_id)
        if clip and clip.get("task_id") == task_id and clip_has_fx(clip):
            return FxClipJobRequest(
                user_id=task["user_id"],
                queue=getattr(request.app.state, "queue_adapter", None),
            )
    return None


async def _queue_fx_clip_edit(
    fx_job: FxClipJobRequest,
    task: Dict[str, Any],
    task_id: str,
    kind: str,
    args: Dict[str, Any],
    clip_ids: list[str],
) -> JSONResponse:
    """Queue ``fx_clip_job`` and answer 202 ``{"status": "queued", "job_id", "kind", "clip_ids"}``.

    Poll ``GET /tasks/{task_id}/clip-jobs/{job_id}``; ``result`` there is this route's synchronous body.
    While another clip job of the task is queued or running: 409 ``CLIP_JOB_IN_PROGRESS`` with its ``job_id``.
    """
    if task.get("status") in {"queued", "processing"}:
        raise ValueError("Wait for processing to finish before editing this task")
    try:
        queued = await enqueue_fx_clip_job(
            task_id=task_id,
            user_id=fx_job.user_id,
            kind=kind,
            args=args,
            queue=fx_job.queue,
            clip_ids=clip_ids,
        )
    except FxClipJobInProgress as exc:
        raise HTTPException(status_code=409, detail=exc.detail()) from None
    except Exception as exc:
        logger.warning("Could not queue the %s edit for task %s: %s", kind, task_id, exc)
        raise FxClipJobQueueError("The edit could not be queued") from exc
    return JSONResponse(status_code=202, content=queued.body())


def _clip_edit_queue_unavailable() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "code": "QUEUE_UNAVAILABLE",
            "message": "The edit couldn't be queued for rendering. Nothing was changed; try again.",
        },
    )


@router.patch("/{task_id}/clips/{clip_id}")
async def trim_clip(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Trim clip boundaries and regenerate clip file."""
    try:
        payload = await _read_json_object(request)
        start_offset = _finite_number(payload.get("start_offset", 0), "start_offset")
        end_offset = _finite_number(payload.get("end_offset", 0), "end_offset")

        if start_offset < 0 or end_offset < 0:
            raise HTTPException(status_code=400, detail="Offsets must be non-negative")

        task_service = TaskService(db)
        task = await _require_task_owner(request, task_service, db, task_id)
        fx_job = await _fx_clip_edit(request, task_service, db, task, task_id, [clip_id])
        if fx_job is not None:
            return await _queue_fx_clip_edit(
                fx_job, task, task_id, "trim",
                {"clip_id": clip_id, "start_offset": start_offset, "end_offset": end_offset}, [clip_id],
            )
        updated_clip = await task_service.trim_clip(
            task_id, clip_id, start_offset, end_offset
        )
        return {"clip": updated_clip}
    except FxClipJobQueueError:
        raise _clip_edit_queue_unavailable() from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error trimming clip: {e}")
        raise HTTPException(status_code=500, detail=f"Error trimming clip: {str(e)}")


@router.post("/{task_id}/clips/{clip_id}/split")
async def split_clip(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Split a clip into two clips."""
    try:
        payload = await _read_json_object(request)
        split_time = _finite_number(payload.get("split_time", 0), "split_time")
        if split_time <= 0:
            raise HTTPException(
                status_code=400, detail="split_time must be greater than zero"
            )

        task_service = TaskService(db)
        task = await _require_task_owner(request, task_service, db, task_id)
        fx_job = await _fx_clip_edit(request, task_service, db, task, task_id, [clip_id])
        if fx_job is not None:
            return await _queue_fx_clip_edit(
                fx_job, task, task_id, "split", {"clip_id": clip_id, "split_time": split_time}, [clip_id],
            )
        result = await task_service.split_clip(task_id, clip_id, split_time)
        return result
    except FxClipJobQueueError:
        raise _clip_edit_queue_unavailable() from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error splitting clip: {e}")
        raise HTTPException(status_code=500, detail=f"Error splitting clip: {str(e)}")


@router.post("/{task_id}/clips/merge")
async def merge_clips(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Merge multiple clips into one clip."""
    try:
        payload = await _read_json_object(request)
        clip_ids = payload.get("clip_ids") or []
        if not isinstance(clip_ids, list) or any(not isinstance(cid, str) or not cid for cid in clip_ids):
            raise HTTPException(status_code=400, detail="clip_ids must be an array")

        task_service = TaskService(db)
        task = await _require_task_owner(request, task_service, db, task_id)
        fx_job = await _fx_clip_edit(request, task_service, db, task, task_id, clip_ids)
        if fx_job is not None:
            if len(clip_ids) < 2 or len(set(clip_ids)) != len(clip_ids):
                raise ValueError("At least two distinct clips are required to merge")
            return await _queue_fx_clip_edit(
                fx_job, task, task_id, "merge", {"clip_ids": list(clip_ids)}, list(clip_ids),
            )
        result = await task_service.merge_clips(task_id, clip_ids)
        return result
    except FxClipJobQueueError:
        raise _clip_edit_queue_unavailable() from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error merging clips: {e}")
        raise HTTPException(status_code=500, detail=f"Error merging clips: {str(e)}")


@router.patch("/{task_id}/clips/{clip_id}/captions")
async def update_clip_captions(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Update clip caption text, timing style and highlighted words."""
    try:
        payload = await _read_json_object(request)
        caption_text = str(payload.get("caption_text", "")).strip()
        position = str(payload.get("position", "bottom"))
        highlight_words = payload.get("highlight_words") or []
        if not isinstance(highlight_words, list):
            raise HTTPException(
                status_code=400, detail="highlight_words must be an array"
            )

        font_size = payload.get("font_size")
        if font_size is not None:
            font_size = _finite_number(font_size, "font_size")
            if not math.isfinite(font_size) or not 12 <= font_size <= 72:
                raise ValueError("Font size must be between 12 and 72")
            font_size = int(font_size)
        position_y = payload.get("position_y")
        if position_y is not None:
            position_y = _finite_number(position_y, "position_y")
            if not math.isfinite(position_y) or not 0.1 <= position_y <= 0.85:
                raise ValueError("Caption position must be between 0.1 and 0.85")
        if position not in {"top", "middle", "bottom"}:
            raise ValueError("Invalid caption position")

        task_service = TaskService(db)
        task = await _require_task_owner(request, task_service, db, task_id)
        fx_job = await _fx_clip_edit(request, task_service, db, task, task_id, [clip_id])
        if fx_job is not None:
            return await _queue_fx_clip_edit(
                fx_job, task, task_id, "captions",
                {
                    "clip_id": clip_id,
                    "caption_text": caption_text,
                    "position": position,
                    "highlight_words": [str(word) for word in highlight_words],
                    "font_size": font_size,
                    "position_y": position_y,
                },
                [clip_id],
            )
        updated_clip = await task_service.update_clip_captions(
            task_id,
            clip_id,
            caption_text,
            position,
            [str(word) for word in highlight_words],
            font_size=font_size,
            position_y=position_y,
        )
        return {"clip": updated_clip}
    except FxClipJobQueueError:
        raise _clip_edit_queue_unavailable() from None
    except YouTubeGeoRestrictedError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "YOUTUBE_GEO_RESTRICTED", "message": str(exc)},
        ) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating captions: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error updating captions: {str(e)}"
        )


@router.post("/{task_id}/clips/{clip_id}/regenerate")
async def regenerate_clip(
    task_id: str, clip_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Regenerate a single clip after editing timing values."""
    try:
        payload = await _read_json_object(request)
        start_offset = _finite_number(payload.get("start_offset", 0), "start_offset")
        end_offset = _finite_number(payload.get("end_offset", 0), "end_offset")

        task_service = TaskService(db)
        task = await _require_task_owner(request, task_service, db, task_id)
        fx_job = await _fx_clip_edit(request, task_service, db, task, task_id, [clip_id])
        if fx_job is not None:
            return await _queue_fx_clip_edit(
                fx_job, task, task_id, "trim",
                {"clip_id": clip_id, "start_offset": start_offset, "end_offset": end_offset}, [clip_id],
            )
        updated_clip = await task_service.trim_clip(
            task_id, clip_id, start_offset, end_offset
        )
        return {"clip": updated_clip, "message": "Clip regenerated successfully"}
    except FxClipJobQueueError:
        raise _clip_edit_queue_unavailable() from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error regenerating clip: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error regenerating clip: {str(e)}"
        )


@router.post("/{task_id}/settings")
async def apply_task_settings(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Update task-level styling settings and optionally apply to all existing clips.

    ``edit_style`` omitted (or null) keeps the stored style. An omitted ``caption_template`` keeps a stored
    animated template (legacy tasks still fall back to "default"). Only turning dynamic edits on is flag-gated.
    Re-rendering clips with dynamic edits, or into them, runs on the video worker: 202 with a pollable job.
    """
    try:
        payload = await _read_json_object(request)
        font_family = _normalize_font_family(payload.get("font_family"))
        font_size = _normalize_font_size(payload.get("font_size"))
        font_color = _normalize_font_color(payload.get("font_color"))
        caption_template = payload.get("caption_template", "default")
        apply_to_existing = bool(payload.get("apply_to_existing", False))
        try:
            requested_style = (
                parse_edit_style(payload["edit_style"]) if payload.get("edit_style") is not None else None
            )
        except EditStyleError as exc:
            raise _invalid_edit_style(exc) from None

        task_service = TaskService(db)
        await _require_task_owner(request, task_service, db, task_id)
        task_record = await task_service.task_repo.get_task_by_id(db, task_id)
        if not task_record:
            raise HTTPException(status_code=404, detail="Task not found")

        stored_template = task_record.get("caption_template")
        if "caption_template" not in payload and is_fx_template(stored_template):
            caption_template = stored_template
        stored_style = read_edit_style(task_record.get("edit_style"))
        if stored_style.look is not None:
            picked = ("caption_template" in payload and caption_template != (stored_template or "default")) or any(
                value is not None and value != task_record.get(name)
                for name, value in (("font_family", font_family), ("font_size", font_size), ("font_color", font_color))
            )
            kept = keep_look(requested_style or stored_style, stored_style, payload.get("edit_style"), captions_picked=picked)
            if requested_style is not None or kept != stored_style:
                requested_style = kept
        fleece = await _fleece_makes_clips(db, request, task_record["user_id"])
        if fleece or requested_style is not None:
            requested_style = _with_engine(requested_style if requested_style is not None else stored_style, fleece)
        target_style = requested_style if requested_style is not None else stored_style
        # Gate only a transition to FX (style off -> on, template legacy -> FX), so
        # the kill switch never blocks turning edits off or a font change.
        turns_fx_on = (target_style.active and not stored_style.active) or (
            is_fx_template(caption_template) and not is_fx_template(stored_template)
        )
        if turns_fx_on and not fleece and not await _dynamic_edits_enabled(db, request, task_record["user_id"]):
            raise _dynamic_edits_not_available()
        # Clips that already carry dynamic edits re-render on the worker too, even
        # into a legacy look. Route unit tests without a database skip the lookup.
        fx_job = None
        if apply_to_existing and (
            fx_active(target_style, caption_template)
            or (db is not None and await task_service.task_repo.has_fx_clips(db, task_id))
        ):
            fx_job = FxClipJobRequest(
                user_id=task_record["user_id"],
                queue=getattr(request.app.state, "queue_adapter", None),
            )
        # Like cleanup below: an omitted flag keeps the task's B-roll setting,
        # so a styling-only update doesn't strip B-roll from every clip.
        include_broll = (
            payload["include_broll"] is True
            if "include_broll" in payload
            else bool(task_record.get("include_broll"))
        )

        # Cleanup fields the request omits keep the task's stored values, so a
        # styling-only update can't silently switch pause/filler cleanup off.
        metadata = await _load_task_source_metadata(task_id, db=db)
        cleanup_settings = updated_cleanup_settings(payload, metadata)
        if font_family is not None and not is_font_accessible(
            font_family, task_record["user_id"]
        ):
            raise HTTPException(
                status_code=400, detail="Selected font is not available"
            )
        task = await task_service.update_task_settings(
            task_id,
            font_family,
            font_size,
            font_color,
            caption_template,
            include_broll,
            apply_to_existing,
            cleanup_settings,
            **({"edit_style": target_style.to_json()} if requested_style is not None else {}),
            **({"fx_job": fx_job} if fx_job is not None else {}),
        )
        if isinstance(task, QueuedClipJob):
            # The job re-renders and then stores the cleanup settings, like the
            # synchronous path does after its regeneration (§13.0).
            return JSONResponse(status_code=202, content=task.body())
        # Settings edits must not write the job ID captured before a lengthy
        # regeneration: a concurrent resume may have reserved a newer attempt.
        metadata.pop("processing_job_id", None)
        await _save_task_source_metadata(
            task_id,
            _merge_task_source_metadata(
                metadata,
                source_url=metadata.get("url") or task_record.get("source_url"),
                source_type=metadata.get("source_type") or task_record.get("source_type"),
                output_format=metadata.get("output_format") or task.get("output_format"),
                add_subtitles=(
                    metadata["add_subtitles"]
                    if isinstance(metadata.get("add_subtitles"), bool)
                    else task.get("add_subtitles")
                ),
                cleanup_settings=cleanup_settings,
            ),
            db=db,
        )
        return {"task": task, "message": "Task settings updated"}
    except YouTubeGeoRestrictedError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "YOUTUBE_GEO_RESTRICTED", "message": str(exc)},
        ) from None
    except FxClipJobInProgress as exc:
        raise HTTPException(status_code=409, detail=exc.detail()) from None
    except FxClipJobQueueError:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "QUEUE_UNAVAILABLE",
                "message": "Your settings were saved, but the clips couldn't be queued for re-rendering. Try again.",
            },
        ) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating task settings: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error updating task settings: {str(e)}"
        )


async def _close_queued_clip_job(job_id: str, state: Dict[str, Any], error: Dict[str, str]) -> bool:
    """Give up on a clip job no worker has started, so that none starts it later. False if a worker has it.

    The user is told to try again, and a retry would otherwise run next to the first job once the queue
    clears (two trims or splits of one clip). Unreachable Redis is False too: the job may still run.
    """
    try:
        if await claim_fx_clip_job(job_id, FX_CLIP_JOB_CLOSED) != FX_CLIP_JOB_CLOSED:
            return False
        await write_fx_clip_job_state(job_id, {**state, "status": "failed", "progress": 0.0, "error": error})
        await release_fx_clip_job_marker(str(state.get("task_id") or ""), job_id)
        return True
    except Exception as exc:  # noqa: BLE001 - not closed, so not reported as failed
        logger.warning("Could not close queued clip job %s: %s", job_id, exc)
        return False


@router.get("/{task_id}/clip-jobs/{job_id}")
async def get_clip_job(
    task_id: str, job_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Status of a clip edit queued on the video worker (202 from settings, captions, trim, split or merge).

    ``{"status": "queued"|"running"|"done"|"failed", "kind", "progress": 0-1, "error"?: {code, message},
    "result"?: the body the synchronous route would have returned}``. Clients poll every 2 s.
    A job queued for 15 minutes is ``WORKER_UNAVAILABLE``; a running job without a heartbeat for 2 minutes, or one
    older than its budget, is ``WORKER_STOPPED`` (``fx_clip_jobs.stale_job_error``).
    """
    task_service = TaskService(db)
    await _require_task_owner(request, task_service, db, task_id)
    if not re.fullmatch(r"[0-9a-f]{32}", job_id or ""):
        raise HTTPException(status_code=404, detail="Clip job not found")
    try:
        state = await read_fx_clip_job_state(job_id)
    except Exception as exc:  # noqa: BLE001 - Redis down is a retryable 503, not a failed job
        logger.warning("Could not read clip job %s: %s", job_id, exc)
        raise HTTPException(status_code=503, detail="Clip job status is unavailable. Try again.") from None
    if not state or state.get("task_id") != task_id:
        raise HTTPException(status_code=404, detail="Clip job not found")

    status = state.get("status") if state.get("status") in FX_CLIP_JOB_STATUSES else "queued"
    try:
        progress = min(1.0, max(0.0, float(state.get("progress") or 0.0)))
    except (TypeError, ValueError):
        progress = 0.0
    body: Dict[str, Any] = {"status": status, "kind": state.get("kind"), "progress": progress}
    try:
        queued_at = float(state.get("queued_at") or 0.0)
    except (TypeError, ValueError):
        queued_at = 0.0
    if status == "queued" and queued_at and time.time() - queued_at > FX_CLIP_JOB_QUEUE_TIMEOUT_SECONDS:
        error = {
            "code": "WORKER_UNAVAILABLE",
            "message": "No worker picked up this edit. Please try again.",
        }
        # Failed only once no worker can run it any more; a job a worker has just taken stays queued here.
        if await _close_queued_clip_job(job_id, state, error):
            body["status"] = "failed"
            body["error"] = error
        return body
    stale = stale_job_error({**state, "status": status})
    if stale and status == "queued" and not await _close_queued_clip_job(job_id, state, stale):
        return body
    if stale:
        # The worker died mid-job (no heartbeat) or the job outlived its budget: nothing will finish it.
        body["status"] = "failed"
        body["error"] = stale
        return body
    if status == "done":
        body["progress"] = 1.0
        if "result" in state:
            body["result"] = state["result"]
    if status == "failed":
        error = state.get("error") if isinstance(state.get("error"), dict) else {}
        body["error"] = {
            "code": str(error.get("code") or "CLIP_JOB_FAILED"),
            "message": str(error.get("message") or "The edit could not be rendered."),
        }
    return body


@router.get("/{task_id}/clips/{clip_id}/export")
@media_work
async def export_clip(
    task_id: str,
    clip_id: str,
    request: Request,
    preset: str = "tiktok",
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Export clip with a social platform preset."""
    try:
        preset_name = preset.lower().strip()
        if preset_name not in EXPORT_PRESETS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid preset. Use one of: {', '.join(EXPORT_PRESETS.keys())}",
            )

        task_service = TaskService(db)
        task = await _require_task_reader(request, task_service, db, task_id)
        clip = await task_service.clip_repo.get_clip_by_id(db, clip_id)
        if not clip or clip.get("task_id") != task_id:
            raise HTTPException(status_code=404, detail="Clip not found")

        from pathlib import Path

        # Release the DB connection before the (potentially multi-minute) ffmpeg
        # re-encode and file streaming below — see get_clip_file for why holding
        # it here turns into "idle in transaction" connection-pool exhaustion.
        await db.close()

        runtime_config = get_config()
        output_path = await run_in_thread(
            export_with_preset,
            await run_in_thread(MediaStorage().local_path, clip["file_path"]),
            Path(runtime_config.temp_dir) / "exports",
            preset_name,
        )

        download_name = f"{Path(clip['filename']).stem}_{preset_name}.mp4"
        capture_clip_export(request, task, surface="preset", format=preset_name)
        return FileResponse(
            path=str(output_path), media_type="video/mp4", filename=download_name,
            background=BackgroundTask(output_path.unlink, missing_ok=True),
        )
    except HTTPException:
        raise
    except PoolTimeout:
        raise pool_busy(request) from None
    except Exception as e:
        logger.error(f"Error exporting clip: {e}")
        raise HTTPException(status_code=500, detail=f"Error exporting clip: {str(e)}")


@router.post("/{task_id}/cancel")
async def cancel_task(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Cancel an active queued or processing task."""
    try:
        task_service = TaskService(db)
        task = await _require_task_owner(request, task_service, db, task_id)

        if task.get("status") in ["completed", "error", "cancelled"]:
            return {"message": f"Task already in terminal state: {task.get('status')}"}

        runtime_config = get_config()
        redis_client = redis.Redis(
            host=runtime_config.redis_host,
            port=runtime_config.redis_port,
            password=runtime_config.redis_password,
            decode_responses=True,
        )
        try:
            await redis_client.setex(f"task_cancel:{task_id}", 3600, "1")
        finally:
            await redis_client.aclose()

        await task_service.task_repo.update_task_status(
            db,
            task_id,
            "cancelled",
            progress=0,
            progress_message="Cancelled by user",
            expected_statuses=["queued", "processing"],
        )

        return {"message": "Task cancellation requested"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error cancelling task: {e}")
        raise HTTPException(status_code=500, detail=f"Error cancelling task: {str(e)}")


@router.get("/metrics/performance")
async def get_performance_metrics(
    request: Request, db: AsyncSession = Depends(get_db)
):
    """Get aggregate processing performance metrics by mode."""
    try:
        await require_admin_user(request, db, get_config())
        task_service = TaskService(db)
        return await task_service.get_performance_metrics()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error loading performance metrics: {e}")
        raise HTTPException(status_code=500, detail=f"Error loading metrics: {str(e)}")


@router.post("/{task_id}/resume")
async def resume_task(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Retry a cancelled or errored task while preserving completed clips."""
    return await _run_task_again(task_id, request, db)


@router.post("/{task_id}/unlock")
async def unlock_preview_task(
    task_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """Render the rest of a free preview's clips in place, now that the account has a plan.

    Charges the video's minutes like a new project. The transcript and analysis are reused, so
    the clips are the moments the preview listed. On a 1080p plan the preview's own clip is made
    again at full quality.
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    if isinstance(body, dict) and body.get("when_paid") is True:
        # Asked before checkout: remembered, and the worker unlocks it as soon as the plan is
        # active, even if this tab is closed by then (onboarding/preview.py).
        task_service = TaskService(db)
        task = await _require_task_owner(request, task_service, db, task_id)
        summary = await BillingService(db).get_usage_summary(task["user_id"])
        if not grants_paid_access(summary.get("plan"), summary.get("subscription_status"), summary.get("subscription_provider")):
            if not is_locked_preview(task):
                return {"message": "Already unlocked", "job_id": None}
            await task_service.task_repo.save_preview(
                db, task_id, {**(preview_state(task) or {}), "unlock_requested_at": datetime.now(timezone.utc).isoformat()}
            )
            return {"message": "Unlocks when the plan is active", "job_id": None, "pending": True}
    return await _run_task_again(task_id, request, db, unlock=True)


async def unlock_requested_preview(db: AsyncSession, task_id: str) -> Optional[str]:
    """The worker's half of "unlock when paid": unlock now if the owner has a plan. Returns the job
    id, or None when it isn't time yet (no plan) or there's nothing to do."""
    try:
        result = await _run_task_again(task_id, None, db, unlock=True)
    except HTTPException as exc:
        if exc.status_code == 402:
            return None
        raise
    return (result or {}).get("job_id")


async def _unlock_preview_state(db: AsyncSession, task_service: TaskService, task: dict, task_id: str) -> None:
    summary = await BillingService(db).get_usage_summary(task["user_id"])
    _quality, short_side = reduced_media_limits(summary)
    if short_side is None:
        # Full HD: the 720p preview clip is rendered again with the rest.
        await task_service.clip_repo.delete_clips_by_task(db, task_id)
        await task_service.checkpoint_repo.forget_completed_positions(db, task_id)
    else:
        await task_service.checkpoint_repo.seed_preview_output(db, task_id)
    await task_service.task_repo.save_preview(
        db, task_id, {**(preview_state(task) or {}), "unlocked_at": datetime.now(timezone.utc).isoformat()}
    )


async def _run_task_again(task_id: str, request: Optional[Request], db: AsyncSession, *, unlock: bool = False):
    """Resume a task, or unlock a free preview. ``request`` is None when the worker unlocks a
    preview whose owner asked for it before checkout (the owner was checked then)."""
    try:
        task_service = TaskService(db)
        if request is not None:
            task = await _require_task_owner(request, task_service, db, task_id)

        async with task_run_guard(db, task_id):
            task = await task_service.task_repo.get_task_by_id(db, task_id)
            if not unlock and is_locked_preview(task):
                # Retrying a locked preview after subscribing is an unlock: charged once, and every
                # clip is made, not the preview's one again.
                unlock = True
            if unlock and not is_locked_preview(task):
                if is_preview(task):
                    return {"message": "Already unlocked", "job_id": None}
                raise HTTPException(status_code=400, detail="Only a free preview can be unlocked")
            if task.get("status") == "queued":
                return {"message": "Task already queued"}
            if unlock and task.get("status") == "processing":
                raise HTTPException(
                    status_code=409,
                    detail={"code": "PREVIEW_IN_PROGRESS", "message": "The preview is still being made. Unlock it when it's ready."},
                )
            if task.get("status") not in (["completed", "cancelled", "error"] if unlock else ["cancelled", "error"]):
                raise HTTPException(
                    status_code=400,
                    detail="Only cancelled/error/queued tasks can be retried",
                )
            # The rollout gate holds for resumes too: switching it off (or
            # leaving the allowlist) stops a workflow task from running again.
            spec = workflow_spec_from_task(task, "auto")  # the length never decides the gate
            if not spec.legacy and not await workflow_allowed_for(
                db, task["user_id"], spec.workflow, platform=client_platform(request) if request is not None else "web"
            ):
                error = workflow_not_available()
                raise HTTPException(status_code=error.status, detail=error.to_detail())

            source_url = task.get("source_url")
            source_type = task.get("source_type")
            output_format = "vertical"
            add_subtitles = True

            metadata = await _load_task_source_metadata(task_id, db=db)
            if not source_url:
                source_url = metadata.get("url")
            if not source_type:
                source_type = metadata.get("source_type")
            of = metadata.get("output_format", output_format)
            if of in VALID_OUTPUT_FORMATS:
                output_format = of
            asub = metadata.get("add_subtitles", add_subtitles)
            if isinstance(asub, bool):
                add_subtitles = asub
            cleanup_settings = normalize_clip_cleanup_settings(
                metadata.get("cut_long_pauses"),
                metadata.get("pause_threshold_ms"),
                metadata.get("remove_filler_words"),
                metadata.get("filtered_words"),
            )

            if not source_url or not source_type:
                raise HTTPException(status_code=400, detail="Task source URL is missing")

            task_team_id = task.get("team_id")
            async with generation_allowance_guard(
                db,
                task["user_id"],
                enabled=get_config().monetization_enabled,
                **({"team_id": task_team_id} if task_team_id else {}),
            ):
                if task_team_id:
                    await BillingService(db).assert_can_resume_task(
                        task["user_id"], task_id, team_id=task_team_id
                    )
                else:
                    await BillingService(db).assert_can_resume_task(
                        task["user_id"], task_id
                    )
                if unlock:
                    await _unlock_preview_state(db, task_service, task, task_id)

                try:
                    runtime_config = get_config()
                    redis_client = redis.Redis(
                        host=runtime_config.redis_host,
                        port=runtime_config.redis_port,
                        password=runtime_config.redis_password,
                        decode_responses=True,
                    )
                    try:
                        await redis_client.delete(f"task_cancel:{task_id}")
                    finally:
                        await redis_client.aclose()

                    await task_service.task_repo.update_task_status(
                        db,
                        task_id,
                        "queued",
                        progress=0,
                        progress_message="Unlocking every clip" if unlock else "Re-queued by user",
                    )

                    processing_mode = (
                        task.get("processing_mode") or runtime_config.default_processing_mode
                    )

                    processing_job_id = f"{task_id}:{secrets.token_hex(16)}"
                    metadata["processing_job_id"] = processing_job_id
                    await _save_task_source_metadata(task_id, metadata, db=db)
                    job_id = await JobQueue.enqueue_processing_job(
                        "process_video_task",
                        processing_mode,
                        task_id,
                        source_url,
                        source_type,
                        task["user_id"],
                        task.get("font_family"),
                        task.get("font_size"),
                        task.get("font_color"),
                        task.get("caption_template") or "default",
                        processing_mode,
                        output_format,
                        add_subtitles,
                        cleanup_settings,
                        normalize_clip_length(metadata.get("clip_length")),
                        _job_id=processing_job_id,
                    )
                except Exception:
                    if unlock:
                        # Still locked, so Unlock (or the cron) can try again. The minutes stay charged
                        # to this task and are reused then, never charged twice.
                        await task_service.task_repo.save_preview(db, task_id, preview_state(task) or {})
                    await task_service.task_repo.update_task_status(
                        db, task_id, task["status"],
                        progress_message="Could not queue generation. Please try again.",
                        expected_statuses=["queued", task["status"]],
                    )
                    raise

                return {"message": "Unlocking every clip" if unlock else "Generation retry queued", "job_id": job_id}
    except GenerationAllowanceBusy as e:
        raise HTTPException(status_code=409, detail=str(e), headers={"Retry-After": "1"})
    except BillingLimitExceeded as e:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "SUBSCRIPTION_REQUIRED",
                "message": e.summary.get("reason") or "Plan usage limit reached",
                "billing": jsonable_encoder(e.summary),
            },
        )
    except TaskRunBusy as e:
        raise HTTPException(status_code=409, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrying generation: {e}")
        raise HTTPException(status_code=500, detail=f"Error retrying generation: {str(e)}")


@router.get("/dead-letter/list")
async def list_dead_letter_tasks(request: Request, db: AsyncSession = Depends(get_db)):
    """List tasks that exhausted retries and landed in dead-letter store."""
    runtime_config = get_config()
    await require_admin_user(request, db, runtime_config)
    redis_client = redis.Redis(
        host=runtime_config.redis_host,
        port=runtime_config.redis_port,
        password=runtime_config.redis_password,
        decode_responses=True,
    )
    try:
        ids_result = redis_client.smembers("tasks:dead_letter")
        ids = await ids_result if inspect.isawaitable(ids_result) else ids_result
        items = []
        safe_ids = list(ids or [])
        for task_id in sorted(safe_ids):
            payload = await redis_client.get(f"dead_letter:{task_id}")
            if payload:
                try:
                    items.append(json.loads(payload))
                except json.JSONDecodeError:
                    items.append({"task_id": task_id, "raw": payload})

        return {"total": len(items), "tasks": items}
    finally:
        await redis_client.aclose()

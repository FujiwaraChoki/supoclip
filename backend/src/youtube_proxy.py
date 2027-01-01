"""yt-dlp downloads through a configurable residential proxy.

Section downloads stay on yt-dlp's native HTTP client. ``--download-sections``
hands the media URL to ffmpeg, and ffmpeg does not route SOCKS proxies and
mishandles authenticated HTTP proxies, so the media would leave from the
server IP instead of the proxy.
"""

from __future__ import annotations

import logging
import math
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from collections.abc import Iterable
from typing import Any, Callable, Optional
from urllib.parse import urljoin, urlsplit

from .config import get_config
from .download_progress import DownloadRecovery, report_download_recovery
from .media.source_limits import contain_raw_aac
from .youtube_proxy_trial import (
    exception_chain as _exception_chain,
    is_proxy_account_error,
    recent_country_successes,
    record_country_success,
    trial_config,
    trial_log,
    trial_retry,
)

logger = logging.getLogger(__name__)

YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY = "yt_dlp_proxy"
_ATTEMPT_LOG_KEYS = (
    "youtube_provider",
    "youtube_video_id",
    "youtube_download_kind",
    "youtube_outcome",
    "youtube_bytes",
    "task_id",
)


class YouTubeDownloadError(RuntimeError):
    """A YouTube download attempt failed."""


class YouTubeGeoRestrictedError(YouTubeDownloadError):
    """The source has region restrictions and download recovery did not succeed."""

    def __init__(self):
        super().__init__(
            "This YouTube video has regional restrictions, and we could not download it. "
            "Upload the video file or choose a different source."
        )


class YouTubeAgeRestrictedError(YouTubeDownloadError):
    """YouTube only plays the source to signed-in adults, which no provider can do."""

    def __init__(self):
        super().__init__(
            "This YouTube video is age-restricted, and we can't download it. "
            "Download the video yourself and upload the file instead."
        )


def is_geo_restricted_error(exc: BaseException) -> bool:
    from yt_dlp.utils import GeoRestrictedError

    for error in _exception_chain(exc):
        if isinstance(error, (GeoRestrictedError, YouTubeGeoRestrictedError)):
            return True
        message = str(error).lower()
        if any(marker in message for marker in (
            "not made this video available in your country",
            "not available in your country",
            "not available from your location",
            "this youtube video has regional restrictions",
        )):
            return True
    return False


def is_age_restricted_error(exc: BaseException) -> bool:
    for error in _exception_chain(exc):
        if isinstance(error, YouTubeAgeRestrictedError):
            return True
        message = str(error).lower()
        if "confirm your age" in message or "age-restricted" in message:
            return True
    return False


def _allowed_geo_countries(exc: BaseException) -> list[str]:
    """Use structured extractor evidence, never guess from a generic 403."""
    from yt_dlp.utils import GeoRestrictedError, ISO3166Utils

    countries = set()
    for error in _exception_chain(exc):
        if not isinstance(error, GeoRestrictedError):
            continue
        values = error.countries
        if not isinstance(values, (list, tuple, set)):
            continue
        for value in values:
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z]{2}", value):
                if ISO3166Utils.short2full(value.upper()):
                    countries.add(value.lower())
    # Prefer widely available proxy exits when the source explicitly permits them.
    preferred = [country for country in ("us", "ca", "gb") if country in countries]
    return preferred + sorted(countries.difference(preferred))


class DownloadBudgetExceeded(YouTubeDownloadError):
    """The per-job byte limit was crossed."""


class PartialDownloadUnavailable(YouTubeDownloadError):
    """The formats cannot be sliced without an ffmpeg network fetch."""


class DownloadDeadlineExceeded(YouTubeDownloadError):
    """One proxy attempt expired; independent providers may still be tried."""


class AudioDownloadForbidden(YouTubeDownloadError):
    """Direct audio was forbidden and the HLS audio retry did not produce a file."""


_SECTION_IDLE_SECONDS = 60


@dataclass
class _SectionTransferClock:
    # Socket options are copied for each audio/video format. Both clients and
    # yt-dlp's progress hook must observe the same deadline.
    deadline: float
    hard_deadline: float

    def on_new_bytes(self) -> None:
        self.deadline = min(self.hard_deadline, time.monotonic() + _SECTION_IDLE_SECONDS)


def _check_deadline(options: dict) -> float:
    section_clock = options.get("_youtube_section_clock")
    deadline = section_clock.deadline if section_clock else options.get("_youtube_deadline")
    remaining = deadline - time.monotonic() if deadline is not None else 20.0
    if remaining <= 0:
        raise DownloadDeadlineExceeded("Residential proxy download attempt timed out")
    return remaining


@contextmanager
def _proxy_client(options: dict):
    import yt_dlp
    from yt_dlp.networking import Request

    _check_deadline(options)
    with yt_dlp.YoutubeDL(options) as client:
        if "_youtube_deadline" in options:
            original_open = client.urlopen

            def bounded_open(request):
                remaining = _check_deadline(options)
                if isinstance(request, str):
                    request = Request(request)
                # Bound each socket operation by the remaining attempt time.
                request.extensions["timeout"] = min(20.0, remaining)
                return original_open(request)

            client.urlopen = bounded_open
        yield client
        _check_deadline(options)


_DEFAULT_PROXY_CLIENT = _proxy_client
_VIDEO_INFO_CACHE_LOCK = threading.Lock()
_VIDEO_INFO_CACHE: "OrderedDict[tuple[str, str], tuple[float, dict]]" = OrderedDict()
_VIDEO_INFO_CACHE_TTL_SECONDS = 900.0
_VIDEO_INFO_CACHE_MAX = 128


def _video_info_cache_eligible(options: dict[str, Any]) -> bool:
    if _proxy_client is not _DEFAULT_PROXY_CLIENT:
        return False
    try:
        import unittest.mock
        import yt_dlp

        if isinstance(yt_dlp.YoutubeDL, unittest.mock.NonCallableMock):
            return False
        if not isinstance(yt_dlp.YoutubeDL, type):
            return False
        if yt_dlp.YoutubeDL.__module__ != "yt_dlp.YoutubeDL":
            return False
    except Exception:
        return False
    return True


def _invalidate_video_info_cache(url: str, proxy: str = "") -> None:
    with _VIDEO_INFO_CACHE_LOCK:
        _VIDEO_INFO_CACHE.pop((url, proxy), None)


class ByteBudget:
    """Shared byte counter for one job (audio, sections, and fallbacks)."""

    def __init__(self, limit: int, *, job: Optional["ByteBudget"] = None):
        self._job = job
        self.limit = max(0, int(limit))
        self.total = 0
        self._lock = job._lock if job else threading.Lock()
        self.format_lock = job.format_lock if job else threading.Lock()
        # Recovery belongs to this job, never to the process-wide configuration.
        self._proxy_routes: dict[tuple[Optional[str], str], tuple[str, str]] = (
            job._proxy_routes if job else {}
        )

    def transfer(self) -> "ByteBudget":
        """Isolate progress deltas for one downloader while enforcing the job limit."""
        return ByteBudget(self.limit, job=self._job or self)

    def add(self, nbytes: int) -> None:
        if nbytes <= 0:
            return
        with self._lock:
            self.total += int(nbytes)
            if self._job is not None:
                self._job.total += int(nbytes)
            total = (self._job or self).total
            if self.limit and total > self.limit:
                raise DownloadBudgetExceeded(
                    f"YouTube download exceeded the {self.limit} byte job limit "
                    f"({total} bytes)"
                )

    def snapshot(self) -> int:
        with self._lock:
            return self.total

    def proxy_route(self, task_id: Optional[str], video_id: str) -> Optional[tuple[str, str]]:
        with self._lock:
            return self._proxy_routes.get((task_id, video_id))

    def remember_proxy_route(self, task_id: Optional[str], video_id: str,
                             country: str, session: str) -> None:
        with self._lock:
            self._proxy_routes[(task_id, video_id)] = (country, session)

    def rotate_proxy_session(self, task_id: Optional[str], video_id: str,
                             country: str, session: str, previous: str) -> str:
        with self._lock:
            route = self._proxy_routes.get((task_id, video_id))
            if route and route[0] != country:
                # A regional probe must not borrow a session from a different
                # country. Publish the new route only once metadata succeeds.
                return session
            if route and route[1] != previous:
                return route[1]
            self._proxy_routes[(task_id, video_id)] = (country, session)
            return session


def proxy_configured(config=None) -> bool:
    runtime = trial_config(config or get_config())
    return bool((getattr(runtime, "youtube_proxy_url", "") or "").strip())


def capped_height(value: int | None = None, config=None) -> int:
    """Never request above 1080p. Lower env values are honored."""
    runtime = trial_config(config or get_config())
    raw = runtime.youtube_max_height if value is None else value
    try:
        height = int(raw)
    except (TypeError, ValueError):
        height = 1080
    return max(144, min(height, 1080))


def video_format_selector(height: int | None = None) -> str:
    limit = capped_height(height)
    return f"bv*[height<={limit}]+ba/b[height<={limit}]"


def audio_format_selector() -> str:
    # Format 140 is the common 128kbps m4a track. Modest bitrate keeps the
    # full-duration audio pass near ~0.06 GB per source hour.
    return "ba[ext=m4a][abr<=160]/140/ba[ext=m4a]/ba"


def sticky_session_id(task_id: Optional[str], video_id: Optional[str] = None) -> str:
    """URL-safe sticky id so one job keeps a single proxy exit IP."""
    seed = (task_id or "").strip() or (video_id or "").strip()
    cleaned = re.sub(r"[^A-Za-z0-9]", "", seed)
    if len(cleaned) >= 8:
        return cleaned[:24]
    # Stable for a given seed, and not empty when both inputs are missing.
    digest_source = seed or "job"
    import hashlib

    return hashlib.sha256(digest_source.encode()).hexdigest()[:16]


def normalize_country(value: Optional[str]) -> str:
    text = (value or "").strip().lower()
    if not text:
        return ""
    if not re.fullmatch(r"[a-z]{2}", text):
        logger.warning("Ignoring invalid YOUTUBE_PROXY_COUNTRY value")
        return ""
    return text


def render_proxy_url(template: str, session_id: str, country: str = "") -> str:
    """Substitute ``{session}`` and ``{country}`` in a proxy URL template.

    Example: ``http://user-session-{session}:pass@host:port``
    """
    raw = (template or "").strip()
    if not raw:
        raise YouTubeDownloadError("YOUTUBE_PROXY_URL is empty")
    if not session_id or not re.fullmatch(r"[A-Za-z0-9]{8,24}", session_id):
        raise YouTubeDownloadError("Proxy session id is not URL-safe")
    rendered = raw.replace("{session}", session_id).replace("{country}", country or "")
    if "{session}" in rendered or "{country}" in rendered:
        raise YouTubeDownloadError("Proxy URL template still contains a placeholder")
    return rendered


def redact_secrets(text: str) -> str:
    """Strip userinfo so proxy passwords never land in logs."""
    return re.sub(r"//[^/\s:@]+:[^/\s@]+@", "//***:***@", text or "")


_URL_IN_LOG = re.compile(r"https?://\S+")


def public_download_error(exc: BaseException | str) -> str:
    """Error text safe for logs: no proxy userinfo and no signed media URLs."""
    text = exc if isinstance(exc, str) else str(exc)
    text = _URL_IN_LOG.sub("[url]", redact_secrets(text))
    return text[:500]


def is_forbidden_media_error(exc: BaseException) -> bool:
    """True for HTTP 403 and yt-dlp's ``unable to download video data`` failures.

    Budget and deadline errors are not retried as forbidden media. A capped
    job must not start another, larger download.
    """
    if isinstance(exc, (DownloadBudgetExceeded, DownloadDeadlineExceeded, AudioDownloadForbidden)):
        return False
    text = str(exc).lower()
    if (
        "http error 403" in text
        or "403: forbidden" in text
        or "unable to download video data" in text
    ):
        return True
    cause = exc.__cause__
    if isinstance(cause, BaseException) and cause is not exc:
        return is_forbidden_media_error(cause)
    return False


@trial_log
def log_youtube_attempt(
    *,
    provider: str,
    video_id: str,
    kind: str,
    outcome: str,
    nbytes: int,
    task_id: Optional[str] = None,
    error: Optional[str] = None,
    fallback: Optional[str] = None,
    exc: Optional[BaseException] = None,
) -> None:
    """One structured line per attempt so Axiom can sum bytes and cost.

    ``fallback`` is set only when that retry produced the file (``hls_audio``
    or ``section``). Failure lines stay free of proxy credentials and media URLs.
    ``exc`` adds its type, and the stack of an unexpected (non-download) error.
    """
    message = (
        "youtube_download provider=%s video_id=%s kind=%s outcome=%s bytes=%s task_id=%s"
    )
    extra = {
        "youtube_provider": provider,
        "youtube_video_id": video_id,
        "youtube_download_kind": kind,
        "youtube_outcome": outcome,
        "youtube_bytes": int(nbytes),
        "task_id": task_id or "",
    }
    args: list[Any] = [provider, video_id, kind, outcome, int(nbytes), task_id or "-"]
    if fallback:
        extra["youtube_fallback"] = fallback
        message += " fallback=%s"
        args.append(fallback)
    if exc is not None:
        extra["youtube_error_type"] = type(exc).__name__
        message += " error_type=%s"
        args.append(type(exc).__name__)
    if error:
        message += " error=%s"
        args.append(public_download_error(error))
        logger.warning(message, *args, extra=extra)
        if exc is not None and not _is_download_error(exc):
            logger.warning(
                "youtube_download_traceback video_id=%s kind=%s task_id=%s error_type=%s\n%s",
                video_id, kind, task_id or "-", type(exc).__name__, _stack_text(exc),
                extra=extra,
            )
        return
    logger.info(message, *args, extra=extra)


def _is_download_error(exc: BaseException) -> bool:
    """yt-dlp and SupoClip download failures; anything else is a code-path bug."""
    if isinstance(exc, YouTubeDownloadError):
        return True
    try:
        from yt_dlp.utils import DownloadError
    except Exception:
        return False
    return isinstance(exc, DownloadError)


def _stack_text(exc: BaseException) -> str:
    """Code frames only (file, line, function, source); never the error's values."""
    return "".join(traceback.format_tb(exc.__traceback__, limit=-20)).rstrip()


def base_proxy_params(task_id: Optional[str] = None, video_id: Optional[str] = None, config=None,
                      *, session_id: Optional[str] = None,
                      country: Optional[str] = None, allow_direct: bool = False) -> dict[str, Any]:
    """yt-dlp params that send metadata and media through the proxy.

    Player clients are left at yt-dlp defaults. PO tokens are requested only
    when a bgutil HTTP provider URL is configured. ``allow_direct`` leaves the
    proxy out when none is configured (a part of a live stream on a self-hosted
    server); otherwise an empty ``YOUTUBE_PROXY_URL`` is an error as before.
    """
    runtime = trial_config(config or get_config())
    session = session_id or sticky_session_id(task_id, video_id)
    country = normalize_country(
        getattr(runtime, "youtube_proxy_country", "") if country is None else country
    )
    params: dict[str, Any] = {
        # yt-dlp treats 0.0.0.0 as "force IPv4" (the -4 flag).
        "source_address": "0.0.0.0",
        "socket_timeout": 30,
        "retries": 1,
        "fragment_retries": 1,
        "concurrent_fragment_downloads": 4,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": False,
        "overwrites": True,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    if (getattr(runtime, "youtube_proxy_url", "") or "").strip() or not allow_direct:
        params["proxy"] = render_proxy_url(runtime.youtube_proxy_url, session, country)
    pot_url = (getattr(runtime, "youtube_pot_provider_url", "") or "").strip()
    if pot_url:
        params["extractor_args"] = {
            "youtubepot-bgutilhttp": {"base_url": [pot_url]},
        }
    if shutil.which("deno"):
        # yt-dlp needs a JS runtime for YouTube's player challenge. Prefer the
        # deno binary installed in the image; do not pin a player client.
        params["js_runtimes"] = {"deno": {}}
    return params


_DEFAULT_BASE_PROXY_PARAMS = base_proxy_params


def _progress_hook(budget: ByteBudget, seen: dict[str, int]) -> Callable[[dict], bool]:
    def hook(status: dict) -> bool:
        if status.get("status") not in {"downloading", "finished"}:
            return False
        filename = str(status.get("filename") or status.get("tmpfilename") or "")
        downloaded = status.get("downloaded_bytes")
        if downloaded is None and status["status"] == "finished":
            downloaded = status.get("total_bytes")
        downloaded = int(downloaded or 0)
        previous = seen.get(filename, 0)
        if downloaded > previous:
            seen[filename] = downloaded
            budget.add(downloaded - previous)
            return True
        return False

    return hook


def download_options(
    task_id: Optional[str],
    video_id: str,
    budget: ByteBudget,
    *,
    seen: Optional[dict[str, int]] = None,
    session_id: Optional[str] = None,
    country: Optional[str] = None,
    allow_direct: bool = False,
) -> dict[str, Any]:
    """Options for a native yt-dlp download. Never sets ``download_ranges``."""
    options = base_proxy_params(
        task_id, video_id, session_id=session_id, country=country, allow_direct=allow_direct,
    )
    options["_youtube_deadline"] = time.monotonic() + max(
        30, getattr(get_config(), "youtube_proxy_timeout_seconds", 300)
    )
    observed = seen if seen is not None else {}
    count_bytes = _progress_hook(budget, observed)
    options["_youtube_count_bytes"] = count_bytes
    options["_youtube_seen_bytes"] = observed

    def bounded_progress(status):
        received = count_bytes(status)
        _check_deadline(options)
        section_clock = options.get("_youtube_section_clock")
        if received and section_clock:
            section_clock.on_new_bytes()

    options["progress_hooks"] = [bounded_progress]
    # Guard: section cuts must not be delegated to ffmpeg's protocol handler.
    options.pop("download_ranges", None)
    return options


def is_bot_check_error(exc: BaseException) -> bool:
    """True when YouTube flags the current residential exit IP with a bot check."""
    for error in _exception_chain(exc):
        if isinstance(error, (DownloadBudgetExceeded, PartialDownloadUnavailable)):
            return False
        message = str(error).lower()
        if "sign in to confirm" in message and "not a bot" in message:
            return True
    return False


def is_transient_proxy_error(exc: BaseException) -> bool:
    """Only transport failures merit a new residential session, never bad media."""
    if is_proxy_account_error(exc):
        return False
    transient = False
    for error in _exception_chain(exc):
        if isinstance(error, (DownloadBudgetExceeded, PartialDownloadUnavailable)):
            return False
        if isinstance(error, (DownloadDeadlineExceeded, TimeoutError, ConnectionError)):
            transient = True
        message = str(error).lower()
        if any(marker in message for marker in (
            "unable to connect to proxy", "tunnel connection failed", "no_host_connection",
            "no_ray", "timed out", "connection reset", "connection aborted",
            "remote end closed", "http error 502", "http error 503", "http error 504",
        )):
            transient = True
        # yt-dlp's IncompleteRead is often wrapped in a DownloadError. A peer
        # closing a response early is recoverable just like a connection reset.
        if re.search(r"\b\d+ bytes read, \d+ more expected\b", message):
            transient = True
    return transient


_MAX_REGION_RETRIES = 3


@dataclass
class _RegionRetries:
    """Country evidence for one operation, shared with its backup provider."""

    allowed: list[str] = field(default_factory=list)
    attempted: set[str] = field(default_factory=set)

    def ranked(self) -> list[str]:
        # A successful country is useful only when this video permits it.
        successes = recent_country_successes()
        return sorted(self.allowed, key=lambda code: (code in self.attempted, -successes[code]))

    def restricted(self, exc: BaseException) -> bool:
        if is_geo_restricted_error(exc):
            self.allowed = _allowed_geo_countries(exc) or self.allowed
            return True
        # Some extractors give a less specific response on the regional retry.
        # This alone cannot establish a restriction or supply a country list.
        return bool(self.allowed) and any(
            str(error).strip().lower().rstrip(".").endswith("this video is not available")
            for error in _exception_chain(exc)
        )


def _with_proxy_retry(operation: Callable, *, task_id: Optional[str], video_id: str,
                      budget: ByteBudget, cleanup: Callable[[], None],
                      deadline: Optional[float] = None, allow_direct: bool = False,
                      metadata_only: bool = False):
    return _retry_provider(
        operation, task_id=task_id, video_id=video_id, budget=budget,
        cleanup=cleanup, deadline=deadline, allow_direct=allow_direct,
        regions=_RegionRetries(), metadata_only=metadata_only,
    )


@trial_retry
def _retry_provider(operation: Callable, *, task_id: Optional[str], video_id: str,
                    budget: ByteBudget, cleanup: Callable[[], None],
                    deadline: Optional[float], allow_direct: bool,
                    regions: _RegionRetries, metadata_only: bool):
    """Re-extract metadata and all fragments on the same session for each attempt."""
    runtime = trial_config(get_config())
    initial_seconds = max(30, getattr(runtime, "youtube_proxy_timeout_seconds", 300))
    overall_deadline = time.monotonic() + initial_seconds + 60
    if deadline is not None:
        overall_deadline = min(overall_deadline, deadline)
    route = budget.proxy_route(task_id, video_id)
    country = route[0] if route else normalize_country(getattr(runtime, "youtube_proxy_country", ""))
    session = route[1] if route else sticky_session_id(task_id, video_id)
    can_target = "{country}" in (runtime.youtube_proxy_url or "")
    # The secondary provider gets one permitted exit after regional recovery
    # on the primary. Prefer an untried country, or a new provider in the only
    # available country when all permitted countries have been tried.
    backup_region = bool(can_target and regions.allowed)
    if backup_region:
        country = regions.ranked()[0]
        session = secrets.token_hex(12)
    region_retries = 0
    ranking = None
    bot_retry = False
    transport_retry = False
    retry_deadline = None
    # Initial attempt, country changes, one bot rotation and one transport retry.
    for attempt in range(1 + _MAX_REGION_RETRIES + 2):
        regions.attempted.add(country)
        options = download_options(
            task_id, video_id, budget,
            session_id=session, country=country, allow_direct=allow_direct,
        )
        options["_youtube_deadline"] = min(
            overall_deadline, retry_deadline if attempt else time.monotonic() + initial_seconds
        )
        options["_youtube_overall_deadline"] = overall_deadline
        options["_youtube_metadata_ready"] = lambda country=country, session=session: (
            budget.remember_proxy_route(task_id, video_id, country, session)
        )
        try:
            _check_deadline(options)
            result = operation(options)
            budget.remember_proxy_route(task_id, video_id, country, session)
            if not metadata_only and (backup_region or region_retries):
                record_country_success(country)
            return result
        except Exception as exc:
            cleanup()
            if isinstance(exc, DownloadBudgetExceeded):
                raise
            previous_allowed = regions.allowed
            is_geo = regions.restricted(exc)
            now = time.monotonic()
            next_country = None
            if (
                is_geo and regions.allowed and can_target and not backup_region
                and region_retries < _MAX_REGION_RETRIES and now < overall_deadline
            ):
                if ranking is None or previous_allowed != regions.allowed:
                    ranking = regions.ranked()
                next_country = next((code for code in ranking if code not in regions.attempted), None)
            can_rotate_bot = (
                not is_geo and not bot_retry and is_bot_check_error(exc)
                and "{session}" in (runtime.youtube_proxy_url or "")
            )
            if next_country:
                country = next_country
                region_retries += 1
                # Region errors normally happen before transfer. Preserve the
                # unused initial allowance for downloading from the working exit.
                retry_deadline = overall_deadline
                logger.info(
                    "youtube_proxy_region_retry country=%s video_id=%s task_id=%s",
                    country, video_id, task_id or "-",
                )
            elif now < overall_deadline and can_rotate_bot:
                bot_retry = True
                # Bot-check errors happen during metadata extraction on a flagged
                # residential exit IP; rotate session and preserve download time.
                retry_deadline = overall_deadline
                session = budget.rotate_proxy_session(
                    task_id, video_id, country, secrets.token_hex(12), session
                )
                report_download_recovery(DownloadRecovery.CONNECTION)
                logger.info(
                    "youtube_proxy_retry attempt=%s video_id=%s task_id=%s error=%s",
                    attempt + 2, video_id, task_id or "-", public_download_error(exc),
                )
                continue
            elif now < overall_deadline and not is_geo and not transport_retry and is_transient_proxy_error(exc):
                transport_retry = True
                retry_deadline = min(overall_deadline, now + 60)
            else:
                if is_geo:
                    raise YouTubeGeoRestrictedError() from exc
                raise
            session = secrets.token_hex(12)
            report_download_recovery(DownloadRecovery.CONNECTION)
            logger.info(
                "youtube_proxy_retry attempt=%s video_id=%s task_id=%s error=%s",
                attempt + 2, video_id, task_id or "-", public_download_error(exc),
            )


def _is_video_format(fmt: dict) -> bool:
    return fmt.get("vcodec") not in (None, "none") and (fmt.get("height") or 0) > 0


def _is_audio_only(fmt: dict) -> bool:
    # YouTube HLS audio renditions can omit CODECS in their master playlist.
    # yt-dlp still explicitly marks them video-free; do not discard them.
    audio = fmt.get("acodec") not in (None, "none") or (
        fmt.get("vcodec") == "none" and fmt.get("acodec") is None
        and "m3u8" in (fmt.get("protocol") or "")
    )
    return audio and fmt.get("vcodec") in (None, "none")


def _fragmented(fmt: dict) -> bool:
    protocol = fmt.get("protocol") or ""
    return bool(fmt.get("fragments") or "dash" in protocol or "m3u8" in protocol)


def _has_media_timing(fmt: dict) -> bool:
    """True when fragments carry a duration or a start time.

    Byte-range chunk lists have neither, so they cannot be sliced by time
    without handing the URL to ffmpeg.
    """
    fragments = fmt.get("fragments")
    if not fragments or callable(fragments):
        return False
    try:
        sample = fragments[:8] if isinstance(fragments, list) else list(islice(fragments, 8))
    except TypeError:
        return False
    return any(
        isinstance(frag, dict)
        and (frag.get("duration") is not None or frag.get("start_time") is not None)
        for frag in sample
    )


def pick_video_format(formats: list[dict], height: int | None = None) -> Optional[dict]:
    limit = capped_height(height)
    candidates = [fmt for fmt in formats if _is_video_format(fmt) and (fmt.get("height") or 0) <= limit]
    if not candidates:
        return None

    def score(fmt: dict) -> tuple:
        mp4 = 1 if fmt.get("ext") in {"mp4", "m4v"} else 0
        return (
            int(_has_media_timing(fmt)),
            int(_fragmented(fmt)),
            mp4,
            fmt.get("height") or 0,
            fmt.get("tbr") or 0,
        )

    return max(candidates, key=score)


_DUB_MARK = re.compile(r"dubbed|auto-dub", re.IGNORECASE)
_ORIGINAL_MARK = re.compile(r"\boriginal\b", re.IGNORECASE)
_DESC_LANGUAGE = re.compile(r"(?:^|[-_])desc(?:$|[-_])", re.IGNORECASE)
_DESC_NOTE = re.compile(r"\b(?:descriptive|audio description)\b", re.IGNORECASE)


def _is_dubbed_audio(fmt: dict) -> bool:
    """True for auto-dub renditions, even when language_preference prefers them."""
    text = " ".join(str(fmt.get(key) or "") for key in ("format_note", "format_id", "format"))
    return _DUB_MARK.search(text) is not None


def _is_descriptive_audio(fmt: dict) -> bool:
    """Audio description, not the spoken original.

    yt-dlp marks these as a language like ``en-desc`` and ``language_preference=-10``.
    ``-1`` is its ordinary non-preferred value and is not a description track.
    """
    language = fmt.get("language")
    if isinstance(language, str) and _DESC_LANGUAGE.search(language):
        return True
    text = " ".join(str(fmt.get(key) or "") for key in ("format_note", "format", "format_id"))
    if _DESC_NOTE.search(text):
        return True
    preference = fmt.get("language_preference")
    if isinstance(preference, bool) or not isinstance(preference, (int, float)):
        return False
    return preference <= -10


def _primary_language(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace("_", "-")
    if not text or text in {"und", "none", "null"} or _DESC_LANGUAGE.search(text):
        return None
    primary = text.split("-", 1)[0]
    if not primary.isalpha() or not 2 <= len(primary) <= 3:
        return None
    return primary


def _format_language(fmt: dict) -> Optional[str]:
    return _primary_language(fmt.get("language"))


def _note_says_original(fmt: dict) -> bool:
    return _ORIGINAL_MARK.search(fmt.get("format_note") or "") is not None


def _audio_variant_index(fmt: dict) -> Optional[str]:
    """Numeric YouTube track suffix, such as ``0`` in ``233-0``. Protocol tags are not tracks."""
    _, sep, rest = str(fmt.get("format_id") or "").partition("-")
    if sep and rest.isdigit():
        return rest
    return None


def _resolved_original_language(
    candidates: list[dict], source_language: Optional[str]
) -> tuple[Optional[str], bool]:
    """Language to keep, and whether a track is explicitly labeled original.

    A labeled original track wins over the info-dict language. Client locale
    can mark an auto-dub as the video language; that must not redefine original.
    """
    labeled = [fmt for fmt in candidates if _note_says_original(fmt)]
    if labeled:
        for fmt in labeled:
            lang = _format_language(fmt)
            if lang:
                return lang, True
        return None, True
    return _primary_language(source_language), False


def _is_identifiable_original(fmt: dict, original_language: Optional[str], labeled: bool) -> bool:
    if _note_says_original(fmt):
        return True
    if labeled and not original_language:
        return False
    lang = _format_language(fmt)
    return bool(original_language and lang == original_language)


def _without_language_mismatches(
    candidates: list[dict], original_language: Optional[str], labeled: bool
) -> list[dict]:
    if not original_language:
        return candidates
    if not any(_is_identifiable_original(fmt, original_language, labeled) for fmt in candidates):
        return candidates
    kept = [
        fmt for fmt in candidates
        if _note_says_original(fmt) or _format_language(fmt) in (None, original_language)
    ]
    return kept or candidates


def _video_language(info: dict) -> Optional[str]:
    language = info.get("language")
    if isinstance(language, str) and language.strip():
        return language.strip()
    return None


def _original_audio_resolution(
    formats: list[dict], source_language: Optional[str] = None
) -> tuple[Optional[str], bool]:
    """Original language from every non-dubbed, non-description audio format.

    A progressive itag such as 140 often carries the ``original`` label when
    the HLS renditions do not. Resolving after a protocol filter would ignore
    that label and trust the client locale instead.
    """
    pool = [
        fmt for fmt in formats
        if _is_audio_only(fmt) and not _is_dubbed_audio(fmt) and not _is_descriptive_audio(fmt)
    ]
    return _resolved_original_language(pool, source_language)


def _prefer_original_audio(
    candidates: list[dict],
    source_language: Optional[str] = None,
    *,
    original_audio: Optional[tuple[Optional[str], bool]] = None,
) -> list[dict]:
    """Drop dubs and description tracks, then keep the original-language tracks.

    ``language_preference`` is only a fallback. YouTube raises it for the
    client locale, so an English auto-dub can outrank the source track.
    ``original_audio`` is the resolution from the full format list. A narrowed
    HLS pool must not replace it with the client locale.
    """
    remaining = [fmt for fmt in candidates if not _is_dubbed_audio(fmt)]
    if not remaining:
        return []
    spoken = [fmt for fmt in remaining if not _is_descriptive_audio(fmt)]
    if spoken:
        remaining = spoken
    if original_audio is None:
        original_language, labeled = _resolved_original_language(remaining, source_language)
    else:
        original_language, labeled = original_audio
    remaining = _without_language_mismatches(remaining, original_language, labeled)
    identifiable = [
        fmt for fmt in remaining if _is_identifiable_original(fmt, original_language, labeled)
    ]
    if identifiable:
        # Non-dubbed tracks that only carry language_preference stay available so
        # modest itag selection still sees them. HLS ranking prefers a track that
        # is actually identifiable as original over those extras.
        chosen = {id(fmt) for fmt in identifiable}
        extras = [
            fmt for fmt in remaining
            if (fmt.get("language_preference") or 0) > 0 and id(fmt) not in chosen
        ]
        return identifiable + extras
    if any(_audio_variant_index(fmt) is not None for fmt in remaining):
        plain = [
            fmt for fmt in remaining
            if fmt.get("format_id") not in (None, "") and _audio_variant_index(fmt) is None
        ]
        if plain:
            return plain
    preferred = [fmt for fmt in remaining if (fmt.get("language_preference") or 0) > 0]
    return preferred or remaining


def pick_audio_format(
    formats: list[dict],
    *,
    modest: bool = True,
    source_language: Optional[str] = None,
    original_audio: Optional[tuple[Optional[str], bool]] = None,
) -> Optional[dict]:
    candidates = [fmt for fmt in formats if _is_audio_only(fmt)]
    if not candidates:
        return None
    if original_audio is None:
        original_audio = _original_audio_resolution(formats, source_language)
    candidates = _prefer_original_audio(
        candidates, source_language, original_audio=original_audio
    )
    if not candidates:
        return None
    if modest:
        preferred = [
            fmt for fmt in candidates
            if str(fmt.get("format_id")).split("-", 1)[0] == "140"
            or ((fmt.get("abr") or 999) <= 160 and fmt.get("ext") in {"m4a", "mp4"})
        ]
        pool = preferred or candidates
        return min(
            pool,
            key=lambda fmt: (
                0 if str(fmt.get("format_id")).split("-", 1)[0] == "140" else 1,
                -(fmt.get("abr") or 0),
                fmt.get("filesize") or 0,
            ),
        )

    def score(fmt: dict) -> tuple:
        m4a = 1 if fmt.get("ext") in {"m4a", "mp4"} or str(fmt.get("format_id")) == "140" else 0
        return (int(_has_media_timing(fmt)), int(_fragmented(fmt)), m4a,
                fmt.get("abr") or fmt.get("tbr") or 0,
                int("high" in (fmt.get("format_note") or "").lower()))

    return max(candidates, key=score)


def _log_hls_audio_choice(fmt: dict, candidates: int) -> None:
    preference = fmt.get("language_preference")
    logger.info(
        "hls_audio_selected format_id=%s format_note=%s language=%s language_preference=%s candidates=%s",
        fmt.get("format_id") or "-",
        (fmt.get("format_note") or "-").replace("\n", " ")[:200],
        fmt.get("language") or "-",
        "-" if preference is None else preference,
        candidates,
    )


def _hls_audio_rank(fmt: dict, original_language: Optional[str], labeled: bool, prefer_plain: bool) -> tuple:
    note = fmt.get("format_note") or ""
    return (
        0 if _is_identifiable_original(fmt, original_language, labeled) else 1,
        0 if prefer_plain and _audio_variant_index(fmt) is None else 1,
        fmt.get("abr") or fmt.get("tbr") or 10**6,
        0 if "low" in note.lower() else 1,
        fmt.get("filesize") or 0,
        str(fmt.get("format_id") or ""),
    )


def pick_hls_audio_format(
    formats: list[dict],
    *,
    exclude_ids: Optional[set[str]] = None,
    source_language: Optional[str] = None,
    original_audio: Optional[tuple[Optional[str], bool]] = None,
) -> Optional[dict]:
    """Modest original-language HLS audio, or the lowest muxed HLS rendition under the height cap.

    The choice stays in-process. A yt-dlp format string such as
    ``bestaudio[protocol^=m3u8]`` can hand the playlist to ffmpeg, and ffmpeg
    does not use this job's proxy. ``m3u8`` matches yt-dlp's ``m3u8_native``
    protocol as well (the same rule as ``protocol^=m3u8``). Dubbed tracks are
    removed before bitrate ranking so a low-abr auto-dub cannot win.

    The original language is resolved from every audio format, including
    progressive renditions, before this function narrows to HLS.
    """
    if original_audio is None:
        original_audio = _original_audio_resolution(formats, source_language)
    original_language, labeled = original_audio
    excluded = {str(item) for item in (exclude_ids or set()) if item not in (None, "")}

    def allowed(fmt: dict) -> bool:
        return "m3u8" in (fmt.get("protocol") or "") and str(fmt.get("format_id") or "") not in excluded

    hls_audio = [fmt for fmt in formats if allowed(fmt) and _is_audio_only(fmt)]
    if hls_audio:
        pool = _prefer_original_audio(
            hls_audio, source_language, original_audio=original_audio
        )
        if pool:
            prefer_plain = not any(
                _is_identifiable_original(fmt, original_language, labeled) for fmt in pool
            )
            chosen = min(
                pool,
                key=lambda fmt: _hls_audio_rank(fmt, original_language, labeled, prefer_plain),
            )
            _log_hls_audio_choice(chosen, len(hls_audio))
            return chosen
    limit = capped_height()
    muxed = [
        fmt for fmt in formats
        if allowed(fmt)
        and _is_video_format(fmt)
        and fmt.get("acodec") not in (None, "none")
        and 0 < (fmt.get("height") or 0) <= limit
    ]
    muxed_pool = _prefer_original_audio(muxed, source_language, original_audio=original_audio)
    if not muxed_pool:
        return None
    chosen = min(
        muxed_pool,
        key=lambda fmt: (
            0 if _is_identifiable_original(fmt, original_language, labeled) else 1,
            fmt.get("height") or limit,
            fmt.get("tbr") or fmt.get("abr") or 10**9,
            str(fmt.get("format_id") or ""),
        ),
    )
    _log_hls_audio_choice(chosen, len(muxed))
    return chosen


# Expanding a fragment list is bounded. yt-dlp gives a finished live stream
# (live-VOD) its fragments as a LazyList over a generator that first asks
# YouTube how far the recording goes (HEAD requests, retried before giving up)
# and then yields one dict per segment, up to YouTube's 120-hour window. At
# 1-5 s per segment that can be hundreds of thousands of items.
#   50,000 fragments ≈ 69 h of 5 s segments or 27 h of 2 s ones, more than any
#   source our limits accept (hosted plans take at most 3 h), and keeps the
#   list itself around 40 MB at worst.
#   30 s covers those requests at yt-dlp's socket timeout, so a stalled
#   manifest fails the attempt instead of holding the download.
FRAGMENT_LIST_MAX_ITEMS = 50_000
FRAGMENT_LIST_MAX_SECONDS = 30.0


class FragmentListUnavailable(YouTubeDownloadError):
    """A format's fragment list could not be expanded within its limits."""


# YouTube keeps at most this much of a finished live stream (yt-dlp's MAX_DURATION).
_LIVE_VOD_WINDOW_SECONDS = 432_000


def resolve_fragments(
    fmt: dict, *, deadline: Optional[float] = None, options: Optional[dict] = None,
) -> Optional[list]:
    """The format's fragments as a list, or None when it has none.

    Accepts every shape yt-dlp produces, within ``FRAGMENT_LIST_MAX_SECONDS``
    (or ``deadline``, a ``time.monotonic()`` value, if sooner) and
    ``FRAGMENT_LIST_MAX_ITEMS``; past either it raises
    ``FragmentListUnavailable``, and a deadline already past raises before
    anything is read:

    - a list: as is.
    - a finished live stream (a lazy list over yt-dlp's generator, with the
      base ``url`` and ``target_duration``): rebuilt from one HEAD request made
      through ``_proxy_client`` under the deadline, so the request's own
      timeout is the time left. yt-dlp's generator would make that request
      with its own timeouts, which no deadline here can interrupt. Needs
      ``options``.
    - any other lazy shape: read in the caller's thread, checking the
      deadline between items, so nothing keeps running once the caller
      gives up. A format yt-dlp still marks live is refused: its generator
      follows the stream indefinitely (live parts use the DVR path).
    """
    fragments = fmt.get("fragments")
    if fragments is None:
        return None
    if isinstance(fragments, list):
        return fragments or None
    limit = time.monotonic() + FRAGMENT_LIST_MAX_SECONDS
    if deadline is not None:
        limit = min(limit, deadline)
    if limit <= time.monotonic():
        raise FragmentListUnavailable("No time was left to read the fragment list")
    if fmt.get("is_live"):
        raise FragmentListUnavailable("A stream that is still live has no complete fragment list")
    if options is not None and _is_live_vod_list(fmt):
        return _live_vod_fragments(fmt, options, limit) or None
    if callable(fragments):
        def produce():
            return fragments({
                "filename": "section",
                "live": False,
                "total_frags": None,
                "fragment_index": 0,
            })
    elif isinstance(fragments, Iterable) and not isinstance(fragments, (str, bytes, dict)):
        def produce():
            return iter(fragments)
    else:
        return None
    return _expand_fragments(produce, limit) or None


def _is_live_vod_list(fmt: dict) -> bool:
    """The shape yt-dlp gives a finished live stream: a lazy list on a base URL."""
    fragments = fmt.get("fragments")
    return (
        not callable(fragments)
        and not isinstance(fragments, list)
        and bool(fmt.get("url"))
        and bool(fmt.get("target_duration"))
        and not fmt.get("fragment_base_url")
    )


def _live_vod_fragments(fmt: dict, options: dict, limit: float) -> list:
    """yt-dlp's post-live fragment list, from one HEAD request bounded by ``limit``.

    The same list ``_live_adaptive_fragments`` yields once the stream has
    ended: sequence numbers up to two below ``X-Head-Seqnum`` (the newest
    segment may be incomplete), within YouTube's 120-hour window.
    """
    from yt_dlp.utils import update_url_query

    from .youtube_head_probe import HeadProbeFailed, HeadProbeTimeout, head_header

    # One HEAD, ended at ``limit`` even if the server keeps trickling bytes:
    # a socket timeout only covers inactivity, so it runs in a child process
    # that is terminated at the deadline (see youtube_head_probe).
    try:
        value = head_header(
            fmt["url"], fmt.get("http_headers") or {}, options, "X-Head-Seqnum",
            limit - time.monotonic(),
        )
    except HeadProbeTimeout:
        raise FragmentListUnavailable(
            f"The fragment list took longer than {FRAGMENT_LIST_MAX_SECONDS:g} s to read"
        ) from None
    except HeadProbeFailed as exc:
        raise YouTubeDownloadError(
            f"Fragment list request failed ({exc.kind}"
            + (f", HTTP {exc.status}" if exc.status else "")
            + f"): {public_download_error(str(exc))}"
        ) from None
    try:
        head = int(value)
    except (TypeError, ValueError):
        raise LiveDvrUnavailable("The live stream did not say how far its recording goes") from None
    if head <= 0:
        raise LiveDvrUnavailable("The live stream has no recorded segments yet")
    count = max(0, head - 1)
    first = max(0, count - int(_LIVE_VOD_WINDOW_SECONDS // float(fmt["target_duration"])))
    if count - first > FRAGMENT_LIST_MAX_ITEMS:
        raise FragmentListUnavailable(
            f"The fragment list has more than {FRAGMENT_LIST_MAX_ITEMS} fragments"
        )
    return [
        {"url": update_url_query(fmt["url"], {"sq": str(index)}), "fragment_count": count}
        for index in range(first, count)
    ]


def _expand_fragments(produce: Callable[[], Iterable], limit: float) -> list:
    items: list = []
    try:
        for item in produce():
            if time.monotonic() >= limit:
                raise FragmentListUnavailable(
                    f"The fragment list took longer than {FRAGMENT_LIST_MAX_SECONDS:g} s to read"
                )
            if len(items) >= FRAGMENT_LIST_MAX_ITEMS:
                raise FragmentListUnavailable(
                    f"The fragment list has more than {FRAGMENT_LIST_MAX_ITEMS} fragments"
                )
            items.append(item)
    except FragmentListUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.info("Could not expand media fragments: %s", redact_secrets(str(exc)))
        return []
    return items


def _hls_url(base: str, value: str) -> str:
    try:
        address = urljoin(base, value)
        parsed = urlsplit(address)
        valid = (parsed.scheme == "https" and parsed.hostname
                 and parsed.hostname.endswith(".googlevideo.com")
                 and not parsed.username and not parsed.password and parsed.port in (None, 443)
                 and not any(char in address for char in '\r\n"'))
    except ValueError:
        valid = False
    if not valid:
        raise PartialDownloadUnavailable("HLS playlist contains an unsupported media address")
    return address


def parse_hls_fragments(playlist: str, base_url: str, duration: float) -> list[dict]:
    """Expand a complete, unencrypted YouTube media playlist onto its source timeline.

    Unsupported HLS features use the full-file fallback rather than guessing at
    offsets, skipping content, or letting ffmpeg fetch a remote playlist.
    """
    from yt_dlp.utils import parse_m3u8_attributes

    lines = [line.strip() for line in playlist.lstrip("\ufeff").splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U" or lines[-1] != "#EXT-X-ENDLIST":
        raise PartialDownloadUnavailable("Section downloads require a complete HLS media playlist")
    fragments: list[dict] = []
    cursor = 0.0
    pending = None
    sequence = 0
    media_seen = False
    for line in lines[1:]:
        if line.startswith(("#EXT-X-STREAM-INF:", "#EXT-X-I-FRAME-STREAM-INF:",
                            "#EXT-X-BYTERANGE:", "#EXT-X-DISCONTINUITY", "#EXT-X-GAP",
                            "#EXT-X-SKIP:", "#EXT-X-START:", "#EXT-X-I-FRAMES-ONLY")):
            # A zero discontinuity-sequence is normal for complete VOD playlists.
            if line == "#EXT-X-DISCONTINUITY-SEQUENCE:0":
                continue
            raise PartialDownloadUnavailable("HLS playlist needs the full-file fallback")
        if line.startswith("#EXT-X-KEY:"):
            if parse_m3u8_attributes(line.partition(":")[2]).get("METHOD") != "NONE":
                raise PartialDownloadUnavailable("Encrypted HLS is not supported by section downloads")
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            if media_seen:
                raise PartialDownloadUnavailable("HLS sequence changed during the playlist")
            try:
                sequence = int(line.partition(":")[2])
            except ValueError:
                raise PartialDownloadUnavailable("Invalid HLS media sequence") from None
            if sequence < 0:
                raise PartialDownloadUnavailable("Invalid HLS media sequence")
        elif line.startswith("#EXT-X-MAP:"):
            attrs = parse_m3u8_attributes(line.partition(":")[2])
            if media_seen or fragments or attrs.get("BYTERANGE") or not attrs.get("URI"):
                raise PartialDownloadUnavailable("HLS initialization requires the full-file fallback")
            fragments.append({"url": _hls_url(base_url, attrs["URI"]), "is_init": True})
        elif line.startswith("#EXTINF:"):
            if pending is not None:
                raise PartialDownloadUnavailable("HLS segment has no media address")
            try:
                pending = float(line.partition(":")[2].split(",", 1)[0])
            except ValueError:
                raise PartialDownloadUnavailable("Invalid HLS segment duration") from None
            if not math.isfinite(pending) or pending <= 0:
                raise PartialDownloadUnavailable("Invalid HLS segment duration")
        elif not line.startswith("#"):
            if pending is None:
                raise PartialDownloadUnavailable("HLS segment has no timing information")
            fragments.append({"url": _hls_url(base_url, line), "start_time": cursor,
                              "end_time": cursor + pending, "duration": pending,
                              "media_sequence": sequence})
            cursor += pending
            sequence += 1
            pending = None
            media_seen = True
    expected = float(duration)
    if (pending is not None or not media_seen or not math.isfinite(expected) or expected <= 0
            or abs(cursor - expected) > max(2.0, expected * .001)):
        raise PartialDownloadUnavailable("HLS playlist does not cover the full source timeline")
    return fragments


# A media playlist grows with its source: one signed segment URL (hundreds of
# bytes up to ~2 KB) every few seconds. Multi-hour sources were seen above
# 180 bytes per second, so the cap allows 1,000 (a 24 h source: ~86 MB) between
# a floor that is also used when the duration is unknown and a hard ceiling.
HLS_PLAYLIST_MIN_BYTES = 4_000_000
HLS_PLAYLIST_BYTES_PER_SECOND = 1_000
HLS_PLAYLIST_MAX_BYTES = 96_000_000


def hls_playlist_byte_limit(duration: float | None) -> int:
    try:
        seconds = float(duration or 0)
    except (TypeError, ValueError):
        return HLS_PLAYLIST_MIN_BYTES
    if not math.isfinite(seconds) or seconds <= 0:
        return HLS_PLAYLIST_MIN_BYTES
    scaled = int(seconds * HLS_PLAYLIST_BYTES_PER_SECOND)
    return min(HLS_PLAYLIST_MAX_BYTES, max(HLS_PLAYLIST_MIN_BYTES, scaled))


def expand_hls_format(fmt: dict, options: dict, budget: ByteBudget, duration: float) -> dict:
    if "m3u8" not in (fmt.get("protocol") or "") or _has_media_timing(fmt):
        return fmt
    import yt_dlp
    from yt_dlp.networking import Request

    address = _hls_url(fmt["url"], fmt["url"])
    limit = hls_playlist_byte_limit(duration)
    try:
        with _proxy_client(options) as ydl:
            response = ydl.urlopen(Request(address, headers=fmt.get("http_headers") or {}))
            try:
                base_url = _hls_url(address, response.url)
                payload = response.read(limit + 1)
            finally:
                response.close()
        budget.add(len(payload))
        if len(payload) > limit:
            raise PartialDownloadUnavailable("HLS playlist exceeds its size limit")
        fragments = parse_hls_fragments(payload.decode("utf-8"), base_url, duration)
    except (DownloadBudgetExceeded, DownloadDeadlineExceeded, PartialDownloadUnavailable):
        raise
    except Exception:
        raise YouTubeDownloadError("Could not fetch the HLS media playlist through the proxy") from None
    return dict(fmt, fragments=fragments)


def _section_hls_playlist(fragments: list[dict]) -> str:
    media = [fragment for fragment in fragments if fragment.get("duration")]
    if not media:
        raise PartialDownloadUnavailable("No timed HLS segments cover this section")
    lines = ["#EXTM3U", "#EXT-X-VERSION:7",
             f"#EXT-X-TARGETDURATION:{math.ceil(max(f['duration'] for f in media))}",
             f"#EXT-X-MEDIA-SEQUENCE:{media[0].get('media_sequence', 0)}",
             "#EXT-X-PLAYLIST-TYPE:VOD"]
    for fragment in fragments:
        if fragment.get("is_init"):
            lines.append(f'#EXT-X-MAP:URI="{fragment["url"]}"')
        else:
            lines.extend([f'#EXTINF:{fragment["duration"]:.9f},', fragment["url"]])
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def select_fragments_for_window(
    fragments: list,
    start: float,
    end: float,
) -> Optional[tuple[list, float, float]]:
    """Keep init fragments plus media fragments overlapping ``[start, end)``.

    Returns ``(fragments, media_start, media_end)`` in original timeline seconds.
    ``None`` means the fragments have no timing and must not be partially fetched
    via ffmpeg.
    """
    if end <= start or not fragments:
        return None

    cursor = 0.0
    timed = False
    selected: list = []
    media_start: Optional[float] = None
    media_end: Optional[float] = None
    for fragment in fragments:
        frag_start = fragment.get("start_time")
        frag_end = fragment.get("end_time")
        duration = fragment.get("duration")
        if frag_start is not None and frag_end is not None:
            fs, fe = float(frag_start), float(frag_end)
            timed = True
        elif duration is not None:
            fs, fe = cursor, cursor + float(duration)
            cursor = fe
            timed = True
            if fe - fs <= 0.001:
                selected.append(fragment)
                continue
        else:
            # Initialization or index fragments have no media duration.
            selected.append(fragment)
            continue
        if fe > start and fs < end:
            selected.append(fragment)
            media_start = fs if media_start is None else min(media_start, fs)
            media_end = fe if media_end is None else max(media_end, fe)
    if not timed or media_start is None or media_end is None or media_end <= media_start:
        return None
    return selected, media_start, media_end


def select_window(
    fmt: dict, start: float, end: float, options: Optional[dict] = None,
) -> Optional[tuple[list, float, float]]:
    try:
        fragments = resolve_fragments(
            fmt, options=options, deadline=(options or {}).get("_youtube_deadline"),
        )
    except FragmentListUnavailable as exc:
        # A section needs a sliceable list; without one the caller falls back.
        logger.info("No usable fragment list for a section: %s", exc)
        return None
    if not fragments:
        return None
    return select_fragments_for_window(fragments, start, end)


def _discard_output(dest_stem: Path) -> None:
    """Remove a failed attempt so the next retry cannot reuse a partial file."""
    parent = dest_stem.parent
    if not parent.exists():
        return
    for path in parent.glob(dest_stem.name + ".*"):
        if path.is_file():
            path.unlink(missing_ok=True)


def _find_download(dest_stem: Path) -> Path:
    matches = [
        path for path in dest_stem.parent.glob(dest_stem.name + ".*")
        if path.is_file() and path.suffix.lower() not in {".part", ".ytdl", ".json", ".txt"}
    ]
    if not matches:
        raise YouTubeDownloadError(f"yt-dlp did not produce a file for {dest_stem.name}")
    return max(matches, key=lambda path: path.stat().st_size)


def native_download_format(
    options: dict[str, Any],
    url: str,
    video_id: str,
    fmt: dict,
    dest_stem: Path,
    fragments: Optional[list] = None,
) -> Path:
    """Download one format with yt-dlp's own HTTP stack (proxy-aware)."""
    import yt_dlp

    dest_stem.parent.mkdir(parents=True, exist_ok=True)
    params = dict(options)
    params.pop("download_ranges", None)
    params["outtmpl"] = str(dest_stem) + ".%(ext)s"
    params["overwrites"] = True
    params["external_downloader"] = {"default": "native"}
    params["skip_unavailable_fragments"] = False
    info: dict[str, Any] = {
        "id": video_id,
        "title": video_id,
        "extractor": "youtube",
        "extractor_key": "Youtube",
        "webpage_url": url,
        "ext": fmt.get("ext") or "mp4",
        "url": fmt.get("url"),
        "protocol": fmt.get("protocol") or "https",
        "http_headers": fmt.get("http_headers") or {},
        "format_id": fmt.get("format_id"),
        "vcodec": fmt.get("vcodec"),
        "acodec": fmt.get("acodec"),
        "width": fmt.get("width"),
        "height": fmt.get("height"),
        "downloader_options": fmt.get("downloader_options") or {},
        "fragment_base_url": fmt.get("fragment_base_url"),
        "extra_param_to_segment_url": fmt.get("extra_param_to_segment_url"),
    }
    if fragments is None and "dash" in info["protocol"]:
        # DashSegmentsFD reads info['fragments'] even for a full download.
        listed = resolve_fragments(fmt, deadline=options.get("_youtube_deadline"), options=options)
        if not listed:
            raise YouTubeDownloadError(
                f"DASH format {fmt.get('format_id') or '-'} has no fragment list"
            )
        info["fragments"] = listed
        info["protocol"] = "http_dash_segments"
    elif fragments is not None:
        info["fragments"] = fragments
        protocol = fmt.get("protocol") or ""
        info["protocol"] = "m3u8_native" if "m3u8" in protocol else "http_dash_segments"
        if "m3u8" in protocol:
            # HlsFD ignores info['fragments']; give it only the selected playlist.
            # This also preserves its native TS/fMP4 handling and local fixups.
            info["hls_media_playlist_data"] = _section_hls_playlist(fragments)
    # Section metadata would make yt-dlp pick FFmpegFD and bypass the proxy.
    info.pop("section_start", None)
    info.pop("section_end", None)
    try:
        with _proxy_client(params) as ydl:
            ydl.process_info(info)
    except Exception as exc:
        _account_failed_media(
            options, dest_stem, exc, extensions={"." + info["ext"]},
            include_incomplete=fragments is None,
            incomplete_filename=str(dest_stem) + "." + info["ext"],
        )
        raise
    return _find_download(dest_stem)


_DEFAULT_NATIVE_DOWNLOAD_FORMAT = native_download_format


def _metadata_ready(options: dict[str, Any]) -> None:
    """Keep a proven route even if format selection or media transfer later fails."""
    callback = options.get("_youtube_metadata_ready")
    if callback:
        callback()


def extract_video_info(url: str, options: dict[str, Any]) -> dict:
    proxy_key = str(options.get("proxy") or "")
    cache_key = (url, proxy_key)
    use_cache = _video_info_cache_eligible(options)
    if use_cache:
        now = time.monotonic()
        with _VIDEO_INFO_CACHE_LOCK:
            cached = _VIDEO_INFO_CACHE.get(cache_key)
            if cached is not None:
                expires_at, cached_info = cached
                if now < expires_at and not is_live_info(cached_info):
                    _VIDEO_INFO_CACHE.move_to_end(cache_key)
                    _metadata_ready(options)
                    return dict(cached_info)
                _VIDEO_INFO_CACHE.pop(cache_key, None)
    params = dict(options)
    params.pop("download_ranges", None)
    params.update({"skip_download": True, "quiet": True, "noplaylist": True})
    with _proxy_client(params) as ydl:
        info = ydl.extract_info(url, download=False)
    if not isinstance(info, dict):
        raise YouTubeDownloadError("yt-dlp returned no video info")
    _metadata_ready(options)
    if use_cache and not is_live_info(info):
        with _VIDEO_INFO_CACHE_LOCK:
            _VIDEO_INFO_CACHE[cache_key] = (
                time.monotonic() + _VIDEO_INFO_CACHE_TTL_SECONDS,
                dict(info),
            )
            _VIDEO_INFO_CACHE.move_to_end(cache_key)
            while len(_VIDEO_INFO_CACHE) > _VIDEO_INFO_CACHE_MAX:
                _VIDEO_INFO_CACHE.popitem(last=False)
    return info


_DEFAULT_EXTRACT_VIDEO_INFO = extract_video_info


def extract_video_info_with_proxy(
    url: str,
    video_id: str,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
    deadline: Optional[float] = None,
) -> dict:
    """Metadata preflight gets the same bounded region recovery as media."""
    return _with_proxy_retry(
        lambda options: extract_video_info(url, options),
        task_id=task_id, video_id=video_id,
        budget=budget or ByteBudget(get_config().youtube_download_max_bytes),
        cleanup=lambda: None, deadline=deadline, metadata_only=True,
    )


def _account_file(path: Path, budget: ByteBudget, seen_before: int) -> int:
    """Count on-disk bytes when the progress hook did not observe the transfer."""
    if budget.snapshot() == seen_before and path.exists():
        budget.add(path.stat().st_size)
    return max(0, budget.snapshot() - seen_before)


def download_audio(
    url: str,
    video_id: str,
    dest_stem: Path,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
) -> Path:
    counter = budget or ByteBudget(get_config().youtube_download_max_bytes)
    return _with_proxy_retry(
        lambda options: _download_audio_attempt(
            url, video_id, dest_stem, task_id=task_id, budget=counter, options=options,
        ),
        task_id=task_id, video_id=video_id, budget=counter,
        cleanup=lambda: _discard_output(dest_stem),
    )


def _download_audio_attempt(
    url: str,
    video_id: str,
    dest_stem: Path,
    *,
    task_id: Optional[str],
    budget: ByteBudget,
    options: dict[str, Any],
) -> Path:
    """Download modest full-duration audio. ``dest_stem`` has no suffix.

    The first attempt is unchanged: the modest https/m4a format (typically
    itag 140) through the native downloader. A 403 or yt-dlp's "unable to
    download video data" error retries once with an HLS audio format from
    that same info response. The format dict is passed to ``process_info``
    so ffmpeg is not asked to fetch a remote playlist.
    """
    counter = budget
    started = counter.snapshot()
    logged_failure = False
    hls_retry = False

    def _fail(kind: str, exc: BaseException, attempt_started: int) -> None:
        nonlocal logged_failure
        logged_failure = True
        log_youtube_attempt(
            provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY,
            video_id=video_id,
            kind=kind,
            outcome="failure",
            nbytes=max(0, counter.snapshot() - attempt_started),
            task_id=task_id,
            error=str(exc),
            exc=exc,
        )

    try:
        info = extract_video_info(url, options)
        formats = info.get("formats") or []
        source_language = _video_language(info)
        original_audio = _original_audio_resolution(formats, source_language)
        fmt = pick_audio_format(
            formats,
            modest=True,
            source_language=source_language,
            original_audio=original_audio,
        )
        if not fmt:
            raise YouTubeDownloadError("No audio format is available")
        attempt_started = counter.snapshot()
        try:
            path = native_download_format(options, url, video_id, fmt, dest_stem)
        except (DownloadBudgetExceeded, DownloadDeadlineExceeded):
            raise
        except Exception as exc:
            if not is_forbidden_media_error(exc):
                raise
            _fail("audio", exc, attempt_started)
            excluded: set[str] = set()
            if "m3u8" in (fmt.get("protocol") or ""):
                excluded.add(str(fmt.get("format_id") or ""))
            hls = pick_hls_audio_format(
                formats,
                exclude_ids=excluded,
                source_language=source_language,
                original_audio=original_audio,
            )
            if hls is None:
                raise AudioDownloadForbidden("No HLS audio format is available") from exc
            hls_retry = True
            report_download_recovery(DownloadRecovery.AUDIO)
            logger.info(
                "youtube_audio_fallback retrying via=hls_audio video_id=%s format_id=%s protocol=%s task_id=%s",
                video_id,
                hls.get("format_id") or "-",
                hls.get("protocol") or "-",
                task_id or "-",
            )
            _discard_output(dest_stem)
            attempt_started = counter.snapshot()
            try:
                path = native_download_format(options, url, video_id, hls, dest_stem)
            except DownloadBudgetExceeded as budget_exc:
                _fail("audio_hls", budget_exc, attempt_started)
                raise
            except Exception as hls_exc:
                _discard_output(dest_stem)
                _fail("audio_hls", hls_exc, attempt_started)
                raise AudioDownloadForbidden("HLS audio download failed") from hls_exc
            # HLS audio is raw ADTS: without a container its length is a
            # bitrate guess, which once cut the last minute off a series.
            path = contain_raw_aac(path)
        nbytes = _account_file(path, counter, started if not hls_retry else attempt_started)
        log_youtube_attempt(
            provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY,
            video_id=video_id,
            kind="audio_hls" if hls_retry else "audio",
            outcome="success",
            nbytes=nbytes,
            task_id=task_id,
            fallback="hls_audio" if hls_retry else None,
        )
        return path
    except Exception as exc:
        if not logged_failure:
            _fail("audio_hls" if hls_retry else "audio", exc, started)
        raise


# ------------------------------------------------------------- live DVR
#
# A live YouTube video has no complete HLS playlist, but its DASH formats are
# addressable by segment number from the first second of the stream: segment
# ``sq=N`` covers ``[N*d, (N+1)*d)`` where ``d`` is the format's target duration
# (``X-Head-Seqnum`` on the base URL says how far it goes). yt-dlp exposes these
# formats with ``live_from_start``. A part of the stream is the segments under
# it, fetched by yt-dlp's own HTTP client (through the proxy) and remuxed once
# locally, because each segment repeats the MP4 header.

LIVE_DVR_STATUSES = frozenset({"is_live", "post_live"})


class LiveDvrUnavailable(YouTubeDownloadError):
    """The stream does not keep (or no longer keeps) the requested part."""


def is_live_info(info: dict) -> bool:
    return info.get("live_status") in LIVE_DVR_STATUSES


def dvr_formats(info: dict) -> list[dict]:
    """Formats addressable by segment number (``live_from_start``)."""
    return [
        fmt for fmt in info.get("formats") or []
        if fmt.get("target_duration") and fmt.get("url") and "dash" in str(fmt.get("protocol") or "")
    ]


def _with_query(url: str, **params: Any) -> str:
    from yt_dlp.utils import update_url_query

    return update_url_query(url, {key: str(value) for key, value in params.items()})


def dvr_head_sequence(fmt: dict, options: dict) -> int:
    """The newest segment number the stream has published."""
    from yt_dlp.networking import HEADRequest

    with _proxy_client(options) as ydl:
        response = ydl.urlopen(HEADRequest(fmt["url"], headers=fmt.get("http_headers") or {}))
        try:
            value = response.headers.get("X-Head-Seqnum")
        finally:
            response.close()
    try:
        head = int(value)
    except (TypeError, ValueError):
        raise LiveDvrUnavailable("The live stream did not say how far its recording goes") from None
    if head <= 0:
        raise LiveDvrUnavailable("The live stream has no recorded segments yet")
    return head


def _dvr_segment_available(fmt: dict, options: dict, sequence: int) -> bool:
    from yt_dlp.networking import HEADRequest
    from yt_dlp.networking.exceptions import HTTPError

    try:
        with _proxy_client(options) as ydl:
            response = ydl.urlopen(HEADRequest(
                _with_query(fmt["url"], sq=sequence), headers=fmt.get("http_headers") or {},
            ))
            response.close()
        return True
    except HTTPError as exc:
        if exc.status in (403, 404, 410):
            return False
        raise


def live_dvr_fragments(
    fmt: dict, start: float, end: float, *, head: int,
) -> tuple[list[dict], float, float]:
    """Segments of one DVR format under ``[start, end)`` and their timeline bounds.

    The newest segment (``head``) may still be growing, so a part ends before it.
    """
    duration = float(fmt["target_duration"])
    if duration <= 0:
        raise LiveDvrUnavailable("The live stream reported no segment length")
    first = max(0, int(math.floor(start / duration)))
    last = min(int(head), int(math.ceil(end / duration)))
    if last <= first:
        raise LiveDvrUnavailable(
            f"The live stream's recording does not reach {start:.0f}s yet ({head * duration:.0f}s so far)"
        )
    fragments = [
        {
            "url": _with_query(fmt["url"], sq=index),
            "start_time": index * duration,
            "end_time": (index + 1) * duration,
            "duration": duration,
        }
        for index in range(first, last)
    ]
    return fragments, first * duration, last * duration


def _remux_dvr_download(path: Path) -> Path:
    """One clean MP4 from concatenated live segments (each repeats the header).

    yt-dlp does the same after a ``--live-from-start`` download
    (FFmpegFixupDuplicateMoovPP). Local file only.
    """
    fixed = path.with_name(path.stem + ".dvr" + path.suffix)
    command = [
        "ffmpeg", "-y", "-nostdin", "-v", "error", "-i", str(path),
        "-map", "0", "-dn", "-ignore_unknown", "-c", "copy", str(fixed),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not fixed.exists() or fixed.stat().st_size <= 0:
        fixed.unlink(missing_ok=True)
        raise YouTubeDownloadError(
            "Could not remux the live segments locally: " + redact_secrets((result.stderr or "")[-400:])
        )
    fixed.replace(path)
    return path


def _download_dvr_format(
    options: dict, url: str, video_id: str, fmt: dict, stem: Path, start: float, end: float, head: int,
) -> tuple[Path, float, float]:
    fragments, media_start, media_end = live_dvr_fragments(fmt, start, end, head=head)
    if not _dvr_segment_available(fmt, options, int(round(media_start / float(fmt["target_duration"])))):
        raise LiveDvrUnavailable(
            "This stream doesn't let viewers rewind that far, so that part can't be clipped"
        )
    path = native_download_format(
        options, url, video_id, dict(fmt, protocol="http_dash_segments"), stem, fragments,
    )
    return _remux_dvr_download(path), media_start, media_end


def _live_info(url: str, options: dict) -> dict:
    """Metadata with DVR formats when the video is live (a no-op for any other video)."""
    return extract_video_info(url, dict(options, live_from_start=True))


def _download_live_audio(
    info: dict, url: str, video_id: str, start: float, end: float, dest_stem: Path,
    options: dict, counter: ByteBudget, before: int, task_id: Optional[str],
) -> tuple[Path, float, float]:
    formats = dvr_formats(info)
    source_language = _video_language(info)
    fmt = pick_audio_format(formats, source_language=source_language)
    if fmt is None:
        raise LiveDvrUnavailable("This live stream has no rewindable audio")
    options["_youtube_section_clock"] = _SectionTransferClock(
        deadline=min(options["_youtube_deadline"], time.monotonic() + _SECTION_IDLE_SECONDS),
        hard_deadline=options["_youtube_overall_deadline"],
    )
    head = dvr_head_sequence(fmt, options)
    path, media_start, media_end = _download_dvr_format(
        options, url, video_id, fmt, dest_stem, start, end, head,
    )
    nbytes = _account_file(path, counter, before)
    log_youtube_attempt(
        provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY, video_id=video_id, kind="live_audio",
        outcome="success", nbytes=nbytes, task_id=task_id,
    )
    return path, media_start, media_end


def _download_live_section(
    info: dict, url: str, video_id: str, start: float, end: float, dest: Path, work: Path,
    options: dict, counter: ByteBudget, before: int, task_id: Optional[str],
) -> tuple[Path, float, float]:
    formats = dvr_formats(info)
    source_language = _video_language(info)
    video_fmt = pick_video_format(formats)
    audio_fmt = pick_audio_format(formats, modest=False, source_language=source_language)
    if not video_fmt or not audio_fmt:
        raise LiveDvrUnavailable("This live stream has no rewindable video at or below 1080p")
    work.mkdir(parents=True, exist_ok=True)
    options["_youtube_section_clock"] = _SectionTransferClock(
        deadline=min(options["_youtube_deadline"], time.monotonic() + _SECTION_IDLE_SECONDS),
        hard_deadline=options["_youtube_overall_deadline"],
    )
    head = min(dvr_head_sequence(video_fmt, options), dvr_head_sequence(audio_fmt, options))
    video_path, video_start, video_end = _download_dvr_format(
        options, url, video_id, video_fmt, work / "video", start, end, head,
    )
    audio_path, audio_start, audio_end = _download_dvr_format(
        options, url, video_id, audio_fmt, work / "audio", start, end, head,
    )
    media_start = max(video_start, audio_start)
    media_end = min(video_end, audio_end)
    if media_end - media_start < 0.5:
        raise PartialDownloadUnavailable("Live audio and video segments do not overlap")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _mux_local_window(
        video_path, audio_path, dest,
        video_offset=max(0.0, media_start - video_start),
        audio_offset=max(0.0, media_start - audio_start),
        duration=media_end - media_start,
    )
    _account_file(dest, counter, counter.snapshot())
    log_youtube_attempt(
        provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY, video_id=video_id, kind="live_section",
        outcome="success", nbytes=counter.snapshot() - before, task_id=task_id,
    )
    return dest, media_start, media_end


def download_audio_section(
    url: str,
    video_id: str,
    start: float,
    end: float,
    dest_stem: Path,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
    live: bool = False,
) -> tuple[Path, float, float]:
    """Audio of one time window only, for a picked part of a long video.

    Returns the file and its original-timeline bounds (whole HLS fragments,
    so it may start a few seconds before ``start``). Formats without timed
    fragments raise ``PartialDownloadUnavailable``. ``live``: a part of a live
    stream, read from the live DVR while the video is still live.
    """
    counter = budget or ByteBudget(get_config().youtube_download_max_bytes)
    return _with_proxy_retry(
        lambda options: _download_audio_section_attempt(
            url, video_id, start, end, dest_stem, task_id=task_id, budget=counter, options=options,
            live=live,
        ),
        task_id=task_id, video_id=video_id, budget=counter,
        cleanup=lambda: _discard_output(dest_stem), allow_direct=live,
    )


def _download_audio_section_attempt(
    url: str,
    video_id: str,
    start: float,
    end: float,
    dest_stem: Path,
    *,
    task_id: Optional[str],
    budget: ByteBudget,
    options: dict[str, Any],
    live: bool = False,
) -> tuple[Path, float, float]:
    counter = budget
    before = counter.snapshot()
    try:
        info = _live_info(url, options)
        if is_live_info(info) and dvr_formats(info):
            return _download_live_audio(
                info, url, video_id, start, end, dest_stem, options, counter, before, task_id,
            )
        formats = info.get("formats") or []
        source_language = _video_language(info)
        fmt = pick_hls_audio_format(
            formats,
            source_language=source_language,
            original_audio=_original_audio_resolution(formats, source_language),
        )
        if fmt is None:
            raise PartialDownloadUnavailable("No HLS audio format is available for a section")
        duration = info.get("duration") or 0
        fmt = expand_hls_format(fmt, options, counter, duration)
        window = select_window(fmt, start, min(end, float(duration)) if duration else end, options)
        if not window:
            raise PartialDownloadUnavailable(
                "Audio format has no timed fragments; refusing an ffmpeg section download"
            )
        fragments, media_start, media_end = window
        options["_youtube_section_clock"] = _SectionTransferClock(
            deadline=min(options["_youtube_deadline"], time.monotonic() + _SECTION_IDLE_SECONDS),
            hard_deadline=options["_youtube_overall_deadline"],
        )
        path = native_download_format(options, url, video_id, fmt, dest_stem, fragments)
        path = contain_raw_aac(path)
        nbytes = _account_file(path, counter, before)
        log_youtube_attempt(
            provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY,
            video_id=video_id,
            kind="audio_section",
            outcome="success",
            nbytes=nbytes,
            task_id=task_id,
        )
        return path, media_start, media_end
    except Exception as exc:
        log_youtube_attempt(
            provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY,
            video_id=video_id,
            kind="audio_section",
            outcome="failure",
            nbytes=max(0, counter.snapshot() - before),
            task_id=task_id,
            error=str(exc),
        )
        raise


def download_section_file(
    url: str,
    video_id: str,
    start: float,
    end: float,
    dest: Path,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
    fallback: Optional[str] = None,
    live: bool = False,
    section_cache: Optional[dict[Any, Any]] = None,
) -> tuple[Path, float, float]:
    counter = budget or ByteBudget(get_config().youtube_download_max_bytes)
    return _with_proxy_retry(
        lambda options: _download_section_attempt(
            url, video_id, start, end, dest, task_id=task_id, budget=counter,
            fallback=fallback, options=options, live=live, section_cache=section_cache,
        ),
        task_id=task_id, video_id=video_id, budget=counter,
        cleanup=lambda: dest.unlink(missing_ok=True), allow_direct=live,
    )


def _download_section_attempt(
    url: str,
    video_id: str,
    start: float,
    end: float,
    dest: Path,
    *,
    task_id: Optional[str],
    budget: ByteBudget,
    fallback: Optional[str],
    options: dict[str, Any],
    live: bool = False,
    section_cache: Optional[dict[Any, Any]] = None,
) -> tuple[Path, float, float]:
    """Download one time window. Returns the file and its original-timeline bounds.

    Media bytes go through yt-dlp. ffmpeg only trims and muxes local files.
    A video that is live (or just ended and still processing) is read from its
    DVR by segment number; anything else is unchanged.
    """
    counter = budget
    before = counter.snapshot()
    work = dest.parent / f".parts-{dest.stem}"
    cache_key = (url, options.get("proxy") or "", bool(live))
    try:
        # Only resolve signed formats once per route. The media transfers
        # below remain independent and use separate temporary files.
        with nullcontext() if live else counter.format_lock:
            cached = (
                section_cache.get(cache_key)
                if section_cache is not None and not live
                else None
            )
            if cached is not None:
                duration, video_fmt, audio_fmt = cached
            else:
                info = _live_info(url, options)
                if is_live_info(info) and dvr_formats(info):
                    return _download_live_section(
                        info, url, video_id, start, end, dest, work, options, counter, before, task_id,
                    )
                formats = info.get("formats") or []
                source_language = _video_language(info)
                original_audio = _original_audio_resolution(formats, source_language)
                video_fmt = pick_video_format(formats)
                audio_fmt = pick_audio_format(
                    formats,
                    modest=False,
                    source_language=source_language,
                    original_audio=original_audio,
                )
                if not video_fmt or not audio_fmt:
                    raise PartialDownloadUnavailable("No capped video or audio format is available")
                duration = info.get("duration") or 0
                with ThreadPoolExecutor(max_workers=2) as expand_pool:
                    v_exp = expand_pool.submit(expand_hls_format, video_fmt, dict(options), counter, duration)
                    a_exp = expand_pool.submit(expand_hls_format, audio_fmt, dict(options), counter, duration)
                    video_fmt = v_exp.result()
                    audio_fmt = a_exp.result()
                if section_cache is not None and not live and not is_live_info(info):
                    section_cache[cache_key] = (duration, video_fmt, audio_fmt)
        window_end = min(end, float(duration)) if duration else end
        video_window = select_window(video_fmt, start, window_end, options)
        audio_window = select_window(audio_fmt, start, window_end, options)
        if not video_window or not audio_window:
            raise PartialDownloadUnavailable(
                "Selected formats have no timed fragments; refusing an ffmpeg section download"
            )
        video_fragments, video_start, video_end = video_window
        audio_fragments, audio_start, audio_end = audio_window
        media_start = max(video_start, audio_start)
        media_end = min(video_end, audio_end)
        if media_end - media_start < 0.5:
            raise PartialDownloadUnavailable("Audio and video fragment windows do not overlap")
        work.mkdir(parents=True, exist_ok=True)
        before_media = counter.snapshot()
        # First byte still has to arrive inside this attempt's deadline.
        # After that, a moving transfer can use the remaining shared time.
        options["_youtube_section_clock"] = _SectionTransferClock(
            deadline=min(options["_youtube_deadline"], time.monotonic() + _SECTION_IDLE_SECONDS),
            hard_deadline=options["_youtube_overall_deadline"],
        )
        if (
            native_download_format is _DEFAULT_NATIVE_DOWNLOAD_FORMAT
            and extract_video_info is _DEFAULT_EXTRACT_VIDEO_INFO
            and base_proxy_params is _DEFAULT_BASE_PROXY_PARAMS
        ):
            with ThreadPoolExecutor(max_workers=2) as dl_pool:
                v_fut = dl_pool.submit(
                    native_download_format, dict(options), url, video_id, video_fmt, work / "video", video_fragments
                )
                a_fut = dl_pool.submit(
                    native_download_format, dict(options), url, video_id, audio_fmt, work / "audio", audio_fragments
                )
                video_path = v_fut.result()
                audio_path = a_fut.result()
        else:
            video_path = native_download_format(
                options, url, video_id, video_fmt, work / "video", video_fragments
            )
            audio_path = native_download_format(
                options, url, video_id, audio_fmt, work / "audio", audio_fragments
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        _mux_local_window(
            video_path,
            audio_path,
            dest,
            video_offset=max(0.0, media_start - video_start),
            audio_offset=max(0.0, media_start - audio_start),
            duration=media_end - media_start,
        )
        _account_file(dest, counter, before_media)
        nbytes = counter.snapshot() - before
        log_youtube_attempt(
            provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY,
            video_id=video_id,
            kind="section",
            outcome="success",
            nbytes=nbytes,
            task_id=task_id,
            fallback=fallback,
        )
        return dest, media_start, media_end
    except Exception as exc:
        _invalidate_video_info_cache(url, str(options.get("proxy") or ""))
        if section_cache is not None:
            with counter.format_lock:
                section_cache.pop(cache_key, None)
        log_youtube_attempt(
            provider=YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY,
            video_id=video_id,
            kind="section",
            outcome="failure",
            nbytes=max(0, counter.snapshot() - before),
            task_id=task_id,
            error=str(exc),
        )
        if dest.exists():
            dest.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _account_failed_media(
    options: dict[str, Any],
    stem: Path,
    exc: BaseException,
    *,
    extensions: Optional[set[str]] = None,
    include_incomplete: bool = True,
    incomplete_filename: Optional[str] = None,
) -> None:
    """Charge an attempt's bytes missed between socket reads and progress hooks.

    ``stem`` must belong to this attempt. Local merged output contains already
    charged component bytes and is excluded even if yt-dlp removed those inputs.
    """
    count_bytes = options.get("_youtube_count_bytes")
    if count_bytes is None:
        return
    extensions = extensions or {".mp4", ".m4a", ".webm", ".mkv", ".opus", ".ogg", ".mp3"}
    seen = options.get("_youtube_seen_bytes", {})
    component_prefix = str(stem) + ".f"
    media = [
        path for path in stem.parent.glob(stem.name + ".*")
        if path.is_file() and Path(str(path).removesuffix(".part")).suffix.lower() in extensions
    ]
    has_components = any(name.startswith(component_prefix) for name in seen) or any(
        str(path).startswith(component_prefix) for path in media
    )
    if has_components:
        media = [path for path in media if str(path).startswith(component_prefix)]
    incomplete = re.search(r"\b(\d+) bytes read, \d+ more expected\b", str(exc)) if include_incomplete else None
    for path in media:
        count_bytes({
            "status": "downloading", "filename": str(path).removesuffix(".part"),
            "downloaded_bytes": path.stat().st_size,
        })
    if incomplete:
        # A complete video can remain while the next audio response fails before
        # its first write. Only an explicit name or a unique partial identifies
        # that response; a sole completed file is not evidence of ownership.
        partials = [path for path in media if path.suffix == ".part"]
        filename = incomplete_filename
        if filename is None and len(partials) == 1:
            filename = str(partials[0]).removesuffix(".part")
        if filename is None:
            filename = str(stem) + ".incomplete"
        count_bytes({"status": "downloading", "filename": filename,
                     "downloaded_bytes": int(incomplete.group(1))})


# A full download is refused up front only when its estimate is clearly past
# what the job has left: an exact size over it, or an estimate 1.5x over it.
# Missing or unreadable sizes fall through to the download, which the byte
# budget still stops.
FULL_DOWNLOAD_ESTIMATE_MARGIN = 1.5


def _positive(value) -> float:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def estimate_download_bytes(info: dict) -> tuple[int, bool]:
    """Expected bytes of the selected format(s) and whether every size was exact.

    Returns ``(0, False)`` when any selected format has no usable estimate.
    """
    formats = info.get("requested_formats") or [info]
    duration = _positive(info.get("duration"))
    total = 0.0
    exact = True
    for fmt in formats:
        size = _positive(fmt.get("filesize"))
        if not size:
            exact = False
            size = _positive(fmt.get("filesize_approx"))
        if not size and duration:
            # tbr is in kbit/s.
            size = _positive(fmt.get("tbr")) * 1000 / 8 * duration
        if not size:
            return 0, False
        total += size
    return int(total), exact


def full_download_refusal(info: dict, budget: ByteBudget) -> Optional[str]:
    if not budget.limit or not isinstance(info, dict):
        return None
    estimate, exact = estimate_download_bytes(info)
    remaining = budget.limit - budget.snapshot()
    if not estimate or estimate <= remaining * (1 if exact else FULL_DOWNLOAD_ESTIMATE_MARGIN):
        return None
    return (
        f"This video is too large to download in full (about {estimate / 1e9:.1f} GB, "
        f"over the {budget.limit / 1e9:.1f} GB download limit for one video)."
    )


def download_full_with_proxy(
    url: str,
    video_id: str,
    dest_dir: Path,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
    quality: Optional[str] = None,
) -> Path:
    """Download into owned staging paths, preserving shared media and sidecars."""
    runtime = trial_config(get_config())
    counter = budget or ByteBudget(runtime.youtube_download_max_bytes)
    dest_dir.mkdir(parents=True, exist_ok=True)
    job_dir = Path(tempfile.mkdtemp(prefix=f"proxy-{video_id}-", dir=dest_dir))

    def download(options):
        before = counter.snapshot()
        with tempfile.TemporaryDirectory(prefix="attempt-", dir=job_dir) as directory:
            stem = Path(directory) / video_id
            refused: list[str] = []

            def metadata_available(info, *, incomplete=False):
                if not incomplete:
                    # Called after format selection and before any media byte.
                    refusal = full_download_refusal(info, counter)
                    if refusal:
                        refused.append(refusal)
                        return refusal
                    _metadata_ready(options)
                return None

            options.update({
                "format": video_format_selector(int(quality) if quality else None),
                "merge_output_format": "mp4",
                "outtmpl": str(stem) + ".%(ext)s",
                "match_filter": metadata_available,
            })
            try:
                with _proxy_client(options) as ydl:
                    ydl.download([url])
            except Exception as exc:
                _account_failed_media(options, stem, exc)
                raise
            if refused:
                raise DownloadBudgetExceeded(refused[0])
            path = _find_download(stem)
            _account_file(path, counter, before)
            result = job_dir / (video_id + path.suffix)
            path.replace(result)
            return result

    try:
        result = _with_proxy_retry(
            download, task_id=task_id, video_id=video_id, budget=counter,
            cleanup=lambda: None,  # Each operation owns a TemporaryDirectory.
        )
        # Uncached-source deployments keep their transcript beside the old
        # shared download. A unique download still reuses those word timings.
        from .youtube_source import copy_transcript_sidecar

        copy_transcript_sidecar(dest_dir / f"{video_id}.mp4", result)
        return result
    except BaseException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise


def _mux_local_window(
    video_path: Path,
    audio_path: Path,
    dest: Path,
    *,
    video_offset: float,
    audio_offset: float,
    duration: float,
) -> None:
    """Trim and mux already-downloaded files. Inputs are local paths only."""
    command = [
        "ffmpeg", "-y", "-nostdin",
        "-ss", f"{video_offset:.3f}", "-i", str(video_path),
        "-ss", f"{audio_offset:.3f}", "-i", str(audio_path),
        "-t", f"{duration:.3f}",
        "-map", "0:v:0", "-map", "1:a:0",
        "-c", "copy",
        str(dest),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not dest.exists() or dest.stat().st_size <= 0:
        raise YouTubeDownloadError(
            "Could not mux the downloaded section locally: "
            + redact_secrets((result.stderr or "")[-500:])
        )

"""One bounded production trial; the normal proxy remains the fallback.

Admission is atomic and persistent in Redis. Routing is local to an admitted
generation and propagates through asyncio.to_thread, never global config.
"""
import copy
import functools
import json
import logging
import os
import threading
import time
import uuid
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)
_route = ContextVar("youtube_proxy_trial_route", default=None)
_provider = ContextVar("youtube_proxy_trial_provider", default=None)
_PROVIDER_COOLDOWN_SECONDS = 300
_BARE_407_COOLDOWN_SECONDS = 60
_BARE_407_STRIKE_WINDOW_SECONDS = 60
_BARE_407_STRIKES_REQUIRED = 2
_LOCAL_REDIS_CACHE_SECONDS = 30
_local_cooldowns: dict[tuple[str, str], float] = {}
_bare_407_strikes: dict[tuple[str, str], list[float]] = {}
_cooldown_lock = threading.Lock()

PROXY_EXHAUSTED_MARKERS = ("traffic_exhausted",)
PROXY_AUTH_407_MARKERS = (
    "tunnel connection failed: 407",
    "http error 407",
    "proxy authentication required",
)
PROXY_ACCOUNT_ERROR_MARKERS = PROXY_EXHAUSTED_MARKERS + PROXY_AUTH_407_MARKERS


def exception_chain(exc: BaseException):
    """Walk explicit __cause__ and yt-dlp exc_info, never implicit __context__."""
    pending = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        # Implicit exception context may describe a prior provider's failure,
        # rather than the reason this operation failed.
        pending.append(current.__cause__)
        exc_info = getattr(current, "exc_info", None)
        if isinstance(exc_info, tuple) and len(exc_info) > 1:
            pending.append(exc_info[1])


def is_proxy_exhausted_error(exc: BaseException) -> bool:
    """True when a proxy explicitly reports exhausted traffic/balance."""
    for error in exception_chain(exc):
        message = str(error).lower()
        if any(marker in message for marker in PROXY_EXHAUSTED_MARKERS):
            return True
    return False


def is_proxy_account_error(exc: BaseException) -> bool:
    """True when a proxy rejects requests due to exhausted traffic or auth (HTTP 407)."""
    for error in exception_chain(exc):
        message = str(error).lower()
        if any(marker in message for marker in PROXY_ACCOUNT_ERROR_MARKERS):
            return True
    return False


def _cooldown_key(prefix: str, provider: str) -> str:
    return f"{prefix}:cooldown:{provider}"


def _clear_local_cooldowns() -> None:
    with _cooldown_lock:
        _local_cooldowns.clear()
        _bare_407_strikes.clear()


def _mark_provider_exhausted(prefix: str, provider: str, exc: BaseException) -> None:
    now = time.monotonic()
    key = (prefix, provider)
    if is_proxy_exhausted_error(exc):
        cooldown_seconds = _PROVIDER_COOLDOWN_SECONDS
    else:
        # Bare 407 (without TRAFFIC_EXHAUSTED) requires two strikes within the
        # strike window before tripping a shorter cooldown, avoiding false trips
        # on isolated bad-targeting or transient auth hiccups.
        with _cooldown_lock:
            cutoff = now - _BARE_407_STRIKE_WINDOW_SECONDS
            strikes = [ts for ts in _bare_407_strikes.get(key, []) if ts >= cutoff]
            strikes.append(now)
            _bare_407_strikes[key] = strikes
            if len(strikes) < _BARE_407_STRIKES_REQUIRED:
                logger.warning(
                    "youtube_proxy_407_strike provider=%s strikes=%s/%s error_type=%s",
                    provider, len(strikes), _BARE_407_STRIKES_REQUIRED, type(exc).__name__,
                )
                return
            _bare_407_strikes.pop(key, None)
        cooldown_seconds = _BARE_407_COOLDOWN_SECONDS
    with _cooldown_lock:
        _local_cooldowns[key] = now + cooldown_seconds
    try:
        _sync_redis().setex(_cooldown_key(prefix, provider), cooldown_seconds, "1")
    except Exception:
        logger.warning("YouTube proxy cooldown write failed provider=%s", provider)
    logger.error(
        "youtube_proxy_provider_exhausted provider=%s cooldown_seconds=%s error_type=%s",
        provider, cooldown_seconds, type(exc).__name__,
    )


def _is_provider_in_cooldown(prefix: str, provider: str) -> bool:
    now = time.monotonic()
    with _cooldown_lock:
        if _local_cooldowns.get((prefix, provider), 0.0) > now:
            return True
    try:
        val = _sync_redis().get(_cooldown_key(prefix, provider))
    except Exception:
        return False
    if val in (b"1", "1"):
        with _cooldown_lock:
            _local_cooldowns[(prefix, provider)] = now + _LOCAL_REDIS_CACHE_SECONDS
        return True
    return False


async def _is_provider_in_cooldown_async(redis, prefix: str, provider: str) -> bool:
    now = time.monotonic()
    with _cooldown_lock:
        if _local_cooldowns.get((prefix, provider), 0.0) > now:
            return True
    try:
        val = await redis.get(_cooldown_key(prefix, provider))
    except Exception:
        return False
    if val in (b"1", "1"):
        with _cooldown_lock:
            _local_cooldowns[(prefix, provider)] = now + _LOCAL_REDIS_CACHE_SECONDS
        return True
    return False

ADMIT = """
local existing = redis.call('HGET', KEYS[2], 'sequence')
if existing then return tonumber(existing) end
if redis.call('HGET', KEYS[1], 'status') ~= 'active' then return 0 end
local count = tonumber(redis.call('HGET', KEYS[1], 'admitted') or '0')
if count >= 30 then return 0 end
count = count + 1
redis.call('HSET', KEYS[1], 'admitted', count)
if count == 30 then redis.call('HSET', KEYS[1], 'status', 'draining') end
redis.call('HSET', KEYS[2], 'sequence', count, 'task_id', ARGV[1],
           'admitted_at', ARGV[2], 'active_provider', 'geonode')
redis.call('ZADD', KEYS[3], count, ARGV[1])
return count
"""


@dataclass
class Route:
    prefix: str
    task_id: str
    sequence: int
    template: str
    active: str = "geonode"
    lock: object = field(default_factory=threading.Lock)

    @property
    def key(self):
        return self.prefix + ":job:" + self.task_id


@functools.lru_cache(maxsize=1)
def _sync_redis():
    import redis
    from .config import get_config
    c = get_config()
    return redis.Redis(host=c.redis_host, port=c.redis_port,
                       password=c.redis_password, socket_connect_timeout=1,
                       socket_timeout=1)


def _country_history_key() -> str | None:
    route = _route.get()
    provider = _provider.get()
    if route is None or provider is None:
        return None
    return f"{route.prefix}:region-successes:{provider}"


def recent_country_successes() -> Counter[str]:
    """Count recent media recoveries, independently for each proxy provider."""
    key = _country_history_key()
    if key:
        try:
            values = _sync_redis().lrange(key, 0, 99)
            return Counter(v.decode("ascii") if isinstance(v, bytes) else v for v in values)
        except Exception:
            logger.warning("Could not read YouTube region history")
    return Counter()


def record_country_success(country: str) -> None:
    key = _country_history_key()
    if key:
        try:
            pipe = _sync_redis().pipeline(transaction=True)
            pipe.lpush(key, country)
            pipe.ltrim(key, 0, 99)
            pipe.expire(key, 604800)
            pipe.execute()
        except Exception:
            logger.warning("Could not save YouTube region history")


def _record(route, event, **values):
    """Metrics must never turn a successful download into a job failure."""
    try:
        values.update(event=event, timestamp=time.time(), task_id=route.task_id,
                      sequence=route.sequence)
        with route.lock:
            p = _sync_redis().pipeline(transaction=True)
            p.rpush(route.prefix + ":events", json.dumps(values))
            if os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER") in {"geonode", "dataimpulse"}:
                p.ltrim(route.prefix + ":events", -10000, -1)
                p.expire(route.prefix + ":events", 604800)
            if event == "provider_call":
                name = values["provider"]
                p.hincrby(route.key, name + "_bytes", values["bytes"])
                p.hincrbyfloat(route.key, name + "_seconds", values["seconds"])
                p.hincrby(route.key, name + "_calls", 1)
                if not values["success"]:
                    p.hincrby(route.key, name + "_failed_calls", 1)
            elif event == "fallback":
                p.hset(route.key, mapping={"active_provider": values.get("provider", "dataimpulse"),
                                          "fallback": "1"})
            if os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER") in {"geonode", "dataimpulse"}:
                p.expire(route.key, 604800)
            p.execute()
    except Exception:
        logger.warning("YouTube trial metric write failed task_id=%s", route.task_id)


def trial_config(config):
    route = _route.get()
    if route is None or (_provider.get() or route.active) != "geonode":
        return config
    result = copy.copy(config)
    result.youtube_proxy_url = route.template
    return result


def trial_log(function):
    @functools.wraps(function)
    def wrapped(**kwargs):
        route = _route.get()
        if route is not None and kwargs.get("provider") == "yt_dlp_proxy":
            provider = _provider.get() or route.active
            kwargs["provider"] = "yt_dlp_" + provider
            _record(route, "attempt", provider=provider,
                    kind=kwargs.get("kind"), outcome=kwargs.get("outcome"),
                    bytes=int(kwargs.get("nbytes", 0)))
        return function(**kwargs)
    return wrapped


def trial_retry(function):
    @functools.wraps(function)
    def wrapped(operation, **kwargs):
        route = _route.get()
        if route is None:
            if os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER") not in {"geonode", "dataimpulse"}:
                return function(operation, **kwargs)
            try:
                route = Route(os.environ["YOUTUBE_PROXY_TRIAL_PREFIX"],
                              kwargs.get("task_id") or "standalone-" + uuid.uuid4().hex,
                              0, _template(), active=os.environ["YOUTUBE_PROXY_DEFAULT_PROVIDER"])
            except Exception:
                return function(operation, **kwargs)
            token = _route.set(route)
            try:
                return wrapped(operation, **kwargs)
            finally:
                _route.reset(token)
        budget = kwargs["budget"]
        primary = os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER", "geonode")
        secondary = "dataimpulse" if primary == "geonode" else "geonode"
        provider = route.active
        skipped_for_cooldown = False
        if _is_provider_in_cooldown(route.prefix, provider):
            alt = "dataimpulse" if provider == "geonode" else "geonode"
            if not _is_provider_in_cooldown(route.prefix, alt):
                provider = alt
                skipped_for_cooldown = True
        tried: set[str] = set()
        fallback_error_type: str | None = None
        while True:
            tried.add(provider)
            token = _provider.set(provider)
            before, started, success = budget.snapshot(), time.monotonic(), False
            try:
                result = function(operation, **kwargs)
                success = True
                # Only pin a fallback provider in Redis when we actually failed
                # over after trying route.active, never when route.active was
                # merely bypassed during a temporary cooldown.
                if provider != route.active and not skipped_for_cooldown:
                    route.active = provider
                    _record(route, "fallback", provider=provider,
                            error_type=fallback_error_type or "recovered")
                return result
            except Exception as exc:
                account_error = is_proxy_account_error(exc)
                if account_error:
                    _mark_provider_exhausted(route.prefix, provider, exc)
                terminal = any(c.__name__ in {"DownloadBudgetExceeded", "TransferStopped"}
                               for c in type(exc).__mro__)
                exhausted = budget.limit > 0 and budget.snapshot() >= budget.limit
                other = "dataimpulse" if provider == "geonode" else "geonode"
                if account_error:
                    # An exhausted/407 provider always fails over to the other
                    # provider (including pinned secondary -> healthy primary).
                    next_provider = other
                elif provider == primary:
                    next_provider = secondary
                else:
                    next_provider = None
                if (
                    next_provider is None
                    or next_provider in tried
                    or terminal
                    or exhausted
                    or _is_provider_in_cooldown(route.prefix, next_provider)
                ):
                    raise
                # Preserve the same shared byte budget. Try the alternate provider
                # without pinning active_provider in Redis until it succeeds.
                fallback_error_type = type(exc).__name__
                skipped_for_cooldown = False
                _record(route, "fallback_attempt", provider=next_provider, error_type=fallback_error_type)
                provider = next_provider
            finally:
                # The provider ContextVar still identifies this attempt even
                # after route.active has changed for the next iteration.
                _record(route, "provider_call", provider=_provider.get(),
                        success=success, bytes=max(0, budget.snapshot() - before),
                        seconds=round(time.monotonic() - started, 4))
                _provider.reset(token)
    return wrapped


def _template():
    secret = json.loads(Path(os.environ["YOUTUBE_PROXY_TRIAL_SECRET_FILE"]).read_text())
    template = secret["GEONODE_PROXY_URL"]
    parsed = urlsplit(template)
    if parsed.scheme != "http" or parsed.hostname != "proxy.geonode.io" or not parsed.password:
        raise ValueError("Invalid primary proxy configuration")
    return template


async def run_trial_job(function, redis, trial_task_id, trial_source_type, **kwargs):
    task_id, source_type = trial_task_id, trial_source_type
    prefix = os.environ.get("YOUTUBE_PROXY_TRIAL_PREFIX", "")
    if not prefix or source_type != "youtube":
        return await function(**kwargs)
    try:
        template = _template()
        job_key = prefix + ":job:" + task_id
        if os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER") in {"geonode", "dataimpulse"}:
            sequence = 0
        else:
            sequence = await redis.eval(ADMIT, 3, prefix, job_key, prefix + ":jobs",
                                        task_id, str(time.time()))
    except Exception:
        logger.warning("YouTube trial admission unavailable; using normal proxy task_id=%s", task_id)
        return await function(**kwargs)
    if not sequence and os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER") not in {"geonode", "dataimpulse"}:
        return await function(**kwargs)
    try:
        active = await redis.hget(job_key, "active_provider")
    except Exception:
        active = b"dataimpulse"
    if isinstance(active, bytes):
        active = active.decode()
    default_provider = os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER", "geonode")
    chosen = active if active in {"geonode", "dataimpulse"} else default_provider
    if await _is_provider_in_cooldown_async(redis, prefix, chosen):
        alt = "dataimpulse" if chosen == "geonode" else "geonode"
        if not await _is_provider_in_cooldown_async(redis, prefix, alt):
            chosen = alt
    route = Route(prefix, task_id, int(sequence), template, active=chosen)
    token = _route.set(route)
    started = time.monotonic()
    result, failure = None, None
    logger.info("YouTube proxy routing provider=%s sequence=%s task_id=%s", route.active, sequence, task_id)
    try:
        try:
            await redis.hset(job_key, mapping={"last_started_at": str(time.time()),
                                              "worker_status": "running"})
        except Exception:
            logger.warning("YouTube trial start metric write failed task_id=%s", task_id)
        result = await function(**kwargs)
        return result
    except BaseException as exc:
        failure = type(exc).__name__
        raise
    finally:
        _route.reset(token)
        try:
            await redis.hset(job_key, mapping={
                "worker_status": "raised" if failure else "returned",
                "exception_type": failure or "",
                "last_finished_at": str(time.time()),
                "last_worker_seconds": str(round(time.monotonic() - started, 4)),
            })
            if failure and failure not in {"CancelledError", "KeyboardInterrupt", "TaskRunBusy"}:
                # Clear pinned fallback provider on real task failures so
                # subsequent manual retries start fresh on the primary proxy.
                await redis.hdel(job_key, "active_provider")
            if os.environ.get("YOUTUBE_PROXY_DEFAULT_PROVIDER") in {"geonode", "dataimpulse"}:
                await redis.expire(job_key, 604800)
        except Exception:
            logger.warning("YouTube trial final metric write failed task_id=%s", task_id)

"""Opt-in timings for local pipeline profiling, without media or prompt payloads."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from functools import wraps
import logging
import os
from time import perf_counter

logger = logging.getLogger(__name__)


def enabled() -> bool:
    return os.getenv("PIPELINE_PROFILE", "").lower() in {"1", "true", "yes"}


@contextmanager
def stage(name: str):
    """Measure inclusive wall time; nested or concurrent durations are not additive."""
    if not enabled():
        yield
        return
    started = perf_counter()
    outcome = {"value": "returned"}
    try:
        yield outcome
    except asyncio.CancelledError:
        outcome["value"] = "cancelled"
        raise
    except BaseException:
        outcome["value"] = "exception"
        raise
    finally:
        try:
            logger.info("pipeline_stage", extra={
                "pipeline_stage": name,
                "pipeline_elapsed_ms": round((perf_counter() - started) * 1000, 3),
                "pipeline_outcome": outcome["value"],
            })
        except Exception:
            # Profiling cannot turn a successful media operation into a failure.
            pass


def profile_async(name: str):
    def decorate(fn):
        @wraps(fn)
        async def wrapped(*args, **kwargs):
            with stage(name):
                return await fn(*args, **kwargs)
        return wrapped
    return decorate

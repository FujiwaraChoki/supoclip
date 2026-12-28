"""Pixabay video search and ID lookup for self-hosted B-roll."""

import asyncio
import hashlib
import json
import logging
from typing import Any

import aiohttp
from redis.exceptions import RedisError

from .workers.job_queue import JobQueue

logger = logging.getLogger(__name__)
API_URL = "https://pixabay.com/api/videos/"
VIDEO_PREFIX = "https://cdn.pixabay.com/video/"
CACHE_SECONDS = 24 * 3600


def _normalize(hit: dict) -> dict | None:
    """Map Pixabay's named sizes to the renditions used by the clip and editor pickers."""
    sizes = hit.get("videos")
    if not isinstance(sizes, dict):
        return None
    files = []
    for size in sizes.values():
        if not isinstance(size, dict) or not str(size.get("url")).startswith(VIDEO_PREFIX):
            continue
        try:
            width, height = int(size["width"]), int(size["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if width > 0 and height > 0:
            files.append({"width": width, "height": height, "link": size["url"]})
    if not files:
        return None
    try:
        video_id, duration = int(hit["id"]), int(hit["duration"])
    except (KeyError, TypeError, ValueError):
        return None
    if video_id <= 0 or duration <= 0:
        return None
    largest = max(files, key=lambda f: f["width"] * f["height"])
    preview = sizes.get("small") or sizes.get("medium") or sizes.get("large")
    return {
        "provider": "pixabay",
        "id": video_id,
        "duration": duration,
        "width": largest["width"],
        "height": largest["height"],
        "tags": str(hit.get("tags") or "").split(","),
        "url": hit.get("pageURL") or f"https://pixabay.com/videos/id-{video_id}/",
        "image": preview.get("thumbnail") if isinstance(preview, dict) else None,
        "user": {"name": hit.get("user")},
        "video_files": files,
    }


async def _request(params: dict) -> tuple[int, int, dict]:
    # The key travels in the query string. Avoid HTTP clients that log request URLs at INFO.
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as client:
        async with client.get(API_URL, params=params, allow_redirects=False) as response:
            if response.status == 429:
                reset = response.headers.get("X-RateLimit-Reset", "")
                return 429, int(reset) if reset.isdigit() else 60, {}
            return response.status, 0, await response.json() if response.status == 200 else {}


async def fetch_page(api_key: str | None, **params: Any) -> tuple[list[dict], bool]:
    """Share the required 24-hour cache and quota cooldown across API and workers."""
    if not api_key:
        return [], False
    scope = hashlib.sha256(api_key.encode()).hexdigest()[:24]
    prefix = f"supoclip:pixabay:{scope}:"
    if "q" in params:
        params["q"] = params["q"].lower()
    key = prefix + "page:" + hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    try:
        pool = await JobQueue.get_pool()
        cached, paused = await pool.mget(key, prefix + "paused")
        if cached:
            results, has_more = json.loads(cached)
            return results, has_more
        if paused:
            return [], False
        status, reset, data = await _request({"key": api_key, "safesearch": "true", **params})
        if status == 429:
            await pool.setex(prefix + "paused", max(1, reset), "1")
        if status != 200:
            logger.warning("Pixabay returned HTTP %s", status)
            return [], False
        hits = data.get("hits") if isinstance(data, dict) else None
        if not isinstance(hits, list):
            return [], False
        results = [video for hit in hits if isinstance(hit, dict) and (video := _normalize(hit))]
        # Pagination tracks raw hits, including videos without usable renditions.
        per_page = params.get("per_page", 0)
        total = data.get("totalHits")
        has_more = bool(per_page and len(hits) == per_page)
        if per_page and isinstance(total, int):
            has_more = params.get("page", 1) * per_page < total
        try:
            await pool.setex(key, CACHE_SECONDS, json.dumps([results, has_more]))
        except (RedisError, OSError) as exc:
            logger.warning("Could not cache Pixabay results (%s)", type(exc).__name__)
        return results, has_more
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, RedisError, ValueError) as exc:
        logger.warning("Pixabay unavailable (%s)", type(exc).__name__)
        return [], False

"""Live and still-processing streams: say what they are instead of "couldn't verify its length".

A livestream has no final length, so it can't be charged or clipped yet. When
the metadata says so (yt-dlp's ``live_status``/``is_live``, the Data API's
``liveBroadcastContent``), the API answers 422 ``SOURCE_IS_LIVE`` or
``SOURCE_PROCESSING`` with a next step. A missing length without that signal
keeps the hedged ``VIDEO_DURATION_UNAVAILABLE``.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# yt-dlp ``live_status`` values, normalized from the Data API too.
LIVE = "is_live"
UPCOMING = "is_upcoming"
POST_LIVE = "post_live"

NO_MINUTES = "No minutes were used."


def live_state(metadata: Optional[Dict[str, Any]]) -> Optional[str]:
    """``is_live``, ``is_upcoming`` or ``post_live`` when the source isn't a finished recording."""
    metadata = metadata or {}
    status = str(metadata.get("live_status") or "").strip().lower()
    if status in {LIVE, UPCOMING, POST_LIVE}:
        return status
    if metadata.get("is_live") is True:
        return LIVE
    return None


def live_source_detail(
    platform: str,
    state: str = LIVE,
    *,
    channel: Optional[str] = None,
    videos_url: Optional[str] = None,
) -> Dict[str, Any]:
    """422 ``SOURCE_IS_LIVE``: a stream that is on air (or not started), or a channel link."""
    if channel:
        message = (
            f"That's a {platform} channel link, which plays the live stream. "
            f"Paste a link to a past broadcast from {videos_url or 'its videos page'} instead. {NO_MINUTES}"
        )
    elif state == UPCOMING:
        message = (
            f"This {platform} stream hasn't started yet. Clip it after it ends, "
            f"once the recording is up. {NO_MINUTES}"
        )
    else:
        message = (
            f"This {platform} stream is still live, so its recording isn't finished. "
            f"Clip it after the stream ends. {NO_MINUTES}"
        )
    detail: Dict[str, Any] = {
        "code": "SOURCE_IS_LIVE",
        "message": message,
        "platform": platform,
        "live_status": UPCOMING if state == UPCOMING and not channel else LIVE,
    }
    if channel:
        detail["channel"] = channel
    if videos_url:
        detail["videos_url"] = videos_url
    return detail


def processing_source_detail(platform: str) -> Dict[str, Any]:
    """422 ``SOURCE_PROCESSING``: the stream ended but the platform is still preparing the recording."""
    return {
        "code": "SOURCE_PROCESSING",
        "message": (
            f"{platform} is still processing this stream's recording. Long streams can take "
            f"a few hours. Try again once it's done. {NO_MINUTES}"
        ),
        "platform": platform,
        "live_status": POST_LIVE,
    }


def detail_for_state(platform: str, state: str) -> Dict[str, Any]:
    if state == POST_LIVE:
        return processing_source_detail(platform)
    return live_source_detail(platform, state)

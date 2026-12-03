"""LongCut's side of the transcripts shared with SupoClip (``src.shared_transcripts``).

Before transcribing a YouTube video, LongCut looks for what SupoClip (or an earlier LongCut job) already
transcribed of it: the shared store, and SupoClip's own cache beside a video it downloaded whole. It transcribes
only the stretches nobody has, joins them in, and stores the result for the next job, all before choosing cuts.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Optional

log = logging.getLogger("longcut")

# SupoClip's media volume, mounted read-only (docker-compose.yml): its whole-video caches live there.
SUPOCLIP_UPLOADS = Path(os.getenv("LONGCUT_SUPOCLIP_UPLOADS", "/app/uploads"))


def _store():
    try:
        from src import shared_transcripts

        return shared_transcripts if shared_transcripts.shared_dir() and shared_transcripts.provider_has_words() else None
    except Exception:  # noqa: BLE001 - an older backend without the module: no sharing
        return None


def supoclip_cache(key: str, duration: Optional[float]) -> Optional[tuple[dict, list[tuple[float, float]]]]:
    """SupoClip's word timings for a video it transcribed, on the original timeline, with what they cover."""
    cache = SUPOCLIP_UPLOADS / f"{key}.transcript_cache.json"
    if not cache.is_file():
        return None
    try:
        payload = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not payload.get("words"):
        return None
    timeline = cache.with_name(f"{key}.timeline.json")
    if timeline.is_file():
        # A file of some parts of the video: words are on its own timeline.
        try:
            from src.youtube_source import load_time_map, unshift_transcript

            time_map = load_time_map(cache.with_name(f"{key}.mp4"))
            if time_map is None or not time_map.spans:
                return None
            spans = [(s.original_start, s.original_end) for s in time_map.spans]
            return unshift_transcript(payload, time_map), spans
        except Exception:  # noqa: BLE001
            return None
    video = next((p for p in cache.parent.glob(f"{key}.*") if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov", ".m4v"}), None)
    length = None
    if video is not None:
        try:
            from src.media.ffmpeg import ffprobe_duration

            length = ffprobe_duration(video)
        except Exception:  # noqa: BLE001
            length = None
    if not length:
        return None  # can't tell what it covers
    if duration and abs(length - duration) > 3.0:
        return None
    return payload, [(0.0, float(length))]


def reuse(video: Path, source_url: Optional[str], duration: Optional[float]) -> Optional[dict]:
    """The whole video's transcript from what is already stored, transcribing only the missing stretches."""
    store = _store()
    key = store.video_key(source_url) if store else None
    if not key or not duration:
        return None
    if store.load(key) is None:
        found = supoclip_cache(key, duration)
        if found:
            log.info("Found SupoClip's transcript of this video; sharing it.")
            store.save(key, found[0], found[1], duration=duration)
    try:
        return store.transcript_for(key, video, (0.0, float(duration)), duration=duration, on_progress=log.info)
    except Exception as error:  # noqa: BLE001 - fall back to one full transcription
        log.info("Couldn't reuse the stored transcript (%s); transcribing the whole video.", str(error).splitlines()[0])
        return None


def remember(source_url: Optional[str], data: dict, duration: Optional[float]) -> None:
    """Store LongCut's transcript of the whole video for SupoClip and later jobs."""
    store = _store()
    key = store.video_key(source_url) if store else None
    if not key or not duration or not data.get("words"):
        return
    entry = store.load(key)
    if entry and not store.gaps(entry["covered"], 0.0, float(duration)):
        return  # already all there
    store.save(key, data, [(0.0, float(duration))], duration=duration)

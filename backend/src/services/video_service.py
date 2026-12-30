"""
Video service - handles video processing business logic.
"""

import asyncio
import copy
import inspect
import math
import os
import shutil
import tempfile
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable, Awaitable
import logging
import json
import subprocess
import time
import uuid
from functools import partial

from ..stream_transfer import run_stream_download
from ..utils.async_helpers import run_in_thread
from ..download_progress import (
    DownloadRecovery,
    ProgressCallback,
    report_download_recovery,
    run_download_in_thread,
)
from ..repositories.minute_usage_repository import charged_duration
from ..youtube_utils import (
    async_get_youtube_video_info,
    async_get_youtube_video_title,
    cleanup_downloaded_files,
    download_youtube_video,
    get_youtube_video_id,
)
from ..youtube_proxy import (
    ByteBudget,
    DownloadBudgetExceeded,
    PartialDownloadUnavailable,
    YouTubeAgeRestrictedError,
    YouTubeGeoRestrictedError,
    proxy_configured,
    public_download_error,
)
from ..youtube_source import (
    cached_full_media,
    download_analysis_source,
    materialize_clip_source,
    resolve_full_youtube_download,
    copy_transcript_sidecar,
    download_range_audio,
    load_time_map,
    local_ranges_for,
    persist_cache_sidecar,
    preserve_geo_restriction,
)
from ..video_utils import (
    get_video_transcript,
    create_clips_with_transitions,
    create_optimized_clip,
    load_cached_transcript_data,
    parse_timestamp_to_seconds,
    build_keep_ranges_from_source_ranges,
    build_clip_signal_summary,
    keep_ranges_transcript_text,
    seconds_to_mmss,
    get_transcript_text_in_range,
    get_absolute_words_in_range,
    fx_broll_windows,
    fx_junctions,
    clip_output_path,
    rendered_clip_info,
    save_render_timeline,
    save_fx_render,
    FX_HOOK_WINDOW_START,
)
from ..edit_fx import assets as fx_assets
from ..edit_fx.beats import (
    heuristic_beats,
    reanchor_beats,
    timeline_hash as beats_timeline_hash,
    words_hash,
    words_with_timing,
)
from ..edit_fx.beats_llm import plan_beats
from ..edit_fx.compat import known_fields, log_dropped
from ..edit_fx.contracts import EditBeats, EditStyle, FxPlan
from ..edit_fx.jobs import FxJob, fx_active
from ..edit_fx.pacing import paced_cleanup
from ..edit_fx import env as fx_env
from ..media import final_look, render_check, silent, story, tighten as tightening
from ..media.reveal import HIDDEN
from ..media.story_board import LeftOut
from ..edit_fx.reactions import attach_reactions, ensure_reaction_file, reactions_available
from ..edit_fx.resolver import ResolveInput, resolve
from ..edit_fx.rng import plan_seed
from ..edit_fx.settings import read_edit_style
from ..media.common import hook_title_window
from ..media.fx_chain import FxRenderInput
from ..media import quiet
from ..media.source_music import needs_no_song
from ..broll import BRollSession, broll_configured, broll_overlays_for, plan_clip_broll
from ..clip_source_map import (
    save_clip_vertical_layout,
    normalize_source_ranges,
)
from ..ai import (
    get_most_relevant_parts_by_transcript,
    hook_title_for_speech,
    max_final_clips_for_duration,
    sanitize_hook_title,
    short_source_speech_bounds,
)
from ..clip_openings import OPENING_HOOK_PENALTY, opening_text_issue, review_opening
from ..clip_duration import clip_duration
from ..transcription_profile import transcription_profile
from ..config import get_config
from ..workflows.contracts import PlanCache, PlanContext, WorkflowResult, WorkflowSpec
from ..workflows.durations import workflow_budget
from ..workflows.language import title_script_mismatch
from ..media.fallback_window import SCAN_SECONDS as FALLBACK_SCAN_SECONDS, fallback_span
from ..media.source_limits import (
    exceeds_output_limits,
    normalize_source_media,
    probe_media_duration,
    probe_video_geometry,
)
_DEFAULT_NORMALIZE_SOURCE_MEDIA = normalize_source_media
from ..media.upload_ingest import (
    materialize_stored_upload,
    persist_local_upload,
    read_upload_reference,
    upload_needs_remote_copy,
)
from ..media.upload_section import fetch_upload_section
from ..media_storage import MediaStorage
from ..source_range import (
    SourceRange,
    cut_audio_range,
    private_link,
    restored_segment,
    segment_end_seconds,
    shift_segment,
)
from ..media.mp4_fragments import fragmented_mp4_duration
from ..media.ffmpeg import (
    cap_video_short_side,
    clip_thumbnail_path,
    ffprobe_duration,
    ffprobe_video_size,
    output_offsets_for_ranges,
    rendered_clip_duration,
    rendered_ranges_duration,
)
from ..media.render_ranges import (
    burned_hook_title,
    point_labels_for,
    expand_ranges_with_groups,
    output_offsets_for_junctions,
    rendered_duration,
    resolve_render_ranges,
    segment_bounds,
)
from ..media.timeline import get_words_for_keep_ranges, parse_transcript_lines, prefetch_audio_peak_times
from ..media.visual_suitability import (
    is_visually_static,
    segment_static_analysis,
    segment_static_fraction,
    segment_shows_interruption_notice,
    still_picture_shows_face,
)

_DEFAULT_SEGMENT_STATIC_FRACTION = segment_static_fraction
_DEFAULT_STILL_PICTURE_SHOWS_FACE = still_picture_shows_face
from ..stream_source import (
    PROCESSING_OPERATION,
    StreamSourceError,
    detect_stream_source,
    download_stream_audio,
    download_stream_range_audio,
    download_stream_sections,
    download_stream_video,
)

logger = logging.getLogger(__name__)
UPLOAD_URL_PREFIX = "upload://"
OPENING_CONTEXT_SECONDS = 10.0
# Published Twitch clips run up to 60 seconds. Allow for container padding.
TWITCH_CLIP_MAX_SECONDS = 61.0
# Probing an upload in storage happens inside the create-task request. Give up
# well before the proxy in front of the API (60 s) so the caller gets an answer.
UPLOAD_PROBE_TIMEOUT_SECONDS = 40


def _probe_stored_duration(signed_url: str, started: float) -> float:
    """Length of an upload in storage, within ``UPLOAD_PROBE_TIMEOUT_SECONDS`` of ``started``.

    ffprobe reads only the container headers through ranged requests, except
    for a fragmented MP4, where it reads every fragment. Its length comes from
    the last fragments instead.
    """
    duration = fragmented_mp4_duration(signed_url)
    if duration is not None:
        return duration
    remaining = UPLOAD_PROBE_TIMEOUT_SECONDS - (time.monotonic() - started)
    return ffprobe_duration(signed_url, timeout=max(1, remaining))


# --------------------------------------------------------------------------- dynamic edits planning (FINAL §6.1, §13.1)


@dataclass
class _FxPlanned:
    """A clip's resolved effects, ready for the (synchronous) renderer."""
    plan: FxPlan
    beats: Optional[EditBeats]
    words: List[Dict[str, Any]]
    timing: str
    rule: str                                  # how it was decided (logs, tests): reuse|re-resolve|reanchor|llm|heuristic|cached
    face_track: Optional[Dict[str, Any]] = None
    reaction_files: Dict[str, Path] = field(default_factory=dict)


def fx_words_for_ranges(
    transcript_data: Optional[Dict[str, Any]],
    keep_ranges: List[tuple],
    output_offsets: Optional[List[float]] = None,
) -> List[Dict[str, Any]]:
    """Words on the clip (S == E) timeline, each also carrying its source (A) times ``src_start``/``src_end``.

    The same projection as ``get_words_for_keep_ranges`` (crossfade offsets included); the A times let beats
    follow their words when a later cleanup change moves them (§13.1 re-anchoring).
    """
    if not transcript_data or not transcript_data.get("words") or not keep_ranges:
        return []
    ranges = normalize_source_ranges(keep_ranges)
    offsets = list(output_offsets) if output_offsets is not None else output_offsets_for_ranges(ranges)
    words: List[Dict[str, Any]] = []
    for (keep_start, keep_end), offset in zip(ranges, offsets):
        for word in get_absolute_words_in_range(transcript_data, keep_start, keep_end):
            words.append({
                "text": word["text"],
                "start": round(offset + (word["start"] - keep_start), 3),
                "end": round(offset + (word["end"] - keep_start), 3),
                "src_start": round(float(word["start"]), 3),
                "src_end": round(float(word["end"]), 3),
            })
    return words


def fx_lines_for_ranges(
    transcript_data: Optional[Dict[str, Any]],
    keep_ranges: List[tuple],
    output_offsets: Optional[List[float]] = None,
) -> List[Dict[str, Any]]:
    """Caption lines ``[{start, end, text}]`` on the clip timeline from the cached utterances (ms).

    Used for approximate word timing when a provider gave no usable word times (G12): an utterance belongs to the
    kept range holding its midpoint and is clipped to it.
    """
    if not transcript_data or not keep_ranges:
        return []
    ranges = normalize_source_ranges(keep_ranges)
    offsets = list(output_offsets) if output_offsets is not None else output_offsets_for_ranges(ranges)
    lines: List[Dict[str, Any]] = []
    for utterance in transcript_data.get("utterances") or []:
        try:
            start = float(utterance.get("start")) / 1000.0
            end = float(utterance.get("end")) / 1000.0
        except (TypeError, ValueError):
            continue
        text = str(utterance.get("text") or "").strip()
        if not text or end <= start:
            continue
        middle = (start + end) / 2.0
        for (keep_start, keep_end), offset in zip(ranges, offsets):
            if keep_start <= middle < keep_end:
                lines.append({
                    "start": round(offset + max(start, keep_start) - keep_start, 3),
                    "end": round(offset + min(end, keep_end) - keep_start, 3),
                    "text": text,
                    # A times of the clipped line: approximate words get A times too, so beats can re-anchor.
                    "src_start": round(max(start, keep_start), 3),
                    "src_end": round(min(end, keep_end), 3),
                })
                break
    return lines


def with_original_source_times(items: List[Dict[str, Any]], time_map) -> List[Dict[str, Any]]:
    """``src_start``/``src_end`` moved from a section download's local timeline to the original source.

    A partial YouTube download is a concatenation of sections, so its transcript is shifted onto the local file.
    Beats keep A times in the original video, so a later re-render (another download, the full source) re-anchors.
    """
    if time_map is None:
        return items
    out: List[Dict[str, Any]] = []
    for item in items:
        copied = dict(item)
        for key in ("src_start", "src_end"):
            if copied.get(key) is not None:
                copied[key] = round(float(time_map.to_original(float(copied[key]))), 3)
        out.append(copied)
    return out


def _fx_timeline_hash(keep_ranges: List[tuple], output_offsets: Optional[List[float]], words: List[Dict[str, Any]],
                      time_map) -> str:
    """§13.1 ``timeline_hash`` with the ranges in the original video's time.

    A section download's ``keep_ranges`` are positions in that download, which another download of the same clip
    (another padding, more sections, the full file) lays out differently. Hashing the original-source ranges lets
    a settings re-render of such a clip reuse or re-resolve its plan (rules 2/3) instead of re-anchoring (rule 4).
    Without a time map (uploads, full downloads) the ranges are already source time and the hash is unchanged.
    """
    ranges = keep_ranges
    if time_map is not None:
        ranges = []
        for start, end in time_map.to_original_ranges([(float(a), float(b)) for a, b in keep_ranges]):
            # A range that crosses a stitched-section boundary in one download and not in another is the same
            # stretch of the original video: join pieces that touch there.
            if ranges and abs(start - ranges[-1][1]) < 1e-3:
                ranges[-1] = (ranges[-1][0], end)
            else:
                ranges.append((start, end))
    return beats_timeline_hash(ranges, output_offsets, words)


def _clip_timeline_seconds(keep_ranges: List[tuple], output_offsets: Optional[List[float]]) -> float:
    """E duration of the stage-1 render before the probe clamp (AR-M13)."""
    if output_offsets is not None:
        return rendered_duration(keep_ranges, output_offsets)
    return rendered_ranges_duration(keep_ranges)


def _beats_redis():
    """An async Redis client for the beat cache (``fx_beats:*``), or None. The cache is an optimisation only."""
    try:
        import redis.asyncio as redis_asyncio

        config = get_config()
        return redis_asyncio.Redis(
            host=config.redis_host, port=config.redis_port, password=config.redis_password,
            socket_connect_timeout=2, socket_timeout=5,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Beat cache unavailable: %s", exc)
        return None


async def _close_redis(client) -> None:
    if client is None:
        return
    try:
        await client.aclose()
    except Exception:  # noqa: BLE001
        pass


def _read_beats(raw: Any) -> Optional[EditBeats]:
    """Lenient read of stored beats (checkpoint, sidecar). None when unreadable (AI-M9: never fatal)."""
    if not raw:
        return None
    try:
        if isinstance(raw, EditBeats):
            return raw
        clean, dropped = known_fields(EditBeats, dict(raw))
        log_dropped("fx.edit_beats", dropped)
        return EditBeats.model_validate(clean)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fx_beats_unreadable (%s); planning again", exc)
        return None


def _read_plan(raw: Any) -> Optional[FxPlan]:
    if not raw:
        return None
    try:
        if isinstance(raw, FxPlan):
            return raw
        clean, dropped = known_fields(FxPlan, dict(raw))
        log_dropped("fx.edit_fx", dropped)
        return FxPlan.model_validate(clean)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fx_plan_unreadable (%s); resolving again", exc)
        return None


async def _llm_beats(words: List[Dict[str, Any]], clip_seconds: float, timing: str, language: Optional[str]) -> EditBeats:
    redis_client = _beats_redis()
    try:
        return await plan_beats(words, clip_seconds, timing=timing, language=language, redis=redis_client)
    finally:
        await _close_redis(redis_client)


def _resolve_fx(
    *,
    words: List[Dict[str, Any]],
    beats: EditBeats,
    style: EditStyle,
    template: str,
    seed: int,
    keep_ranges: List[tuple],
    output_offsets: Optional[List[float]],
    group_output_starts: Optional[List[Optional[float]]],
    broll_placements: Optional[List[Dict[str, Any]]],
    hook_title: Optional[str],
    max_clip_seconds: Optional[float],
) -> FxPlan:
    """``resolve`` with the generation inputs of FINAL §6.1.2.3 (cuts at junction centres, passage breaks, B-roll
    windows, the hook band, the built-in asset manifest). Pure apart from reading the committed manifest."""
    duration = _clip_timeline_seconds(keep_ranges, output_offsets)
    cuts, breaks = fx_junctions(keep_ranges, output_offsets, group_output_starts)
    index = fx_assets.load_index()
    return resolve(
        ResolveInput(
            words=tuple(words),
            beats=beats,
            duration=duration,
            cuts=tuple(cuts),
            passage_breaks=tuple(breaks),
            broll_windows=tuple(fx_broll_windows(broll_placements)),
            hook_window=(FX_HOOK_WINDOW_START, hook_title_window(duration)) if hook_title else None,
            max_clip_seconds=max_clip_seconds,
            sfx_variants=fx_assets.sfx_variants(),
            beds=index.beds,
            bed_lengths=index.bed_lengths,
            reactions_available=reactions_available(),
        ),
        style,
        template,
        seed,
    )


async def _attach_reaction_files(plan: FxPlan, scratch: Path) -> tuple[FxPlan, Dict[str, Path]]:
    """GIPHY reactions for the plan (when opted in and configured), downloaded into the render's ``scratch``.
    A reaction whose file is unavailable is dropped from the plan, so the sidecar describes what rendered."""
    if not any(c.kind == "reaction" for c in plan.cues):
        return plan, {}
    if plan.style.reactions and reactions_available():
        plan = await attach_reactions(plan, rng_seed=plan.seed)
    files: Dict[str, Path] = {}
    for cue in plan.cues:
        if cue.kind != "reaction":
            continue
        path = await ensure_reaction_file(cue, scratch)
        if path is not None:
            files[cue.id] = path
    missing = {c.id for c in plan.cues if c.kind == "reaction" and c.id not in files}
    if missing:
        plan = plan.model_copy(update={"cues": tuple(c for c in plan.cues if c.id not in missing)})
    return plan, files


async def _without_second_song(plan: FxPlan, video_path: Path, keep_ranges: List[tuple]) -> FxPlan:
    """``plan`` without its own music when the video plays some under the clip, or an audience is heard. A mood picked by hand stays:
    somebody asked for that song. Unreadable sound counts as music, the smaller mistake of the two."""
    if plan.music is None or plan.style.music_mood != "auto":
        return plan
    try:
        found = await run_in_thread(needs_no_song, video_path, keep_ranges)
    except Exception as exc:  # noqa: BLE001 - never costs the clip its other effects
        logger.warning("source_music_failed error=%s; adding no music", type(exc).__name__)
        found = True
    return plan.model_copy(update={"music": None}) if found else plan


async def _mood_of_silence(video_path: Path, keep_ranges: List[tuple], style: EditStyle, words: List[Dict[str, Any]], headline: str) -> Optional[str]:
    """The music for a clip in which nobody speaks and nothing is heard (``media.quiet``). None: it stays as it is."""
    from ..edit_fx import env as fx_env
    from ..media.fleece import model_key

    key = model_key()
    if not key or not fx_env.fleece_job() or not (style.active and style.music and style.graphics) or style.music_mood != "auto" or words:
        return None
    try:
        return await run_in_thread(quiet.mood, video_path, keep_ranges, headline, key, fx_env.story_model())
    except Exception as exc:  # noqa: BLE001 - then it stays silent
        logger.warning("quiet_mood_failed error=%s", type(exc).__name__)
        return None


async def _seen_finished(clip_path: Path, words: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What somebody says who sees the finished clip (``media.final_look``). None when nobody looked."""
    from ..edit_fx import env as fx_env
    from ..media.fleece import model_key

    key = model_key()
    if not key or not fx_env.final_look_enabled():
        return None
    try:
        return await run_in_thread(final_look.look, clip_path, words, key, fx_env.story_model())
    except Exception as exc:  # noqa: BLE001 - then it is delivered like any other
        logger.warning("final_look_failed error=%s", type(exc).__name__)
        return None


async def plan_clip_fx(
    *,
    video_path: Path,
    keep_ranges: List[tuple],
    output_offsets: Optional[List[float]],
    group_output_starts: Optional[List[Optional[float]]],
    style: EditStyle,
    template: str,
    task_id: str,
    clip_index: int,
    hook_title: Optional[str],
    max_clip_seconds: Optional[float],
    broll: Optional[Awaitable[List[Dict[str, Any]]]] = None,
    cached_beats: Optional[Dict[str, Any]] = None,
    stored: Optional[Dict[str, Any]] = None,
    recompute_cleanup: bool = False,
) -> tuple[_FxPlanned, List[Dict[str, Any]]]:
    """Decide a clip's effects in the async worker code (beats, resolve), never inside the sync renderer.

    ``broll`` is the clip's B-roll planning, awaited concurrently with the beat model (generation). ``stored`` holds
    a re-render's sidecar data (``edit_fx``, ``edit_beats``, ``edit_style``, ``face_track``) and applies the §13.1
    rules; ``cached_beats`` are this clip's checkpoint beats (generation retry/resume). Returns the planned effects
    and the B-roll placements.
    """
    transcript = await run_in_thread(load_cached_transcript_data, video_path)
    time_map = await run_in_thread(load_time_map, video_path)
    raw_words = with_original_source_times(fx_words_for_ranges(transcript, keep_ranges, output_offsets), time_map)
    lines = with_original_source_times(fx_lines_for_ranges(transcript, keep_ranges, output_offsets), time_map)
    words, timing = words_with_timing(raw_words, lines)
    language = (transcript or {}).get("language_code") if isinstance(transcript, dict) else None
    current_hash = _fx_timeline_hash(keep_ranges, output_offsets, words, time_map)
    clip_seconds = _clip_timeline_seconds(keep_ranges, output_offsets)
    stored = stored or {}
    seed = plan_seed(task_id, clip_index)

    stored_plan = _read_plan(stored.get("edit_fx"))
    stored_beats = _read_beats(stored.get("edit_beats"))
    stored_style = stored.get("edit_style")
    current_style = style.to_json()
    if stored_plan is not None:
        seed = stored_plan.seed

    rule = ""
    beats: Optional[EditBeats] = None
    reuse_plan: Optional[FxPlan] = None
    face_track = None
    same_timeline = stored_beats is not None and stored_beats.timeline_hash == current_hash and bool(current_hash)

    # §13.1 rule 2: nothing that shapes the plan changed → reuse it verbatim.
    if (
        stored_plan is not None
        and same_timeline
        and not recompute_cleanup
        and isinstance(stored_style, dict)
        and read_edit_style(stored_style).to_json() == current_style
        and stored_plan.template == template
    ):
        reuse_plan, beats, rule = stored_plan, stored_beats, "reuse"
        face_track = stored.get("face_track") or None
    elif same_timeline:
        # Rule 3: same timeline, another style or template → re-resolve with the stored seed (no model call).
        beats, rule = stored_beats, "re-resolve"
        face_track = stored.get("face_track") or None
    elif stored_beats is not None:
        # Rule 4: the timeline moved → beats follow their source words (swears re-derived on the new words).
        moved = reanchor_beats(stored_beats, words)
        if moved is not None:
            beats, rule = moved, "reanchor"

    async def no_broll() -> List[Dict[str, Any]]:
        return []

    cached = _read_beats(cached_beats) if beats is None and reuse_plan is None else None
    if cached is not None and cached.words_hash == words_hash(words):
        beats, rule = cached, "cached"

    if beats is None and reuse_plan is None:
        if style.active:
            # Rule 5: the beat model, concurrently with B-roll planning.
            beats, placements = await asyncio.gather(
                _llm_beats(words, clip_seconds, timing, language), broll or no_broll()
            )
            rule = "llm"
        else:
            # Rule 6 / style only: deterministic beats, no model call.
            beats, rule = heuristic_beats(words, timing=timing), "heuristic"
            placements = await (broll or no_broll())
    else:
        placements = await (broll or no_broll())

    mood = await _mood_of_silence(video_path, keep_ranges, style, words, hook_title or "") if rule == "llm" else None
    if beats is not None and mood is not None:
        beats = beats.model_copy(update={"mood": mood, "source": "llm"})
    if beats is not None:
        beats = beats.model_copy(update={"timeline_hash": current_hash})
    if reuse_plan is not None:
        plan = reuse_plan
    else:
        plan = _resolve_fx(
            words=words, beats=beats, style=style, template=template, seed=seed, keep_ranges=keep_ranges,
            output_offsets=output_offsets, group_output_starts=group_output_starts, broll_placements=placements,
            hook_title=hook_title, max_clip_seconds=max_clip_seconds,
        )
    if not words and beats is not None and beats.source == "llm" and reuse_plan is None and plan.music is not None:
        # A mood without a word is one that ``media.quiet`` chose. The song is all there is to hear: not the murmur that lies
        # under a voice, and no single whoosh over it.
        plan = plan.model_copy(update={"music": plan.music.model_copy(update={"gain_db": quiet.GAIN_DB, "duck_db": 0.0}),
                                       "cues": tuple(cue for cue in plan.cues if cue.kind != "sfx")})
    plan = await _without_second_song(plan, video_path, keep_ranges)
    logger.info(
        "fx_plan clip=%s rule=%s timing=%s beats=%d cues=%d music=%s intensity=%s template=%s",
        clip_index + 1, rule, timing, len(beats.beats) if beats else 0, len(plan.cues),
        plan.music.bed if plan.music else None, style.intensity, template,
    )
    return _FxPlanned(plan=plan, beats=beats, words=words, timing=timing, rule=rule, face_track=face_track), placements


async def _ready(value):
    return value


async def _prepare_fx_render(
    planned: _FxPlanned,
    job: FxJob,
    scratch: Path,
    beats_lock: Optional[asyncio.Lock] = None,
) -> None:
    """Checkpoint new beats and keep only reactions with a local file."""
    if planned.rule == "llm" and planned.beats is not None and job.on_beats is not None:
        # Batch clips share a checkpoint. A failed write only costs a model call on retry.
        async with beats_lock or nullcontext():
            try:
                await job.on_beats(job.clip_index, planned.beats.model_dump(mode="json"))
            except Exception as exc:
                logger.warning("Could not checkpoint the beats of clip %d: %s", job.clip_index + 1, exc)
    planned.plan, planned.reaction_files = await _attach_reaction_files(planned.plan, scratch)


async def resolve_upload_for_edit(video_service, url: str) -> Path:
    """Open an uploaded source for an existing clip.

    A real video service falls back to the session storage reference. Fakes
    that only implement the local resolver stay on that path.
    """
    opener = getattr(video_service, "resolve_stored_upload", None)
    if opener is None:
        return await run_in_thread(video_service.resolve_local_video_path, url)
    return await opener(url)


_private_link = private_link


def _sync_plan_ranges(plan: Dict[str, Any], segments: List[Dict[str, Any]]) -> None:
    """Drop the plan's recap points / trailer beats whose ranges no longer play."""
    playing = [
        (float(start), float(end))
        for segment in segments
        for start, end in segment.get("source_ranges") or []
    ]

    def plays(item_range) -> bool:
        start, end = float(item_range[0]), float(item_range[1])
        return any(abs(start - a) < 1e-3 and abs(end - b) < 1e-3 for a, b in playing)

    for key in ("points", "beats"):
        items = plan.get(key)
        if isinstance(items, list):
            plan[key] = [
                item for item in items
                if not isinstance(item, dict) or all(plays(r) for r in item.get("ranges") or [])
            ]


SCORE_KEYS = ("hook_score", "engagement_score", "value_score", "shareability_score")


def stored_segment_scores(segment: Dict[str, Any]) -> Dict[str, Any]:
    """Scores of a segment that was stored as JSON, in the shape clips are saved with.

    A checkpoint keeps the model's answer, with the scores nested under ``virality``. The shared
    analysis cache keeps the render payload, where the same scores are top-level keys. Both are
    read here, so a clip made from a cached analysis keeps its score and hook type.
    """
    virality = segment.get("virality")
    if hasattr(virality, "model_dump"):
        virality = virality.model_dump()
    if isinstance(virality, dict) and virality:
        return {
            "virality_score": virality.get("total_score", 0),
            **{key: virality.get(key, 0) for key in SCORE_KEYS},
            "hook_type": virality.get("hook_type"),
        }
    return {
        "virality_score": segment.get("virality_score") or 0,
        **{key: segment.get(key) or 0 for key in SCORE_KEYS},
        "hook_type": segment.get("hook_type"),
    }


def cached_scores_were_lost(segments: List[Any]) -> bool:
    """True for a cached analysis whose every moment carries a stored score of zero.

    Until scores were read from both stored shapes, a run that started from the cache wrote the
    analysis back with every score at zero. A moment the model picked never scores zero, and a
    starter clip for a video without speech (``fallback``) has no score to lose.
    """
    stored = [segment for segment in segments if isinstance(segment, dict) and "virality_score" in segment]
    if not stored or len(stored) != len(segments):
        return False
    return all(
        not segment.get("virality_score") and not segment.get("hook_type") and not segment.get("virality")
        for segment in stored
    )


# Clips per task whose edges the model reviews (one small call each).
EDGE_REVIEW_MAX_CLIPS = 24


class VideoService:
    """Service for video processing operations."""

    async def measure_source_duration(self, url: str, user_id: str) -> int:
        """Resolve the full source length for older/unmetered task entry paths."""
        source_type = self.determine_source_type(url)
        if source_type == "youtube":
            metadata = await asyncio.wait_for(
                async_get_youtube_video_info(url),
                timeout=get_config().youtube_preflight_timeout_seconds,
            )
            duration = (metadata or {}).get("duration")
        elif source_type in {"twitch", "kick"}:
            from ..stream_source import fetch_stream_info, PREFLIGHT_DEADLINE_SECONDS

            metadata = await asyncio.wait_for(
                run_in_thread(fetch_stream_info, url, deadline_seconds=PREFLIGHT_DEADLINE_SECONDS),
                timeout=PREFLIGHT_DEADLINE_SECONDS + 5,
            )
            duration = (metadata or {}).get("duration")
        else:
            duration = await run_in_thread(self.probe_upload_duration, url, user_id)
        return charged_duration(duration)

    @staticmethod
    def _ground_segment_text(
        segment_payload: Dict[str, Any],
        transcript_data: Optional[Dict[str, Any]],
    ) -> str:
        if not transcript_data:
            return str(segment_payload.get("text") or "").strip()

        start_time = str(segment_payload.get("start_time") or "").strip()
        end_time = str(segment_payload.get("end_time") or "").strip()
        if not start_time or not end_time:
            return str(segment_payload.get("text") or "").strip()

        start_seconds = parse_timestamp_to_seconds(start_time)
        end_seconds = parse_timestamp_to_seconds(end_time)
        if end_seconds <= start_seconds:
            return str(segment_payload.get("text") or "").strip()

        grounded_text = get_transcript_text_in_range(
            transcript_data,
            start_seconds,
            end_seconds,
        ).strip()
        return grounded_text or str(segment_payload.get("text") or "").strip()

    @staticmethod
    def _segment_words(
        transcript_data: Optional[Dict[str, Any]], start: float, end: float
    ) -> List[Dict[str, Any]]:
        """Transcript words in source seconds from ``start`` to ``end``.

        Zero-length words are kept: the opening review needs every token.
        """
        words = []
        for word in (transcript_data or {}).get("words") or []:
            word_start = float(word.get("start", 0)) / 1000.0
            if start <= word_start < end:
                words.append(
                    {
                        "text": str(word.get("text", "")),
                        "start": word_start,
                        "end": max(word_start, float(word.get("end", 0)) / 1000.0),
                    }
                )
        return sorted(words, key=lambda word: word["start"])

    @staticmethod
    async def _review_segment_edges(
        segments: List[Dict[str, Any]],
        video_path: Path,
        clip_length: str = "auto",
    ) -> List[Dict[str, Any]]:
        """Let the model check where each highlight opens and closes; store the edges it and the code agree on.

        The labels are resolved to sentences first (``media.sentence_bounds``). The model then sees the
        sentences around each edge and may move it a few sentences: to the question an opening answers, to
        the line that names "he", to the answer or the payoff a closing stops short of. ``apply_edge_review``
        accepts a move only onto a sentence edge, close by and inside the length range. The result is stored
        as ``edge_seconds`` (first word start, last word end), which the render resolves exactly. Segments
        that already carry them, or that have explicit ranges, are left alone. Any failure keeps the
        rule-based edges.
        """
        from ..ai import review_clip_edges
        from ..media.sentence_bounds import apply_edge_review, edge_review_request, resolve_units, unit_index_for

        if not get_config().clip_edge_review:
            return segments
        index = unit_index_for(video_path)
        if index is None:
            return segments
        bounds = clip_duration(clip_length)
        requests: List[Dict[str, Any]] = []
        resolved: Dict[int, tuple[int, int]] = {}
        for number, segment in enumerate(segments, start=1):
            if len(requests) >= EDGE_REVIEW_MAX_CLIPS:
                break  # best-first list: the tail is reserve that rarely renders
            if (segment.get("edge_seconds") or segment.get("source_ranges") or segment.get("keep_ranges")
                    or segment.get("hook_type") == "fallback"):
                continue
            try:
                start = parse_timestamp_to_seconds(str(segment.get("start_time") or ""))
                end = parse_timestamp_to_seconds(str(segment.get("end_time") or ""))
                units = resolve_units(index, float(start), float(end), float(bounds.maximum))
            except Exception:
                units = None
            if units is None:
                continue
            resolved[number] = units
            # What the clip is about: a leftover of the topic before, or a payoff that comes one line after
            # the cut, can only be told against it.
            requests.append(edge_review_request(
                index, units[0], units[1], number,
                title=str(segment.get("hook_title") or ""), about=str(segment.get("reasoning") or "")[:400]))
        if not requests:
            return segments
        chosen = await review_clip_edges(requests)
        moved = 0
        for number, (first, last) in resolved.items():
            segment = segments[number - 1]
            opening_id, closing_id = chosen.get(number, (first, last))
            new_first, new_last = apply_edge_review(
                index, first, last, opening_id, closing_id, float(bounds.minimum), float(bounds.maximum))
            if (opening_id, closing_id) != (new_first, new_last):
                logger.info(
                    "Edge review proposal for clip %s-%s not taken as given (asked %+d / %+d sentences, applied %+d / %+d)",
                    segment.get("start_time"), segment.get("end_time"),
                    opening_id - first, closing_id - last, new_first - first, new_last - last,
                )
            if (new_first, new_last) != (first, last):
                moved += 1
                logger.info(
                    "Edge review moved clip %s-%s: opens %d sentence(s) %s, closes %d sentence(s) %s",
                    segment.get("start_time"), segment.get("end_time"),
                    abs(new_first - first), "earlier" if new_first < first else "later",
                    abs(new_last - last), "later" if new_last > last else "earlier",
                )
                segment["start_time"] = seconds_to_mmss(math.floor(index.unit(new_first).start))
                segment["end_time"] = seconds_to_mmss(math.floor(index.unit(new_last).end))
                segment["text"] = index.text(new_first, new_last)
                hook_start = segment.get("hook_start_time")
                try:
                    if hook_start and parse_timestamp_to_seconds(str(hook_start)) < index.unit(new_first).start:
                        segment["hook_start_time"] = segment["hook_end_time"] = None
                except Exception:
                    segment["hook_start_time"] = segment["hook_end_time"] = None
            segment["edge_seconds"] = [round(index.unit(new_first).start, 3), round(index.unit(new_last).end, 3)]
        logger.info("Edge review: %d of %d clips moved", moved, len(resolved))
        return segments

    @staticmethod
    def _refine_segment_openings(
        segments: List[Dict[str, Any]],
        transcript_data: Optional[Dict[str, Any]],
        clip_length: str = "auto",
    ) -> List[Dict[str, Any]]:
        """Trim lead-in banter or fragments off each opening, or demote the clip.

        A start that only moves within limits keeps the clip's point; an
        opening that still leans on missing context loses hook points, and the
        list is re-sorted so the demoted clip no longer leads.
        """
        min_duration = clip_duration(clip_length).minimum
        # "Mas...", "Pero...", "Dar..." lean on the line before as "But..." does.
        language = (transcript_data or {}).get("language_code") if isinstance(transcript_data, dict) else None
        language = language if isinstance(language, str) else None
        penalised = False
        for segment in segments:
            # Cached analyses were reviewed when first stored; a second pass
            # would apply the penalty again.
            if segment.get("opening_reviewed"):
                continue
            segment["opening_reviewed"] = True
            try:
                start = parse_timestamp_to_seconds(str(segment.get("start_time") or ""))
                end = parse_timestamp_to_seconds(str(segment.get("end_time") or ""))
            except Exception:
                continue
            if end <= start:
                continue
            # Earlier words show where the opening sentence really starts.
            words = VideoService._segment_words(transcript_data, start - OPENING_CONTEXT_SECONDS, end)
            if words:
                review = review_opening(words, start, end, min_duration, language=language)
                issue, should_penalise = review.issue, review.penalise
                if review.start is not None and review.start <= start:
                    # The trim target is not after the stored start, so the
                    # opening stays as it is; rank it like an untrimmable one.
                    should_penalise = True
            else:
                issue = opening_text_issue(str(segment.get("text") or ""), language)
                review = None
                should_penalise = issue is not None
            if review is not None and review.start is not None and review.start > start:
                new_start = seconds_to_mmss(review.start)
                logger.info(
                    "Opening of %s-%s is %s (%r); starting at %s instead",
                    segment.get("start_time"),
                    segment.get("end_time"),
                    issue,
                    review.skipped_text,
                    new_start,
                )
                segment["start_time"] = new_start
                kept_words = VideoService._segment_words(
                    transcript_data, review.first_word_start or review.start, end
                )
                segment["text"] = " ".join(word["text"] for word in kept_words) or segment.get("text", "")
                hook_start = segment.get("hook_start_time")
                try:
                    if hook_start and parse_timestamp_to_seconds(str(hook_start)) < review.start:
                        segment["hook_start_time"] = None
                        segment["hook_end_time"] = None
                except Exception:
                    segment["hook_start_time"] = None
                    segment["hook_end_time"] = None
            if should_penalise:
                hook_score = int(segment.get("hook_score") or 0)
                reduced = max(0, hook_score - OPENING_HOOK_PENALTY)
                segment["hook_score"] = reduced
                segment["virality_score"] = max(
                    0, int(segment.get("virality_score") or 0) - (hook_score - reduced)
                )
                penalised = True
                logger.info(
                    "Opening of %s-%s still depends on missing context (%s); hook score %d -> %d",
                    segment.get("start_time"),
                    segment.get("end_time"),
                    issue,
                    hook_score,
                    reduced,
                )
        if penalised:
            # Analysis output is already best-first; a stable sort only moves
            # the demoted clips.
            segments = sorted(
                segments, key=lambda segment: int(segment.get("virality_score") or 0), reverse=True
            )
        return segments

    @staticmethod
    def _check_segment_visual_suitability(
        video_path: Path, segment: Dict[str, Any]
    ) -> tuple[Optional[float], bool, bool]:
        """Return (static_fraction, is_static, has_notice) for one candidate segment."""
        fraction: Optional[float] = None
        notice = False
        is_static = False
        try:
            start = parse_timestamp_to_seconds(str(segment.get("start_time") or ""))
            end = parse_timestamp_to_seconds(str(segment.get("end_time") or ""))
            # Planned (topic) segments are judged on what they play, not their labels.
            planned = normalize_source_ranges(segment.get("source_ranges"))
            ranges = local_ranges_for(video_path, planned or [(start, end)])
            decoded_frames = None
            if segment_static_fraction is _DEFAULT_SEGMENT_STATIC_FRACTION:
                from ..context_pool import ContextPool

                with ContextPool(max_workers=2) as sub_pool:
                    static_fut = sub_pool.submit(segment_static_analysis, video_path, ranges)
                    notice_fut = sub_pool.submit(segment_shows_interruption_notice, video_path, ranges)
                    fraction, decoded_frames = static_fut.result()
                    notice = notice_fut.result()
            else:
                fraction = segment_static_fraction(video_path, ranges)
                notice = segment_shows_interruption_notice(video_path, ranges)
            is_static = is_visually_static(fraction) or notice
            # A presenter in front of a fixed backdrop barely moves either;
            # only a held picture without a face is a card or placeholder.
            if is_static:
                has_face = (
                    still_picture_shows_face(video_path, ranges, frames=decoded_frames)
                    if (decoded_frames is not None and still_picture_shows_face is _DEFAULT_STILL_PICTURE_SHOWS_FACE)
                    else still_picture_shows_face(video_path, ranges)
                )
                if has_face:
                    logger.info(
                        "Segment %s-%s holds one picture for %.0f%% but shows a face; keeping it",
                        segment.get("start_time"),
                        segment.get("end_time"),
                        (fraction or 0.0) * 100,
                    )
                    is_static = False
        except Exception as exc:
            logger.warning(
                "Visual check unavailable for segment %s-%s: %s",
                segment.get("start_time"),
                segment.get("end_time"),
                exc,
            )
            is_static = False
        return fraction, is_static, notice

    @staticmethod
    def _drop_static_segments(
        video_path: Path,
        segments: List[Dict[str, Any]],
        *,
        allow_all_static: bool = True,
        status_out: Optional[Dict[str, Any]] = None,
        max_keep: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Leave out segments whose picture is one still frame (slate, card, black).

        Selection only reads the transcript, so a strong passage spoken over a
        "footage unavailable" card would otherwise lead the results. When every
        segment is static (an audio podcast with cover art), all are kept.
        When ``max_keep`` is provided, evaluates rank-ordered batches in parallel
        and stops as soon as ``max_keep`` usable segments are confirmed.
        """
        if not segments:
            if status_out is not None:
                status_out["any_notice"] = False
            return segments

        from ..context_pool import ContextPool

        parallel = (
            len(segments) > 1
            and segment_static_fraction is _DEFAULT_SEGMENT_STATIC_FRACTION
        )
        max_workers = min(8, max(2, os.cpu_count() or 4))

        def _eval_batch(batch: List[Dict[str, Any]]) -> List[tuple[Optional[float], bool, bool]]:
            if parallel and len(batch) > 1:
                with ContextPool(max_workers=min(max_workers, len(batch))) as pool:
                    return list(
                        pool.map(
                            lambda seg: VideoService._check_segment_visual_suitability(video_path, seg),
                            batch,
                        )
                    )
            return [
                VideoService._check_segment_visual_suitability(video_path, seg)
                for seg in batch
            ]

        evaluated_segments: List[Dict[str, Any]] = []
        fractions: List[Optional[float]] = []
        static: List[bool] = []
        notices: List[bool] = []

        if max_keep is not None and max_keep > 0 and max_keep < len(segments):
            cursor = 0
            kept_count = 0
            while cursor < len(segments) and kept_count < max_keep:
                needed = max_keep - kept_count
                batch = segments[cursor : cursor + needed]
                cursor += len(batch)
                results = _eval_batch(batch)
                for seg, (fraction, is_static, notice) in zip(batch, results):
                    evaluated_segments.append(seg)
                    fractions.append(fraction)
                    static.append(is_static)
                    notices.append(notice)
                    if not is_static:
                        kept_count += 1
        else:
            results = _eval_batch(segments)
            for seg, (fraction, is_static, notice) in zip(segments, results):
                evaluated_segments.append(seg)
                fractions.append(fraction)
                static.append(is_static)
                notices.append(notice)

        if status_out is not None:
            status_out["any_notice"] = any(notices)
        if not any(static):
            return evaluated_segments if max_keep is not None else segments
        if allow_all_static and all(static) and not any(notices):
            logger.warning(
                "Every selected segment shows a still picture; keeping them all "
                "because the whole source looks static"
            )
            return segments
        kept = []
        for segment, fraction, is_static in zip(evaluated_segments, fractions, static):
            if is_static:
                logger.warning(
                    "Dropping segment %s-%s: one still picture covers %.0f%% of it "
                    "(interruption card, placeholder or black)",
                    segment.get("start_time"),
                    segment.get("end_time"),
                    (fraction or 0.0) * 100,
                )
                continue
            kept.append(segment)
        return kept

    @staticmethod
    def _range_picture(video_path: Path, ranges: List[tuple]) -> tuple[bool, bool]:
        """(holds one still picture without a face, shows an interruption notice) over these source ranges."""
        local = local_ranges_for(video_path, [(float(start), float(end)) for start, end in ranges])
        fraction = segment_static_fraction(video_path, local)
        notice = segment_shows_interruption_notice(video_path, local)
        static = is_visually_static(fraction) or notice
        return static and not still_picture_shows_face(video_path, local), notice

    @staticmethod
    def _picture_is_static(video_path: Path, ranges: List[tuple]) -> bool:
        """One still picture (card, placeholder, black) over these source ranges, without a face."""
        return VideoService._range_picture(video_path, ranges)[0]

    @staticmethod
    def _log_static_parts(video_path: Path, segments: List[Dict[str, Any]]) -> None:
        """Warn about series parts that hold a still picture; parts are never dropped."""
        if not segments:
            return

        def _check(segment: Dict[str, Any]) -> tuple[Optional[bool], Optional[Exception]]:
            try:
                return (
                    bool(VideoService._picture_is_static(video_path, segment.get("source_ranges") or [])),
                    None,
                )
            except Exception as exc:
                return None, exc

        if len(segments) > 1:
            from ..context_pool import ContextPool

            workers = min(8, max(2, os.cpu_count() or 4), len(segments))
            with ContextPool(max_workers=workers) as pool:
                outcomes = list(pool.map(_check, segments))
        else:
            outcomes = [_check(segments[0])]

        for segment, (is_static, exc) in zip(segments, outcomes):
            if exc is not None:
                logger.warning(
                    "Visual check unavailable for part %s: %s", segment.get("part_number"), exc
                )
            elif is_static:
                logger.warning(
                    "Part %s holds one still picture for most of its length; keeping it",
                    segment.get("part_number"),
                )

    @staticmethod
    def _planned_play_seconds(
        video_path: Optional[Path],
        ranges: List[tuple],
        fades: List[float],
        cleanup_settings: Optional[Dict[str, Any]],
    ) -> float:
        """How long these planned ranges play once rendered: cleanup cuts and junction fades included."""
        if video_path is not None:
            try:
                local = local_ranges_for(video_path, [(float(start), float(end)) for start, end in ranges])
                if len(local) == len(ranges):
                    keep, groups = expand_ranges_with_groups(video_path, local, cleanup_settings)
                    return rendered_duration(keep, output_offsets_for_junctions(keep, groups, fades))
            except Exception as exc:
                logger.warning("Could not measure the planned edit; estimating it: %s", exc)
        return sum(float(end) - float(start) for start, end in ranges) - sum(fades)

    @staticmethod
    def _drop_static_ranges(
        video_path: Path,
        segment: Dict[str, Any],
        min_seconds: float,
        cleanup_settings: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Remove still-picture ranges from a recap or trailer when the edit can spare them.

        Only a droppable point (recap) or an escalation/context beat (trailer)
        goes, and only while at least two ranges and ``min_seconds`` of
        rendered edit remain. Essential ranges stay even when static: the one
        output is never left without its opening, its payoff or its button.
        When every range shows a still picture (an audio podcast with cover
        art) the picture says nothing about the passage, so all of them stay.
        """
        meta = dict(segment.get("workflow_meta") or {})
        items_key = "points" if "points" in meta else "beats"
        ranges = [tuple(item) for item in segment.get("source_ranges") or []]
        fades = [float(value) for value in segment.get("junction_fades") or [0.0] * max(0, len(ranges) - 1)]
        items = [dict(item) for item in meta.get(items_key) or []]
        if len(ranges) <= 2:
            return segment

        checks: List[tuple[bool, bool]] = []
        for index, item_range in enumerate(ranges):
            try:
                checks.append(VideoService._range_picture(video_path, [item_range]))
            except Exception as exc:
                logger.warning("Visual check unavailable for range %d: %s", index + 1, exc)
                checks.append((False, False))
        if not any(static for static, _ in checks):
            return segment
        if all(static for static, _ in checks) and not any(notice for _, notice in checks):
            logger.warning(
                "Every range of the edit shows a still picture; keeping them all "
                "because the whole source looks static"
            )
            return segment

        def droppable(index: int) -> bool:
            owners = [item for item in items if item.get("range_index") == index]
            if not owners:
                return False
            if items_key == "points":
                return all(bool(item.get("droppable")) for item in owners)
            return all(item.get("role") not in ("cold_open", "button") for item in owners)

        dropped = False
        for index in reversed(range(len(ranges))):
            if len(ranges) <= 2 or not checks[index][0] or not droppable(index):
                continue
            if index == 0:
                next_fades = fades[1:]
            elif index == len(ranges) - 1:
                next_fades = fades[:-1]
            else:
                # The neighbours now meet; keep the softer of the two junctions.
                next_fades = [*fades[: index - 1], max(fades[index - 1], fades[index]), *fades[index + 1:]]
            next_ranges = ranges[:index] + ranges[index + 1:]
            remaining = VideoService._planned_play_seconds(
                video_path, next_ranges, next_fades, cleanup_settings
            )
            if remaining < min_seconds:
                logger.info(
                    "Range %d holds a still picture but the edit needs it to stay in budget; keeping it",
                    index + 1,
                )
                continue
            logger.warning("Dropping range %d of the edit: it holds one still picture", index + 1)
            ranges, fades = next_ranges, next_fades
            checks = checks[:index] + checks[index + 1:]
            items = [
                {**item, "range_index": item["range_index"] - (1 if item["range_index"] > index else 0)}
                for item in items
                if item.get("range_index") != index
            ]
            dropped = True

        if not dropped:
            return segment
        meta[items_key] = items
        meta["ranges"] = [list(item) for item in ranges]
        meta["junction_fades"] = fades
        return {
            **segment,
            "source_ranges": [list(item) for item in ranges],
            "junction_fades": fades,
            "start_time": seconds_to_mmss(ranges[0][0]),
            "end_time": seconds_to_mmss(ranges[0][1]),
            "workflow_meta": meta,
        }

    @staticmethod
    async def _plan_workflow_segments(
        *,
        workflow_spec: WorkflowSpec,
        task_id: Optional[str],
        transcript: str,
        transcript_data: Optional[Dict[str, Any]],
        source_seconds: float,
        cached_analysis_json: Optional[str],
        performance_context: Optional[str],
        cleanup_settings: Optional[Dict[str, Any]],
        plan_cache: Optional[PlanCache],
        outline_cache_key: Optional[str],
        progress_callback: Optional[Callable[[int, str, str], Awaitable[None]]],
        should_cancel: Optional[Callable[[], Awaitable[bool]]],
    ) -> WorkflowResult:
        """The workflow's locked segments: from the plan cache, else from the planner."""
        from ..workflows import pipeline, units

        if plan_cache is None or not outline_cache_key:
            raise ValueError("Workflow planning needs a plan cache and an outline cache key")

        # Planners cut on word timings; a plan cached for other timings is stale.
        units_fingerprint = await run_in_thread(units.units_fingerprint, transcript_data, transcript)
        cached = WorkflowResult.from_cache_json(
            cached_analysis_json, workflow_spec.workflow, units_fingerprint
        )
        # Replan translated titles together with their copies in the plan and part metadata.
        if cached is not None and not any(
            title_script_mismatch(
                (segment.get("workflow_meta") or {}).get("title") or segment.get("hook_title") or "",
                segment.get("text") or "",
            )
            for segment in cached.segments
        ):
            logger.info("Reusing the cached %s plan", workflow_spec.workflow)
            return cached

        # Planners may report from concurrent passes; one task session serves them all.
        progress_lock = asyncio.Lock()

        async def report(percent: int, message: str) -> None:
            async with progress_lock:
                if should_cancel and await should_cancel():
                    raise Exception("Task cancelled")
                if progress_callback:
                    await progress_callback(percent, message, "processing")

        context = PlanContext(
            spec=workflow_spec,
            task_id=task_id,
            transcript_text=transcript,
            transcript_data=transcript_data,
            source_seconds=source_seconds,
            cleanup_settings=cleanup_settings or {},
            performance_context=performance_context,
            progress=report,
            plan_cache=plan_cache,
            outline_cache_key=outline_cache_key,
        )
        result = await pipeline.plan_workflow(context)
        logger.info(
            "Planned %s: %d segment(s)", workflow_spec.workflow, len(result.segments)
        )
        return result

    @staticmethod
    def _get_file_duration(path: Path) -> Optional[float]:
        """Return media duration in seconds via ffprobe, or None on failure."""
        return probe_media_duration(path)

    @staticmethod
    def _build_fallback_segment(
        video_duration: Optional[float],
        transcript: str,
        target_duration: int,
        action_span: Optional[tuple[float, float]] = None,
    ) -> Dict[str, Any]:
        """Create a bounded starter clip when AI analysis selects no segments.

        ``action_span`` is the stretch of sustained action found in a video without speech
        (``_locate_fallback_action``); without one the clip comes from the opening of the video.
        """
        fallback_duration = max(1.0, float(target_duration or 30))
        if video_duration and video_duration > 0:
            # Never past the source's end: a 24.6s video plays 0-24.6s, not 0-25s.
            fallback_duration = min(fallback_duration, float(video_duration))
        # The segment spans more than the clip will be, so the render can look at the picture and end on a
        # chapter instead of wherever the target length falls (media/fallback_window.py).
        scan_duration = max(fallback_duration, FALLBACK_SCAN_SECONDS)
        if video_duration and video_duration > 0:
            scan_duration = min(scan_duration, float(video_duration))
        scan_start = 0.0
        located = action_span is not None and action_span[1] - action_span[0] >= fallback_duration
        if located:
            scan_start, scan_duration = float(action_span[0]), float(action_span[1] - action_span[0])

        transcript_preview = " ".join((transcript or "").split())
        if len(transcript_preview) > 240:
            transcript_preview = f"{transcript_preview[:237]}..."

        return {
            # MM:SS rounds, so the labels floor to stay inside the source and
            # the render plays the exact range.
            "start_time": seconds_to_mmss(math.floor(scan_start)),
            "end_time": seconds_to_mmss(math.floor(scan_start + scan_duration)),
            "source_ranges": [[scan_start, scan_start + scan_duration]],
            "fallback_seconds": fallback_duration,
            # A stored fallback without this mark comes from the opening, and the source is searched when
            # it is read back: it may have been stored before sources were searched at all.
            **({"fallback_kind": "action"} if located else {}),
            "text": transcript_preview,
            "relevance_score": 0.25,
            "reasoning": (
                "This video has little speech to select from, so SupoClip picked its busiest stretch of action."
                if located else
                "AI analysis did not identify a strong standalone segment, "
                "so SupoClip generated the first available portion of the video."
            ),
            "virality_score": 0,
            "hook_score": 0,
            "engagement_score": 0,
            "value_score": 0,
            "shareability_score": 0,
            "hook_type": "fallback",
            "hook_title": None,
        }

    @staticmethod
    async def _locate_fallback_action(
        media_path: Path,
        video_duration: Optional[float],
        target_duration: float,
        transcript_data: Optional[Dict[str, Any]],
    ) -> Optional[tuple[float, float]]:
        """Where a video without speech has its action, to make the fallback clip from; None for its opening.

        ``media_path`` is whatever was analysed: the full video, or its sound alone when the picture is
        fetched afterwards (media/fallback_window.py). Never fails the task: the opening stands.
        """
        try:
            return await run_in_thread(
                fallback_span, media_path, video_duration, max(1.0, float(target_duration or 30)), transcript_data,
            )
        except Exception:
            logger.exception("Action search failed; the fallback clip comes from the opening")
            return None

    @staticmethod
    async def _seen_moments(
        video_path: Path, transcript_data: Optional[Dict[str, Any]], duration: Optional[float], most: int, target: float,
    ) -> List[Dict[str, Any]]:
        """Clips of a video in which hardly anybody speaks, found by looking through it (media/silent.py). Nothing when it is one that
        is told by its words, when there is no picture yet, or when no more than one clip can be found."""
        words = (transcript_data or {}).get("words") or []
        if not fx_env.story_enabled() or most < 2 or not silent.sparse(words, duration, silent.HALF_SPOKEN):
            return []
        only_seen = silent.sparse(words, duration)
        try:
            await run_in_thread(ffprobe_video_size, video_path)
        except Exception:  # noqa: BLE001 - the sound alone: the picture is fetched later
            return []
        found = await run_in_thread(silent.moments, video_path, "", most)
        if not only_seen:
            # Somebody talks now and then: their sentences have their own clips, and are not cut to pieces here.
            # What is seen between the sentences of a narrator is worth a short too.
            found = [moment if silent.wordless(words, *moment["range"]) else {**moment, "between": silent.between_words(words, *moment["range"])}
                     for moment in found if silent.wordless(words, *moment["range"]) or silent.narrated(words, *moment["range"])]
        segments = []
        for number, moment in enumerate(found if len(found) > 1 or not only_seen else []):
            start, end = moment["range"]
            segment = VideoService._build_fallback_segment(duration, "", target, action_span=(start, end))
            stands = max(0, min(10, int(moment["stands"])))
            segment.update({
                "source_ranges": [[start, end]], "fallback_kind": "action", "text": get_transcript_text_in_range(transcript_data, start, end) or "" if transcript_data else "",
                "start_time": seconds_to_mmss(math.floor(start)), "end_time": seconds_to_mmss(math.floor(end)),
                "reasoning": f"Hardly anybody speaks in this video, so SupoClip looked through it. Here one sees: {moment['seen']}"[:400],
                "relevance_score": stands / 10, "virality_score": stands * 8,
                **{score: stands * 2 for score in ("hook_score", "engagement_score", "value_score", "shareability_score")},
                silent.MOMENT_KEY: {"seen": moment["seen"], "others": [other["seen"] for i, other in enumerate(found) if i != number],
                                    **({"between": moment["between"]} if moment.get("between") else {})},
            })
            segments.append(segment)
        return segments

    @staticmethod
    def _with_seen(
        spoken: List[Dict[str, Any]], seen: List[Dict[str, Any]], transcript_data: Optional[Dict[str, Any]], duration: Optional[float],
    ) -> List[Dict[str, Any]]:
        """The clips to choose from when moments were found by looking: those alone where hardly anybody speaks, else both, the best first."""
        if not seen:
            return spoken
        if silent.sparse((transcript_data or {}).get("words") or [], duration):
            return seen
        spoken = [segment for segment in spoken if segment.get("hook_type") != "fallback"]
        return sorted([*spoken, *seen], key=lambda segment: -float(segment.get("virality_score") or 0))

    @staticmethod
    def _fallback_from_opening(segments: List[Dict[str, Any]]) -> bool:
        """True for a stored selection that is only a fallback taken from the opening of the video."""
        return bool(segments) and all(
            segment.get("hook_type") == "fallback" and segment.get("fallback_kind") != "action"
            for segment in segments
        )

    @staticmethod
    def resolve_local_video_path(url: str) -> Path:
        """Resolve uploaded-video references without exposing server filesystem paths."""
        if url.startswith(UPLOAD_URL_PREFIX):
            if url.startswith("upload://s3/"):
                storage = MediaStorage()
                return storage.local_path(storage.source_reference(url))
            filename = Path(url.removeprefix(UPLOAD_URL_PREFIX)).name
            path = Path(get_config().temp_dir) / "uploads" / filename
            if path.is_file():
                return path
            reference = read_upload_reference(path)
            if reference:
                try:
                    return MediaStorage().local_path(reference)
                except (ValueError, OSError):
                    return path
            return path
        raise ValueError("Only upload:// references are allowed for local video sources")

    async def resolve_stored_upload(self, url: str) -> Path:
        """Resolve an upload for editing, including its durable object when the local file is gone."""
        local = await run_in_thread(self.resolve_local_video_path, url)
        if local.is_file() or str(url).startswith("upload://s3/"):
            return local
        materialized = await materialize_stored_upload(url)
        if materialized is not None and materialized.is_file():
            return materialized
        return local

    @staticmethod
    def probe_upload_duration(url: str, user_id: str, storage_reference: str | None = None) -> float:
        """Read an uploaded video's length without downloading it."""
        # Checking and signing the upload count against the probe budget: a
        # store that rate-limits them is retried and can take several seconds.
        started = time.monotonic()
        if url.startswith("upload://s3/"):
            storage = MediaStorage()
            reference = storage.validate_source(url, user_id)
            return _probe_stored_duration(storage.signed_url(reference, "source.mp4", expires_in=300), started)
        path = VideoService.resolve_local_video_path(url)
        if path.is_file():
            return fragmented_mp4_duration(path) or ffprobe_duration(path)
        # Local file and sidecar are both gone. The upload session still names
        # the durable object; ffprobe reads its headers through a signed URL.
        if storage_reference:
            storage = MediaStorage()
            if storage.enabled:
                return _probe_stored_duration(storage.signed_url(storage_reference, "source.mp4", expires_in=300), started)
        return ffprobe_duration(path)

    @staticmethod
    async def download_video(
        url: str,
        task_id: Optional[str] = None,
        quality: Optional[str] = None,
        ranges: Optional[list] = None,
        budget: Optional[ByteBudget] = None,
        skip_proxy: bool = False,
        errors: Optional[list] = None,
        progress_callback: Optional[ProgressCallback] = None,
        download_progress: int = 10,
    ) -> Optional[Path]:
        """
        Download YouTube media for rendering.

        With a proxy configured, ``ranges`` downloads only those padded
        sections (reusing the cache). Otherwise this returns a full file,
        stored so later edits do not fetch it again. ``errors`` collects the
        redacted reason of each failed attempt.
        """
        logger.info(f"Starting video download: {url}")
        video_id = get_youtube_video_id(url)

        def _resolve() -> Optional[Path]:
            if not video_id:
                return None
            job_budget = budget or ByteBudget(get_config().youtube_download_max_bytes)
            bypass_proxy = skip_proxy
            section_error = None
            if ranges:
                try:
                    segments = [
                        {"start_time": start, "end_time": end}
                        for start, end in ranges
                    ]
                    return materialize_clip_source(
                        url,
                        video_id,
                        segments,
                        task_id=task_id,
                        budget=job_budget,
                        quality=quality,
                    )
                except DownloadBudgetExceeded:
                    raise
                except Exception as exc:
                    section_error = exc
                    # Only unsupported slicing warrants a full proxy attempt.
                    bypass_proxy = skip_proxy or not isinstance(exc, PartialDownloadUnavailable)
                    if errors is not None and not isinstance(exc, PartialDownloadUnavailable):
                        errors.append(public_download_error(exc))
                    logger.warning(
                        "Section download unavailable for %s, using a full file: %s",
                        video_id,
                        exc,
                    )
                    report_download_recovery(DownloadRecovery.FULL_VIDEO)
            path = resolve_full_youtube_download(
                url,
                video_id,
                lambda **kwargs: download_youtube_video(
                    url, 3, task_id, quality, errors=errors, **kwargs
                ),
                task_id=task_id,
                budget=job_budget,
                skip_proxy=bypass_proxy,
                quality=quality,
            )
            return preserve_geo_restriction(path, section_error)

        try:
            video_path = await run_download_in_thread(
                _resolve, progress_callback=progress_callback, progress=download_progress,
            )
        except DownloadBudgetExceeded:
            logger.error("YouTube download exceeded the per-job byte limit: %s", url)
            raise

        if not video_path:
            logger.error(f"Failed to download video: {url}")
            return None

        logger.info(f"Video downloaded successfully: {video_path}")
        if video_id:
            try:
                await run_in_thread(MediaStorage().restore_youtube_metadata, video_id, Path(video_path))
            except BaseException:
                await run_in_thread(cleanup_downloaded_files, video_id, source_path=Path(video_path))
                raise
        return video_path

    @staticmethod
    async def prepare_source(path: Path) -> Path:
        """Scale a local source down to at most 1080p and 60 fps.

        Plan-specific output (for example 720p) is applied later, when clips
        are rendered. This only enforces the absolute ceiling. An uploaded
        original is copied to object storage first, so the capped file can
        be stored beside that original.
        """
        from ..media.upload_ingest import ensure_local_upload_durable

        await ensure_local_upload_durable(Path(path))
        prepared = await run_in_thread(normalize_source_media, path)
        return prepared if isinstance(prepared, Path) else path

    @staticmethod
    async def _prepare_source_for_pipeline(path: Path) -> Path:
        """Ensure upload durability while deferring 4K/120fps/HDR normalization to per-clip render.

        Full-file transcoding of a 4K/60 or 4K/HDR upload takes minutes before a
        single clip starts, whereas ``render_reframed_clip_ffmpeg`` already scales
        each clip to 1080p, caps FPS at 60, and applies Hable BT.709 tone-mapping
        in one pass. Rare anamorphic sources exceeding 1080p still normalize upfront
        so layout geometry stays square-pixel accurate.
        """
        if (
            VideoService.prepare_source is not _DEFAULT_PREPARE_SOURCE
            or normalize_source_media is not _DEFAULT_NORMALIZE_SOURCE_MEDIA
        ):
            return await VideoService.prepare_source(path)
        from ..media.upload_ingest import ensure_local_upload_durable

        target = Path(path)
        await ensure_local_upload_durable(target)
        geometry = await run_in_thread(probe_video_geometry, target)
        if (
            geometry is not None
            and geometry.anamorphic
            and exceeds_output_limits(geometry.display_width, geometry.display_height, geometry.fps)
        ):
            prepared = await run_in_thread(normalize_source_media, target)
            return prepared if isinstance(prepared, Path) else target
        return target

    @staticmethod
    async def get_video_title(url: str) -> str:
        """
        Get video title asynchronously.
        Returns a default title if retrieval fails.
        """
        try:
            title = await async_get_youtube_video_title(url)
            return title or "YouTube Video"
        except Exception as e:
            logger.warning(f"Failed to get video title: {e}")
            return "YouTube Video"

    @staticmethod
    async def generate_transcript(
        video_path: Path,
        processing_mode: str = "balanced",
        source_url: Optional[str] = None,
    ) -> str:
        """
        Generate transcript from video using the configured provider
        (assemblyai, soniox, whisper, or youtube_captions).
        Runs in thread pool to avoid blocking.
        """
        logger.info(f"Generating transcript for: {video_path}")
        speech_model = "best"
        runtime_config = get_config()
        # The fast-mode model selector is only meaningful for AssemblyAI; the
        # other providers ignore it and would otherwise silently change behaviour.
        if processing_mode == "fast" and runtime_config.transcription_provider == "assemblyai":
            speech_model = runtime_config.fast_mode_transcript_model

        transcript = await run_in_thread(
            get_video_transcript, video_path, speech_model, source_url
        )
        logger.info(f"Transcript generated: {len(transcript)} characters")
        return transcript

    @staticmethod
    async def analyze_transcript(
        transcript: str,
        clip_signals: Optional[str] = None,
        performance_context: Optional[str] = None,
        clip_length: str = "auto",
        instructions: Optional[str] = None,
        *,
        source_duration: Optional[float] = None,
        spoken_words: Optional[List[Dict[str, Any]]] = None,
    ) -> Any:
        """
        Analyze transcript with AI to find relevant segments.
        This is already async, no need to wrap.
        ``instructions`` (the user's steering text) reaches the prompt only
        when set, so the call without them is unchanged.
        ``spoken_words`` are the transcript's timed words, which show the
        analysis where the speech is.
        """
        logger.info("Starting AI analysis of transcript")
        relevant_parts = await get_most_relevant_parts_by_transcript(
            transcript,
            clip_signals=clip_signals,
            performance_context=performance_context,
            clip_length=clip_length,
            include_reserve=True,
            source_duration=source_duration,
            **({"instructions": instructions} if instructions else {}),
            **({"spoken_words": spoken_words} if spoken_words else {}),
        )
        logger.info(
            f"AI analysis complete: {len(relevant_parts.most_relevant_segments)} segments found"
        )
        return relevant_parts

    @staticmethod
    async def plan_broll(
        video_path: Path,
        keep_ranges: List[tuple],
        output_format: str = "vertical",
        max_short_side: Optional[int] = None,
        session: Optional[BRollSession] = None,
        output_offsets: Optional[List[float]] = None,
    ) -> List[Dict[str, Any]]:
        """Plan and fetch stock cutaways for a clip rendered from ``keep_ranges``.

        ``output_offsets`` places planned ranges on the clip timeline; without
        them the renderer's default crossfades apply.
        """
        if not broll_configured() or not keep_ranges:
            return []
        try:
            transcript = await run_in_thread(load_cached_transcript_data, video_path)
            words = get_words_for_keep_ranges(transcript, keep_ranges, output_offsets) if transcript else []
            # The renderer crossfades between kept ranges, which shortens the clip.
            clip_seconds = _clip_timeline_seconds(keep_ranges, output_offsets)
            orientation = "portrait"
            target_short_side = 1080
            if output_format == "original":
                width, height = await run_in_thread(ffprobe_video_size, video_path)
                if width > height:
                    orientation = "landscape"
                target_short_side = min(target_short_side, min(width, height) or target_short_side)
            if max_short_side:
                target_short_side = min(target_short_side, max_short_side)
            return await plan_clip_broll(
                words, clip_seconds, orientation, target_short_side, session
            )
        except Exception as exc:
            logger.warning("B-roll unavailable for this clip: %s", exc)
            return []

    @staticmethod
    async def create_video_clips(
        video_path: Path,
        segments: List[Dict[str, Any]],
        font_family: Optional[str] = None,
        font_size: Optional[int] = None,
        font_color: Optional[str] = None,
        caption_template: str = "default",
        output_format: str = "vertical",
        add_subtitles: bool = True,
        cleanup_settings: Optional[Dict[str, Any]] = None,
        max_short_side: Optional[int] = None,
        max_clip_seconds: float = 60.0,
        include_broll: bool = False,
        fx_jobs: Optional[Dict[int, FxJob]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Create standalone video clips from segments with optional subtitles.
        ``max_short_side`` downscales the finished clips for plans below 1080p.
        With ``include_broll``, a segment's stored ``broll`` placements are
        reused; segments without them get a fresh plan.
        Runs in thread pool as video processing is CPU-intensive.
        output_format: 'vertical' (9:16) or 'original' (keep source size, faster).
        add_subtitles: False skips subtitles; with original format uses ffmpeg stream copy (no re-encode).

        ``fx_jobs`` (dynamic edits re-render, segment index → job; passed only when
        set) decides every segment's effects here, in async code, by the §13.1
        rules (reuse the stored plan, re-resolve, re-anchor, or plan beats), and
        stores the ready plan in ``segment["edit_fx"]``. The synchronous batch
        renderer only consumes it.
        """
        logger.info(f"Creating {len(segments)} video clips subtitles={add_subtitles}")
        clips_output_dir = Path(get_config().temp_dir) / "clips"
        clips_output_dir.mkdir(parents=True, exist_ok=True)

        if include_broll:
            session = BRollSession()
            segments = [dict(segment) for segment in segments]
            for segment in segments:
                placements = segment.get("broll") or []
                if not placements and segment.get("planned"):
                    # The same ranges and junction fades the render will use.
                    resolved = await run_in_thread(
                        resolve_render_ranges,
                        video_path,
                        segment,
                        cleanup_settings,
                        float(segment.get("max_seconds") or max_clip_seconds),
                    )
                    placements = await VideoService.plan_broll(
                        video_path, resolved.keep_ranges, output_format, max_short_side, session,
                        output_offsets=resolved.output_offsets,
                    )
                elif not placements:
                    keep_ranges = normalize_source_ranges(segment.get("keep_ranges"))
                    if not keep_ranges and segment.get("source_ranges"):
                        keep_ranges = await run_in_thread(
                            build_keep_ranges_from_source_ranges,
                            video_path,
                            normalize_source_ranges(segment.get("source_ranges")),
                            cleanup_settings,
                        )
                    placements = await VideoService.plan_broll(
                        video_path, keep_ranges, output_format, max_short_side, session
                    )
                segment["broll"] = placements
                segment["broll_overlays"] = await broll_overlays_for(placements)
        else:
            segments = [{**segment, "broll": [], "broll_overlays": []} for segment in segments]

        with ExitStack() as resources:
            extra_batch_kwargs: Dict[str, Any] = {}
            if fx_jobs:
                scratch = resources.enter_context(tempfile.TemporaryDirectory(prefix="supoclip_fx_"))
                segments = await VideoService._plan_segments_fx(
                    video_path, segments, fx_jobs, caption_template, cleanup_settings, max_clip_seconds, Path(scratch),
                )

                extra_batch_kwargs["fx_enabled"] = True
            if max_short_side and "max_short_side" in inspect.signature(create_clips_with_transitions).parameters:
                extra_batch_kwargs["max_short_side"] = max_short_side

            clips_info = await run_in_thread(
                create_clips_with_transitions,
                video_path,
                segments,
                clips_output_dir,
                font_family,
                font_size,
                font_color,
                caption_template,
                output_format,
                add_subtitles,
                cleanup_settings,
                max_clip_seconds=max_clip_seconds,
                **extra_batch_kwargs,
            )

        if max_short_side:
            for clip_info in clips_info:
                try:
                    changed = await run_in_thread(cap_video_short_side, Path(clip_info["path"]), max_short_side)
                    if changed:
                        # The re-encode can shift the length by a frame.
                        clip_info["duration"] = await run_in_thread(
                            rendered_clip_duration,
                            Path(clip_info["path"]),
                            clip_info.get("keep_ranges") or [],
                        )
                except Exception as e:
                    logger.warning(f"Keeping full-size clip {clip_info.get('filename')}: {e}")

        logger.info(f"Successfully created {len(clips_info)} clips")
        return clips_info

    @staticmethod
    async def _plan_segments_fx(
        video_path: Path,
        segments: List[Dict[str, Any]],
        fx_jobs: Dict[int, FxJob],
        caption_template: str,
        cleanup_settings: Optional[Dict[str, Any]],
        max_clip_seconds: float,
        fx_scratch: Path,
    ) -> List[Dict[str, Any]]:
        """Resolve each segment's effects before the batch render (§6.1.3, §13.1).

        Reads the segment's stored ``edit_fx``/``edit_beats``/``edit_style``/``face_track`` (loaded from the old
        clip's sidecar) and writes the ready plan to ``edit_fx``, the beats to ``edit_beats``, the words to
        ``fx_words``, downloaded reactions to ``fx_reaction_files``, and ``edit_style`` (the current style). A
        segment whose job is missing or not FX-active renders legacy (rule 1) with its FX keys removed.
        """
        # Plan independent clips concurrently so LLM beat generation, face tracking
        # and reaction fetches overlap across the batch while keeping output order.
        fx_concurrency = max(1, min(8, len(segments)))
        gate = asyncio.Semaphore(fx_concurrency)
        beats_lock = asyncio.Lock()

        async def _plan_one(index: int, raw_segment: Dict[str, Any]) -> Dict[str, Any]:
            segment = dict(raw_segment)
            job = fx_jobs.get(index)
            stored = {key: segment.pop(key, None) for key in ("edit_fx", "edit_beats", "edit_style", "face_track")}
            segment.pop("edit_fx_warp", None)
            for key in ("fx_words", "fx_reaction_files", "edit_style"):
                segment.pop(key, None)
            if job is None or not fx_active(job.style, caption_template):
                # Rule 1: off + legacy template is checked first, so FX → legacy never resolves.
                segment.pop("fleece_plan", None)
                return segment
            if burned_hook_title(segment, job.style) is None:
                segment["hide_title"] = True        # the batch render reads the segment, also when its effects fail
            async with gate:
                try:
                    resolved = await run_in_thread(
                        resolve_render_ranges,
                        video_path,
                        segment,
                        cleanup_settings,
                        float(segment.get("max_seconds") or max_clip_seconds),
                    )
                    planned, _ = await plan_clip_fx(
                        video_path=video_path,
                        keep_ranges=resolved.keep_ranges,
                        output_offsets=resolved.output_offsets,
                        group_output_starts=resolved.group_output_starts,
                        style=job.style,
                        template=caption_template,
                        task_id=job.task_id,
                        clip_index=job.clip_index,
                        hook_title=burned_hook_title(segment, job.style),
                        max_clip_seconds=float(segment.get("max_seconds") or max_clip_seconds),
                        # Placements are already planned above; their windows keep cues off the cutaways.
                        broll=_ready(list(segment.get("broll") or [])),
                        stored=stored,
                        cached_beats=job.cached_beats,
                        recompute_cleanup=bool(segment.pop("fx_cleanup_recomputed", False)),
                    )
                    await _prepare_fx_render(planned, job, fx_scratch, beats_lock)
                except Exception as exc:  # noqa: BLE001 - decorative layers never cost the clip (§0.4.7)
                    logger.warning("fx_planning_failed clip=%d (%s); rendering without effects", index + 1, exc)
                    return segment
            segment["edit_fx"] = planned.plan.model_dump(mode="json")
            segment["edit_beats"] = planned.beats.model_dump(mode="json") if planned.beats is not None else None
            segment["edit_style"] = job.style.to_json()
            segment["fx_words"] = planned.words
            segment["fx_reaction_files"] = {cue_id: str(path) for cue_id, path in planned.reaction_files.items()}
            if planned.face_track:
                segment["face_track"] = planned.face_track
            return segment

        if len(segments) <= 1:
            return [await _plan_one(0, segments[0])] if segments else []
        return list(await asyncio.gather(*(_plan_one(i, seg) for i, seg in enumerate(segments))))

    @staticmethod
    async def create_single_clip(
        video_path: Path,
        segment: Dict[str, Any],
        clip_index: int,
        output_dir: Path,
        font_family: Optional[str] = None,
        font_size: Optional[int] = None,
        font_color: Optional[str] = None,
        caption_template: str = "default",
        output_format: str = "vertical",
        add_subtitles: bool = True,
        cleanup_settings: Optional[Dict[str, Any]] = None,
        max_short_side: Optional[int] = None,
        max_clip_seconds: float = 60.0,
        include_broll: bool = False,
        broll_session: Optional[BRollSession] = None,
        fx: Optional[FxJob] = None,
    ) -> Optional[Dict[str, Any]]:
        """Render a single clip in the thread pool and return clip_info dict, or None on failure.

        ``max_short_side`` downscales the finished clip for plans below 1080p.
        ``include_broll`` adds stock cutaways; ``broll_session`` keeps one
        task's clips from reusing the same footage.

        ``fx`` (dynamic edits, passed only when active) plans the clip's beats
        (checkpoint, beat model or heuristic) concurrently with B-roll, resolves
        the effects here, renders them through the fx chain, and records the FX
        sidecar keys; the returned ``clip_info`` then carries ``fx_meta``.
        """
        try:
            start_seconds, end_seconds = segment_bounds(segment)
            duration = end_seconds - start_seconds

            if duration <= 0:
                logger.warning(
                    f"Skipping clip {clip_index + 1}: invalid duration {duration:.1f}s"
                )
                return None

            clip_path = clip_output_path(output_dir, clip_index, segment)
            if fx is not None:
                cleanup_settings = paced_cleanup(cleanup_settings, fx.style, str(segment.get("text") or ""))
            # Sentence edges can run ffmpeg and the local speech recogniser (media.edge_listen), which
            # waits on a lock shared with every other render: on the event loop that froze the whole
            # worker (polling, heartbeats, progress) for minutes.
            tight = fx is not None and tightening.wanted(segment, fx.style, cleanup_settings)
            told, retake = None, segment.get(final_look.RETAKE_KEY)
            recut = bool(retake) and retake["how"] == final_look.RECUT
            if tight:
                board = fx.board
                cut = partial(story.tell, video_path, segment, cleanup_settings, max_clip_seconds, board, fx.clip_index)
                try:
                    told = await run_in_thread(board.result, fx.clip_index, cut) if board and not recut else await run_in_thread(cut)
                except LeftOut as left:
                    return {"left_out": left.reason}
            if told is None and fx is not None and fx.style.active and silent.wanted(segment):
                look = partial(silent.tell, video_path, segment, str(segment.get("source_title") or ""), max_clip_seconds, fx.board, fx.clip_index)
                try:
                    told = await run_in_thread(fx.board.result, fx.clip_index, look) if fx.board and not recut else await run_in_thread(look)
                except LeftOut as left:
                    return {"left_out": left.reason}
                if told is not None and add_subtitles:
                    add_subtitles = await run_in_thread(silent.captioned, video_path, told[0].keep_ranges)
            if recut and (told is None or [list(piece) for piece in told[0].keep_ranges] == [list(piece) for piece in retake["ranges"] or ()]):
                return None         # nothing new
            if told is not None:
                resolved, segment = told
            else:
                resolved = await run_in_thread(
                    resolve_render_ranges, video_path, segment, cleanup_settings, max_clip_seconds
                )
                if tight:
                    resolved = await run_in_thread(tightening.tighten, video_path, resolved, burned_hook_title(segment))
            if (tight or told is not None) and fx_env.aim_enabled():
                resolved = story.cut_hard(resolved)
            keep_ranges = resolved.keep_ranges
            output_offsets = resolved.output_offsets
            start_seconds, end_seconds = resolved.bounds

            with ExitStack() as resources:
                broll_placements: List[Dict[str, Any]] = []
                planned_fx: Optional[_FxPlanned] = None
                if fx is not None:
                    scratch = resources.enter_context(tempfile.TemporaryDirectory(prefix="supoclip_fx_"))
                    # B-roll planning runs as its own task, so a failed FX plan still gets its placements once.
                    broll_task = asyncio.ensure_future(VideoService.plan_broll(
                        video_path, keep_ranges, output_format, max_short_side, broll_session,
                        **({"output_offsets": output_offsets} if output_offsets is not None else {}),
                    )) if include_broll else None
                    try:
                        planned_fx, broll_placements = await plan_clip_fx(
                            video_path=video_path,
                            keep_ranges=keep_ranges,
                            output_offsets=output_offsets,
                            group_output_starts=resolved.group_output_starts,
                            style=fx.style,
                            template=caption_template,
                            task_id=fx.task_id,
                            clip_index=fx.clip_index,
                            hook_title=burned_hook_title(segment, fx.style),
                            max_clip_seconds=max_clip_seconds,
                            broll=broll_task,
                            cached_beats=fx.cached_beats,
                        )
                        await _prepare_fx_render(planned_fx, fx, Path(scratch))
                    except Exception as exc:  # noqa: BLE001 - decorative layers never cost the clip (§0.4.7)
                        logger.warning("fx_planning_failed clip=%d (%s); rendering without effects", clip_index + 1, exc)
                        planned_fx = None
                        broll_placements = []
                        if broll_task is not None:
                            try:
                                broll_placements = await broll_task
                            except Exception as broll_exc:  # noqa: BLE001
                                logger.warning("B-roll planning failed for clip %d: %s", clip_index + 1, broll_exc)
                elif include_broll:
                    broll_placements = await VideoService.plan_broll(
                        video_path, keep_ranges, output_format, max_short_side, broll_session,
                        **({"output_offsets": output_offsets} if output_offsets is not None else {}),
                    )
                broll_overlays = await broll_overlays_for(broll_placements)
                render_report: Dict[str, Any] = {}
                HIDDEN.set(tuple(retake["look"].get("hidden") or ()) if retake and not recut else ())
                point_labels = point_labels_for(segment.get("workflow_meta"), resolved.group_output_starts)

                def draw(path: Path, report: Dict[str, Any], **changes: Any) -> bool:
                    return create_optimized_clip(
                        video_path,
                        start_seconds,
                        end_seconds,
                        path,
                        add_subtitles,
                        font_family,
                        font_size,
                        font_color,
                        caption_template,
                        output_format,
                        keep_ranges,
                        burned_hook_title(segment, fx.style if fx is not None else None),
                        extend_to_sentence=False,
                        layout_report=report,
                        broll_overlays=broll_overlays,
                        **({"output_offsets": output_offsets} if output_offsets is not None else {}),
                        **({"point_labels": point_labels} if point_labels else {}),
                        **({"fx": FxRenderInput(
                            plan=planned_fx.plan,
                            words=planned_fx.words,
                            reaction_files=planned_fx.reaction_files,
                        )} if planned_fx is not None else {}),
                        **({"logo": segment["logo"]} if segment.get("logo") else {}),
                        **({"max_short_side": max_short_side} if max_short_side else {}),
                        **changes,
                    )

                try:
                    # The standard engine looks at what it drew and repairs a plainly wrong clip once.
                    success = await run_in_thread(
                        render_check.render_checked, draw, clip_path, render_report,
                        video_path=video_path, keep_ranges=keep_ranges, output_offsets=output_offsets,
                    )
                except asyncio.CancelledError:
                    # run_in_thread waits for the worker thread to finish before
                    # propagating cancellation, so clean up any file it wrote.
                    try:
                        clip_path.unlink(missing_ok=True)
                        clip_path.with_suffix(".source_map.json").unlink(missing_ok=True)
                        clip_thumbnail_path(clip_path).unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not remove cancelled clip %s", clip_path)
                    raise

            if not success:
                logger.error(f"Failed to create clip {clip_index + 1}")
                return None

            segment = render_check.calibrated(segment, render_report)
            if max_short_side:
                try:
                    await run_in_thread(cap_video_short_side, clip_path, max_short_side)
                except Exception as e:
                    # A higher-resolution clip beats losing the clip entirely.
                    logger.warning(f"Keeping full-size clip {clip_index + 1}: {e}")

            save_render_timeline(clip_path, resolved, render_report, broll_placements)
            fx_meta = None
            if planned_fx is not None:
                # After the 720p cap (§0.4.3): the sidecar records the render, not the resolution.
                fx_meta = save_fx_render(
                    clip_path,
                    style=fx.style.to_json(),
                    beats=planned_fx.beats.model_dump(mode="json") if planned_fx.beats is not None else None,
                    report=render_report,
                    template=caption_template,
                )
            elif render_report.get("vertical_layout"):
                save_clip_vertical_layout(clip_path, render_report["vertical_layout"])
            # Store what plays, after crossfades and the resolution cap.
            cleaned_duration = await run_in_thread(
                rendered_clip_duration, clip_path, keep_ranges, output_offsets
            )
            cutaways = len(broll_placements) if render_report.get("broll_applied") else 0
            logger.info(
                f"Created clip {clip_index + 1}: {cleaned_duration:.1f}s"
                + (f" with {cutaways} B-roll cutaways" if cutaways else "")
            )
            # Single clips can come from a manual selection without analysis scores.
            info = rendered_clip_info(
                clip_index, clip_path, {"relevance_score": 0.0, "reasoning": "", **segment},
                resolved, cleaned_duration, fx_meta,
            )
            if fx is not None and fx.board is not None and planned_fx is not None:
                info["look"] = await _seen_finished(clip_path, planned_fx.words)
                info["seen"] = info["look"] and info["look"]["overall"]
            return info
        except Exception as e:
            logger.error(f"Error creating clip {clip_index + 1}: {e}")
            return None

    @staticmethod
    def determine_source_type(url: str) -> str:
        """Determine and validate the supported source type."""
        video_id = get_youtube_video_id(url)
        if video_id:
            return "youtube"
        if url.startswith(UPLOAD_URL_PREFIX):
            return "video_url"
        if not url.startswith(("http://", "https://")):
            raise ValueError("Only YouTube URLs or upload:// references are supported")
        source, _kind, _source_id = detect_stream_source(url)
        return source

    @staticmethod
    def _full_twitch_clip(
        duration: float, transcript: str, transcript_data: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """The creator already chose the cut. Keep even the pauses between words."""
        ranges = [[0.0, duration]]
        text = get_transcript_text_in_range(transcript_data or {}, 0.0, duration)
        if not text:
            text = " ".join(line["text"] for line in parse_transcript_lines(transcript)) or transcript
        return {
            "start_time": "00:00",
            "end_time": seconds_to_mmss(duration),
            "planned": True,
            "source_ranges": ranges,
            "keep_ranges": ranges,
            "output_offsets": [0.0],
            "max_seconds": duration,
            "workflow_meta": {"planned": True, "ranges": ranges, "max_seconds": duration},
            "text": text,
            "relevance_score": 1.0,
            "reasoning": "The creator selected this entire Twitch clip.",
            "use_source_title": True,
            "hook_title": sanitize_hook_title(text),
        }

    @staticmethod
    async def _select_highlight_segments(
        *,
        video_path: Path,
        transcript: str,
        cached_analysis_json: Optional[str],
        performance_context: Optional[str],
        clip_length: str,
        processing_mode: str,
        file_duration: Optional[float],
        progress_callback: Optional[Callable[[int, str, str], Awaitable[None]]],
        should_cancel: Optional[Callable[[], Awaitable[bool]]],
        runtime_config: Any,
        checkpoint: Dict[str, Any],
        save_checkpoint: Callable[[Dict[str, Any]], Awaitable[None]],
        instructions: Optional[str] = None,
        max_clips: Optional[int] = None,
        spare_clips: bool = False,
    ) -> tuple[Any, List[Dict[str, Any]], int, bool]:
        """Pick standalone highlights: (analysis, ranked segments with reserve, clip limit, final plan).

        ``instructions`` steers the analysis prompt; without them the
        analysis is exactly the original highlights pipeline.
        """
        # Step 3: AI analysis
        if should_cancel and await should_cancel():
            raise Exception("Task cancelled")

        if progress_callback:
            await progress_callback(
                50, "Analyzing content with AI...", "processing"
            )

        relevant_parts = None
        if checkpoint.get("analysis"):
            cached_analysis_json = json.dumps(checkpoint["analysis"])
        if cached_analysis_json:
            try:
                cached_analysis = json.loads(cached_analysis_json)
                segments = cached_analysis.get("most_relevant_segments", [])
                has_checkpoint = any(checkpoint.get(key) for key in ("analysis", "candidates", "segments"))
                if not segments and not (checkpoint.get("candidates") or checkpoint.get("segments")):
                    logger.info(
                        "Ignoring cached transcript analysis with no clip segments"
                    )
                elif not has_checkpoint and (
                    cached_scores_were_lost(segments)
                    or (
                        segments
                        and all(isinstance(segment, dict) and segment.get("hook_type") == "fallback" for segment in segments)
                        and short_source_speech_bounds(transcript, file_duration, clip_length) is not None
                    )
                ):
                    logger.info("Ignoring cached transcript analysis without usable ranked moments")
                else:

                    class _SimpleResult:
                        def __init__(self, payload: Dict[str, Any]):
                            self.summary = payload.get("summary")
                            self.key_topics = payload.get("key_topics")
                            self.most_relevant_segments = payload.get(
                                "most_relevant_segments", []
                            )

                    relevant_parts = _SimpleResult(
                        {
                            "summary": cached_analysis.get("summary"),
                            "key_topics": cached_analysis.get("key_topics", []),
                            "most_relevant_segments": segments,
                        }
                    )
            except Exception:
                relevant_parts = None

        if relevant_parts is None:
            try:
                clip_signals = await run_in_thread(
                    build_clip_signal_summary,
                    video_path,
                    transcript,
                )
            except Exception as exc:
                logger.warning("Clip signal extraction failed: %s", exc)
                clip_signals = None
            try:
                # Word timings show the analysis where people actually talk.
                spoken_words = (load_cached_transcript_data(video_path) or {}).get("words")
            except Exception:
                spoken_words = None
            relevant_parts = await VideoService.analyze_transcript(
                transcript,
                clip_signals=clip_signals,
                performance_context=performance_context,
                clip_length=clip_length,
                source_duration=file_duration,
                **({"instructions": instructions} if instructions else {}),
                **({"spoken_words": spoken_words} if spoken_words else {}),
            )

        await save_checkpoint({"analysis": {
            "summary": relevant_parts.summary,
            "key_topics": relevant_parts.key_topics,
            "most_relevant_segments": [
                segment if isinstance(segment, dict) else segment.model_dump()
                for segment in relevant_parts.most_relevant_segments
            ],
        }})

        # Step 4: Create clips
        if should_cancel and await should_cancel():
            raise Exception("Task cancelled")

        raw_segments = relevant_parts.most_relevant_segments
        prepared_segments = checkpoint.get("segments") or checkpoint.get("candidates")
        final_plan = bool(checkpoint.get("segments"))
        segments_json: List[Dict[str, Any]] = list(prepared_segments or [])
        transcript_data = load_cached_transcript_data(video_path)
        for segment in ([] if prepared_segments else raw_segments):
            if isinstance(segment, dict):
                segment_payload = {
                    "start_time": segment.get("start_time"),
                    "end_time": segment.get("end_time"),
                    "text": segment.get("text", ""),
                    "relevance_score": segment.get("relevance_score", 0.0),
                    "reasoning": segment.get("reasoning", ""),
                    **stored_segment_scores(segment),
                    "hook_title": segment.get("hook_title"),
                    "hook_start_time": segment.get("hook_start_time"),
                    "hook_end_time": segment.get("hook_end_time"),
                }
                if segment.get("opening_reviewed"):
                    segment_payload["opening_reviewed"] = True
                if segment.get("hook_type") == "fallback":
                    # A starter clip read back from an earlier analysis of the same video: it stays a
                    # fallback, with the span to look in and its target length, not a 90-second selection.
                    segment_payload["hook_type"] = "fallback"
                    for key in ("source_ranges", "fallback_seconds", "fallback_kind"):
                        if segment.get(key) is not None:
                            segment_payload[key] = segment[key]
            else:
                virality = segment.virality.model_dump() if segment.virality else {}
                segment_payload = {
                    "start_time": segment.start_time,
                    "end_time": segment.end_time,
                    "text": segment.text,
                    "relevance_score": segment.relevance_score,
                    "reasoning": segment.reasoning,
                    "virality_score": virality.get("total_score", 0),
                    "hook_score": virality.get("hook_score", 0),
                    "engagement_score": virality.get("engagement_score", 0),
                    "value_score": virality.get("value_score", 0),
                    "shareability_score": virality.get("shareability_score", 0),
                    "hook_type": virality.get("hook_type"),
                    "hook_title": getattr(segment, "hook_title", None),
                    "hook_start_time": getattr(segment, "hook_start_time", None),
                    "hook_end_time": getattr(segment, "hook_end_time", None),
                }

            segment_payload["text"] = VideoService._ground_segment_text(
                segment_payload,
                transcript_data,
            )
            segments_json.append(segment_payload)

        try:
            if not prepared_segments:
                segments_json = VideoService._refine_segment_openings(
                    segments_json, transcript_data, clip_length
                )
        except Exception:
            # A heuristic must never fail the task; keep the AI's openings.
            logger.exception("Opening review failed; keeping the selected openings")

        clip_limit = max_final_clips_for_duration(file_duration, runtime_config.max_clips)
        if processing_mode == "fast":
            clip_limit = min(clip_limit, runtime_config.fast_mode_max_clips)
        if max_clips is not None:
            # The creator's count replaces the length-based default, up to the server's limit.
            clip_limit = min(max_clips, max(clip_limit, runtime_config.max_clips))
        # Retain a bounded reserve until picture checks finish, so a rejected
        # slate can be replaced by the next already-ranked candidate. Cap before
        # edge review so tail segments that are immediately dropped never trigger
        # extra LLM edge-review calls.
        if not prepared_segments:
            segments_json = segments_json[: min(24, max(1, clip_limit) * 2)]
            # Cached highlights predate the language check in transcript analysis.
            for segment in segments_json:
                segment["hook_title"] = hook_title_for_speech(segment.get("hook_title"), segment.get("text") or "")

        try:
            if not prepared_segments:
                segments_json = await VideoService._review_segment_edges(segments_json, video_path, clip_length)
        except Exception:
            # Never fail the task over an edge: the rule-based sentence edges stand.
            logger.exception("Edge review failed; keeping the resolved edges")

        if not prepared_segments and VideoService._fallback_from_opening(segments_json):
            # Read back from an earlier analysis, perhaps one made before sources were searched for action:
            # search now. The search is cheap next to a second analysis, and finds the opening again if
            # there is nothing better.
            segments_json = []

        if not segments_json:
            logger.warning(
                "AI analysis selected no segments; using fallback clip window"
            )
            fallback_target = (runtime_config.clip_duration if clip_length == "auto"
                               else clip_duration(clip_length).ideal_minimum)
            fallback = VideoService._build_fallback_segment(
                file_duration,
                transcript,
                fallback_target,
                action_span=await VideoService._locate_fallback_action(
                    video_path, file_duration, fallback_target, transcript_data
                ),
            )
            if transcript_data:
                # Exact source ranges keep their stored text, so it is the
                # words they play rather than the transcript preview.
                # ... of the target length; the render replaces it once it has chosen the clip.
                start = fallback["source_ranges"][0][0]
                end = start + fallback["fallback_seconds"]
                fallback["text"] = (
                    get_transcript_text_in_range(transcript_data, start, end) or fallback["text"]
                )
            segments_json = [fallback]

        if not prepared_segments:
            segments_json = VideoService._with_seen(segments_json, await VideoService._seen_moments(
                video_path, transcript_data, file_duration, clip_limit + (final_look.spares(clip_limit) if spare_clips else 0),
                runtime_config.clip_duration
            ), transcript_data, file_duration)

        return relevant_parts, segments_json, clip_limit, final_plan

    @staticmethod
    async def _persist_source_metadata(video_path: Path) -> None:
        """Store the source's word-timing sidecars (object storage and the YouTube cache)."""
        try:
            await run_in_thread(MediaStorage().save_source_metadata, video_path)
        except Exception:
            logger.warning("Source word timings retained locally for upload retry")
        await run_in_thread(persist_cache_sidecar, video_path)

    @staticmethod
    async def _drain_background(task: Optional[asyncio.Task]) -> None:
        """Let a background task finish, ignoring its outcome (failure paths only)."""
        if task is None:
            return
        try:
            await asyncio.shield(task)
        except BaseException:  # noqa: BLE001 - the pipeline's own error wins
            pass

    @staticmethod
    def _stop_background(task: Optional[asyncio.Task]) -> None:
        """Stop waiting for an optional prefetch the pipeline no longer needs."""
        if task is not None and not task.done():
            task.cancel()

    @staticmethod
    async def process_video_complete(
        url: str,
        source_type: str,
        task_id: Optional[str] = None,
        font_family: Optional[str] = None,
        font_size: Optional[int] = None,
        font_color: Optional[str] = None,
        caption_template: str = "default",
        processing_mode: str = "fast",
        output_format: str = "vertical",
        add_subtitles: bool = True,
        max_video_duration: Optional[int] = None,
        download_quality: Optional[str] = None,
        cached_transcript: Optional[str] = None,
        cached_analysis_json: Optional[str] = None,
        progress_callback: Optional[Callable[[int, str, str], Awaitable[None]]] = None,
        should_cancel: Optional[Callable[[], Awaitable[bool]]] = None,
        performance_context: Optional[str] = None,
        clip_length: str = "auto",
        checkpoint: Optional[Dict[str, Any]] = None,
        checkpoint_callback: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
        *,
        workflow_spec: Optional[WorkflowSpec] = None,
        plan_cache: Optional[PlanCache] = None,
        outline_cache_key: Optional[str] = None,
        cleanup_settings: Optional[Dict[str, Any]] = None,
        source_range: Optional[SourceRange] = None,
        plan_reach: Optional[Callable[[Path, List[Dict[str, Any]]], None]] = None,
        spare_clips: bool = False,
    ) -> Dict[str, Any]:
        """
        Complete video processing pipeline.
        Returns dict with segments and clips info.

        Without ``workflow_spec`` (or for highlights) this picks standalone
        highlights. Any other workflow is planned by ``plan_workflow`` from the
        word-timed transcript, using ``plan_cache`` and ``outline_cache_key``
        for its cached plan and outline, and returns locked segments plus the
        ``workflow_plan`` to persist.

        progress_callback: Optional function to call with progress updates
                          Signature: async def callback(progress: int, message: str, status: str)

        ``source_range`` processes one picked part of the video. Only that
        part's audio is transcribed and analysed (on its own timeline); the
        selected segments are then moved onto the source's timeline, so every
        clip carries original-video seconds. See ``source_range.py``.

        ``plan_reach`` notes on the chosen segments how much of the source around them their
        clips may play, before only those sections are downloaded (``media.story.plan_reach``).
        """
        video_path: Optional[Path] = None
        audio_first = False
        live_now = False
        checkpoint = dict(checkpoint or {})
        timing_dir = None
        stage_seconds: Dict[str, float] = {}
        stage_start = time.perf_counter()

        def finish_stage(name: str) -> None:
            nonlocal stage_start
            now = time.perf_counter()
            stage_seconds[name] = round(now - stage_start, 3)
            stage_start = now

        range_dir: Optional[Path] = None
        # Just the picked part of an upload, with its own timeline (media/upload_section.py).
        upload_section: Optional[Path] = None
        # Background work that overlaps the pipeline's critical path (see below).
        metadata_task: Optional[asyncio.Task] = None
        peaks_task: Optional[asyncio.Task] = None
        if source_range is not None:
            range_dir = Path(get_config().temp_dir) / "source-ranges" / f"{task_id or 'job'}-{uuid.uuid4().hex[:12]}"
            range_dir.mkdir(parents=True, exist_ok=True)

        async def save_checkpoint(patch: Dict[str, Any]) -> None:
            if checkpoint_callback:
                await checkpoint_callback(patch)
            checkpoint.update(patch)

        try:
            runtime_config = get_config()
            if max_video_duration is None:
                configured = (
                    runtime_config.max_video_duration
                    if getattr(runtime_config, "monetization_enabled", True)
                    else None
                )
                duration_limit = configured if configured and configured > 0 else None
            else:
                duration_limit = max_video_duration if max_video_duration > 0 else None
            if source_range is not None and duration_limit and source_range.length > duration_limit + 1:
                raise Exception(
                    f"The selected part is too long ({int(source_range.length) // 60} min). "
                    f"Maximum allowed duration is {duration_limit // 60} minutes."
                )
            # Step 1: Get video path (download or use existing)
            if should_cancel and await should_cancel():
                raise Exception("Task cancelled")

            if progress_callback:
                await progress_callback(10, "Downloading video...", "processing")

            if source_type == "youtube":
                job_budget = ByteBudget(
                    getattr(runtime_config, "youtube_download_max_bytes", 2_000_000_000)
                )
                metadata_error = None
                try:
                    video_info = await async_get_youtube_video_info(
                        url, task_id=task_id, budget=job_budget,
                    )
                except YouTubeGeoRestrictedError as exc:
                    # A retry already passed admission. Metadata failure must
                    # not prevent reuse of saved media or independent providers.
                    metadata_error = exc
                    video_info = None
                    logger.warning("YouTube metadata unavailable; trying saved media and download providers: %s", exc)
                except TimeoutError:
                    video_info = None
                    logger.warning("YouTube metadata timed out; trying saved media and download providers")
                source_duration = None
                if video_info and video_info.get("age_restricted"):
                    # No download provider can play these without a signed-in
                    # adult account; fail before paying for fallback attempts.
                    raise YouTubeAgeRestrictedError()
                if video_info:
                    duration = video_info.get("duration", 0)
                    source_duration = duration or None
                    if duration_limit and duration and duration > duration_limit and source_range is None:
                        mins = duration_limit // 60
                        raise Exception(
                            f"Video is too long ({duration // 60} min). "
                            f"Maximum allowed duration is {mins} minutes."
                        )

                video_id = get_youtube_video_id(url)
                # A part of a stream that is still live: the video has no length
                # yet and nothing cached can cover it. Its audio comes from the
                # live DVR; a full download of a live video is never attempted.
                live_now = bool(
                    source_range is not None and source_range.live and video_id and not source_duration
                )
                cached_full = (
                    await run_in_thread(cached_full_media, video_id, download_quality)
                    if video_id and not live_now else None
                )
                # Audio first only when a proxy is configured and we do not
                # already have the full source cached. Uploads never reach here.
                # A complete highlights checkpoint already has source-timeline
                # words and final cuts. Only the sidecar is needed for remapping.
                timing_data = checkpoint.get("transcript_data")
                words = timing_data.get("words") if isinstance(timing_data, dict) else None
                if (
                    source_range is None and video_id and not cached_full
                    and source_duration and source_duration > 0 and proxy_configured(runtime_config)
                    and (workflow_spec is None or workflow_spec.workflow == "highlights")
                    and checkpoint.get("segments") and checkpoint.get("analysis")
                    and checkpoint.get("transcript") and isinstance(words, list) and words
                    and timing_data.get("transcription_profile") in (
                        None, transcription_profile(runtime_config, processing_mode)
                    )
                ):
                    timing_dir = tempfile.TemporaryDirectory(prefix="clip-timings-")
                    video_path = Path(timing_dir.name) / "source.m4a"
                    audio_first = True
                elif live_now:
                    try:
                        video_path = await run_download_in_thread(
                            download_range_audio, url, video_id, source_range,
                            range_dir / "analysis.m4a", task_id=task_id, budget=job_budget,
                            progress_callback=progress_callback,
                        )
                    except DownloadBudgetExceeded as exc:
                        raise Exception(str(exc)) from exc
                    audio_first = True
                elif source_range is not None and proxy_configured(runtime_config) and video_id and not cached_full:
                    # Only the picked part's audio crosses the proxy. When it
                    # can't be fetched, the full-file chain below is the fallback.
                    try:
                        video_path = await run_download_in_thread(
                            download_range_audio, url, video_id, source_range,
                            range_dir / "analysis.m4a", task_id=task_id, budget=job_budget,
                            progress_callback=progress_callback,
                        )
                        audio_first = True
                    except DownloadBudgetExceeded as exc:
                        raise Exception(str(exc)) from exc
                    except Exception as exc:
                        logger.warning(
                            "Audio of the selected part unavailable; downloading the full video: %s",
                            public_download_error(exc),
                        )
                        report_download_recovery(DownloadRecovery.BACKUP)
                        video_path = await VideoService.download_video(
                            url, task_id=task_id, quality=download_quality, budget=job_budget,
                            skip_proxy=True, progress_callback=progress_callback,
                        )
                        video_path = preserve_geo_restriction(video_path, exc if video_path is None else None)
                elif proxy_configured(runtime_config) and video_id and not cached_full:
                    def _resolve_analysis():
                        def _download_full():
                            return resolve_full_youtube_download(
                                url,
                                video_id,
                                lambda **kwargs: download_youtube_video(
                                    url, 3, task_id, download_quality, **kwargs
                                ),
                                task_id=task_id,
                                budget=job_budget,
                                skip_proxy=True,
                                quality=download_quality,
                            )

                        return download_analysis_source(
                            url,
                            video_id,
                            task_id=task_id,
                            budget=job_budget,
                            duration=float(source_duration) if source_duration else None,
                            download_full=_download_full,
                        )

                    try:
                        video_path, audio_first = await run_download_in_thread(
                            _resolve_analysis, progress_callback=progress_callback,
                        )
                    except DownloadBudgetExceeded as exc:
                        raise Exception(str(exc)) from exc
                else:
                    audio_first = False
                    video_path = cached_full or await VideoService.download_video(
                        url, task_id=task_id, quality=download_quality, budget=job_budget,
                        progress_callback=progress_callback,
                    )
                video_path = preserve_geo_restriction(video_path, metadata_error)
                if not video_path:
                    raise Exception("Failed to download video")
            elif (
                source_type == "twitch"
                and source_range is None
                and (workflow_spec.workflow if workflow_spec is not None else "highlights") == "highlights"
                and not (workflow_spec.options.instructions if workflow_spec is not None else "")
                and detect_stream_source(url)[:2] == ("twitch", "clip")
            ):
                # Use the actual video's length and timeline, including any quiet
                # frames beyond the audio track. There are no sections to select.
                video_path = await run_stream_download(
                    download_stream_video, url, None, task_id,
                    max_duration=duration_limit, operation=PROCESSING_OPERATION,
                    should_cancel=should_cancel,
                )
            elif source_type in {"twitch", "kick"}:
                # The API preflight already measured the source (and the task
                # seeds that length), so no second metadata request is made here.
                # Each provider checks the plan cap before downloading media.
                try:
                    if source_range is not None:
                        video_path = await run_stream_download(
                            download_stream_range_audio, url, source_range, task_id,
                            operation=PROCESSING_OPERATION, should_cancel=should_cancel,
                        )
                    else:
                        video_path = await run_stream_download(
                            download_stream_audio, url, None, task_id,
                            max_duration=duration_limit, operation=PROCESSING_OPERATION,
                                should_cancel=should_cancel,
                        )
                    audio_first = True
                except StreamSourceError:
                    # Too long, private, or every provider already failed: a
                    # full-video retry would only rerun the same chain.
                    raise
                except Exception as exc:
                    logger.warning("Stream audio download unavailable; using full video: %s", exc)
                    video_path = await run_stream_download(
                        download_stream_video, url,
                        source_range.source_duration if source_range is not None else None, task_id,
                        max_duration=None if source_range is not None else duration_limit,
                        operation=PROCESSING_OPERATION,
                            should_cancel=should_cancel,
                    )
            else:
                if source_range is not None:
                    # A worker without the file reads only the part from the bucket, not a 12-hour upload per part.
                    upload_section = await fetch_upload_section(
                        url, float(source_range.start), float(source_range.end), range_dir,
                        source_duration=source_range.source_duration,
                    )
                if upload_section is not None:
                    video_path = upload_section
                elif url.startswith("upload://s3/"):
                    video_path = await run_in_thread(VideoService.resolve_local_video_path, url)
                else:
                    video_path = await materialize_stored_upload(url)
                    if video_path is None or not video_path.exists():
                        video_path = VideoService.resolve_local_video_path(url)
                if video_path is None or not video_path.exists():
                    raise Exception("Video file not found")

            # Post-download duration guard (catches cases where preflight info was unavailable)
            # A full file fetched for a picked part is checked once the part is cut from it.
            full_for_range = source_range is not None and not audio_first
            if timing_dir is not None:
                file_duration = source_duration
            else:
                file_duration = None if full_for_range else VideoService._get_file_duration(video_path)
            finish_stage("source_fetch_seconds")
            if duration_limit and file_duration and file_duration > duration_limit:
                mins = duration_limit // 60
                raise Exception(
                    f"Video is too long ({int(file_duration) // 60} min). "
                    f"Maximum allowed duration is {mins} minutes."
                )

            if should_cancel and await should_cancel():
                raise Exception("Task cancelled")
            # Uploads only. YouTube and streams already downloaded above. The copy
            # itself starts below, once it is known whether it can overlap transcription.
            upload_copy_owed = (
                source_type not in {"youtube", "twitch", "kick"} and await upload_needs_remote_copy(url)
            )
            # The full file a picked part was cut from; clips render from it.
            range_render_source: Optional[Path] = None
            source_to_prepare = video_path
            if full_for_range:
                range_render_source = video_path
                section_map = await run_in_thread(load_time_map, video_path) if upload_section is not None else None
                video_path = await run_in_thread(
                    cut_audio_range, video_path, range_dir / "analysis.m4a", source_range,
                    **({"offset": section_map.spans[0].original_start} if section_map else {}),
                )
                file_duration = VideoService._get_file_duration(video_path)

            # Step 2: Prepare video + generate transcript
            transcript = checkpoint.get("transcript") or cached_transcript
            transcript_data = checkpoint.get("transcript_data")
            if transcript and isinstance(transcript_data, dict) and transcript_data.get("words"):
                # The source cache may have expired or moved to another worker.
                # Restore the original-source timings, not a stitched timeline.
                sidecar = video_path.with_suffix(".transcript_cache.json")
                temporary = sidecar.with_name(f".{sidecar.name}.{uuid.uuid4().hex}.tmp")
                try:
                    await run_in_thread(temporary.write_text, json.dumps(transcript_data))
                    await run_in_thread(temporary.replace, sidecar)
                finally:
                    temporary.unlink(missing_ok=True)
            # Database text alone cannot recreate timed captions or cleanup.
            # Repair older caches whose word-timing sidecar was removed.
            # The media path can be shared across profiles even though the
            # database keeps their text and analysis in separate rows.
            timings = (load_cached_transcript_data(video_path) or {}) if transcript else {}
            profile = timings.get("transcription_profile")
            # A shared path holds only one set of timings. Alternating different
            # models can require a fresh transcription. Only trust untagged words
            # when restored from the same task's compatible checkpoint.
            expected_profile = transcription_profile(runtime_config, processing_mode)
            restored = isinstance(transcript_data, dict) and bool(transcript_data.get("words"))
            mismatched = (
                profile != expected_profile if profile is not None
                else bool(timings.get("words")) and not restored
            )
            needs_word_timings = (
                bool(transcript)
                and getattr(runtime_config, "transcription_provider", "assemblyai") != "youtube_captions"
                and not timings.get("words")
            )
            needs_transcription = not transcript or mismatched or needs_word_timings

            if should_cancel and await should_cancel():
                raise Exception("Task cancelled")

            overlap_prepare = not audio_first and needs_transcription
            if upload_copy_owed and not overlap_prepare:
                if progress_callback:
                    await progress_callback(12, "Storing upload...", "processing")
                await persist_local_upload(url)
            # Otherwise ``prepare_source`` (which copies the upload to object storage
            # first, see ensure_local_upload_durable) runs next to transcription below,
            # so a fresh multi-GB upload no longer delays the transcript.

            # Audio energy peaks feed the highlight analysis's clip signals. Measuring
            # them decodes the whole audio track, so it runs next to transcription and
            # the analysis reuses the cached result (media.timeline.detect_audio_peak_times).
            if (
                (workflow_spec is None or workflow_spec.workflow == "highlights")
                and not (checkpoint.get("segments") or checkpoint.get("candidates"))
                and (needs_transcription or not (checkpoint.get("analysis") or cached_analysis_json))
            ):
                peaks_task = asyncio.create_task(asyncio.to_thread(prefetch_audio_peak_times, video_path))

            # Overlap 1080p/60fps normalization with transcription for uploads
            # and cached full files. Normalization writes a temp file and swaps
            # the path atomically while transcript caches are keyed by path.
            if overlap_prepare:
                if progress_callback:
                    await progress_callback(15, "Preparing video...", "processing")
                    await progress_callback(30, "Generating transcript...", "processing")
                prepare_task = asyncio.create_task(VideoService._prepare_source_for_pipeline(source_to_prepare))
                try:
                    transcript = await VideoService.generate_transcript(
                        video_path,
                        processing_mode=processing_mode,
                        # YouTube's own captions cover the whole video, not the part.
                        source_url=url if source_type == "youtube" and source_range is None else None,
                    )
                    if mismatched or checkpoint.get("analysis") or checkpoint.get("workflow_final"):
                        # Never combine new word timings with an old clip plan.
                        await save_checkpoint({
                            "analysis": None, "candidates": None, "segments": None, "workflow_final": None,
                        })
                        cached_analysis_json = None
                    # Commit paid work before awaiting normalization so a late
                    # normalization failure never loses a finished transcript.
                    await save_checkpoint({
                        "transcript": transcript,
                        "transcript_data": await run_in_thread(load_cached_transcript_data, video_path),
                    })
                    prepared_source = await prepare_task
                except BaseException:
                    if not prepare_task.done():
                        prepare_task.cancel()
                    try:
                        await prepare_task
                    except BaseException:
                        pass
                    raise
                if full_for_range:
                    range_render_source = prepared_source
                else:
                    if prepared_source != video_path:
                        await run_in_thread(copy_transcript_sidecar, video_path, prepared_source)
                    video_path = prepared_source
            else:
                if progress_callback:
                    await progress_callback(15, "Preparing video...", "processing")
                prepared_source = (
                    source_to_prepare if timing_dir is not None
                    else await VideoService._prepare_source_for_pipeline(source_to_prepare)
                )
                if full_for_range:
                    range_render_source = prepared_source
                else:
                    video_path = prepared_source

                if should_cancel and await should_cancel():
                    raise Exception("Task cancelled")

                if progress_callback:
                    await progress_callback(30, "Generating transcript...", "processing")

                if needs_transcription:
                    transcript = await VideoService.generate_transcript(
                        video_path,
                        processing_mode=processing_mode,
                        # YouTube's own captions cover the whole video, not the part.
                        source_url=url if source_type == "youtube" and source_range is None else None,
                    )
                    if mismatched or checkpoint.get("analysis") or checkpoint.get("workflow_final"):
                        # Never combine new word timings with an old clip plan.
                        await save_checkpoint({
                            "analysis": None, "candidates": None, "segments": None, "workflow_final": None,
                        })
                        cached_analysis_json = None

                # Commit paid work before any subsequent storage, analysis or download
                # can fail. The DB copy also repairs an absent word-timing sidecar.
                await save_checkpoint({
                    "transcript": transcript,
                    "transcript_data": await run_in_thread(load_cached_transcript_data, video_path),
                })

            # Preserve paid word timings before any analysis/cancellation path. The
            # upload runs next to the analysis and is awaited before this pipeline
            # returns, and before any cleanup when it fails.
            finish_stage("prepare_transcribe_seconds")
            if timing_dir is None:
                metadata_task = asyncio.create_task(VideoService._persist_source_metadata(video_path))

            workflow = workflow_spec.workflow if workflow_spec is not None else "highlights"
            instructions = workflow_spec.options.instructions if workflow_spec is not None else ""
            twitch_clip = (
                source_type == "twitch"
                and source_range is None
                and workflow == "highlights"
                and not instructions
                and detect_stream_source(url)[:2] == ("twitch", "clip")
            )
            workflow_result: Optional[WorkflowResult] = None
            workflow_final = checkpoint.get("workflow_final") if workflow != "highlights" else None
            final_plan = False
            if twitch_clip and file_duration is not None and 0 < file_duration <= TWITCH_CLIP_MAX_SECONDS:
                # Rebuild from the media even on retries with an old trimmed plan.
                segments_json = [
                    VideoService._full_twitch_clip(file_duration, transcript, checkpoint["transcript_data"])
                ]
                relevant_parts = None
                clip_limit = 1
            elif workflow == "highlights":
                requested_clips = workflow_spec.setting("max_clips") if workflow_spec is not None else None
                relevant_parts, segments_json, clip_limit, final_plan = await VideoService._select_highlight_segments(
                    video_path=video_path,
                    transcript=transcript,
                    cached_analysis_json=cached_analysis_json,
                    performance_context=performance_context,
                    clip_length=clip_length,
                    processing_mode=processing_mode,
                    file_duration=file_duration,
                    progress_callback=progress_callback,
                    should_cancel=should_cancel,
                    runtime_config=runtime_config,
                    checkpoint=checkpoint,
                    save_checkpoint=save_checkpoint,
                    **({"instructions": instructions} if instructions else {}),
                    **({"max_clips": requested_clips} if requested_clips is not None else {}),
                    **({"spare_clips": True} if spare_clips else {}),
                )
            else:
                if should_cancel and await should_cancel():
                    raise Exception("Task cancelled")
                if progress_callback:
                    await progress_callback(50, "Reading the whole video...", "processing")
                # Planners cut on these word timings, so they are read before planning.
                transcript_data = await run_in_thread(load_cached_transcript_data, video_path)
                source_seconds = float(file_duration or 0.0)
                if source_seconds <= 0:
                    words = (transcript_data or {}).get("words") or []
                    source_seconds = max((float(word.get("end") or 0) for word in words), default=0.0) / 1000.0
                if workflow_final:
                    # A retry finishes the plan its finished parts were cut from.
                    final_plan = True
                    segments_json = copy.deepcopy(workflow_final["segments"])
                    workflow_plan = copy.deepcopy(workflow_final["plan"])
                    clip_limit = len(segments_json)
                else:
                    workflow_final = None
                    workflow_result = await VideoService._plan_workflow_segments(
                        workflow_spec=workflow_spec,
                        task_id=task_id,
                        transcript=transcript,
                        transcript_data=transcript_data,
                        source_seconds=source_seconds,
                        cached_analysis_json=cached_analysis_json,
                        performance_context=performance_context,
                        cleanup_settings=cleanup_settings,
                        plan_cache=plan_cache,
                        outline_cache_key=outline_cache_key,
                        progress_callback=progress_callback,
                        should_cancel=should_cancel,
                    )
                    # Static checks below edit segments and plan; the cached result stays as planned.
                    segments_json = copy.deepcopy(workflow_result.segments)
                    workflow_plan = copy.deepcopy(workflow_result.plan)
                    # Topic plans list a few reserve moments after the selected ones.
                    clip_limit = sum(
                        1 for segment in segments_json
                        if not (segment.get("workflow_meta") or {}).get("reserve")
                    )
                relevant_parts = None

            if workflow == "highlights" and not final_plan:
                await save_checkpoint({"candidates": segments_json})

            if source_range is not None and not final_plan:
                # Analysis ran on the part's own timeline. Everything from here
                # on (sections, render, stored clips) uses the source's.
                segments_json = [shift_segment(segment, source_range.start) for segment in segments_json]
                if source_range.fresh_after is not None:
                    # Continuous live clipping: this part overlaps the previous one
                    # so a moment at the boundary isn't cut. A moment that ended
                    # inside the overlap was the previous part's to find.
                    segments_json = [
                        segment for segment in segments_json
                        if segment_end_seconds(segment) > source_range.fresh_after
                    ]
                    if not segments_json:
                        raise Exception("No new moments in this part of the stream")
            elif source_range is not None:
                # A final plan was saved after that move and is not moved again. Its reviewed edges are used
                # only when they are known to have moved with the labels (a plan saved before they did holds
                # them on the part's timeline).
                segments_json = [restored_segment(segment, source_range.start) for segment in segments_json]
            section_duration = (
                source_range.source_duration if source_range is not None else file_duration
            )

            wanted_clips = target_clip_limit = max(1, clip_limit)
            if spare_clips and workflow == "highlights" and relevant_parts is not None:
                target_clip_limit += final_look.spares(wanted_clips)
            lazy_reserve_segments: List[Dict[str, Any]] = []
            primary_segments = segments_json
            if (
                audio_first
                and workflow in ("highlights", "topic")
                and not final_plan
                and len(segments_json) > target_clip_limit
            ):
                if workflow == "topic":
                    non_reserve = [
                        s for s in segments_json if not (s.get("workflow_meta") or {}).get("reserve")
                    ]
                    reserve_only = [
                        s for s in segments_json if (s.get("workflow_meta") or {}).get("reserve")
                    ]
                    if non_reserve and reserve_only:
                        primary_segments = non_reserve
                        lazy_reserve_segments = reserve_only
                    else:
                        primary_segments = segments_json[:target_clip_limit]
                        lazy_reserve_segments = segments_json[target_clip_limit:]
                else:
                    primary_segments = segments_json[:target_clip_limit]
                    lazy_reserve_segments = segments_json[target_clip_limit:]

            async def _materialize_section_source(
                target_segments: List[Dict[str, Any]],
                audio_source: Path,
            ) -> Path:
                if plan_reach is not None:
                    await run_in_thread(plan_reach, audio_source, target_segments)
                if source_type in {"twitch", "kick"}:
                    materialized = await run_stream_download(
                        download_stream_sections, url, target_segments, section_duration, task_id,
                        max_duration=None if source_range is not None else duration_limit,
                        operation=PROCESSING_OPERATION,
                        should_cancel=should_cancel,
                        **({"live": True} if source_range is not None and source_range.live else {}),
                    )
                    # Shift word timings onto the stitched sections' timeline.
                    await run_in_thread(
                        copy_transcript_sidecar, audio_source, materialized,
                        await run_in_thread(load_time_map, materialized),
                    )
                    return materialized
                return await run_download_in_thread(
                    materialize_clip_source, url, video_id, target_segments,
                    task_id=task_id, budget=job_budget, duration=section_duration,
                    audio_path=audio_source, quality=download_quality,
                    progress_callback=progress_callback, progress=65,
                    **({"live": True} if live_now else {}),
                )

            finish_stage("selection_seconds")
            section_audio_path: Optional[Path] = None
            section_materialized = False
            if audio_first:
                audio_path = video_path
                section_audio_path = audio_path
                if progress_callback:
                    await progress_callback(
                        65, "Downloading selected segments...", "processing"
                    )
                section_error = None
                spoken = await run_in_thread(load_cached_transcript_data, audio_path) if workflow == "highlights" and not final_plan and source_range is None and not live_now else None
                look_through = spoken is not None and silent.worth_all_of_it(spoken.get("words") or [], section_duration)
                try:
                    # Where hardly anybody speaks, the clips are found by looking: that takes all of the picture.
                    video_path = await _materialize_section_source(
                        [{**segments_json[0], "source_ranges": [[0.0, float(section_duration)]]}] if look_through else primary_segments, audio_path)
                    section_materialized = True
                except DownloadBudgetExceeded as exc:
                    raise Exception(str(exc)) from exc
                except Exception as exc:
                    if source_type in {"twitch", "kick"} and isinstance(exc, StreamSourceError):
                        raise
                    if source_type == "youtube" and live_now:
                        # A full download of a live video would never end.
                        raise
                    section_error = exc

                if section_error is not None:
                    lazy_reserve_segments = []
                    if progress_callback:
                        await progress_callback(65, DownloadRecovery.FULL_VIDEO.value, "processing")
                    logger.warning(
                        "Section download failed, falling back to a full download: %s",
                        public_download_error(section_error),
                        extra={"task_id": task_id, "youtube_download_kind": "section_materialization",
                               "youtube_outcome": "failure", "youtube_error_type": type(section_error).__name__},
                    )
                    if source_type in {"twitch", "kick"}:
                        video_path = await run_stream_download(
                            download_stream_video, url, section_duration, task_id,
                            max_duration=None if source_range is not None else duration_limit,
                            operation=PROCESSING_OPERATION,
                            should_cancel=should_cancel,
                        )
                    else:
                        video_path = await VideoService.download_video(
                            url, task_id=task_id, quality=download_quality, budget=job_budget,
                            skip_proxy=not isinstance(section_error, PartialDownloadUnavailable),
                            progress_callback=progress_callback, download_progress=65,
                        )
                        video_path = preserve_geo_restriction(video_path, section_error)
                        if video_path and source_range is not None:
                            # A shared full download never gets the part's word timings.
                            video_path = await run_in_thread(_private_link, Path(video_path), range_dir)
                    if video_path and audio_path:
                        await run_in_thread(copy_transcript_sidecar, audio_path, video_path)
                        if source_range is None:
                            await run_in_thread(persist_cache_sidecar, video_path)
                if not video_path:
                    raise Exception("Failed to download selected segments") from section_error
                # Transcription used the audio download. The picture is only
                # available now, so the 1080p/60 cap has to run again or a
                # section download stays at the source resolution.
                if should_cancel and await should_cancel():
                    raise Exception("Task cancelled")
                video_path = await VideoService._prepare_source_for_pipeline(video_path)
                if look_through:
                    found = await VideoService._seen_moments(
                        Path(video_path), spoken, section_duration, target_clip_limit, runtime_config.clip_duration)
                    if found:
                        segments_json = primary_segments = VideoService._with_seen(segments_json, found, spoken, section_duration)[:target_clip_limit]
                        lazy_reserve_segments = []
            elif range_render_source is not None:
                # Render from the full file, through a private link that carries
                # the part's word timings on the source's timeline.
                # A VOD download belongs to this job's stream operation and is
                # cleaned with it, so it takes the timings directly.
                analysis_path = video_path
                video_path = (
                    # A section of an upload is this job's own file already.
                    range_render_source if source_type in {"twitch", "kick"} or upload_section is not None
                    else await run_in_thread(_private_link, range_render_source, range_dir)
                )
                if upload_section is not None:
                    await run_in_thread(
                        copy_transcript_sidecar, analysis_path, video_path,
                        await run_in_thread(load_time_map, video_path),
                    )
                else:
                    await run_in_thread(copy_transcript_sidecar, analysis_path, video_path)

            finish_stage("materialize_seconds")
            # The picture is only available now when analysis ran on audio.
            if workflow in ("highlights", "topic"):
                if segments_json and not final_plan:
                    # A cached full YouTube download already covers reserve candidates
                    # without needing a second section materialization pass.
                    if (
                        lazy_reserve_segments
                        and section_materialized
                        and source_type == "youtube"
                        and await run_in_thread(load_time_map, video_path) is None
                    ):
                        lazy_reserve_segments = []

                    if lazy_reserve_segments and section_materialized and section_audio_path is not None:
                        drop_fn = VideoService._drop_static_segments
                        drop_params = inspect.signature(drop_fn).parameters
                        accepts_allow_all = "allow_all_static" in drop_params
                        accepts_status = "status_out" in drop_params
                        any_notice = False
                        primary_video_path = video_path

                        primary_status: Dict[str, Any] = {}
                        try:
                            primary_kwargs: Dict[str, Any] = {}
                            if accepts_allow_all:
                                # Defer the whole-source-static fallback until reserve
                                # candidates have also been inspected.
                                primary_kwargs["allow_all_static"] = False
                            if accepts_status:
                                primary_kwargs["status_out"] = primary_status
                            kept = await run_in_thread(
                                drop_fn, video_path, primary_segments, **primary_kwargs
                            )
                            any_notice = bool(primary_status.get("any_notice"))
                        except Exception:
                            logger.exception("Visual suitability check failed; keeping primary segments")
                            kept = list(primary_segments)

                        remaining_reserve = list(lazy_reserve_segments)
                        backfilled = False
                        while len(kept) < target_clip_limit and remaining_reserve:
                            if should_cancel and await should_cancel():
                                raise Exception("Task cancelled")
                            shortfall = target_clip_limit - len(kept)
                            batch = remaining_reserve[:shortfall]
                            remaining_reserve = remaining_reserve[shortfall:]
                            logger.info(
                                "Visual check dropped %d segment(s); fetching %d reserve replacement(s)",
                                shortfall,
                                len(batch),
                            )
                            try:
                                next_video_path = await _materialize_section_source(
                                    kept + batch, section_audio_path
                                )
                                next_video_path = await VideoService._prepare_source_for_pipeline(next_video_path)
                            except Exception as exc:
                                logger.warning(
                                    "Reserve section backfill failed (%s); keeping %d validated segment(s)",
                                    public_download_error(exc) if source_type == "youtube" else exc,
                                    len(kept),
                                )
                                break
                            backfilled = True
                            if (
                                next_video_path != video_path
                                and video_path != primary_video_path
                                and source_type == "youtube"
                                and video_id
                            ):
                                await run_in_thread(cleanup_downloaded_files, video_id, source_path=video_path)
                            video_path = next_video_path
                            batch_status: Dict[str, Any] = {}
                            try:
                                batch_kwargs: Dict[str, Any] = {}
                                if accepts_allow_all:
                                    batch_kwargs["allow_all_static"] = False
                                if accepts_status:
                                    batch_kwargs["status_out"] = batch_status
                                batch_kept = await run_in_thread(
                                    drop_fn, video_path, batch, **batch_kwargs
                                )
                                any_notice = any_notice or bool(batch_status.get("any_notice"))
                            except Exception:
                                logger.exception("Visual suitability check failed on reserve; keeping batch")
                                batch_kept = batch
                            kept.extend(batch_kept)

                        if not kept and not any_notice and accepts_allow_all:
                            logger.warning(
                                "Every selected segment shows a still picture; keeping them all "
                                "because the whole source looks static"
                            )
                            kept = list(primary_segments)
                            if video_path != primary_video_path:
                                if source_type == "youtube" and video_id:
                                    await run_in_thread(cleanup_downloaded_files, video_id, source_path=video_path)
                                video_path = primary_video_path
                            elif backfilled:
                                # Stream section downloads overwrite the same file in place;
                                # re-materialize primary segments so the file matches kept.
                                try:
                                    video_path = await _materialize_section_source(
                                        primary_segments, section_audio_path
                                    )
                                    video_path = await VideoService._prepare_source_for_pipeline(video_path)
                                except Exception:
                                    logger.warning("Could not restore primary stream sections for static source")
                        elif primary_video_path != video_path and source_type == "youtube" and video_id:
                            await run_in_thread(cleanup_downloaded_files, video_id, source_path=primary_video_path)

                        segments_json = kept
                    else:
                        try:
                            drop_fn = VideoService._drop_static_segments
                            drop_kwargs = (
                                {"max_keep": target_clip_limit}
                                if (
                                    not final_plan
                                    and target_clip_limit
                                    and "max_keep" in inspect.signature(drop_fn).parameters
                                )
                                else {}
                            )
                            segments_json = await run_in_thread(
                                drop_fn, video_path, segments_json, **drop_kwargs
                            )
                        except Exception:
                            logger.exception("Visual suitability check failed; keeping every segment")

                if not final_plan:
                    segments_json = segments_json[:target_clip_limit]
                    if target_clip_limit > wanted_clips:
                        # Rendered only when one of the wanted ones turns out poor (media/final_look.py).
                        segments_json = segments_json[:wanted_clips] + [{**segment, "spare": True} for segment in segments_json[wanted_clips:]]
                if not segments_json:
                    raise ValueError("No usable footage remains after excluding interruption notices.")
            elif final_plan:
                pass
            elif workflow == "series":
                # Parts tell one story in order; a still picture is never a reason to skip one.
                await run_in_thread(VideoService._log_static_parts, video_path, segments_json)
            else:
                min_seconds = workflow_budget(
                    workflow, workflow_spec.clip_length, source_seconds, workflow_spec.setting("target_seconds")
                ).min
                segments_json = [
                    await run_in_thread(
                        VideoService._drop_static_ranges,
                        video_path, segment, min_seconds, cleanup_settings,
                    )
                    for segment in segments_json
                ]
                _sync_plan_ranges(workflow_plan, segments_json)

            if workflow != "highlights":
                restored_plan = workflow_final is not None
                if workflow_final is None:
                    for segment in segments_json:
                        (segment.get("workflow_meta") or {}).pop("reserve", None)
                    workflow_final = {
                        "segments": segments_json,
                        "plan": workflow_plan,
                        "summary": workflow_result.summary,
                        "key_topics": workflow_result.key_topics,
                        "analysis_json": workflow_result.to_cache_json(),
                    }
                    # Frozen for retries: finished parts stay valid only against these exact cuts.
                    await save_checkpoint({"workflow_final": workflow_final})
                await metadata_task
                finish_stage("finalize_plan_seconds")
                VideoService._stop_background(peaks_task)
                return {
                    "stage_seconds": stage_seconds,
                    "segments": segments_json,
                    "segments_to_render": segments_json,
                    "video_path": str(video_path),
                    "source_range_dir": str(range_dir) if range_dir else None,
                    "clips": [],
                    "summary": workflow_final["summary"],
                    "key_topics": workflow_final["key_topics"],
                    "transcript": transcript,
                    "analysis_json": workflow_final["analysis_json"],
                    "workflow_plan": workflow_plan,
                    "workflow_plan_restored": restored_plan,
                }

            await save_checkpoint({"segments": segments_json})
            if metadata_task is not None:
                await metadata_task
            finish_stage("finalize_plan_seconds")
            VideoService._stop_background(peaks_task)

            return {
                "stage_seconds": stage_seconds,
                "segments": segments_json,
                "segments_to_render": segments_json,
                "video_path": str(video_path),
                "source_range_dir": str(range_dir) if range_dir else None,
                "clips": [],
                "summary": relevant_parts.summary if relevant_parts else None,
                "key_topics": relevant_parts.key_topics if relevant_parts else None,
                "transcript": transcript,
                "analysis_json": json.dumps(
                    {
                        "summary": relevant_parts.summary if relevant_parts else None,
                        "key_topics": relevant_parts.key_topics
                        if relevant_parts
                        else [],
                        "most_relevant_segments": segments_json,
                    }
                ),
            }

        except (Exception, asyncio.CancelledError) as e:
            VideoService._stop_background(peaks_task)
            # Paid word timings are kept even when the pipeline fails; the media
            # they describe must not be removed while they upload.
            await VideoService._drain_background(metadata_task)
            if range_dir is not None:
                shutil.rmtree(range_dir, ignore_errors=True)
            if source_type == "youtube" and video_path is not None:
                video_id = get_youtube_video_id(url)
                if video_id:
                    try:
                        cleanup_downloaded_files(video_id, source_path=video_path)
                    except Exception:
                        logger.exception("Could not clean up failed YouTube download")
            logger.error(f"Error in video processing pipeline: {e}")
            raise
        finally:
            if timing_dir is not None:
                timing_dir.cleanup()


_DEFAULT_PREPARE_SOURCE = VideoService.prepare_source

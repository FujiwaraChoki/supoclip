"""Cached YouTube audio and clip-range media.

Analysis uses the full audio track. Rendering uses only the selected time
ranges (padded and merged). Files live under ``youtube-cache/<video id>`` and
are copied to object storage when media storage is S3. Edits reuse that cache
and download a new range only when the cut extends past what is stored.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import threading
import fcntl
import inspect
import json
import logging
import math
import os
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable, Optional

from .config import get_config
from .download_progress import DownloadRecovery, report_download_recovery
from .segment_edges import (
    EDGE_KEY, EDGE_OFFSET_KEY, FAR_ROOM, LOCAL_WINDOW_CUTS_KEY, LOCAL_WINDOW_KEY, STORY_FAR_KEY, STORY_SPAN_KEY, far_passages, ordered_pair,
    reviewed_edges,
)
from .youtube_proxy import (
    AudioDownloadForbidden,
    ByteBudget,
    DownloadBudgetExceeded,
    LiveDvrUnavailable,
    PartialDownloadUnavailable,
    YouTubeAgeRestrictedError,
    YouTubeDownloadError,
    YouTubeGeoRestrictedError,
    _exception_chain,
    is_age_restricted_error,
    is_geo_restricted_error,
    YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY,
    capped_height,
    download_audio,
    download_audio_section,
    download_section_file,
    log_youtube_attempt,
    proxy_configured,
    public_download_error,
    redact_secrets,
)

logger = logging.getLogger(__name__)

CACHE_DIRNAME = "youtube-cache"
WORK_DIRNAME = "youtube-work"
MANIFEST_NAME = "manifest.json"
# Checkpoint long selections in minutes of source media, independent of transfer speed.
SECTION_WINDOW_SECONDS = 60
# v2 rejects auto-dub tracks before language_preference. Cached v1 audio is discarded.
AUDIO_POLICY = "original-v2"


def parse_clock(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    if ":" not in text:
        try:
            return float(text)
        except ValueError:
            return None
    parts = text.split(":")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return None
    if len(numbers) == 2:
        return numbers[0] * 60 + numbers[1]
    if len(numbers) == 3:
        return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    return None


def merge_ranges(
    ranges: Iterable[tuple[float, float]],
    *,
    padding: float = 0.0,
    duration: Optional[float] = None,
) -> list[tuple[float, float]]:
    """Pad each range, clamp to the media, and merge overlaps."""
    padded: list[tuple[float, float]] = []
    for start, end in ranges:
        try:
            start_value = float(start)
            end_value = float(end)
        except (TypeError, ValueError):
            continue
        if end_value <= start_value:
            continue
        start_value = max(0.0, start_value - padding)
        end_value = end_value + padding
        if duration is not None and duration > 0:
            end_value = min(end_value, float(duration))
        if end_value > start_value:
            padded.append((start_value, end_value))
    padded.sort()
    merged: list[list[float]] = []
    for start, end in padded:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(start, end) for start, end in merged]


def missing_intervals(
    cached: Iterable[tuple[float, float]],
    needed: Iterable[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Portions of ``needed`` that no cached range fully covers."""
    have = sorted((float(start), float(end)) for start, end in cached if end > start)
    gaps: list[tuple[float, float]] = []
    for start, end in needed:
        cursor = float(start)
        limit = float(end)
        if limit <= cursor:
            continue
        for cached_start, cached_end in have:
            if cached_end <= cursor:
                continue
            if cached_start >= limit:
                break
            if cached_start > cursor + COVERAGE_TOLERANCE_SECONDS:
                gaps.append((cursor, min(cached_start, limit)))
            cursor = max(cursor, cached_end)
            if cursor >= limit:
                break
        if cursor < limit - COVERAGE_TOLERANCE_SECONDS:
            gaps.append((cursor, limit))
    return merge_ranges(gaps, padding=0.0)


def ranges_from_segments(segments: Iterable[dict]) -> list[tuple[float, float]]:
    """Source intervals a render of these segments reads.

    A segment with explicit ranges (a planned workflow clip, an edited or
    merged clip) plays only those. Its MM:SS labels are display text, and for
    a recap or trailer they would span minutes that never play.

    A highlight plays from its reviewed first word to its reviewed last one
    (``edge_seconds``), which can sit a sentence or two outside its labels.
    The interval covers both, so the padded section holds the words the
    render cuts on, and no other section is stitched in next to them. It
    stays on whole seconds, as labels are: a section that started on a
    fraction would put every label of the stitched file between two seconds,
    and ``localize_segment`` writes labels in whole seconds.
    """
    collected: list[tuple[float, float]] = []
    for segment in segments:
        explicit: list[tuple[float, float]] = []
        for key in ("keep_ranges", "source_ranges"):
            for item in segment.get(key) or []:
                if isinstance(item, dict):
                    item_start, item_end = item.get("start"), item.get("end")
                else:
                    try:
                        item_start, item_end = item[0], item[1]
                    except (TypeError, IndexError, KeyError):
                        continue
                if item_start is not None and item_end is not None and float(item_end) > float(item_start):
                    explicit.append((float(item_start), float(item_end)))
        start = parse_clock(segment.get("start_time"))
        end = parse_clock(segment.get("end_time"))
        if not explicit and start is not None and end is not None and end > start:
            edges = reviewed_edges(segment, start, end)
            if edges is not None:
                start, end = min(start, float(math.floor(edges[0]))), max(end, float(math.ceil(edges[1])))
            wider = ordered_pair(segment.get(STORY_SPAN_KEY))
            if wider is not None:
                start, end = min(start, float(math.floor(wider[0]))), max(end, float(math.ceil(wider[1])))
            collected.append((start, end))
            collected.extend((max(0.0, float(math.floor(far[0] - FAR_ROOM[0]))), float(math.ceil(far[1] + FAR_ROOM[1]))) for far in far_passages(segment))
        hook_start = parse_clock(segment.get("hook_start_time"))
        hook_end = parse_clock(segment.get("hook_end_time"))
        if hook_start is not None and hook_end is not None and hook_end > hook_start:
            collected.append((hook_start, hook_end))
        collected.extend(explicit)
    return collected


@dataclass(frozen=True)
class TimeSpan:
    original_start: float
    original_end: float
    local_start: float

    @property
    def local_end(self) -> float:
        return self.local_start + (self.original_end - self.original_start)


# Section cuts land on frame boundaries, so allow a few frames either side.
COVERAGE_TOLERANCE_SECONDS = 0.15
# Older clips stored an end rounded to the whole second ("00:59" for a 58.6s
# source), up to half a second past the file. Such an end means the file's end.
ROUNDED_END_SLACK_SECONDS = 0.5


class SourceCoverageError(ValueError):
    """A media file does not hold every requested source range."""


@dataclass(frozen=True)
class TimeMap:
    """Maps original source time onto a concatenated local file."""

    spans: tuple[TimeSpan, ...]
    # Length of the whole source, when the job that built the file knew it: a span that reaches it ends
    # with the source, not at a cut. None for files written before this was recorded, and for live streams.
    source_duration: Optional[float] = None

    def contains(self, timestamp: float) -> bool:
        return any(span.original_start <= timestamp <= span.original_end for span in self.spans)

    def to_local(self, timestamp: float) -> float:
        for span in self.spans:
            if span.original_start <= timestamp <= span.original_end:
                return span.local_start + (timestamp - span.original_start)
        if not self.spans:
            return timestamp
        nearest = min(
            self.spans,
            key=lambda span: min(abs(timestamp - span.original_start), abs(timestamp - span.original_end)),
        )
        if timestamp < nearest.original_start:
            return nearest.local_start
        return nearest.local_end

    def to_original(self, timestamp: float) -> float:
        for span in self.spans:
            if span.local_start <= timestamp <= span.local_end:
                return span.original_start + (timestamp - span.local_start)
        if not self.spans:
            return timestamp
        nearest = min(
            self.spans,
            key=lambda span: min(abs(timestamp - span.local_start), abs(timestamp - span.local_end)),
        )
        if timestamp < nearest.local_start:
            return nearest.original_start
        return nearest.original_end

    def covered_local_range(
        self, start: float, end: float, tolerance: float = COVERAGE_TOLERANCE_SECONDS
    ) -> Optional[tuple[float, float]]:
        """The local range that plays ``start``-``end`` in full, or None.

        The pieces of the file that hold the range must be adjacent both in
        the source and in the file. Anything else would play a shorter or
        different stretch of the video.
        """
        pieces = []
        for span in self.spans:
            a, b = max(start, span.original_start), min(end, span.original_end)
            if b > a:
                pieces.append((a, b, span.local_start + a - span.original_start, span.local_start + b - span.original_start))
        if not pieces:
            return None
        pieces.sort()
        if pieces[0][0] > start + tolerance or pieces[-1][1] < end - tolerance:
            return None
        for previous, current in zip(pieces, pieces[1:]):
            if current[0] > previous[1] + tolerance or abs(current[2] - previous[3]) > tolerance:
                return None
        return pieces[0][2], pieces[-1][3]

    def contiguous_stretch(
        self, start: float, end: float, tolerance: float = COVERAGE_TOLERANCE_SECONDS
    ) -> Optional[list[TimeSpan]]:
        """The pieces of the file that play the source on without a jump, around ``start``-``end``.

        A file stitched from sections plays stretches of the source that are
        far apart, one right after the other. This is the whole stretch that
        holds most of ``start``-``end`` (pieces that follow each other in the
        source and in the file, within the tolerance ``covered_local_range``
        allows, are one stretch). Before and after it the file shows another
        part of the video. None when the file holds nothing of the range.
        """
        stretches: list[list[TimeSpan]] = []
        for span in sorted(self.spans, key=lambda item: item.local_start):
            previous = stretches[-1][-1] if stretches else None
            if (
                previous is not None
                and abs(span.original_start - previous.original_end) <= tolerance
                and abs(span.local_start - previous.local_end) <= tolerance
            ):
                stretches[-1].append(span)
            else:
                stretches.append([span])
        best: Optional[list[TimeSpan]] = None
        most = 0.0
        for stretch in stretches:
            held = sum(
                max(0.0, min(end, span.original_end) - max(start, span.original_start)) for span in stretch
            )
            if held > most:
                best, most = stretch, held
        return best

    def contiguous_local_range(
        self, start: float, end: float, tolerance: float = COVERAGE_TOLERANCE_SECONDS
    ) -> Optional[tuple[float, float]]:
        """The stretch of the file that plays the source on without a jump, around ``start``-``end``.

        The file's own seconds of ``contiguous_stretch``; None when the file holds nothing of the range.
        """
        best = self.contiguous_stretch(start, end, tolerance)
        if best is None:
            return None
        return best[0].local_start, best[-1].local_end

    def stretch_cuts(
        self, start: float, end: float, tolerance: float = COVERAGE_TOLERANCE_SECONDS
    ) -> tuple[bool, bool]:
        """Whether the stretch around ``start``-``end`` begins and ends at a cut the download made.

        It begins at a cut unless it begins with the source. It ends at one unless the source's length is
        known and the stretch reaches it: whatever is being said at a cut goes on in the source, while the
        source's own last word is the end of what was said.
        """
        best = self.contiguous_stretch(start, end, tolerance)
        if best is None:
            return True, True
        begins_at_cut = best[0].original_start > tolerance
        ends_at_cut = self.source_duration is None or best[-1].original_end < self.source_duration - tolerance
        return begins_at_cut, ends_at_cut

    def to_local_ranges(
        self, ranges: Iterable[tuple[float, float]], *, strict: bool = False
    ) -> list[tuple[float, float]]:
        """Map source ranges onto the file.

        By default a range the file does not hold is clamped to the nearest
        piece. ``strict`` raises ``SourceCoverageError`` instead, so a caller
        never renders a shorter clip than it asked for.
        """
        converted = []
        for start, end in ranges:
            if strict:
                local = self.covered_local_range(float(start), float(end))
                if local is None:
                    raise SourceCoverageError(
                        f"The source file does not contain {float(start):.2f}-{float(end):.2f}s"
                    )
                converted.append(local)
                continue
            local_start = self.to_local(float(start))
            local_end = self.to_local(float(end))
            if local_end > local_start:
                converted.append((local_start, local_end))
        return converted

    def to_original_ranges(self, ranges: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
        converted = []
        for start, end in ranges:
            if not self.spans:
                if end > start:
                    converted.append((float(start), float(end)))
                continue
            # A local range may cross a stitched-section boundary. Map each
            # intersection, never the omitted source interval between them.
            for span in self.spans:
                a, b = max(float(start), span.local_start), min(float(end), span.local_end)
                if b > a:
                    converted.append((span.original_start + a - span.local_start,
                                      span.original_start + b - span.local_start))
        return converted


def build_time_map(pieces: Iterable[tuple[float, float]]) -> TimeMap:
    local = 0.0
    spans: list[TimeSpan] = []
    for start, end in pieces:
        start_value, end_value = float(start), float(end)
        if end_value <= start_value:
            continue
        # A cache-file boundary in a continuous shot is not an edit.
        if spans and spans[-1].original_end == start_value:
            previous = spans[-1]
            spans[-1] = TimeSpan(previous.original_start, end_value, previous.local_start)
        else:
            spans.append(TimeSpan(start_value, end_value, local))
        local += end_value - start_value
    return TimeMap(tuple(spans))


def timeline_path(media_path: Path) -> Path:
    return media_path.with_suffix(".timeline.json")


def save_time_map(media_path: Path, time_map: TimeMap) -> None:
    payload = {
        "version": 1,
        "spans": [
            {
                "original_start": span.original_start,
                "original_end": span.original_end,
                "local_start": span.local_start,
            }
            for span in time_map.spans
        ],
    }
    if time_map.source_duration is not None:
        payload["source_duration"] = time_map.source_duration
    # Write then rename, so a reader never sees half a timeline.
    destination = timeline_path(media_path)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    temporary.replace(destination)


def load_time_map(media_path: Path) -> Optional[TimeMap]:
    path = timeline_path(media_path)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        spans = tuple(
            TimeSpan(
                original_start=float(item["original_start"]),
                original_end=float(item["original_end"]),
                local_start=float(item["local_start"]),
            )
            for item in payload.get("spans") or []
        )
        source_duration = payload.get("source_duration") if isinstance(payload, dict) else None
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        logger.warning("Ignoring unreadable YouTube timeline sidecar %s", path)
        return None
    if (isinstance(source_duration, bool) or not isinstance(source_duration, (int, float))
            or not math.isfinite(source_duration) or source_duration <= 0):
        source_duration = None
    return TimeMap(spans, float(source_duration) if source_duration is not None else None) if spans else None


def shift_transcript(payload: dict, time_map: TimeMap) -> dict:
    """Copy word timings onto the concatenated file's timeline."""
    from .media.transcription import repair_split_words

    # While the words are still the whole text: what is left of them after the move cannot be compared with it.
    payload = repair_split_words(payload)

    def shift_word(word: dict) -> Optional[dict]:
        if not isinstance(word, dict):
            return None
        start = float(word.get("start") or 0)
        end = float(word.get("end") or start)
        midpoint = ((start + end) / 2.0) / 1000.0
        if not time_map.contains(midpoint):
            return None
        copied = dict(word)
        copied["start"] = int(round(time_map.to_local(start / 1000.0) * 1000))
        copied["end"] = int(round(time_map.to_local(end / 1000.0) * 1000))
        return copied

    words = [shifted for word in payload.get("words") or [] if (shifted := shift_word(word))]
    utterances = []
    for utterance in payload.get("utterances") or []:
        if not isinstance(utterance, dict):
            continue
        utterance_words = [
            shifted for word in utterance.get("words") or [] if (shifted := shift_word(word))
        ]
        start = utterance.get("start")
        end = utterance.get("end")
        if start is None or end is None:
            continue
        midpoint = (float(start) + float(end)) / 2.0 / 1000.0
        if not time_map.contains(midpoint) and not utterance_words:
            continue
        copied = dict(utterance)
        copied["start"] = int(round(time_map.to_local(float(start) / 1000.0) * 1000))
        copied["end"] = int(round(time_map.to_local(float(end) / 1000.0) * 1000))
        copied["words"] = utterance_words
        utterances.append(copied)
    shifted_payload = dict(payload)
    shifted_payload["words"] = words
    shifted_payload["utterances"] = utterances
    return shifted_payload


def unshift_transcript(payload: dict, time_map: TimeMap) -> dict:
    """Move word timings from a mapped file's own timeline back onto the source's."""

    def to_original(value) -> int:
        return int(round(time_map.to_original(float(value) / 1000.0) * 1000))

    def unshift_word(word):
        if not isinstance(word, dict):
            return word
        copied = dict(word)
        start = float(word.get("start") or 0)
        copied["start"] = to_original(start)
        copied["end"] = to_original(float(word.get("end") or start))
        return copied

    restored = dict(payload)
    restored["words"] = [unshift_word(word) for word in payload.get("words") or []]
    utterances = []
    for utterance in payload.get("utterances") or []:
        if not isinstance(utterance, dict):
            continue
        copied = dict(utterance)
        for key in ("start", "end"):
            if utterance.get(key) is not None:
                copied[key] = to_original(utterance[key])
        copied["words"] = [unshift_word(word) for word in utterance.get("words") or []]
        utterances.append(copied)
    restored["utterances"] = utterances
    return restored


def copy_transcript_sidecar(source: Path, dest: Path, time_map: Optional[TimeMap] = None) -> None:
    """Copy word timings to ``dest``, on ``time_map``'s timeline when given.

    A source with its own timeline (the audio of a picked part of a video)
    holds local timings; they are moved onto the original timeline first.
    """
    cache = source.with_suffix(".transcript_cache.json")
    if not cache.exists():
        return
    dest_cache = dest.with_suffix(".transcript_cache.json")
    source_map = load_time_map(source)
    if source_map is None and time_map is None:
        try:
            with cache.open("rb") as handle:
                prefix = handle.read(64).lstrip()
            if prefix.startswith(b"{"):
                if cache.resolve() != dest_cache.resolve():
                    shutil.copyfile(cache, dest_cache)
                return
        except OSError:
            return
    try:
        payload = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if source_map is not None:
        payload = unshift_transcript(payload, source_map)
    if time_map is not None:
        payload = shift_transcript(payload, time_map)
    dest_cache.write_text(json.dumps(payload), encoding="utf-8")


def localize_segment(segment: dict, time_map: TimeMap) -> dict:
    """A segment on the timeline of the file ``time_map`` describes (a file stitched from sections)."""
    from .clip_source_map import normalize_source_ranges
    from .media.timeline import seconds_to_mmss

    local = dict(segment)
    for key in ("start_time", "end_time", "hook_start_time", "hook_end_time"):
        parsed = parse_clock(segment.get(key))
        if parsed is None:
            continue
        local[key] = seconds_to_mmss(time_map.to_local(parsed))
    start, end = parse_clock(segment.get("start_time")), parse_clock(segment.get("end_time"))
    # The stretch of the file this clip is in. The render keeps a clip cut from its labels inside it: on
    # either side the file plays another part of the video.
    window = (
        time_map.contiguous_local_range(start, end)
        if start is not None and end is not None and end > start
        else None
    )
    # Reviewed word times take precedence over the labels at render time, so they are mapped exactly or
    # not at all: a word the file does not hold is never snapped to the join between two sections.
    edges = reviewed_edges(segment, start, end)
    placed = time_map.covered_local_range(*edges) if edges is not None else None
    if placed is not None and window is not None and not (
        window[0] - COVERAGE_TOLERANCE_SECONDS <= placed[0] and placed[1] <= window[1] + COVERAGE_TOLERANCE_SECONDS
    ):
        placed = None
    local.pop(EDGE_KEY, None)
    local.pop(EDGE_OFFSET_KEY, None)
    if placed is not None and placed[1] > placed[0]:
        local[EDGE_KEY] = [placed[0], placed[1]]
    elif edges is not None:
        logger.info(
            "Reviewed edges of clip %s-%s are not in the downloaded sections; its labels are resolved instead",
            segment.get("start_time"), segment.get("end_time"),
        )
    if STORY_FAR_KEY in local:
        # A passage the file does not hold in full is as good as none.
        held = [(*there, *around) for far in far_passages(segment) if (there := time_map.covered_local_range(*far[:2])) is not None
                and (around := time_map.contiguous_local_range(*far[:2])) is not None]
        local[STORY_FAR_KEY] = {**segment[STORY_FAR_KEY], "at": [list(item) for item in held]}
    explicit = False
    for key in ("keep_ranges", "source_ranges"):
        ranges = segment.get(key)
        if ranges:
            local[key] = time_map.to_local_ranges(ranges)
            # As the render reads them: ranges it cannot use leave the clip to its labels.
            explicit = explicit or bool(normalize_source_ranges(local[key]))
    local.pop(LOCAL_WINDOW_KEY, None)
    local.pop(LOCAL_WINDOW_CUTS_KEY, None)
    if window is not None and not explicit:
        local[LOCAL_WINDOW_KEY] = [window[0], window[1]]
        # A stretch that begins with the source, or ends with it, cuts no sentence in half there.
        local[LOCAL_WINDOW_CUTS_KEY] = list(time_map.stretch_cuts(start, end))
    return local


def restore_clip_timeline(clip_info: dict, time_map: Optional[TimeMap], original: dict) -> dict:
    if not clip_info or time_map is None:
        return clip_info
    from .clip_source_map import load_clip_source_ranges, load_clip_output_offsets, save_clip_source_ranges

    path = Path(clip_info["path"])
    local_ranges = load_clip_source_ranges(path)
    if local_ranges:
        original_ranges, original_offsets = [], []
        for local_range, offset in zip(local_ranges, load_clip_output_offsets(path, local_ranges)):
            cursor = offset
            for start, end in time_map.to_original_ranges([local_range]):
                original_ranges.append((start, end))
                original_offsets.append(cursor)
                cursor += end - start
        save_clip_source_ranges(path, original_ranges, original_offsets)
    if original.get("start_time") is not None:
        clip_info["start_time"] = original["start_time"]
    if original.get("end_time") is not None:
        clip_info["end_time"] = original["end_time"]
    if clip_info.get("keep_ranges"):
        clip_info["keep_ranges"] = time_map.to_original_ranges(clip_info["keep_ranges"])
    return clip_info


def local_ranges_for(
    media_path: Path, ranges: list[tuple[float, float]], *, strict: bool = False
) -> list[tuple[float, float]]:
    """Source ranges in ``media_path``'s own time.

    ``strict`` raises ``SourceCoverageError`` when the file does not hold a
    range in full, for a section file and for a full file alike.
    """
    time_map = load_time_map(media_path)
    if time_map is not None:
        return time_map.to_local_ranges(ranges, strict=strict)
    converted = [(float(start), float(end)) for start, end in ranges]
    if strict and converted:
        from .media.ffmpeg import ffprobe_duration

        try:
            duration = ffprobe_duration(Path(media_path))
        except RuntimeError:
            # Unreadable media fails the render itself; the prepared length
            # is checked again afterwards.
            logger.warning("Could not read the duration of %s", media_path)
            return converted
        last = max(end for _, end in converted)
        if duration and last > duration + COVERAGE_TOLERANCE_SECONDS:
            clamped = [(start, min(end, duration)) for start, end in converted]
            if last > duration + ROUNDED_END_SLACK_SECONDS + COVERAGE_TOLERANCE_SECONDS or any(
                start >= end for start, end in clamped
            ):
                raise SourceCoverageError(
                    f"The source file ends before {last:.2f}s"
                )
            logger.info("Clamped a rounded end of %.2fs to the file's %.2fs", last, duration)
            return clamped
    return converted


def private_work_copy(media_path: Path, video_id: str, task_id: Optional[str]) -> Optional[Path]:
    """Hard-link another job's assembled timeline into a new work directory.

    A ``youtube-work`` file belongs to the job that assembled it, which may
    delete its directory at any time. The links keep this job's copy whole
    until it removes its own directory. None when linking is not possible.
    """
    import os

    source = Path(media_path)
    if not is_youtube_work_path(source) or not source.is_file():
        return None
    work = _work_dir(video_id, task_id)
    try:
        for sibling in source.parent.glob(f"{source.stem}.*"):
            if sibling.is_file() and not sibling.name.endswith(".tmp"):
                os.link(sibling, work / sibling.name)
    except OSError:
        shutil.rmtree(work, ignore_errors=True)
        return None
    copy = work / source.name
    return copy if copy.exists() else None


@dataclass
class CachedPiece:
    start: float
    end: float
    path: Path


def cache_root(config=None) -> Path:
    runtime = config or get_config()
    return Path(runtime.temp_dir) / CACHE_DIRNAME


def cache_dir_for(video_id: str, config=None) -> Path:
    return cache_root(config) / video_id


def is_preserved_cache_path(path: Optional[Path]) -> bool:
    return path is not None and CACHE_DIRNAME in Path(path).parts


def is_youtube_work_path(path: Optional[Path]) -> bool:
    return path is not None and WORK_DIRNAME in Path(path).parts


def persist_cache_sidecar(media_path: Optional[Path]) -> None:
    """Upload a transcript that sits next to a cached audio or full file."""
    if media_path is None or not is_preserved_cache_path(media_path):
        return
    sidecar = Path(media_path).with_suffix(".transcript_cache.json")
    if sidecar.exists():
        _persist_named(Path(media_path).parent.name, sidecar)


def transcript_source_for(video_id: str, media_path: Path) -> Path:
    """Keep the canonical transcript on the original timeline.

    A per-job render file has word timings shifted onto its local timeline.
    The cached full-length audio still has source timestamps.
    """
    if not video_id or not is_youtube_work_path(media_path):
        return media_path
    original = media_path.with_name("original.m4a")
    if original.with_suffix(".transcript_cache.json").exists():
        return original
    directory = cache_dir_for(video_id)
    if not directory.exists():
        return media_path
    audio = _audio_path(directory, _load_manifest(directory, video_id))
    if audio and audio.with_suffix(".transcript_cache.json").exists():
        return audio
    return media_path


@contextmanager
def _cache_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    handle = (directory / ".lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def _empty_manifest(video_id: str) -> dict:
    return {"version": 1, "video_id": video_id, "audio_policy": AUDIO_POLICY,
            "audio": None, "full": None, "ranges": []}


def _load_manifest(directory: Path, video_id: str) -> dict:
    path = directory / MANIFEST_NAME
    if not path.exists():
        return _empty_manifest(video_id)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_manifest(video_id)
    payload.setdefault("ranges", [])
    payload.setdefault("audio", None)
    payload.setdefault("full", None)
    if payload.get("audio_policy") != AUDIO_POLICY:
        # Earlier selection could choose an automatic dub. Keep a full source
        # file, but regenerate analysis audio and sections under the new policy.
        payload.update(audio=None, ranges=[], audio_policy=AUDIO_POLICY)
    return payload


def _save_manifest(directory: Path, manifest: dict) -> None:
    target = directory / MANIFEST_NAME
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest), encoding="utf-8")
    temporary.replace(target)


def _range_filename(start: float, end: float) -> str:
    return f"r-{int(round(start * 1000)):010d}-{int(round(end * 1000)):010d}.mp4"


def sweep_expired_cache(config=None) -> None:
    runtime = config or get_config()
    root = cache_root(runtime)
    ttl = int(getattr(runtime, "youtube_source_cache_ttl_seconds", 0) or 0)
    if ttl <= 0 or not root.exists():
        return
    now = time.time()
    for child in root.iterdir():
        manifest = child / MANIFEST_NAME
        if child.is_dir() and manifest.exists() and now - manifest.stat().st_mtime > ttl:
            shutil.rmtree(child, ignore_errors=True)
            logger.info("Expired YouTube source cache %s", child.name)


def _storage():
    from .media_storage import MediaStorage

    storage = MediaStorage()
    if not storage.enabled:
        return None
    return storage


_DEFAULT_STORAGE = _storage
_DEFAULT_DOWNLOAD_SECTION_FILE = download_section_file
_BACKGROUND_PERSIST_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="yt-cache-s3")


def _persist_named(video_id: str, path: Path) -> None:
    storage = _storage()
    if storage is None or not path.exists():
        return
    try:
        storage.upload_file(path, storage.key(CACHE_DIRNAME, video_id, path.name))
    except Exception as exc:
        logger.warning("Could not store YouTube cache file %s: %s", path.name, redact_secrets(str(exc)))


_DEFAULT_PERSIST_NAMED = _persist_named


# Each machine keeps its own copy of this cache and mirrors it to object
# storage. The stored manifest is the union of what every machine cached, so a
# machine that has not downloaded a section can fetch it from storage instead
# of going back to YouTube.
REMOTE_REFRESH_SECONDS = 300
REMOTE_CHECKED_NAME = ".remote-checked"


def _manifest_files(manifest: dict) -> list[str]:
    names = []
    for kind in ("audio", "full"):
        if manifest.get(kind):
            names.append(manifest[kind])
            names.append(str(Path(manifest[kind]).with_suffix(".transcript_cache.json").name))
    for item in manifest.get("ranges") or []:
        if item.get("file"):
            names.append(item["file"])
    return names


def _merge_manifests(local: dict, remote: dict, usable: Optional[Callable[[str], bool]] = None) -> dict:
    """``local`` plus the entries only ``remote`` has. ``usable`` filters those by file name."""
    usable = usable or (lambda _name: True)
    merged = dict(local)
    if remote.get("audio_policy") != AUDIO_POLICY:
        # Audio and sections chosen under an earlier policy are not reused.
        remote = {"full": remote.get("full"), "full_height": remote.get("full_height")}
    if not merged.get("audio") and remote.get("audio") and usable(remote["audio"]):
        merged["audio"] = remote["audio"]
    if remote.get("full") and usable(remote["full"]):
        try:
            better = int(remote.get("full_height") or 0) > int(merged.get("full_height") or 0)
        except (TypeError, ValueError):
            better = False
        if not merged.get("full") or better:
            merged["full"] = remote["full"]
            merged["full_height"] = remote.get("full_height")
    known = {item.get("file") for item in merged.get("ranges") or []}
    merged["ranges"] = list(merged.get("ranges") or []) + [
        item for item in remote.get("ranges") or []
        if item.get("file") and item["file"] not in known and usable(item["file"])
    ]
    return merged


def _remote_manifest(storage, video_id: str, directory: Path) -> Optional[dict]:
    """The manifest in object storage, or None when there is none."""
    temporary = directory / f".{MANIFEST_NAME}.remote"
    try:
        if not storage._download(storage.key(CACHE_DIRNAME, video_id, MANIFEST_NAME), temporary, optional=True):
            return None
        return json.loads(temporary.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    finally:
        temporary.unlink(missing_ok=True)


def _persist_manifest(video_id: str, directory: Path) -> None:
    """Add this machine's entries to the stored manifest without dropping another machine's."""
    storage = _storage()
    path = directory / MANIFEST_NAME
    if storage is None or not path.exists():
        return
    from contextlib import ExitStack

    temporary = directory / f".{MANIFEST_NAME}.upload"
    try:
        with ExitStack() as stack:
            try:
                from . import sync_db

                # Two machines reading, merging and writing at once would each
                # lose the other's entry.
                stack.enter_context(sync_db.advisory_lock(f"youtube-cache:{video_id}"))
            except Exception:
                logger.warning("YouTube cache manifest stored without a cross-machine lock")
            remote = _remote_manifest(storage, video_id, directory)
            local = _load_manifest(directory, video_id)
            temporary.write_text(json.dumps(_merge_manifests(local, remote) if remote else local), encoding="utf-8")
            storage.upload_file(temporary, storage.key(CACHE_DIRNAME, video_id, MANIFEST_NAME))
    except Exception as exc:
        logger.warning("Could not store YouTube cache manifest: %s", redact_secrets(str(exc)))
    finally:
        temporary.unlink(missing_ok=True)


_DEFAULT_PERSIST_MANIFEST = _persist_manifest


def _schedule_section_mirror(video_id: str, target: Path, directory: Path) -> None:
    """Mirror a cached section and manifest to object storage off the critical path in production."""
    if (
        _persist_named is _DEFAULT_PERSIST_NAMED
        and _persist_manifest is _DEFAULT_PERSIST_MANIFEST
        and _storage is _DEFAULT_STORAGE
        and download_section_file is _DEFAULT_DOWNLOAD_SECTION_FILE
    ):
        def _mirror() -> None:
            _persist_named(video_id, target)
            _persist_manifest(video_id, directory)

        _BACKGROUND_PERSIST_POOL.submit(_mirror)
        return
    _persist_named(video_id, target)
    _persist_manifest(video_id, directory)


def _restore_remote_cache(
    video_id: str, directory: Path, kind: str = "all",
    quality: Optional[str] = None, needed: Iterable[tuple[float, float]] = (),
) -> Optional[Path]:
    """Restore selected files under the cache lock and return the audio sidecar base."""
    storage = _storage()
    if storage is None:
        return
    checked = directory / REMOTE_CHECKED_NAME
    have_manifest = (directory / MANIFEST_NAME).exists()
    # Cache the index, not just a timestamp. The next stage may need a
    # different subset of the same remote files before the refresh expires.
    try:
        if time.time() - checked.stat().st_mtime >= REMOTE_REFRESH_SECONDS:
            raise FileNotFoundError
        remote = json.loads(checked.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        try:
            remote = _remote_manifest(storage, video_id, directory)
        except Exception as exc:
            logger.warning("Could not restore YouTube cache for %s: %s", video_id, redact_secrets(str(exc)))
            return
        if remote:
            checked.write_text(json.dumps(remote), encoding="utf-8")
    if not remote:
        return
    local = _load_manifest(directory, video_id)
    selected = _merge_manifests(local, remote)
    audio = directory / selected["audio"] if selected.get("audio") else None
    if kind == "ranges":
        ranges = []
        for item in selected["ranges"]:
            try:
                start, end = float(item["start"]), float(item["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if any(start < right and end > left for left, right in needed):
                ranges.append(item)
        selected = {"ranges": ranges}
    elif kind == "full":
        try:
            height = int(selected.get("full_height") or 0)
        except (TypeError, ValueError):
            height = 0
        if height and height < requested_height(quality):
            return
        selected = {"full": selected.get("full")}
    elif kind == "audio":
        selected = {"audio": selected.get("audio")}
    missing = [
        name for name in _manifest_files(selected)
        if not (directory / name).exists()
    ]

    def _download_one(name: str) -> None:
        try:
            storage._download(storage.key(CACHE_DIRNAME, video_id, name), directory / name, optional=True)
        except Exception as exc:
            logger.warning("Could not restore %s for %s: %s", name, video_id, redact_secrets(str(exc)))

    if kind == "ranges" and audio:
        # Edits need the words even when no audio media was requested.
        sidecar = audio.with_suffix(".transcript_cache.json")
        if not sidecar.exists():
            missing.append(sidecar.name)

    if len(missing) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(missing))) as pool:
            list(pool.map(_download_one, missing))
    elif missing:
        _download_one(missing[0])
    # Only entries whose file arrived are recorded, so a failed fetch is tried again.
    merged = _merge_manifests(local, remote, usable=lambda name: (directory / name).is_file())
    if merged != local or not have_manifest:
        _save_manifest(directory, merged)
    return audio


def _pieces(directory: Path, manifest: dict) -> list[CachedPiece]:
    pieces = []
    for item in manifest.get("ranges") or []:
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        path = directory / str(item.get("file") or "")
        if end > start and path.is_file() and path.stat().st_size > 0:
            pieces.append(CachedPiece(start, end, path))
    pieces.sort(key=lambda piece: (piece.start, piece.end))
    return pieces


def _full_path(directory: Path, manifest: dict) -> Optional[Path]:
    name = manifest.get("full")
    if not name:
        return None
    path = directory / name
    if path.is_file() and path.stat().st_size > 0:
        return path
    return None


def requested_height(quality: Optional[str] = None) -> int:
    """Height cap a full download for this plan quality is fetched under."""
    return capped_height(int(quality) if quality else None)


def _full_height(path: Path, manifest: dict) -> int:
    """Height cap the cached full file was downloaded under.

    Entries stored before heights were recorded are probed. A file that reads
    lower than a request (a 720p plan's download, or a source that is itself
    below 1080p) is downloaded again once and then recorded.
    """
    try:
        return int(manifest["full_height"])
    except (KeyError, TypeError, ValueError):
        pass
    from .media.ffmpeg import ffprobe_video_size

    try:
        return ffprobe_video_size(path)[1]
    except Exception:
        return 0


def _usable_full(directory: Path, manifest: dict, quality: Optional[str]) -> Optional[Path]:
    """The cached full file, when it was downloaded at or above ``quality``.

    A 1080p file can serve a 720p plan (clips are scaled down when rendered),
    but a 720p plan's download must not serve a 1080p request.
    """
    path = _full_path(directory, manifest)
    if path is None:
        return None
    stored = _full_height(path, manifest)
    wanted = requested_height(quality)
    if stored >= wanted:
        return path
    logger.info(
        "Cached full source for %s is %sp; %sp requested, not reusing it",
        manifest.get("video_id"), stored, wanted,
    )
    return None


def _audio_path(directory: Path, manifest: dict) -> Optional[Path]:
    name = manifest.get("audio")
    if not name:
        return None
    path = directory / name
    if path.is_file() and path.stat().st_size > 0:
        return path
    return None


def _discard_staged_download(video_id: str, source: Path, dest: Path) -> None:
    if CACHE_DIRNAME in source.parts or not source.exists():
        return
    staging = source.parent
    source.unlink(missing_ok=True)
    transcript = source.with_suffix(".transcript_cache.json")
    if transcript.exists() and transcript.resolve() != dest.with_suffix(".transcript_cache.json").resolve():
        transcript.unlink(missing_ok=True)
    if staging.name.startswith((f"apify-{video_id}-", f"proxy-{video_id}-")):
        shutil.rmtree(staging, ignore_errors=True)


def adopt_full_download(
    video_id: str,
    source: Path,
    *,
    task_id: Optional[str] = None,
    quality: Optional[str] = None,
) -> Path:
    """Move a full download into the durable cache and return that path.

    ``quality`` is the plan quality the file was downloaded with. Each height
    gets its own file, so a better download never rewrites a file another job
    is reading, and an equal or lower one keeps the stored copy.
    """
    runtime = get_config()
    if not getattr(runtime, "youtube_source_cache", True):
        return source
    directory = cache_dir_for(video_id, runtime)
    height = requested_height(quality)
    with _cache_lock(directory):
        _restore_remote_cache(video_id, directory, "full", quality)
        manifest = _load_manifest(directory, video_id)
        previous = _full_path(directory, manifest)
        existing = _usable_full(directory, manifest, quality)
        if existing is not None and existing.resolve() != source.resolve():
            kept = existing
        else:
            kept = None
            dest = directory / f"full-{height}{source.suffix.lower() or '.mp4'}"
            if source.resolve() != dest.resolve():
                shutil.copy2(source, dest)
            manifest["full"] = dest.name
            manifest["full_height"] = height
            _save_manifest(directory, manifest)
    if kept is not None:
        _discard_staged_download(video_id, source, kept)
        log_youtube_attempt(
            provider="cache", video_id=video_id, kind="full",
            outcome="cache_hit", nbytes=0, task_id=task_id,
        )
        return kept
    copy_transcript_sidecar(source, dest)
    if previous is not None and not dest.with_suffix(".transcript_cache.json").exists():
        # Same source timeline, so an upgraded file keeps the word timings.
        copy_transcript_sidecar(previous, dest)
    _discard_staged_download(video_id, source, dest)
    transcript = dest.with_suffix(".transcript_cache.json")
    if transcript.exists():
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_media = pool.submit(_persist_named, video_id, dest)
            f_transcript = pool.submit(_persist_named, video_id, transcript)
            f_media.result()
            f_transcript.result()
    else:
        _persist_named(video_id, dest)
    _persist_manifest(video_id, directory)
    log_youtube_attempt(
        provider="cache",
        video_id=video_id,
        kind="full",
        outcome="stored",
        nbytes=dest.stat().st_size,
        task_id=task_id,
    )
    return dest


def _positive_duration(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return number


def _full_timeline_via_sections(
    url: str,
    video_id: str,
    duration: Optional[float],
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
) -> Path:
    """Download the whole source with the section path when HLS slicing applies.

    The section downloader prefers timed HLS fragments and refuses an ffmpeg
    network cut. A missing duration, or formats that cannot be sliced, raise
    ``PartialDownloadUnavailable`` so the caller can continue to the paid chain.
    """
    length = _positive_duration(duration)
    if length is None:
        raise PartialDownloadUnavailable("Section fallback needs a known duration")
    from .youtube_proxy import sticky_session_id

    name = sticky_session_id(task_id, video_id)
    work = Path(get_config().temp_dir) / WORK_DIRNAME / f"audio-fallback-{video_id}-{name}"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    target = work / "timeline.mp4"
    try:
        path, media_start, _media_end = download_section_file(
            url,
            video_id,
            0.0,
            length,
            target,
            task_id=task_id,
            budget=budget,
            fallback="section",
        )
        if media_start > 1.0:
            raise PartialDownloadUnavailable(
                "Section fallback does not start on the source timeline"
            )
        runtime = get_config()
        if not getattr(runtime, "youtube_source_cache", True):
            kept = Path(runtime.temp_dir) / f"{video_id}-section-fallback{path.suffix or '.mp4'}"
            if kept.exists():
                kept.unlink()
            shutil.move(str(path), kept)
            return kept
        return adopt_full_download(video_id, path, task_id=task_id)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def download_analysis_source(
    url: str,
    video_id: str,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
    duration: Optional[float] = None,
    download_full: Callable[[], Optional[Path]],
) -> tuple[Optional[Path], bool]:
    """Return ``(path, audio_first)`` for a proxied YouTube job.

    Healthy jobs still take the modest https audio pass. When that pass fails
    with HTTP 403 (the HLS retry lives inside ``download_audio``), the full
    timeline is fetched through the section downloader when a duration is
    known and the formats can be sliced. Anything else uses ``download_full``,
    the existing full-file / API Router / Apify chain.
    """
    failure = None
    try_sections = False
    try:
        return download_audio_for_job(url, video_id, task_id=task_id, budget=budget), True
    except DownloadBudgetExceeded:
        raise
    except AudioDownloadForbidden as exc:
        failure = exc
        try_sections = _positive_duration(duration) is not None
    except Exception as exc:
        failure = exc

    if try_sections:
        report_download_recovery(DownloadRecovery.FULL_VIDEO)
        try:
            return _full_timeline_via_sections(
                url, video_id, duration, task_id=task_id, budget=budget,
            ), False
        except DownloadBudgetExceeded:
            raise
        except Exception as exc:
            failure = exc

    logger.warning(
        "Proxy audio download failed for %s, falling back to a full file: %s",
        video_id, public_download_error(failure),
    )
    # Run the independent provider outside the failed attempt's exception
    # handler. Its own transport, local-file and programming errors stay intact.
    report_download_recovery(DownloadRecovery.BACKUP)
    return preserve_geo_restriction(download_full(), failure), False


def download_range_audio(
    url: str,
    video_id: str,
    source_range,
    dest: Path,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
) -> Path:
    """Audio of a picked part of a video, with a timeline back to the source.

    Reuses cached full-length audio when another job already downloaded it.
    Otherwise only the HLS audio fragments under the part go through the
    proxy, so a 2-hour part of an 8-hour stream costs 2 hours of audio. When
    the formats cannot be sliced, the full audio (modest, cached for later
    jobs) is downloaded and cut locally.
    """
    from .source_range import cut_audio_range

    runtime = get_config()
    if getattr(source_range, "live", False):
        return _download_live_range_audio(url, video_id, source_range, dest, task_id=task_id, budget=budget)
    directory = cache_dir_for(video_id, runtime)
    with _cache_lock(directory):
        _restore_remote_cache(video_id, directory, "audio")
        cached = _audio_path(directory, _load_manifest(directory, video_id))
    if cached:
        log_youtube_attempt(
            provider="cache", video_id=video_id, kind="audio",
            outcome="cache_hit", nbytes=0, task_id=task_id,
        )
        return cut_audio_range(cached, dest, source_range)
    if not proxy_configured(runtime):
        raise PartialDownloadUnavailable("A section download requires YOUTUBE_PROXY_URL")
    stem = dest.parent / "range-audio-section"
    try:
        section, media_start, media_end = download_audio_section(
            url, video_id, float(source_range.start), float(source_range.end), stem,
            task_id=task_id, budget=budget,
        )
        if (media_start > source_range.start + COVERAGE_TOLERANCE_SECONDS
                or media_end < source_range.end - 1.0):
            raise YouTubeDownloadError("The audio section does not cover the selected part")
        try:
            return cut_audio_range(section, dest, source_range, offset=media_start)
        finally:
            section.unlink(missing_ok=True)
    except DownloadBudgetExceeded:
        raise
    except Exception as exc:
        logger.warning(
            "Audio section download unavailable for %s, using the full audio: %s",
            video_id, public_download_error(exc),
        )
    full_audio = download_audio_for_job(url, video_id, task_id=task_id, budget=budget)
    return cut_audio_range(full_audio, dest, source_range)


LIVE_PART_UNAVAILABLE = (
    "We couldn't read that part of the live stream. The stream may not let viewers rewind that far. "
    "Try a shorter part, or clip the video once the stream ends."
)
LIVE_PART_DOWNLOAD_FAILED = (
    "We couldn't download that part of the live stream right now. Please try again in a few minutes."
)
LIVE_VIDEO_UNAVAILABLE = (
    "This YouTube video is private or no longer available, so it can't be clipped."
)
_UNAVAILABLE_VIDEO_MARKERS = (
    "private video", "video unavailable", "has been removed", "this video is unavailable",
    "members-only", "join this channel",
)


def _live_part_is_gone(exc: BaseException) -> bool:
    """True when the stream's DVR no longer serves the part.

    Only the DVR download says so (``LiveDvrUnavailable``, or a stream with no
    sliceable part). An HTTP 403/404/410 while reading the video's metadata is
    about the video or the connection, never about how far it rewinds.
    """
    return any(
        isinstance(error, (LiveDvrUnavailable, PartialDownloadUnavailable))
        for error in _exception_chain(exc)
    )


def _live_part_failure(exc: BaseException) -> YouTubeDownloadError:
    """The error to show for a live part that could not be downloaded."""
    if _live_part_is_gone(exc):
        return YouTubeDownloadError(LIVE_PART_UNAVAILABLE)
    if is_geo_restricted_error(exc):
        return YouTubeGeoRestrictedError()
    if is_age_restricted_error(exc):
        return YouTubeAgeRestrictedError()
    messages = [str(error).lower() for error in _exception_chain(exc)]
    if any(marker in message for message in messages for marker in _UNAVAILABLE_VIDEO_MARKERS):
        return YouTubeDownloadError(LIVE_VIDEO_UNAVAILABLE)
    # Proxy, network, bot checks and other failures on the way to the video:
    # the part may well be there, so the person is not told to pick another one.
    return YouTubeDownloadError(LIVE_PART_DOWNLOAD_FAILED)


def _download_live_range_audio(
    url: str, video_id: str, source_range, dest: Path, *,
    task_id: Optional[str], budget: Optional[ByteBudget],
) -> Path:
    """Audio of a part of a live stream, from its DVR while it is still live.

    Nothing cached can cover a stream that is still growing, and a full-length
    download of a live video would never end, so neither is tried. A stream that
    has ended by now reads the same part from the finished video.
    """
    from .source_range import cut_audio_range

    stem = dest.parent / "live-audio-section"
    try:
        section, media_start, media_end = download_audio_section(
            url, video_id, float(source_range.start), float(source_range.end), stem,
            task_id=task_id, budget=budget, live=True,
        )
    except DownloadBudgetExceeded:
        raise
    except (YouTubeGeoRestrictedError, YouTubeAgeRestrictedError):
        raise
    except Exception as exc:
        failure = _live_part_failure(exc)
        logger.warning(
            "Live audio part failed for %s (%s): %s",
            video_id, type(failure).__name__, public_download_error(exc),
        )
        raise failure from exc
    try:
        if (media_start > source_range.start + COVERAGE_TOLERANCE_SECONDS
                or media_end < source_range.end - 5.0):
            raise YouTubeDownloadError(LIVE_PART_UNAVAILABLE)
        return cut_audio_range(section, dest, source_range, offset=media_start)
    finally:
        section.unlink(missing_ok=True)


def preserve_geo_restriction(
    path: Optional[Path], previous_error: Optional[BaseException],
) -> Optional[Path]:
    """Keep a known restriction only when every fallback returned no media.

    Callers evaluate downloads before this helper, so their exceptions are
    never relabelled as restrictions from an earlier attempt.
    """
    if path is None and previous_error is not None and is_geo_restricted_error(previous_error):
        raise YouTubeGeoRestrictedError() from previous_error
    return path


def download_audio_for_job(
    url: str,
    video_id: str,
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
) -> Path:
    """Return cached full-duration audio, downloading it through the proxy when needed."""
    runtime = get_config()
    sweep_expired_cache(runtime)
    directory = cache_dir_for(video_id, runtime)
    with _cache_lock(directory):
        _restore_remote_cache(video_id, directory, "audio")
        manifest = _load_manifest(directory, video_id)
        existing = _audio_path(directory, manifest)
        if existing:
            log_youtube_attempt(
                provider="cache",
                video_id=video_id,
                kind="audio",
                outcome="cache_hit",
                nbytes=0,
                task_id=task_id,
            )
            return existing
        if not proxy_configured(runtime):
            raise YouTubeDownloadError("Audio-first download requires YOUTUBE_PROXY_URL")
        # Hold the per-video lock through download and manifest publication.
        # Concurrent jobs must not overwrite the same native downloader files.
        downloaded = download_audio(
            url, video_id, directory / f"audio-{AUDIO_POLICY}", task_id=task_id, budget=budget,
        )
        manifest["audio"] = downloaded.name
        _save_manifest(directory, manifest)
    _persist_named(video_id, downloaded)
    _persist_manifest(video_id, directory)
    return downloaded


def _cover_pieces(pieces: list[CachedPiece], start: float, end: float) -> Optional[list[CachedPiece]]:
    """Greedy cover of ``[start, end]`` by cached pieces, in timeline order."""
    chosen: list[CachedPiece] = []
    cursor = start
    while cursor < end - COVERAGE_TOLERANCE_SECONDS:
        candidates = [piece for piece in pieces if piece.start <= cursor + COVERAGE_TOLERANCE_SECONDS and piece.end > cursor + 0.05]
        if not candidates:
            return None
        best = max(candidates, key=lambda piece: piece.end)
        chosen.append(best)
        if best.end <= cursor:
            return None
        cursor = best.end
    return chosen


def _plan_slices(
    chosen: list[CachedPiece],
    start: float,
    end: float,
) -> list[tuple[CachedPiece, float, float]]:
    """Non-overlapping original-time slices, in order, covering ``[start, end]``."""
    slices = []
    cursor = start
    for piece in chosen:
        slice_start = max(piece.start, cursor)
        slice_end = min(piece.end, end)
        if slice_end <= slice_start:
            continue
        slices.append((piece, slice_start, slice_end))
        cursor = slice_end
        if cursor >= end - COVERAGE_TOLERANCE_SECONDS:
            break
    if cursor < end - COVERAGE_TOLERANCE_SECONDS:
        return []
    return slices


def assemble_timeline(
    slices: list[tuple[CachedPiece, float, float]],
    dest: Path,
) -> TimeMap:
    """Trim cached files locally and concatenate them onto a t=0 timeline."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not slices:
        raise YouTubeDownloadError("No cached media covers the requested ranges")
    trimmed: list[Path] = []
    bounds: list[tuple[float, float]] = []
    if len(slices) == 1:
        piece, start, end = slices[0]
        if abs(start - piece.start) < .05 and abs(end - piece.end) < .05:
            shutil.copy2(piece.path, dest)
            time_map = build_time_map([(start, end)])
            save_time_map(dest, time_map)
            return time_map
    try:
        trim_jobs = [
            (
                piece.path,
                dest.parent / f"slice-{index}.mkv",
                max(0.0, slice_start - piece.start),
                slice_end - slice_start,
            )
            for index, (piece, slice_start, slice_end) in enumerate(slices)
        ]
        trimmed = [job[1] for job in trim_jobs]
        bounds = [(slice_start, slice_end) for _, slice_start, slice_end in slices]
        durations = [end - start for start, end in bounds]
        workers = min(4, max(1, os.cpu_count() or 2), len(trim_jobs))

        # When every slice covers a whole cached piece from frame 0, stream-copying
        # the video avoids re-encoding every piece with libx264. If mixed codecs
        # prevent concat, fall back cleanly to the uniform re-encode path below.
        all_whole = (
            _trim_local is _DEFAULT_TRIM_LOCAL
            and all(
                abs(slice_start - piece.start) < 0.05 and abs(slice_end - piece.end) < 0.05
                for piece, slice_start, slice_end in slices
            )
        )
        remuxed = False
        if all_whole:
            try:
                if workers > 1:
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = [
                            pool.submit(_remux_whole_piece, src, out, dur)
                            for src, out, _offset, dur in trim_jobs
                        ]
                        for future in futures:
                            future.result()
                else:
                    for src, out, _offset, dur in trim_jobs:
                        _remux_whole_piece(src, out, dur)
                _concat_local(trimmed, dest, durations=durations)
                remuxed = True
            except YouTubeDownloadError:
                for path in trimmed:
                    path.unlink(missing_ok=True)
                dest.unlink(missing_ok=True)

        if not remuxed:
            if workers > 1:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [
                        pool.submit(_trim_local, src, out, offset, dur)
                        for src, out, offset, dur in trim_jobs
                    ]
                    for future in futures:
                        future.result()
            else:
                for src, out, offset, dur in trim_jobs:
                    _trim_local(src, out, offset, dur)
            _concat_local(trimmed, dest, durations=durations)
    finally:
        for path in trimmed:
            path.unlink(missing_ok=True)
    time_map = build_time_map(bounds)
    save_time_map(dest, time_map)
    return time_map


def _trim_video_settings() -> tuple[str, str]:
    try:
        from .media.common import INTERMEDIATE_CRF, INTERMEDIATE_VIDEO_PRESET
        return INTERMEDIATE_VIDEO_PRESET, str(INTERMEDIATE_CRF)
    except Exception:
        preset = os.getenv("INTERMEDIATE_VIDEO_PRESET", "ultrafast").strip() or "ultrafast"
        return preset, "16"


def _remux_whole_piece(source: Path, dest: Path, duration: float) -> None:
    """Remux a whole cached piece without re-encoding video, normalizing audio to PCM."""
    command = [
        "ffmpeg", "-y", "-nostdin",
        "-i", str(source),
        "-t", f"{duration:.3f}",
        "-map", "0:v:0", "-map", "0:a:0",
        "-c:v", "copy",
        "-c:a", "pcm_s16le", "-ar", "48000",
        str(dest),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not dest.exists():
        raise YouTubeDownloadError("Could not remux a cached section locally")


def _trim_local(source: Path, dest: Path, offset: float, duration: float) -> None:
    preset, crf = _trim_video_settings()
    command = [
        "ffmpeg", "-y", "-nostdin",
        "-ss", f"{offset:.3f}", "-i", str(source),
        "-t", f"{duration:.3f}",
        # Stream copy seeks to keyframes, extending cuts and shifting every
        # later span away from the transcript's original-source timestamps.
        "-map", "0:v:0", "-map", "0:a:0",
        "-c:v", "libx264", "-preset", preset, "-crf", crf, "-threads", "2",
        # Encode AAC only once after joining. Per-piece AAC priming otherwise
        # becomes audible padding and shifts later transcript spans.
        "-c:a", "pcm_s16le", "-ar", "48000",
        str(dest),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not dest.exists():
        raise YouTubeDownloadError("Could not trim a cached section locally")


_DEFAULT_TRIM_LOCAL = _trim_local


def _concat_local(files: list[Path], dest: Path, *, durations: Optional[list[float]] = None) -> None:
    listing = dest.with_suffix(".concat.txt")
    lines = []
    for index, path in enumerate(files):
        escaped = str(path.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
        if durations is not None:
            # Use the source timeline, not encoder padding, for the next span.
            lines.append(f"duration {durations[index]:.9f}")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    command = [
        "ffmpeg", "-y", "-nostdin",
        "-f", "concat", "-safe", "0",
        "-i", str(listing),
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        str(dest),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    listing.unlink(missing_ok=True)
    if result.returncode != 0 or not dest.exists():
        raise YouTubeDownloadError("Could not concatenate cached sections locally")


def _work_dir(video_id: str, task_id: Optional[str]) -> Path:
    from .youtube_proxy import sticky_session_id

    # Several jobs of one task (the task itself, editor preparations of its
    # clips) can assemble timelines at the same time. Each gets its own
    # directory, so none of them overwrites or deletes another's file.
    name = sticky_session_id(task_id, video_id)
    directory = Path(get_config().temp_dir) / WORK_DIRNAME / f"{video_id}-{name}-{uuid.uuid4().hex[:12]}"
    directory.mkdir(parents=True, exist_ok=False)
    return directory


def _cache_section_gap(
    url: str, video_id: str, start: float, end: float, directory: Path,
    manifest: dict, task_id: Optional[str], budget: ByteBudget, live: bool = False,
    section_cache: Optional[dict] = None,
    *, publish_lock, stopped: threading.Event,
) -> None:
    """Publish each completed window before asking the proxy for the next."""
    accepts_cache = (
        section_cache is not None
        and "section_cache" in inspect.signature(download_section_file).parameters
    )
    initial_span = end - start
    single_shot_clip = (
        download_section_file is _DEFAULT_DOWNLOAD_SECTION_FILE
        and SECTION_WINDOW_SECONDS >= 60
        and initial_span <= SECTION_WINDOW_SECONDS * 2
    )
    while start < end - COVERAGE_TOLERANCE_SECONDS:
        if stopped.is_set():
            return
        # Clip-sized gaps (<= 2x window, i.e. <= 120s) fetch in one shot instead of splitting
        # across 60s boundaries, avoiding extra requests and enabling stream-copy assembly.
        if single_shot_clip:
            window_end = end
        else:
            window_end = min(start + SECTION_WINDOW_SECONDS, end)
        target = directory / _range_filename(start, window_end)
        extra_kwargs = {}
        if live:
            extra_kwargs["live"] = True
        if accepts_cache:
            extra_kwargs["section_cache"] = section_cache
        _, media_start, media_end = download_section_file(
            url, video_id, start, window_end, target, task_id=task_id, budget=budget,
            **extra_kwargs,
        )
        if (media_start > start + COVERAGE_TOLERANCE_SECONDS
                or media_end < window_end - COVERAGE_TOLERANCE_SECONDS):
            raise YouTubeDownloadError(f"Downloaded section does not cover {start:.2f}-{window_end:.2f}s")
        with publish_lock:
            manifest["ranges"] = [
                item for item in manifest["ranges"] if item.get("file") != target.name
            ]
            manifest["ranges"].append({
                "start": media_start, "end": media_end, "file": target.name, "bytes": target.stat().st_size,
            })
            _save_manifest(directory, manifest)
        _schedule_section_mirror(video_id, target, directory)
        # The last complete media fragment may extend beyond the requested window.
        start = media_end


def materialize_clip_source(
    url: str,
    video_id: str,
    segments: list[dict],
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
    duration: Optional[float] = None,
    audio_path: Optional[Path] = None,
    quality: Optional[str] = None,
    live: bool = False,
) -> Path:
    """Build a render file that covers the selected segments.

    A cached full download at or above ``quality`` is returned unchanged
    (original timestamps). Sections are always fetched at the global cap.
    Otherwise only missing padded ranges are fetched, then assembled into a
    local timeline with a ``.timeline.json`` sidecar. ``live``: sections of a
    stream that is still live (read from its DVR, without a proxy if none is set).
    Their seconds are the stream's own, so they stay valid once it ends.
    """
    runtime = get_config()
    counter = budget or ByteBudget(runtime.youtube_download_max_bytes)
    directory = cache_dir_for(video_id, runtime)
    needed = merge_ranges(
        ranges_from_segments(segments),
        padding=float(runtime.youtube_section_padding_seconds),
        duration=duration,
    )
    if not needed:
        raise YouTubeDownloadError("No clip ranges to download")

    with _cache_lock(directory):
        _restore_remote_cache(video_id, directory, "full", quality)
        manifest = _load_manifest(directory, video_id)
        full = _usable_full(directory, manifest, quality)
        if full:
            log_youtube_attempt(
                provider="cache", video_id=video_id, kind="full",
                outcome="cache_hit", nbytes=0, task_id=task_id,
            )
            return full
        cached_audio = _restore_remote_cache(video_id, directory, "ranges", None, needed)
        manifest = _load_manifest(directory, video_id)
        pieces = _pieces(directory, manifest)
        gaps = missing_intervals([(piece.start, piece.end) for piece in pieces], needed)

        if gaps and not proxy_configured(runtime) and not live:
            raise PartialDownloadUnavailable("Section download requires YOUTUBE_PROXY_URL")

        # Recheck and fill gaps under the same lock so a waiting job reuses
        # completed files instead of writing to another job's native parts.
        publish_lock = threading.Lock()
        stopped = threading.Event()
        remaining = iter(gaps)
        queue_lock = threading.Lock()
        section_cache: dict = {}

        def fill_gaps() -> None:
            lane_budget = counter.transfer() if len(gaps) > 1 and not live else counter
            while not stopped.is_set():
                with queue_lock:
                    gap = next(remaining, None)
                if gap is None:
                    return
                try:
                    _cache_section_gap(
                        url, video_id, *gap, directory, manifest, task_id, lane_budget, live,
                        section_cache=section_cache, publish_lock=publish_lock, stopped=stopped,
                    )
                except Exception:
                    stopped.set()
                    raise

        if len(gaps) > 1 and not live:
            gap_workers = (
                min(4, len(gaps))
                if download_section_file is _DEFAULT_DOWNLOAD_SECTION_FILE
                else 2
            )
            with ThreadPoolExecutor(max_workers=gap_workers) as pool:
                futures = [pool.submit(copy_context().run, fill_gaps) for _ in range(gap_workers)]
                for future in futures:
                    future.result()
        else:
            fill_gaps()

    with _cache_lock(directory):
        manifest = _load_manifest(directory, video_id)
        pieces = _pieces(directory, manifest)
        slices: list[tuple[CachedPiece, float, float]] = []
        for start, end in needed:
            chosen = _cover_pieces(pieces, start, end)
            if not chosen:
                raise YouTubeDownloadError(
                    f"Cached media still does not cover {start:.2f}-{end:.2f}s"
                )
            slices.extend(_plan_slices(chosen, start, end))

    # Adjacent needed ranges may have selected the same slice twice.
    deduped: list[tuple[CachedPiece, float, float]] = []
    for piece, slice_start, slice_end in slices:
        if deduped and deduped[-1][2] > slice_start:
            slice_start = deduped[-1][2]
        if slice_end <= slice_start + 0.05:
            continue
        if deduped and deduped[-1][0].path == piece.path and abs(deduped[-1][1] - slice_start) < 0.05 and abs(deduped[-1][2] - slice_end) < 0.05:
            continue
        deduped.append((piece, slice_start, slice_end))

    work = _work_dir(video_id, task_id)
    render_path = work / "render.mp4"
    time_map = assemble_timeline(deduped, render_path)
    known_duration = _positive_duration(duration)
    if known_duration is not None and math.isfinite(known_duration) and not live:
        # A section that reaches the end of the video ends with it. A live stream has no end yet.
        time_map = replace(time_map, source_duration=known_duration)
        save_time_map(render_path, time_map)
    source_audio = audio_path or cached_audio or _audio_path(directory, _load_manifest(directory, video_id))
    if source_audio:
        # Keep the original words for canonical backup, including a retry
        # whose temporary checkpoint sidecar disappears after assembly.
        original = work / "original.m4a"
        copy_transcript_sidecar(source_audio, original)
        copy_transcript_sidecar(original, render_path, time_map)
    return render_path


def cached_full_media(video_id: str, quality: Optional[str] = None) -> Optional[Path]:
    """Return a fresh cached full download at or above ``quality``, if stored."""
    runtime = get_config()
    if not getattr(runtime, "youtube_source_cache", True):
        return None
    sweep_expired_cache(runtime)
    directory = cache_dir_for(video_id, runtime)
    if not directory.exists() and _storage() is None:
        return None
    with _cache_lock(directory):
        _restore_remote_cache(video_id, directory, "full", quality)
        return _usable_full(directory, _load_manifest(directory, video_id), quality)


def resolve_full_youtube_download(
    url: str,
    video_id: str,
    download_full: Callable[..., Optional[Path]],
    *,
    task_id: Optional[str] = None,
    budget: Optional[ByteBudget] = None,
    skip_proxy: bool = False,
    quality: Optional[str] = None,
) -> Optional[Path]:
    """Return a cached full file, or download one and store it.

    ``download_full`` is the existing provider chain (proxy first unless
    skipped) and must download at ``quality``. A cached file below it is not
    reused.
    """
    runtime = get_config()
    if getattr(runtime, "youtube_source_cache", True):
        sweep_expired_cache(runtime)
        directory = cache_dir_for(video_id, runtime)
        with _cache_lock(directory):
            _restore_remote_cache(video_id, directory, "full", quality)
            full = _usable_full(directory, _load_manifest(directory, video_id), quality)
        if full:
            log_youtube_attempt(
                provider="cache", video_id=video_id, kind="full",
                outcome="cache_hit", nbytes=0, task_id=task_id,
            )
            return full
    downloaded = download_full(skip_proxy=skip_proxy, budget=budget)
    if not downloaded:
        return None
    if getattr(runtime, "youtube_source_cache", True):
        return adopt_full_download(video_id, Path(downloaded), task_id=task_id, quality=quality)
    return Path(downloaded)


__all__ = [
    "DownloadBudgetExceeded",
    "PartialDownloadUnavailable",
    "YouTubeDownloadError",
    "YOUTUBE_DOWNLOAD_PROVIDER_YTDLP_PROXY",
]

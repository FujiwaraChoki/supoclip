"""Read the original transcript and plan exact cuts using retained media only.

The API reads the task checkpoint and, when needed, a small storage manifest.
The worker builds the same plan afresh. No URL downloader or transcription
provider is a fallback for missing footage.
"""

from dataclasses import dataclass
import math
import json
from pathlib import Path, PurePosixPath
import tempfile

from sqlalchemy import text

from .. import youtube_source
from ..editor_document import editor_dir
from ..media.ffmpeg import ffprobe_duration, render_source_ranges_ffmpeg
from ..media.transcription import load_cached_transcript_data
from ..media.upload_ingest import local_upload_path, read_upload_reference
from ..media_storage import MediaStorage, STORAGE_ERRORS, is_s3, owner_key
from ..repositories.task_checkpoint_repository import TaskCheckpointRepository
from ..repositories.upload_repository import get_stored_upload
from ..source_range import SourceRange, media_duration, original_transcript
from ..utils.async_helpers import run_in_thread
from ..youtube_utils import get_youtube_video_id

MIN_SECONDS = 1
MAX_SECONDS = 180


class MissingFootage(ValueError):
    pass


@dataclass(frozen=True)
class Footage:
    start: float
    end: float
    reference: str
    # A clean Studio timeline may start before this continuous passage.
    offset: float = 0
    version: str | None = None
    prepared: bool = False

    def local_path(self, storage: MediaStorage) -> Path:
        if self.prepared:
            directory = Path(self.reference)
            storage.restore_editor_media(directory, version=self.version)
            return directory / "clean.mp4"
        return storage.local_path(self.reference) if is_s3(self.reference) else Path(self.reference)


def timed_words(data: dict) -> list[dict]:
    result = []
    for word in data.get("words") or []:
        try:
            start, end = float(word["start"]) / 1000, float(word["end"]) / 1000
            label = str(word.get("text") or "").strip()
        except (AttributeError, TypeError, ValueError, KeyError):
            continue
        if label and math.isfinite(end) and 0 <= start < end:
            result.append({"text": label, "start": start, "end": end})
    return sorted(result, key=lambda item: item["start"])


def _ranges(pieces: list[Footage]) -> list[list[float]]:
    result = []
    for piece in sorted(pieces, key=lambda entry: entry.start):
        if not result or result[-1][1] < piece.start:
            result.append([piece.start, piece.end])
        else:
            result[-1][1] = max(result[-1][1], piece.end)
    return result


@dataclass
class Source:
    duration: float
    words: list[dict]
    transcript: str
    pieces: list[Footage]
    prepared: list[Footage]
    part: SourceRange | None = None

    @property
    def limits(self) -> tuple[float, float]:
        return (self.part.start, self.part.end) if self.part else (0, self.duration)

    def available(self) -> list[list[float]]:
        # Prepared edits may use different frame rates and resolutions. Do
        # not join them across discontinuities or merge with cached sections.
        spans = _ranges(self.pieces)
        spans.extend([item.start, item.end] for item in self.prepared)
        # Round inward to the precision accepted by the time inputs.
        first, last = self.limits
        intervals = [
            (math.ceil(round(max(first, start) * 1000, 6)),
             math.floor(round(min(end, last) * 1000, 6)))
            for start, end in spans
        ]
        # List each usable passage once regardless of session order. Keep
        # the smaller objects in the catalog so cut() can still prefer them.
        result: list[list[float]] = []
        for left, right in sorted(intervals, key=lambda pair: (pair[0], -pair[1])):
            if right - left >= MIN_SECONDS * 1000 and (not result or right / 1000 > result[-1][1]):
                result.append([left / 1000, right / 1000])
        return result

    def window(self, start: float, end: float) -> tuple[float, float]:
        if not (0 <= start < end <= self.duration and MIN_SECONDS <= round(end - start, 3) <= MAX_SECONDS):
            raise ValueError("Invalid source range")
        for left, right in self.available():
            if left <= start and end <= right:
                return max(left, start - 5), min(end + 5, right)
        raise MissingFootage("This part of the source is no longer available.")

    def cut(self, storage: MediaStorage, start: float, end: float, output: Path) -> tuple[float, float]:
        """Get only objects needed for the selection. Extra handles are optional."""
        earliest, latest = self.window(start, end)
        # The raw file and each prepared timeline can have different clocks.
        # Prefer one small object. Never fetch another one just for trim room.
        choices = sorted(
            (item for item in self.pieces + self.prepared if item.start <= start and end <= item.end),
            key=lambda item: item.end - item.start,
        )
        missing = set()
        for item in choices:
            try:
                source = item.local_path(storage)
                left, right = max(item.start, earliest), min(item.end, latest)
                offset = item.offset - item.start
                if source.is_file() and render_source_ranges_ffmpeg(
                    source, [(left + offset, right + offset)], output,
                ):
                    return left, right
            except STORAGE_ERRORS:
                pass
            missing.add(item.reference)
        slices = self._slices(storage, start, end, missing)
        youtube_source.assemble_timeline(slices, output)
        return slices[0][1], slices[-1][2]

    def _slices(self, storage, start, end, missing=None):
        """Cover the requested interval without gaps, even if the manifest is stale."""
        if missing is None:
            missing = set()
        first, last = self.limits
        if not first <= start < end <= last:
            raise MissingFootage()
        cursor, slices = start, []
        while cursor < end:
            options = [
                item for item in self.pieces
                if item.start <= cursor < item.end and item.reference not in missing
            ]
            if not options:
                raise MissingFootage()
            # Reach the farthest needed edge, breaking ties by object duration.
            item = max(options, key=lambda p: (min(p.end, end), p.start - p.end))
            try:
                path = item.local_path(storage)
                if not path.is_file():
                    raise FileNotFoundError()
            except STORAGE_ERRORS:
                missing.add(item.reference)
                continue
            left = max(item.start, first, start - 5) if not slices else cursor
            stop = min(item.end, last, end + 5)
            if stop <= cursor:
                raise MissingFootage()
            piece = youtube_source.CachedPiece(item.start, item.end, path)
            slices.append((piece, left, stop))
            cursor = stop
        return slices

    def covers(self, storage: MediaStorage, ranges: list, availability: dict[str, bool]) -> bool:
        """Check retained coverage without transferring media to the API machine."""
        first, last = self.limits
        for start, end in ranges:
            if not first <= start < end <= last:
                return False
            cursor = start
            for piece in sorted(self.pieces, key=lambda p: p.start):
                if piece.start > cursor or cursor >= end:
                    break
                if piece.end <= cursor:
                    continue
                ref = piece.reference
                if ref not in availability:
                    availability[ref] = storage.exists(ref) if is_s3(ref) else Path(ref).is_file()
                if availability[ref]:
                    cursor = piece.end
            if cursor < end:
                return False
        return bool(ranges)

    def retained_timeline(self, storage: MediaStorage, ranges: list, target: Path):
        """Prepare a private timeline from retained source sections only.

        Include trim room when already available on either side. A clean Studio
        copy covers its own clip through the existing session, never an unrelated
        source section here. No downloader or transcription service is involved.
        """
        # Resolve the requested cuts before expanding them. Expanded cuts
        # can overlap, so merge the chosen coverage before concatenation.
        spans = []
        missing = set()
        for start, end in youtube_source.merge_ranges(ranges):
            spans.extend(self._slices(storage, start, end, missing))
        slices = []
        for piece, start, end in sorted(spans, key=lambda item: item[1]):
            if slices and slices[-1][2] >= start:
                previous, left, right = slices[-1]
                if piece == previous:
                    slices[-1] = (previous, left, max(right, end))
                    continue
                start = right
            if end > start:
                slices.append((piece, start, end))
        if not slices:
            raise MissingFootage()
        if len(slices) == 1:
            # The section assembler expects audio, while an upload can be silent.
            piece, start, end = slices[0]
            if not render_source_ranges_ffmpeg(piece.path, [(start - piece.start, end - piece.start)], target):
                raise MissingFootage()
            mapping = youtube_source.build_time_map([(start, end)])
            youtube_source.save_time_map(target, mapping)
        else:
            mapping = youtube_source.assemble_timeline(slices, target)
        local = mapping.to_local_ranges(ranges, strict=True)
        if self.words:
            words = [
                {**w, "start": round(w["start"] * 1000), "end": round(w["end"] * 1000)}
                for w in self.words
            ]
            payload = youtube_source.shift_transcript({"version": 2, "words": words, "utterances": []}, mapping)
            target.with_suffix(".transcript_cache.json").write_text(json.dumps(payload))
        return local


def _prepared_spans(storage, task_id, rows) -> list[Footage]:
    result = []
    for row in rows:
        timeline = row.timeline
        ranges = timeline.get("ranges", [])
        offsets = timeline.get("offsets") or [0]
        if len(ranges) != len(offsets):
            continue
        directory = editor_dir(storage.config.temp_dir, task_id, row.clip_id, row.filename)
        for i, ((start, end), offset) in enumerate(zip(ranges, offsets)):
            # Do not expose a baked crossfade as clean original footage.
            left = max(offset, offsets[i - 1] + ranges[i - 1][1] - ranges[i - 1][0]) if i else offset
            right = min(offset + end - start, float(row.duration))
            if i + 1 < len(offsets):
                right = min(right, offsets[i + 1])
            if right > left:
                result.append(Footage(round(start + left - offset, 3), round(start + right - offset, 3),
                                      str(directory), left, row.version, True))
    return result


def _read_timings(storage, refs: list[str]) -> dict:
    """Old tasks may have a word sidecar without a checkpoint. Never fetch video here."""
    with tempfile.TemporaryDirectory() as scratch:
        for ref in refs:
            try:
                if is_s3(ref):
                    path = Path(scratch) / "source.mp4"
                    if not storage.fetch(ref, path.with_suffix(".transcript_cache.json")):
                        continue
                else:
                    path = Path(ref)
                data = load_cached_transcript_data(path)
                if isinstance(data, dict) and data.get("words"):
                    return data
            except STORAGE_ERRORS:
                continue
    return {}


def _lookup(task, storage, reference, data, fallback, rows, part: SourceRange | None = None):
    url = task.get("source_url") or ""
    duration = float(task.get("source_duration_seconds") or 0)
    pieces, sidecars = [], []
    prepared = _prepared_spans(storage, task["id"], rows)
    if url.startswith("upload://"):
        if url.startswith("upload://s3/"):
            if not url.startswith(f"upload://s3/{owner_key(task['user_id'])}/"):
                raise MissingFootage()
            reference = storage.source_reference(url)
        else:
            path = local_upload_path(url)
            reference = reference or read_upload_reference(path) or str(path)
        if is_s3(reference):
            key = storage.parse(reference)
            sidecars.append(storage.reference(str(PurePosixPath(key).with_suffix(".transcript_cache.json"))))
            exists = storage.exists(reference)
        else:
            sidecars.append(reference)
            exists = Path(reference).is_file()
            if exists and not duration:
                duration = ffprobe_duration(Path(reference))
        if exists and duration > 0:
            pieces.append(Footage(0, duration, reference))
    elif task.get("source_type") == "youtube" and (video_id := get_youtube_video_id(url)):
        manifest = youtube_source.saved_manifest(video_id, storage)

        def cached(name):
            if storage.enabled:
                return storage.reference(storage.key(youtube_source.CACHE_DIRNAME, video_id, name))
            return str(youtube_source.cache_dir_for(video_id) / name)

        if storage.bucket:
            sidecars.append(storage.youtube_metadata_reference(video_id))
        for name in (manifest.get("audio"), manifest.get("full")):
            if name:
                sidecars.append(cached(str(Path(name).with_suffix(".transcript_cache.json"))) if storage.enabled
                                else cached(name))
        if manifest.get("full") and duration:
            pieces.append(Footage(0, duration, cached(manifest["full"])))
        for entry in manifest.get("ranges") or []:
            try:
                a, b = float(entry["start"]), float(entry["end"])
                if 0 <= a < b and math.isfinite(b):
                    pieces.append(Footage(a, b, cached(entry["file"])))
            except (TypeError, KeyError, ValueError):
                continue
    # Checkpoints for a selected part use local time. A shared sidecar
    # already uses the original clock and may cover an entirely different part.
    if part and data.get("words"):
        data = original_transcript(data, part)
    elif not data.get("words") and not data.get("transcription_profile") and sidecars:
        shared = _read_timings(storage, sidecars)
        if shared:
            data = {**data, "words": shared["words"]}
    words = timed_words(data)
    if part:
        words = [word for word in words if part.start <= word["start"] < word["end"] <= part.end]
    if not duration:
        duration = max([0, *(item.end for item in pieces + prepared), *(word["end"] for word in words)])
    return Source(duration, words, "" if words else str(data.get("text") or fallback), pieces, prepared, part)


async def source_for(db, task: dict, storage: MediaStorage) -> Source:
    """Close the request connection before reading any storage objects."""
    data, fallback, raw_part = await TaskCheckpointRepository.transcript(db, task["id"])
    metadata = {"source_range": raw_part}
    part = SourceRange.from_metadata(metadata)
    if part:
        # The task's billed duration can be shorter than its first timestamp.
        # The end of a live capture can also exceed its initial duration estimate.
        duration = max(part.end, media_duration(task, metadata) or 0)
        task = {**task, "source_duration_seconds": duration}
    upload = await get_stored_upload(db, task.get("source_url"))
    if upload and upload.user_id != task["user_id"]:
        raise MissingFootage()
    rows = (await db.execute(text("""
        SELECT s.clip_id, s.filename, s.asset->'sourceTimeline' AS timeline,
               s.asset->>'duration' AS duration, s.asset->>'mediaVersion' AS version
        FROM editor_sessions s JOIN generated_clips c
            ON c.id = s.clip_id AND c.filename = s.filename AND c.task_id = s.task_id
        WHERE s.task_id = :task AND s.asset->>'status' = 'ready'
          AND s.asset ? 'sourceTimeline'
    """), {"task": task["id"]})).all()
    await db.close()
    return await run_in_thread(_lookup, task, storage, upload and upload.storage_reference, data, fallback, rows, part)

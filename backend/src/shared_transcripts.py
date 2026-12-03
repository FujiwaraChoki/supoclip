"""Transcripts shared by every job of the same YouTube video (SupoClip clips and LongCut cuts).

Transcribing is the slow, paid step. A video clipped in SupoClip and then cut long in LongCut (or the other way
round, or two parts of one stream) is transcribed once: each job stores what it transcribed here, on the
original video's timeline, and the next job takes the parts it needs. When the stored transcript covers only
some of what a job needs (SupoClip transcribed one part of a stream), only the missing stretches are
transcribed and joined in, before any clip or cut is chosen.

One JSON file per video in ``SHARED_TRANSCRIPTS_DIR`` (unset: nothing is shared and every job behaves as
before)::

    {"version": 1, "key": "<video id>", "duration": 5400.0, "covered": [[0.0, 1800.0]],
     "cache_version": 2, "language_code": "pt", "words": [...], "utterances": [...], "text": "..."}

Words and utterances use the transcript cache format (milliseconds). ``covered`` lists the stretches of the
original video, in seconds, that the words stand for, silence included.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Sequence

logger = logging.getLogger(__name__)

VERSION = 1
# Stretches this close together are one stretch; a gap shorter than this is not worth a transcription.
JOIN_SECONDS = 1.5
# Uncovered stretches closer than this are transcribed in one go (fewer, longer requests).
GAP_JOIN_SECONDS = 30.0
# Audio taken either side of a missing stretch, so its first and last words are heard whole.
GAP_PADDING_SECONDS = 2.0
# A stored transcript whose video length differs by more than this is another video (or another edit).
DURATION_TOLERANCE_SECONDS = 3.0

Span = tuple[float, float]


def shared_dir() -> Optional[Path]:
    value = os.getenv("SHARED_TRANSCRIPTS_DIR", "").strip()
    return Path(value) if value else None


def video_key(url: Optional[str]) -> Optional[str]:
    """The YouTube video id of a link; None for anything else."""
    if not url:
        return None
    try:
        from .youtube_utils import get_youtube_video_id

        return get_youtube_video_id(url)
    except Exception:  # noqa: BLE001 - sharing is an optimisation
        return None


def provider_has_words() -> bool:
    """YouTube's captions have no word timings: nothing worth sharing."""
    try:
        from .config import get_config

        return getattr(get_config(), "transcription_provider", "assemblyai") != "youtube_captions"
    except Exception:  # noqa: BLE001
        return True


# --- Stretches.


def merge_spans(spans: Sequence[Span], join: float = JOIN_SECONDS) -> list[Span]:
    merged: list[list[float]] = []
    for start, end in sorted((float(a), float(b)) for a, b in spans if b > a):
        if merged and start <= merged[-1][1] + join:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def gaps(covered: Sequence[Span], start: float, end: float, *, join: float = JOIN_SECONDS) -> list[Span]:
    """Parts of [start, end] that ``covered`` leaves out, ignoring slivers shorter than ``join``."""
    missing: list[Span] = []
    cursor = start
    for a, b in merge_spans(covered, join):
        if b <= cursor:
            continue
        if a >= end:
            break
        if a - cursor > join:
            missing.append((cursor, a))
        cursor = max(cursor, b)
    if end - cursor > join:
        missing.append((cursor, end))
    return missing


# --- Transcript payloads (cache format, milliseconds).


def _ms(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _inside(item: dict, start: float, end: float) -> bool:
    """A word or utterance belongs to the stretch its midpoint falls in."""
    a, b = _ms(item.get("start")), _ms(item.get("end", item.get("start")))
    middle = (a + max(a, b)) / 2000.0
    return start <= middle < end


def _shift_item(item: dict, offset_ms: float) -> dict:
    copied = dict(item)
    for key in ("start", "end"):
        if copied.get(key) is not None:
            copied[key] = int(round(_ms(copied[key]) + offset_ms))
    if isinstance(item.get("words"), list):
        copied["words"] = [_shift_item(w, offset_ms) for w in item["words"] if isinstance(w, dict)]
    return copied


def shifted(payload: dict, seconds: float) -> dict:
    """Every timing moved by ``seconds`` (a part's own timeline onto the video's)."""
    offset = seconds * 1000.0
    out = dict(payload)
    out["words"] = [_shift_item(w, offset) for w in payload.get("words") or [] if isinstance(w, dict)]
    out["utterances"] = [_shift_item(u, offset) for u in payload.get("utterances") or [] if isinstance(u, dict)]
    return out


def sliced(payload: dict, spans: Sequence[Span]) -> dict:
    """Only the words and utterances inside ``spans`` (utterance words trimmed to them too)."""

    def keep(item: dict) -> bool:
        return any(_inside(item, a, b) for a, b in spans)

    out = dict(payload)
    out["words"] = [w for w in payload.get("words") or [] if isinstance(w, dict) and keep(w)]
    utterances = []
    for utterance in payload.get("utterances") or []:
        if not isinstance(utterance, dict):
            continue
        words = [w for w in utterance.get("words") or [] if isinstance(w, dict) and keep(w)]
        if words:
            copied = dict(utterance, words=words)
            copied["start"], copied["end"] = words[0].get("start"), words[-1].get("end")
            copied["text"] = _join([w.get("text", "") for w in words]) if len(words) != len(utterance.get("words") or []) else utterance.get("text", "")
            utterances.append(copied)
        elif not utterance.get("words") and keep(utterance):
            utterances.append(dict(utterance))
    out["utterances"] = utterances
    out["text"] = _join([u.get("text", "") for u in utterances]) or _join([w.get("text", "") for w in out["words"]])
    return out


def _join(parts: Sequence[str]) -> str:
    return " ".join(p.strip() for p in parts if p and p.strip())


def combined(base: dict, base_spans: Sequence[Span], extra: dict, extra_spans: Sequence[Span]) -> dict:
    """``extra`` over ``base``: inside ``extra_spans`` the new words win, elsewhere the old ones stay."""
    extra_spans = merge_spans(extra_spans, 0.0)
    old_only = []
    for a, b in merge_spans(base_spans, 0.0):
        cursor = a
        for x, y in extra_spans:
            if y <= cursor or x >= b:
                continue
            if x > cursor:
                old_only.append((cursor, x))
            cursor = max(cursor, y)
        if cursor < b:
            old_only.append((cursor, b))
    kept = sliced(base, old_only) if old_only else {"words": [], "utterances": []}
    new = sliced(extra, extra_spans)
    words = sorted([*kept["words"], *new["words"]], key=lambda w: _ms(w.get("start")))
    utterances = sorted([*kept["utterances"], *new["utterances"]], key=lambda u: _ms(u.get("start")))
    return {
        "version": extra.get("version") or base.get("version"),
        "words": words,
        "utterances": utterances,
        "text": _join([u.get("text", "") for u in utterances]) or _join([w.get("text", "") for w in words]),
        "language_code": base.get("language_code") or extra.get("language_code"),
    }


# --- The store.


def _path(key: str) -> Optional[Path]:
    folder = shared_dir()
    if folder is None or not key or "/" in key or key.startswith("."):
        return None
    return folder / f"{key}.json"


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as handle:
        try:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        yield


def load(key: Optional[str]) -> Optional[dict]:
    path = _path(key or "")
    if path is None or not path.exists():
        return None
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logger.warning("Shared transcript %s is unreadable: %s", key, error)
        return None
    if entry.get("version") != VERSION or not entry.get("words"):
        return None
    entry["covered"] = merge_spans([tuple(span) for span in entry.get("covered") or []], 0.0)
    return entry


def save(key: Optional[str], payload: dict, covered: Sequence[Span], *, duration: Optional[float] = None) -> bool:
    """Add a transcript (original timeline) of ``covered`` to the video's shared one."""
    path = _path(key or "")
    if path is None or not payload.get("words") or not covered:
        return False
    try:
        with _locked(path):
            entry = load(key)
            if entry and not _same_length(entry, duration):
                entry = None  # another edit of the video: start over
            if entry:
                merged = combined(entry, entry["covered"], payload, covered)
                spans = merge_spans([*entry["covered"], *covered], 0.0)
                duration = duration or entry.get("duration")
            else:
                merged = combined({"words": [], "utterances": []}, [], payload, covered)
                spans = merge_spans(covered, 0.0)
            body = {"version": VERSION, "key": key, "duration": duration, "covered": [list(s) for s in spans],
                    "cache_version": merged.get("version"), **{
                k: merged[k] for k in ("language_code", "words", "utterances", "text")
            }}
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                temporary.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        logger.info("Shared transcript %s now covers %s", key, _describe(spans))
        return True
    except OSError as error:
        logger.warning("Could not store the shared transcript %s: %s", key, error)
        return False


def _same_length(entry: dict, duration: Optional[float]) -> bool:
    known = entry.get("duration")
    return not known or not duration or abs(float(known) - float(duration)) <= DURATION_TOLERANCE_SECONDS


def _describe(spans: Sequence[Span]) -> str:
    def clock(s: float) -> str:
        s = int(s)
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"

    return ", ".join(f"{clock(a)}-{clock(b)}" for a, b in spans) or "nothing"


# --- Filling in what is missing.


def cut_audio(source: Path, start: float, length: float, dest: Path) -> Path:
    command = [
        "ffmpeg", "-y", "-nostdin", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-i", str(source),
        "-t", f"{length:.3f}", "-map", "0:a:0", "-vn", "-sn", "-dn", "-c:a", "aac", "-b:a", "96k", "-ac", "1",
        str(dest),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not dest.exists() or dest.stat().st_size <= 0:
        raise RuntimeError("Could not cut audio for a missing stretch: " + (result.stderr or "")[-300:])
    return dest


def default_transcribe(speech_model: str = "best") -> Callable[[Path], Optional[dict]]:
    def transcribe(path: Path) -> Optional[dict]:
        from .media.transcription import get_video_transcript, load_cached_transcript_data

        get_video_transcript(path, speech_model, None)
        return load_cached_transcript_data(path)

    return transcribe


def transcript_for(
    key: Optional[str],
    media: Path,
    need: Span,
    *,
    media_offset: float = 0.0,
    duration: Optional[float] = None,
    transcribe: Optional[Callable[[Path], Optional[dict]]] = None,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Optional[dict]:
    """The transcript of ``need`` (original-video seconds), from the shared one plus the missing stretches.

    ``media`` holds the video's audio from ``media_offset`` on (a part's audio file starts later than 0).
    Returns None when nothing is stored for the video: the caller transcribes as usual and calls ``save``.
    """
    entry = load(key)
    if not entry or not _same_length(entry, duration):
        return None
    start, end = need
    missing = gaps(entry["covered"], start, end)
    if missing and not any(a < end and b > start for a, b in entry["covered"]):
        return None  # nothing of this part is stored: one normal transcription is simpler
    say = on_progress or (lambda message: logger.info("%s", message))
    if missing:
        batches = merge_spans(missing, GAP_JOIN_SECONDS)
        say(f"Reusing the stored transcript; transcribing the missing {_describe(batches)}")
        transcribe = transcribe or default_transcribe()
        payload: dict = {"words": [], "utterances": []}
        done: list[Span] = []
        with tempfile.TemporaryDirectory(prefix="shared-transcript-") as folder:
            for number, (a, b) in enumerate(batches, 1):
                cut_start = max(media_offset, a - GAP_PADDING_SECONDS)
                cut_end = b + GAP_PADDING_SECONDS
                audio = cut_audio(media, cut_start - media_offset, cut_end - cut_start, Path(folder) / f"gap-{number}.m4a")
                part = transcribe(audio)
                if not part or not part.get("words"):
                    raise RuntimeError(f"The missing stretch {_describe([(a, b)])} came back without word timings")
                part = shifted(part, cut_start)
                payload = combined(payload, done, part, [(a, b)])
                done.append((a, b))
        save(key, payload, done, duration=duration)
        entry = load(key) or entry
    else:
        say("Reusing the stored transcript of this video (nothing to transcribe)")
    return _as_transcript(entry, [(start, end)])


def _as_transcript(entry: dict, spans: Sequence[Span]) -> dict:
    """The stored words of ``spans`` as a transcript cache payload."""
    result = sliced(entry, spans)
    for extra in ("covered", "key", "duration", "cache_version", "version"):
        result.pop(extra, None)
    if entry.get("cache_version"):
        result["version"] = entry["cache_version"]
    return result


# --- SupoClip's side: a media file that may be one part of the video (``<file>.timeline.json``).


def _media_mapping(media: Path, need: Span) -> tuple[Any, Optional[float], list[Span]]:
    """The file's time map, where its audio starts on the video (None: several parts), and what it holds."""
    from .youtube_source import load_time_map

    time_map = load_time_map(Path(media))
    if time_map is None or not time_map.spans:
        return None, 0.0, [need]
    spans = [(float(s.original_start), float(s.original_end)) for s in time_map.spans]
    offset = (spans[0][0] - float(time_map.spans[0].local_start)) if len(spans) == 1 else None
    held = [(max(a, need[0]), min(b, need[1])) for a, b in spans if min(b, need[1]) > max(a, need[0])]
    return time_map, offset, held


def reuse_for_media(
    key: Optional[str], media: Path, need: Span, *, duration: Optional[float] = None, speech_model: str = "best",
) -> Optional[dict]:
    """The stored transcript of ``need``, on ``media``'s own timeline, or None to transcribe as usual."""
    if not key or shared_dir() is None or not provider_has_words():
        return None
    try:
        from .youtube_source import shift_transcript

        time_map, offset, held = _media_mapping(media, need)
        entry = load(key)
        if not entry or not held:
            return None
        if offset is None and any(gaps(entry["covered"], a, b) for a, b in held):
            return None  # a file of several parts: only a complete transcript is reused
        parts = [
            transcript_for(key, media, span, media_offset=offset or 0.0, duration=duration,
                           transcribe=default_transcribe(speech_model))
            for span in held
        ]
        if any(part is None for part in parts):
            return None
        original = _as_transcript(load(key) or entry, held)
        return shift_transcript(original, time_map) if time_map is not None else original
    except Exception as error:  # noqa: BLE001 - transcribe as usual
        logger.warning("Shared transcript %s not reused: %s", key, error)
        return None


def remember_media(key: Optional[str], media: Path, need: Span, *, duration: Optional[float] = None) -> None:
    """Store the transcript just made for ``media`` (its cache sidecar) for the next job of this video."""
    if not key or shared_dir() is None or not provider_has_words():
        return
    try:
        from .media.transcription import load_cached_transcript_data
        from .youtube_source import unshift_transcript

        payload = load_cached_transcript_data(Path(media))
        if not payload or not payload.get("words"):
            return
        time_map, _offset, held = _media_mapping(media, need)
        original = unshift_transcript(payload, time_map) if time_map is not None else payload
        save(key, original, held, duration=duration)
    except Exception as error:  # noqa: BLE001
        logger.warning("Shared transcript %s not stored: %s", key, error)

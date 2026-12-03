"""Third-party music, to keep cuts clear of YouTube Content ID matches on songs.

Two layers, both optional (``--music``):

* ``avoid``: before planning, find stretches that are music rather than talk: words the transcript itself
  tags as music (``♪``, ``[Music]``, ``(música)``...) and stretches of 8 s or more with no speech but loud audio
  (intros, song breaks, B-roll with a soundtrack). The model is told to keep cuts out of them, and a cut that
  still contains one gets one more try.
* ``remove`` (also avoids): after rendering, the cut's audio goes through Demucs (htdemucs), a model that
  splits a mix into voice, drums, bass and the rest, and only the voice is kept. That also takes out
  background music under speech, which the first layer cannot see. It is slow on a CPU (roughly the cut's
  length, or less with more cores) and voices can sound a little thinner.

Neither is a guarantee: a song someone sings, or music the model mistakes for voice, can still match.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional, Sequence

import numpy as np

from .units import Unit, Word, clock

logger = logging.getLogger(__name__)

MusicMode = Literal["keep", "avoid", "remove"]
MUSIC_MODES = ("keep", "avoid", "remove")

# Transcript tags for music, in the languages SupoClip transcribes most.
MUSIC_TAG = re.compile(
    r"[♪♫♬]|[\[(]\s*(?:music|música|musica|musique|musik|musica de fundo|música de fundo|song|canción|instrumental)"
    r"[^\])]*[\])]",
    re.IGNORECASE,
)
MIN_GAP_SECONDS = 8.0  # a pause in speech shorter than this is just a pause
LOUD_DB = -38.0  # a speechless second louder than this (RMS, dBFS) has something playing
LOUD_SHARE = 0.6  # share of a gap's seconds that must be loud
MERGE_SECONDS = 3.0
ANALYSIS_RATE = 8000


@dataclass(frozen=True)
class Span:
    start: float
    end: float
    why: str  # "tagged" or "no speech, loud"

    def label(self) -> str:
        return f"{clock(self.start)}-{clock(self.end)}"


# --- detection


def loudness_per_second(video: Path, duration: float) -> np.ndarray:
    """RMS level of each second of audio, in dBFS (mono, 8 kHz is plenty for loudness)."""
    seconds = int(duration) + 1
    levels = np.full(seconds, -120.0)
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1",
        "-ar", str(ANALYSIS_RATE), "-f", "s16le", "-",
    ]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert process.stdout is not None
    chunk = ANALYSIS_RATE * 2  # bytes in one second
    index = 0
    while index < seconds:
        raw = process.stdout.read(chunk)
        if not raw:
            break
        samples = np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size:
            rms = float(np.sqrt(np.mean(samples * samples)))
            levels[index] = 20 * np.log10(max(rms, 1e-6))
        index += 1
    process.stdout.close()
    process.wait()
    return levels


def tagged_spans(words: Sequence[Word]) -> list[Span]:
    return [Span(w.start, w.end, "tagged") for w in words if MUSIC_TAG.search(w.text)]


def silent_loud_spans(words: Sequence[Word], levels: np.ndarray, duration: float) -> list[Span]:
    """Gaps between spoken words of MIN_GAP_SECONDS or more where most seconds are loud."""
    spoken = [w for w in words if not MUSIC_TAG.search(w.text)]
    edges = [0.0] + [t for w in spoken for t in (w.start, w.end)] + [duration]
    spans = []
    for start, end in zip(edges[::2], edges[1::2]):
        if end - start < MIN_GAP_SECONDS:
            continue
        window = levels[int(start) : max(int(start) + 1, int(end))]
        if window.size and float(np.mean(window > LOUD_DB)) >= LOUD_SHARE:
            spans.append(Span(start, end, "no speech, loud"))
    return spans


def merge(spans: Sequence[Span]) -> list[Span]:
    merged: list[Span] = []
    for span in sorted(spans, key=lambda s: s.start):
        if merged and span.start - merged[-1].end <= MERGE_SECONDS:
            last = merged[-1]
            why = last.why if last.why == span.why else "tagged"
            merged[-1] = Span(last.start, max(last.end, span.end), why)
        else:
            merged.append(span)
    return merged


def find_music(video: Path, words: Sequence[Word], duration: float) -> list[Span]:
    spans = tagged_spans(words)
    try:
        spans += silent_loud_spans(words, loudness_per_second(video, duration), duration)
    except (OSError, subprocess.SubprocessError) as error:
        logger.info("   music check skipped the audio levels: %s", error)
    return merge(spans)


# --- planning


def spans_in_ranges(spans: Sequence[Span], ranges: Sequence[tuple[int, int]], units: Sequence[Unit]) -> list[Span]:
    """Music a cut would keep: the part of each span inside a kept range (from first unit start to last unit end)."""
    found = []
    for span in spans:
        for first, last in ranges:
            start, end = units[first - 1].start, units[last - 1].end
            overlap = min(end, span.end) - max(start, span.start)
            if overlap >= 2.0:
                found.append(Span(max(start, span.start), min(end, span.end), span.why))
    return found


def prompt_block(spans: Sequence[Span], units: Sequence[Unit]) -> str:
    """The music stretches as the model should read them, with the units around each one."""
    if not spans:
        return ""
    lines = []
    for span in spans:
        before = max((u.id for u in units if u.end <= span.start + 0.5), default=None)
        after = min((u.id for u in units if u.start >= span.end - 0.5), default=None)
        where = []
        if before:
            where.append(f"after unit {before}")
        if after:
            where.append(f"before unit {after}")
        lines.append(f"- {span.label()} ({span.why}){': ' + ', '.join(where) if where else ''}")
    return (
        "Third-party music: the creator must avoid copyright claims, so no cut may contain these stretches of "
        "music. Choose cuts that sit between them; in stitched mode, end a range before one and start the next "
        "after it.\n" + "\n".join(lines)
    )


# --- removal


def demucs_available() -> bool:
    try:
        import demucs.apply  # noqa: F401
        import demucs.pretrained  # noqa: F401
    except Exception:  # noqa: BLE001 - any import problem means "not installed properly"
        return False
    return True


def _decode(path: Path, rate: int) -> np.ndarray:
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "2",
               "-ar", str(rate), "-f", "f32le", "-"]
    raw = subprocess.run(command, capture_output=True, check=True, timeout=3600).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy()


def isolate_voice(audio: np.ndarray, rate: int, model=None, chunk_seconds: float = 120.0, pad_seconds: float = 4.0):
    """Voice stem of a (2, n) float array. Long audio goes through in chunks with context on both sides, so
    memory stays bounded and the seams have the model's full view."""
    import torch
    from demucs.apply import apply_model

    if model is None:
        from demucs.pretrained import get_model

        model = get_model("htdemucs")
    model.eval()
    vocals_index = model.sources.index("vocals")
    total = audio.shape[1]
    chunk, pad = int(chunk_seconds * rate), int(pad_seconds * rate)
    out = np.zeros_like(audio)
    for start in range(0, total, chunk):
        end = min(total, start + chunk)
        lo, hi = max(0, start - pad), min(total, end + pad)
        piece = torch.from_numpy(audio[:, lo:hi])[None]
        with torch.no_grad():
            stems = apply_model(model, piece, device="cpu", split=True, overlap=0.25, progress=False)
        vocals = stems[0, vocals_index].numpy()
        out[:, start:end] = vocals[:, start - lo : start - lo + (end - start)]
    return out


def remove_music(video: Path, *, model=None) -> None:
    """Replace ``video``'s audio with its voice stem, in place (the picture is copied, not re-encoded)."""
    from demucs.pretrained import get_model

    model = model or get_model("htdemucs")
    rate = model.samplerate
    voice = isolate_voice(_decode(video, rate), rate, model=model)
    temp = video.with_name(video.stem + ".voice.mp4")
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(video),
        "-f", "f32le", "-ar", str(rate), "-ac", "2", "-i", "-",
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-shortest", "-movflags", "+faststart", str(temp),
    ]
    data = np.ascontiguousarray(np.clip(voice, -1.0, 1.0).T, dtype=np.float32).tobytes()
    result = subprocess.run(command, input=data, capture_output=True, timeout=3600)
    if result.returncode != 0 or not temp.exists():
        temp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed while replacing the audio:\n{result.stderr.decode(errors='replace')[-2000:]}")
    temp.replace(video)


def resolve_mode(requested: str) -> tuple[str, Optional[str]]:
    """The mode that can run here, and a note when it had to step down."""
    if requested == "remove" and not demucs_available():
        return "avoid", "Demucs isn't installed, so music under speech can't be removed; avoiding music stretches only."
    return requested, None

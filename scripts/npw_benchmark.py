#!/usr/bin/env python3
"""Reproducible, zero-private-data E2E pipeline & wire-bytes benchmark harness for SupoClip (NPW).

Measures:
  1. Every stage of clip generation on a deterministic synthetic 75s 1080p30 multi-scene video
     generating 4 vertical (9:16) captioned clips, plus subprocess & VideoCapture counts.
  2. Actual ASGI/HTTP wire bytes (post-compression, honoring Content-Encoding, ETag/304,
     thumbnail endpoints, and frontend polling/ClipCover behavior) across the full E2E user journey.
  3. Optional `--compare baseline.json` mode printing exact E2E speedup multipliers and
     wire-byte reduction ratios.

Usage:
  PYTHONPATH=/tmp/npw-worktrees/profiler/backend /home/loki/Work/supoclip/backend/.venv/bin/python \
      /tmp/npw-worktrees/profiler/scripts/npw_benchmark.py \
      --cache-dir /tmp/npw-bench --json-out /tmp/npw-bench/baseline.json
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np

# Ensure backend package is importable (respect explicit PYTHONPATH if set)
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
# NPW_BACKEND_DIR lets one script benchmark any checkout (A/B across PR branches).
BACKEND_DIR = Path(os.environ.get("NPW_BACKEND_DIR", str(REPO_ROOT / "backend"))).resolve()
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


# ---------------------------------------------------------------------------
# Subprocess & OpenCV VideoCapture instrumentation
# ---------------------------------------------------------------------------


class CallTracker:
    """Thread-safe instrumentation for subprocess and cv2.VideoCapture calls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.proc_counts: Counter[str] = Counter()
            self.proc_ms: defaultdict[str, float] = defaultdict(float)
            self.vc_opens: int = 0
            self.vc_open_ms: float = 0.0

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "proc_counts": dict(self.proc_counts),
                "proc_ms": {k: round(v, 1) for k, v in self.proc_ms.items()},
                "vc_opens": self.vc_opens,
                "vc_open_ms": round(self.vc_open_ms, 1),
            }

    def record_proc(self, tool: str, elapsed_ms: float) -> None:
        with self._lock:
            self.proc_counts[tool] += 1
            self.proc_ms[tool] += elapsed_ms

    def record_vc(self, elapsed_ms: float) -> None:
        with self._lock:
            self.vc_opens += 1
            self.vc_open_ms += elapsed_ms


TRACKER = CallTracker()
_ORIG_SUBPROCESS_RUN = subprocess.run
_ORIG_SUBPROCESS_POPEN = subprocess.Popen
_ORIG_CV2_VC = cv2.VideoCapture


def _classify_cmd(args: Any) -> str:
    if isinstance(args, (list, tuple)) and args:
        return Path(str(args[0])).name
    parts = str(args).split()
    return Path(parts[0]).name if parts else "unknown"


def _instrumented_run(*args: Any, **kwargs: Any):
    cmd = args[0] if args else kwargs.get("args", "")
    tool = _classify_cmd(cmd)
    t0 = time.perf_counter()
    try:
        return _ORIG_SUBPROCESS_RUN(*args, **kwargs)
    finally:
        TRACKER.record_proc(tool, (time.perf_counter() - t0) * 1000.0)


class _InstrumentedPopen(_ORIG_SUBPROCESS_POPEN):
    def __init__(self, *args: Any, **kwargs: Any):
        cmd = args[0] if args else kwargs.get("args", "")
        self._npw_tool = _classify_cmd(cmd)
        self._npw_t0 = time.perf_counter()
        self._npw_recorded = False
        super().__init__(*args, **kwargs)

    def _record_once(self) -> None:
        if not self._npw_recorded:
            self._npw_recorded = True
            TRACKER.record_proc(self._npw_tool, (time.perf_counter() - self._npw_t0) * 1000.0)

    def wait(self, *args: Any, **kwargs: Any):
        try:
            return super().wait(*args, **kwargs)
        finally:
            self._record_once()

    def communicate(self, *args: Any, **kwargs: Any):
        try:
            return super().communicate(*args, **kwargs)
        finally:
            self._record_once()

    def __exit__(self, exc_type, value, traceback):
        try:
            return super().__exit__(exc_type, value, traceback)
        finally:
            self._record_once()


def _instrumented_vc(*args: Any, **kwargs: Any):
    t0 = time.perf_counter()
    cap = _ORIG_CV2_VC(*args, **kwargs)
    TRACKER.record_vc((time.perf_counter() - t0) * 1000.0)
    return cap


@contextmanager
def instrument_io():
    subprocess.run = _instrumented_run  # type: ignore[assignment]
    subprocess.Popen = _InstrumentedPopen  # type: ignore[assignment]
    cv2.VideoCapture = _instrumented_vc  # type: ignore[assignment]
    try:
        yield
    finally:
        subprocess.run = _ORIG_SUBPROCESS_RUN
        subprocess.Popen = _ORIG_SUBPROCESS_POPEN
        cv2.VideoCapture = _ORIG_CV2_VC


def _clear_process_caches() -> None:
    """Clear in-process CV/edge caches so parallel E2E measures a clean cold task run."""
    try:
        from src.media import edge_listen

        for attr in ("_HEARD", "_HEARD_SPANS", "_SPEECH_LIMITS", "_PCM_CACHE", "_WHOLE_PCM_CACHE"):
            obj = getattr(edge_listen, attr, None)
            if hasattr(obj, "clear"):
                obj.clear()
    except Exception:
        pass
    try:
        from src.media import frame_pack

        clear_fn = getattr(frame_pack, "clear_frame_pack_cache", None)
        if callable(clear_fn):
            clear_fn()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Synthetic 75s 1080p30 Multi-Scene Video + Speech-like Audio + Transcript
# ---------------------------------------------------------------------------


SYNTHETIC_CAPTIONS = [
    "WELCOME TO THE BENCHMARK STUDIO SESSION",
    "HERE IS HOW VIDEO PIPELINES SCALE FAST",
    "FIRST WE MEASURE EVERY SINGLE BOTTLENECK",
    "CPU DECODE AND OCR TAKE MOST OF THE TIME",
    "CACHING FRAMES ELIMINATES REDUNDANT WORK",
    "NOW LOOK AT THE TWO SPEAKER INTERVIEW VIEW",
    "BOTH SPEAKERS TRADE IDEAS ACROSS THE FRAME",
    "SMART REFRAMING TRACKS THE ACTIVE VOICE",
    "NEXT WE SHOW SLIDES WITH READABLE METRICS",
    "REVENUE GREW TEN TIMES OVER THREE QUARTERS",
    "KEEPING ON SCREEN TEXT LEGIBLE MATTERS MOST",
    "FINALLY WATCH THE WIDE DYNAMIC ACTION SHOT",
    "SMOOTH MOTION AND CLEAN AUDIO LEVELS WIN",
    "THIS COMPLETES OUR SYNTHETIC TEST CLIP",
]


def _draw_synthetic_person(
    frame: np.ndarray, cx: int, cy: int, scale: float, shirt_bgr: Tuple[int, int, int], phase: float
) -> None:
    cv2.ellipse(
        frame,
        (cx, int(cy + 190 * scale)),
        (int(175 * scale), int(145 * scale)),
        0,
        0,
        360,
        shirt_bgr,
        -1,
    )
    cv2.rectangle(
        frame,
        (int(cx - 32 * scale), int(cy + 65 * scale)),
        (int(cx + 32 * scale), int(cy + 130 * scale)),
        (165, 195, 230),
        -1,
    )
    cv2.ellipse(
        frame, (cx, cy), (int(72 * scale), int(94 * scale)), 0, 0, 360, (172, 202, 236), -1
    )
    cv2.ellipse(
        frame,
        (cx, int(cy - 30 * scale)),
        (int(76 * scale), int(68 * scale)),
        0,
        180,
        360,
        (45, 38, 35),
        -1,
    )
    eye_y = int(cy - 12 * scale)
    for side in (-1, 1):
        ex = int(cx + side * 26 * scale)
        cv2.ellipse(
            frame, (ex, eye_y), (int(12 * scale), int(7 * scale)), 0, 0, 360, (245, 245, 245), -1
        )
        cv2.circle(frame, (ex, eye_y), max(2, int(5 * scale)), (35, 30, 25), -1)
        cv2.line(
            frame,
            (int(ex - 15 * scale), int(eye_y - 16 * scale)),
            (int(ex + 15 * scale), int(eye_y - 18 * scale)),
            (40, 35, 30),
            max(2, int(4 * scale)),
        )
    cv2.line(
        frame,
        (cx, int(cy - 5 * scale)),
        (int(cx - 4 * scale), int(cy + 20 * scale)),
        (135, 162, 196),
        max(2, int(3 * scale)),
    )
    mouth_h = max(3, int((6 + 7 * abs(math.sin(phase * 6.0))) * scale))
    cv2.ellipse(
        frame, (cx, int(cy + 44 * scale)), (int(22 * scale), mouth_h), 0, 0, 360, (95, 85, 175), -1
    )


def _generate_synthetic_audio(wav_path: Path, duration_sec: float, sample_rate: int = 48000) -> None:
    total_samples = int(duration_sec * sample_rate)
    t = np.arange(total_samples, dtype=np.float32) / sample_rate
    syllable = 0.5 * (1.0 + np.sin(2.0 * np.pi * 3.8 * t))
    prosody = 0.45 + 0.55 * np.abs(np.sin(2.0 * np.pi * 0.22 * t + 0.4))
    env = np.clip(syllable * prosody, 0.0, 1.0)
    for peak_t in (8.0, 24.0, 44.0, 62.0):
        env[np.abs(t - peak_t) < 0.8] = 1.0
    for gap_start in (10.5, 29.0, 48.0, 66.5):
        env[(t >= gap_start) & (t <= gap_start + 0.9)] = 0.002

    f0 = 145.0 + 25.0 * np.sin(2.0 * np.pi * 0.5 * t)
    phase = 2.0 * np.pi * np.cumsum(f0) / sample_rate
    sig = (
        0.45 * np.sin(phase)
        + 0.30 * np.sin(2.0 * phase)
        + 0.18 * np.sin(3.0 * phase)
        + 0.12 * np.sin(2.0 * np.pi * 1150.0 * t)
        + 0.06 * np.sin(2.0 * np.pi * 2450.0 * t)
    )
    mono = np.clip(sig * env * 0.65, -0.98, 0.98)
    pcm = (mono * 32767.0).astype(np.int16)
    stereo = np.empty(total_samples * 2, dtype=np.int16)
    stereo[0::2] = pcm
    stereo[1::2] = pcm

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(stereo.tobytes())


def generate_synthetic_source(cache_dir: Path, duration_sec: float = 75.0) -> Tuple[Path, List[Dict[str, Any]]]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    video_path = cache_dir / "synthetic_benchmark_75s_1080p30.mp4"
    sidecar_path = video_path.with_suffix(".transcript_cache.json")

    segments = [
        {
            "start_time": "00:01",
            "end_time": "00:18",
            "text": "Welcome to the benchmark studio session where we measure every single bottleneck in video clip pipelines.",
            "relevance_score": 0.95,
            "reasoning": "Strong opening hook explaining pipeline profiling.",
            "virality_score": 88,
            "hook_score": 90,
            "engagement_score": 86,
            "value_score": 89,
            "shareability_score": 85,
            "hook_type": "insight",
            "hook_title": "Why Video Pipelines Slow Down",
        },
        {
            "start_time": "00:20",
            "end_time": "00:36",
            "text": "Both speakers trade ideas across the frame while smart reframing tracks the active voice seamlessly.",
            "relevance_score": 0.91,
            "reasoning": "High energy two-speaker exchange.",
            "virality_score": 84,
            "hook_score": 82,
            "engagement_score": 87,
            "value_score": 83,
            "shareability_score": 84,
            "hook_type": "debate",
            "hook_title": "Active Speaker Framing Test",
        },
        {
            "start_time": "00:38",
            "end_time": "00:55",
            "text": "Next we show slides with readable metrics showing revenue grew ten times over three quarters.",
            "relevance_score": 0.93,
            "reasoning": "Concrete visual metrics and slide walkthrough.",
            "virality_score": 86,
            "hook_score": 85,
            "engagement_score": 88,
            "value_score": 90,
            "shareability_score": 81,
            "hook_type": "data",
            "hook_title": "10x Growth Breakdown",
        },
        {
            "start_time": "00:57",
            "end_time": "01:13",
            "text": "Finally watch the wide dynamic action shot with smooth motion and clean broadcast audio levels.",
            "relevance_score": 0.89,
            "reasoning": "Dynamic closing sequence with clear payoff.",
            "virality_score": 81,
            "hook_score": 80,
            "engagement_score": 82,
            "value_score": 81,
            "shareability_score": 80,
            "hook_type": "payoff",
            "hook_title": "Dynamic Action Framing",
        },
    ]

    if video_path.exists() and video_path.stat().st_size > 1_000_000 and sidecar_path.exists():
        return video_path, segments

    width, height, fps = 1920, 1080, 30
    total_frames = int(duration_sec * fps)
    wav_path = cache_dir / "synthetic_audio.wav"
    _generate_synthetic_audio(wav_path, duration_sec)

    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "warning",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-i",
        str(wav_path),
        "-threads",
        "4",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-g",
        "60",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-t",
        str(duration_sec),
        "-movflags",
        "+faststart",
        str(video_path),
    ]
    err_log = cache_dir / "gen_ffmpeg.err"
    with err_log.open("wb") as err_fh:
        proc = _ORIG_SUBPROCESS_POPEN(
            ffmpeg_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err_fh
        )
    assert proc.stdin is not None

    y_grad = np.linspace(0, 1, height, dtype=np.float32)[:, None]
    x_grad = np.linspace(0, 1, width, dtype=np.float32)[None, :]
    bg_studio = np.zeros((height, width, 3), dtype=np.uint8)
    bg_studio[:, :, 0] = (35 + 45 * y_grad).astype(np.uint8)
    bg_studio[:, :, 1] = (28 + 30 * x_grad).astype(np.uint8)
    bg_studio[:, :, 2] = (45 + 35 * (1.0 - y_grad)).astype(np.uint8)

    bg_slide = np.full((height, width, 3), (242, 245, 248), dtype=np.uint8)
    cv2.rectangle(bg_slide, (0, 0), (width, 130), (38, 48, 72), -1)
    cv2.putText(
        bg_slide,
        "Q3 PERFORMANCE METRICS & ARCHITECTURE REVIEW",
        (80, 85),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.55,
        (255, 255, 255),
        3,
        cv2.LINE_AA,
    )
    for idx, bullet in enumerate(
        [
            "1. Unified frame decode reduces CPU overhead by 85%",
            "2. Pre-screened OCR skips unchanged frames automatically",
            "3. Single-pass FFmpeg filtergraph fuses scale + captions + WebP",
            "4. Brotli/GZip + ETag + WebP posters cut wire bytes > 15x",
        ]
    ):
        cv2.putText(
            bg_slide,
            bullet,
            (110, 250 + idx * 95),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.15,
            (32, 38, 52),
            2,
            cv2.LINE_AA,
        )

    for frame_idx in range(total_frames):
        t = frame_idx / fps
        cap_text = SYNTHETIC_CAPTIONS[int(t / 5.4) % len(SYNTHETIC_CAPTIONS)]

        if t < 18.75:
            frame = bg_studio.copy()
            bar_x = int((t * 140) % width)
            cv2.rectangle(frame, (bar_x, 80), (bar_x + 120, 105), (90, 170, 255), -1)
            cx = int(960 + 85 * math.sin(t * 0.7))
            _draw_synthetic_person(frame, cx, 420, 1.35, (65, 95, 165), t)
        elif t < 37.5:
            frame = bg_studio.copy()
            cv2.rectangle(frame, (40, 80), (930, 900), (50, 56, 70), -1)
            cv2.rectangle(frame, (990, 80), (1880, 900), (58, 50, 66), -1)
            cv2.line(frame, (960, 0), (960, height), (20, 20, 24), 8)
            _draw_synthetic_person(frame, int(485 + 30 * math.sin(t * 1.1)), 430, 1.1, (70, 130, 95), t)
            _draw_synthetic_person(frame, int(1435 + 30 * math.cos(t * 0.9)), 430, 1.1, (140, 80, 75), t + 1.5)
        elif t < 56.25:
            frame = bg_slide.copy()
            for bi in range(5):
                bh = int(120 + 90 * abs(math.sin(t * 0.8 + bi * 0.7)))
                bx = 160 + bi * 180
                cv2.rectangle(frame, (bx, 900 - bh), (bx + 110, 900), (210, 120, 45), -1)
            cv2.rectangle(frame, (1440, 590), (1860, 920), (45, 48, 60), -1)
            _draw_synthetic_person(frame, 1650, 710, 0.55, (85, 110, 175), t)
        else:
            frame = bg_studio.copy()
            pan = int(420 + 1080 * (0.5 + 0.5 * math.sin((t - 56.25) * 0.45)))
            for gi in range(0, width, 160):
                gx = (gi + int(t * 90)) % width
                cv2.line(frame, (gx, 0), (gx, height), (55, 62, 78), 2)
            _draw_synthetic_person(frame, pan, 450, 1.25, (150, 90, 55), t)

        if t < 37.5:
            cv2.rectangle(frame, (260, 915), (1660, 1005), (18, 18, 22), -1)
            cv2.putText(
                frame,
                cap_text,
                (300, 975),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.35,
                (255, 255, 255),
                3,
                cv2.LINE_AA,
            )

        try:
            proc.stdin.write(frame.tobytes())
        except BrokenPipeError:
            break

    try:
        proc.stdin.close()
    except OSError:
        pass
    rc = proc.wait()
    stderr_out = err_log.read_text(encoding="utf-8", errors="replace") if err_log.exists() else ""
    err_log.unlink(missing_ok=True)
    wav_path.unlink(missing_ok=True)
    if rc != 0:
        raise RuntimeError(f"Synthetic video generation failed with exit code {rc}: {stderr_out[-600:]}")

    sentences = [
        ("A", 0.5, 10.2, "Welcome to the benchmark studio session where we measure every single bottleneck in video clip generation pipelines."),
        ("A", 11.5, 18.4, "CPU video decoding and OCR take most of the wall clock time unless frames are cached and pre screened."),
        ("B", 19.6, 28.8, "Now look at the two speaker interview view where both speakers trade ideas across the split screen frame."),
        ("A", 30.0, 36.8, "Smart reframing tracks the active speaker voice and keeps both faces centered cleanly in vertical format."),
        ("A", 38.2, 47.7, "Next we show presentation slides with readable metrics demonstrating how revenue grew ten times over three quarters."),
        ("B", 49.0, 55.6, "Keeping on screen text legible matters most when converting horizontal slide decks into vertical short clips."),
        ("A", 57.0, 66.2, "Finally watch the wide dynamic action shot with smooth camera panning and clean broadcast audio loudness levels."),
        ("A", 67.5, 74.2, "This completes our reproducible synthetic end to end benchmark clip across every major rendering stage."),
    ]
    words: List[Dict[str, Any]] = []
    utterances: List[Dict[str, Any]] = []
    transcript_lines: List[str] = []
    for spk, s0, s1, text in sentences:
        toks = text.split()
        step = (s1 - s0) / max(1, len(toks))
        u_words = []
        for idx, tok in enumerate(toks):
            ws = int(round((s0 + idx * step) * 1000))
            we = int(round((s0 + (idx + 0.85) * step) * 1000))
            w_obj = {"text": tok, "start": ws, "end": we, "confidence": 0.98, "speaker": spk}
            words.append(w_obj)
            u_words.append(w_obj)
        utterances.append(
            {
                "speaker": spk,
                "start": int(round(s0 * 1000)),
                "end": int(round(s1 * 1000)),
                "text": text,
                "words": u_words,
            }
        )
        mm, ss = divmod(int(s0), 60)
        transcript_lines.append(f"[{mm:02d}:{ss:02d}] Speaker {spk}: {text}")

    sidecar_payload = {
        "text": "\n".join(transcript_lines),
        "words": words,
        "utterances": utterances,
        "language_code": "en_us",
        "audio_duration": duration_sec,
    }
    sidecar_path.write_text(json.dumps(sidecar_payload), encoding="utf-8")
    return video_path, segments


# ---------------------------------------------------------------------------
# Part A: Pipeline Stage-by-Stage & E2E Benchmark
# ---------------------------------------------------------------------------


def benchmark_pipeline(video_path: Path, segments: List[Dict[str, Any]]) -> Dict[str, Any]:
    from src.ai import build_transcript_analysis_prompt, build_transcript_system_prompt
    from src.config import get_config
    from src.media.ffmpeg import cap_video_short_side, ffprobe_video_size, rendered_clip_duration
    from src.media.render_ranges import resolve_render_ranges
    from src.media.source_limits import normalize_source_media, probe_media_duration
    from src.media.transcription import _prepare_audio_for_transcription
    from src.services.email_previews import clip_preview
    from src.services.video_service import VideoService
    from src.video_utils import (
        build_clip_signal_summary,
        create_optimized_clip,
        load_cached_transcript_data,
    )
    import src.media.edge_shots as edge_shots_mod
    import src.media.letterbox as letterbox_mod
    import src.media.reframing as reframing_mod
    import src.video_utils as video_utils_mod

    transcript_data = load_cached_transcript_data(video_path)
    transcript_text = transcript_data["text"]
    config = get_config()
    configured_concurrency = max(1, int(getattr(config, "clip_render_concurrency", 2)))

    stages: Dict[str, Dict[str, Any]] = {}

    def run_stage(name: str, fn: Callable[[], Any]) -> Any:
        TRACKER.reset()
        t0 = time.perf_counter()
        result = fn()
        ms = (time.perf_counter() - t0) * 1000.0
        stages[name] = {"ms": round(ms, 1), **TRACKER.snapshot()}
        return result

    with instrument_io():
        run_stage(
            "1_ingest_probe_normalize",
            lambda: (
                probe_media_duration(video_path),
                ffprobe_video_size(video_path),
                normalize_source_media(video_path),
            ),
        )

        # Cold audio extraction (remove any cached extraction output)
        for ext in (".transcription.mp3", ".transcription.m4a", ".transcription.opus", ".transcription.ogg"):
            video_path.with_name(f"{video_path.stem}{ext}").unlink(missing_ok=True)
        extracted_audio = run_stage(
            "2_transcription_audio_extract", lambda: _prepare_audio_for_transcription(video_path)
        )
        tx_audio_bytes = (
            Path(extracted_audio).stat().st_size
            if extracted_audio and Path(extracted_audio).exists()
            else 0
        )

        clip_signals = run_stage(
            "3_audio_peak_signal_summary",
            lambda: build_clip_signal_summary(video_path, transcript_text),
        )

        sys_prompt = build_transcript_system_prompt("auto")
        user_prompt_75s = build_transcript_analysis_prompt(
            transcript_text, clip_signals=clip_signals, clip_length="auto"
        )
        transcript_30m = "\n".join(
            f"[{m:02d}:{s:02d}] Speaker {'A' if i % 2 == 0 else 'B'}: "
            f"This is realistic spoken podcast dialogue segment number {i} discussing engineering and product growth."
            for i in range(360)
            for m, s in [divmod(i * 5, 60)]
        )
        user_prompt_30m = build_transcript_analysis_prompt(
            transcript_30m, clip_signals=clip_signals, clip_length="auto"
        )
        ai_prompt_metrics = {
            "system_prompt_bytes": len(sys_prompt.encode("utf-8")),
            "user_prompt_75s_bytes": len(user_prompt_75s.encode("utf-8")),
            "total_prompt_75s_est_tokens": (len(sys_prompt) + len(user_prompt_75s)) // 4,
            "user_prompt_30m_bytes": len(user_prompt_30m.encode("utf-8")),
            "total_prompt_30m_est_tokens": (len(sys_prompt) + len(user_prompt_30m)) // 4,
        }

        candidates = [dict(s) for s in segments] + [
            {**segments[0], "start_time": "00:05", "end_time": "00:22"},
            {**segments[2], "start_time": "00:42", "end_time": "00:59"},
        ]
        refined = run_stage(
            "4_refine_openings",
            lambda: VideoService._refine_segment_openings(candidates, transcript_data, "auto"),
        )
        reviewed = run_stage(
            "5_review_segment_edges",
            lambda: asyncio.run(VideoService._review_segment_edges(refined, video_path, "auto")),
        )
        kept_segments = run_stage(
            "6_visual_suitability_static_check",
            lambda: VideoService._drop_static_segments(video_path, reviewed, max_keep=4),
        )
        kept_segments = kept_segments[:4]

        # Granular per-clip stage breakdown (cold)
        _clear_process_caches()
        substage_ms: defaultdict[str, float] = defaultdict(float)

        def wrap_timer(mod: Any, attr: str, label: str):
            orig = getattr(mod, attr)

            def wrapped(*a: Any, **kw: Any):
                t0 = time.perf_counter()
                try:
                    return orig(*a, **kw)
                finally:
                    substage_ms[label] += (time.perf_counter() - t0) * 1000.0

            return orig, wrapped

        patches = [
            (letterbox_mod, "detect_letterbox", "cv_letterbox"),
            (reframing_mod, "analyze_vertical_clip", "cv_analyze_vertical_clip"),
            (reframing_mod, "build_context_layout_plan", "cv_context_layout_and_ocr"),
            (edge_shots_mod, "has_stray_edge_shots_in_ranges", "clip_edge_shots"),
            (video_utils_mod, "build_vertical_filter_plan", "clip_vertical_filter_plan_total"),
            (video_utils_mod, "_resolve_source_captions", "clip_source_captions_ocr"),
            (video_utils_mod, "build_assemblyai_ass_subtitles", "clip_ass_subtitles"),
            (video_utils_mod, "render_reframed_clip_ffmpeg", "clip_ffmpeg_render_encode"),
            (video_utils_mod, "build_clip_speaker_turns", "clip_speaker_turns"),
        ]
        originals = []
        for mod, attr, label in patches:
            if hasattr(mod, attr):
                orig, wrapped = wrap_timer(mod, attr, label)
                originals.append((mod, attr, orig))
                setattr(mod, attr, wrapped)

        rendered_clip_paths: List[Path] = []
        rendered_clip_sizes: List[int] = []
        preview_sizes: List[int] = []
        webp_thumb_sizes: List[int] = []
        fused_thumb_count = 0

        with tempfile.TemporaryDirectory(prefix="npw_bench_clips_") as out_tmp:
            out_dir = Path(out_tmp)
            cleanup_settings = {"remove_fillers": True, "remove_silences": True}

            TRACKER.reset()
            seq_t0 = time.perf_counter()
            resolve_ms_total = 0.0
            probe_dur_ms_total = 0.0
            preview_ms_total = 0.0

            for idx, seg in enumerate(kept_segments):
                t_res = time.perf_counter()
                resolved = resolve_render_ranges(video_path, seg, cleanup_settings, 60.0)
                resolve_ms_total += (time.perf_counter() - t_res) * 1000.0

                out_mp4 = out_dir / f"seq_clip_{idx + 1}.mp4"
                report: Dict[str, Any] = {}
                ok = create_optimized_clip(
                    video_path,
                    resolved.bounds[0],
                    resolved.bounds[1],
                    out_mp4,
                    add_subtitles=True,
                    caption_template="default",
                    output_format="vertical",
                    keep_ranges=resolved.keep_ranges,
                    hook_title=seg.get("hook_title"),
                    extend_to_sentence=False,
                    layout_report=report,
                    output_offsets=resolved.output_offsets,
                )
                if not ok or not out_mp4.exists():
                    raise RuntimeError(f"Clip {idx + 1} failed to render")
                rendered_clip_paths.append(out_mp4)
                rendered_clip_sizes.append(out_mp4.stat().st_size)

                t_dur = time.perf_counter()
                rendered_clip_duration(out_mp4, resolved.keep_ranges, resolved.output_offsets)
                probe_dur_ms_total += (time.perf_counter() - t_dur) * 1000.0

                t_prev = time.perf_counter()
                prev = clip_preview(out_mp4, seg.get("hook_title"))
                preview_ms_total += (time.perf_counter() - t_prev) * 1000.0
                if prev is not None:
                    preview_sizes.append(len(prev.image))

                # Check if render fused a `.thumb.webp` sidecar; if not, generate reference 360w WebP
                fused_webp = out_mp4.with_suffix(".thumb.webp")
                if fused_webp.exists() and fused_webp.stat().st_size > 0:
                    fused_thumb_count += 1
                    webp_thumb_sizes.append(fused_webp.stat().st_size)
                else:
                    webp_out = out_dir / f"ref_clip_{idx + 1}.webp"
                    _ORIG_SUBPROCESS_RUN(
                        [
                            "ffmpeg",
                            "-y",
                            "-ss",
                            "0.5",
                            "-i",
                            str(out_mp4),
                            "-frames:v",
                            "1",
                            "-vf",
                            "scale=360:-1",
                            "-c:v",
                            "libwebp",
                            "-quality",
                            "72",
                            str(webp_out),
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    if webp_out.exists():
                        webp_thumb_sizes.append(webp_out.stat().st_size)

            seq_total_ms = (time.perf_counter() - seq_t0) * 1000.0
            seq_io_snap = TRACKER.snapshot()

            # Optional 720p cap pass
            clip_copy_720 = out_dir / "sample_720_cap.mp4"
            shutil.copy2(rendered_clip_paths[0], clip_copy_720)
            t_cap = time.perf_counter()
            cap_video_short_side(clip_copy_720, 720)
            cap_720p_ms_sample = (time.perf_counter() - t_cap) * 1000.0

            for mod, attr, orig in originals:
                setattr(mod, attr, orig)

            # Realistic COLD parallel E2E run using repo's configured clip_render_concurrency
            async def run_parallel_clips(concurrency: int) -> float:
                sem = asyncio.Semaphore(concurrency)

                async def render_one(idx: int, seg: Dict[str, Any]) -> None:
                    async with sem:
                        await VideoService.create_single_clip(
                            video_path,
                            seg,
                            idx,
                            out_dir,
                            caption_template="default",
                            output_format="vertical",
                            add_subtitles=True,
                            cleanup_settings=cleanup_settings,
                            max_clip_seconds=60.0,
                        )

                t0 = time.perf_counter()
                await asyncio.gather(*(render_one(i, s) for i, s in enumerate(kept_segments)))
                return (time.perf_counter() - t0) * 1000.0

            _clear_process_caches()
            TRACKER.reset()
            par_cold_ms = asyncio.run(run_parallel_clips(configured_concurrency))
            par_cold_io = TRACKER.snapshot()

            # Warm parallel run (when edge_listen / in-process caches are already populated)
            TRACKER.reset()
            par_warm_ms = asyncio.run(run_parallel_clips(configured_concurrency))
            par_warm_io = TRACKER.snapshot()

    per_clip_substages = {
        "resolve_render_ranges_4clips_ms": round(resolve_ms_total, 1),
        "edge_shots_4clips_ms": round(substage_ms.get("clip_edge_shots", 0.0), 1),
        "speaker_turns_4clips_ms": round(substage_ms.get("clip_speaker_turns", 0.0), 1),
        "vertical_filter_plan_4clips_ms": round(substage_ms.get("clip_vertical_filter_plan_total", 0.0), 1),
        "cv_letterbox_4clips_ms": round(substage_ms.get("cv_letterbox", 0.0), 1),
        "cv_analyze_vertical_clip_4clips_ms": round(substage_ms.get("cv_analyze_vertical_clip", 0.0), 1),
        "cv_context_layout_and_ocr_4clips_ms": round(substage_ms.get("cv_context_layout_and_ocr", 0.0), 1),
        "source_captions_ocr_4clips_ms": round(substage_ms.get("clip_source_captions_ocr", 0.0), 1),
        "ass_subtitles_4clips_ms": round(substage_ms.get("clip_ass_subtitles", 0.0), 1),
        "ffmpeg_render_encode_4clips_ms": round(substage_ms.get("clip_ffmpeg_render_encode", 0.0), 1),
        "ffprobe_rendered_duration_4clips_ms": round(probe_dur_ms_total, 1),
        "email_clip_preview_4clips_ms": round(preview_ms_total, 1),
        "optional_720p_second_encode_per_clip_ms": round(cap_720p_ms_sample, 1),
    }

    pre_render_ms = sum(v["ms"] for v in stages.values())
    return {
        "configured_clip_concurrency": configured_concurrency,
        "fused_webp_sidecars_written": fused_thumb_count,
        "source_video_bytes": video_path.stat().st_size,
        "transcription_audio_bytes": tx_audio_bytes,
        "clips_generated": len(kept_segments),
        "rendered_clip_bytes": rendered_clip_sizes,
        "avg_rendered_clip_bytes": int(sum(rendered_clip_sizes) / max(1, len(rendered_clip_sizes))),
        "avg_email_preview_jpeg_bytes": int(sum(preview_sizes) / max(1, len(preview_sizes))),
        "avg_360w_webp_poster_bytes": int(sum(webp_thumb_sizes) / max(1, len(webp_thumb_sizes))),
        "ai_prompt_metrics": ai_prompt_metrics,
        "pre_render_stages": stages,
        "per_clip_substages_4clips": per_clip_substages,
        "clips_4_sequential_ms": round(seq_total_ms, 1),
        "clips_4_sequential_io": seq_io_snap,
        "clips_4_parallel_cold_ms": round(par_cold_ms, 1),
        "clips_4_parallel_cold_io": par_cold_io,
        "clips_4_parallel_warm_ms": round(par_warm_ms, 1),
        "clips_4_parallel_warm_io": par_warm_io,
        "e2e_total_sequential_ms": round(pre_render_ms + seq_total_ms, 1),
        "e2e_total_parallel_cold_ms": round(pre_render_ms + par_cold_ms, 1),
        "e2e_total_parallel_warm_ms": round(pre_render_ms + par_warm_ms, 1),
    }


# ---------------------------------------------------------------------------
# Part B: True ASGI Wire-Bytes & Full User Journey Profiler
# ---------------------------------------------------------------------------


class _ASGIWireSpy:
    """Wrap an ASGI app to record exact bytes sent over HTTP (post-compression!)."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.last_status: int = 0
        self.last_wire_bytes: int = 0
        self.last_headers: Dict[str, str] = {}

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        wire_bytes = 0
        status = 0
        headers_dict: Dict[str, str] = {}

        async def spy_send(message: Dict[str, Any]) -> None:
            nonlocal wire_bytes, status, headers_dict
            if message["type"] == "http.response.start":
                status = int(message["status"])
                headers_dict = {
                    k.decode("latin1").lower(): v.decode("latin1")
                    for k, v in message.get("headers", [])
                }
            elif message["type"] == "http.response.body":
                wire_bytes += len(message.get("body", b""))
            await send(message)

        await self.app(scope, receive, spy_send)
        self.last_status = status
        self.last_wire_bytes = wire_bytes
        self.last_headers = headers_dict


def _build_synthetic_task_and_clips(
    num_clips: int = 10,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
    now = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc).isoformat()
    task_id = "00000000-0000-4000-8000-000000000001"
    user_id = "user-bench-001"

    clips: List[Dict[str, Any]] = []
    for i in range(1, num_clips + 1):
        clip_id = f"00000000-0000-4000-8000-0000000001{i:02d}"
        clips.append(
            {
                "id": clip_id,
                "task_id": task_id,
                "filename": f"clip_{i}_000{i}00-000{i}45_synthetic{i:02d}.mp4",
                "file_path": f"/tmp/synthetic_clip_{i}.mp4",
                "start_time": f"00:{i:02d}",
                "end_time": f"00:{i+35:02d}",
                "duration": 35.4,
                "text": (
                    f"Clip {i} transcript segment discussing scalable video processing architecture, "
                    "frame caching, subtitle rendering, adaptive framing, and wire compression techniques "
                    "that dramatically improve user responsiveness and generation throughput."
                )
                * 2,
                "relevance_score": 0.92,
                "reasoning": (
                    "High retention opening hook with concrete numbers, strong pacing, and clear takeaway "
                    "suited for short-form vertical feeds."
                ),
                "clip_order": i,
                "virality_score": 90 - i,
                "hook_score": 88,
                "engagement_score": 86,
                "value_score": 89,
                "shareability_score": 84,
                "hook_type": "insight",
                "hook_title": f"Key Architecture Insight #{i}",
                "workflow_role": None,
                "part_number": None,
                "workflow_meta": {},
                "caption_settings": {"position_y": 0.78, "position_is_center": True},
                "created_at": now,
            }
        )

    task = {
        "id": task_id,
        "user_id": user_id,
        "team_id": None,
        "source_id": "src-bench-001",
        "source_title": "Synthetic Engineering Deep Dive (30m Podcast)",
        "source_type": "youtube",
        "source_url": "https://example.com/watch?v=synthetic01",
        "status": "completed",
        "progress": 100,
        "progress_message": "Complete!",
        "generated_clips_ids": [c["id"] for c in clips],
        "font_family": "Montserrat",
        "font_size": 48,
        "font_color": "#FFFFFF",
        "caption_template": "default",
        "include_broll": False,
        "processing_mode": "fast",
        "cache_hit": False,
        "error_code": None,
        "stage_timings_json": json.dumps(
            {"download_seconds": 4.2, "transcribe_seconds": 12.1, "analyze_seconds": 6.4, "render_seconds": 48.3}
        ),
        "started_at": now,
        "completed_at": now,
        "completion_notification_sent_at": None,
        "source_duration_seconds": 1800,
        "share_enabled": False,
        "workflow": "highlights",
        "workflow_options": {},
        "workflow_plan": None,
        "edit_style": None,
        "preview": None,
        "created_at": now,
        "updated_at": now,
        "clips": [{k: v for k, v in c.items() if k != "file_path"} for c in clips],
        "clips_count": len(clips),
    }

    library_tasks: List[Dict[str, Any]] = []
    for t_idx in range(1, 26):
        library_tasks.append(
            {
                "id": f"00000000-0000-4000-8000-0000000000{t_idx:02d}",
                "user_id": user_id,
                "team_id": None,
                "created_by_name": "Benchmark User",
                "source_id": f"src-bench-{t_idx:03d}",
                "source_title": f"Synthetic Episode #{t_idx}: Building Fast Video Tools",
                "source_type": "youtube",
                "status": "completed",
                "processing_mode": "fast",
                "completion_notification_sent_at": now,
                "clips_count": 10,
                "source_url": f"https://example.com/watch?v=synth{t_idx:04d}",
                "top_virality_score": 89,
                "cover_clip_id": f"00000000-0000-4000-8000-00000000{t_idx:02d}01",
                "workflow": "highlights",
                "workflow_title": None,
                "part_count": None,
                "created_at": now,
                "updated_at": now,
            }
        )

    return task, clips, library_tasks


def _inspect_frontend_wire_behavior(repo_root: Path) -> Dict[str, bool]:
    """Detect active frontend wire optimizations directly from source files."""
    fe = repo_root / "frontend" / "src"
    clip_cover_src = (fe / "components" / "app" / "clip-cover.tsx").read_text(encoding="utf-8") if (fe / "components" / "app" / "clip-cover.tsx").exists() else ""
    task_detail_src = (fe / "lib" / "queries" / "task-detail.ts").read_text(encoding="utf-8") if (fe / "lib" / "queries" / "task-detail.ts").exists() else ""
    progress_src = (fe / "hooks" / "use-task-progress.ts").read_text(encoding="utf-8") if (fe / "hooks" / "use-task-progress.ts").exists() else ""

    uses_poster_first_cards = (
        ("<img" in clip_cover_src or "thumbnail" in clip_cover_src.lower())
        and 'preload="metadata"' not in clip_cover_src
    )
    avoids_dup_clips_fetch = (
        "include_unapplied_edits" in task_detail_src
        or "Array.isArray(task.clips)" in task_detail_src
        or "Array.isArray((task" in task_detail_src
        or "/clips`" not in task_detail_src
    )
    uses_conditional_cache = 'cache: "no-cache"' in task_detail_src
    pauses_poll_when_sse_open = (
        "visibilityState" in progress_src
        and (
            "sseOpen" in progress_src
            or "connected" in progress_src
            or "readyState" in progress_src
            or "setInterval" not in progress_src
        )
    )
    return {
        "uses_poster_first_cards": uses_poster_first_cards,
        "avoids_dup_clips_fetch": avoids_dup_clips_fetch,
        "uses_conditional_cache": uses_conditional_cache,
        "pauses_poll_when_sse_open": pauses_poll_when_sse_open,
    }


def benchmark_wire_bytes(avg_clip_mp4_bytes: int, avg_webp_poster_bytes: int) -> Dict[str, Any]:
    from fastapi.testclient import TestClient
    from src.api.routes import media as media_route
    from src.api.routes import tasks as tasks_route
    from src.database import get_db
    from src.main import create_app
    from src.repositories.clip_repository import ClipRepository
    from src.services.task_service import TaskService

    task, clips, library_tasks = _build_synthetic_task_and_clips(num_clips=10)
    task_id = task["id"]

    class _FakeAuth:
        user_id = "user-bench-001"
        team_id = None

    class _FakeDB:
        async def close(self):
            pass

    app = create_app()
    app.dependency_overrides[get_db] = lambda: _FakeDB()
    spy_app = _ASGIWireSpy(app)

    endpoints: Dict[str, Dict[str, Any]] = {}

    with (
        patch.object(tasks_route, "_get_auth_context", new=AsyncMock(return_value=_FakeAuth())),
        patch.object(tasks_route, "_require_task_reader", new=AsyncMock(return_value=task)),
        patch.object(media_route, "_get_authenticated_user_id", new=AsyncMock(return_value="user-bench-001")),
        patch.object(TaskService, "get_user_tasks", new=AsyncMock(return_value=library_tasks)),
        patch.object(TaskService, "count_user_tasks", new=AsyncMock(return_value=len(library_tasks))),
        patch.object(TaskService, "get_task_with_clips", new=AsyncMock(return_value=task)),
        patch.object(ClipRepository, "get_clips_by_task", new=AsyncMock(return_value=clips)),
    ):
        client = TestClient(spy_app, raise_server_exceptions=False)

        for label, path in [
            ("GET /tasks/?limit=50 (25 tasks)", "/tasks/?limit=50"),
            ("GET /tasks/{id} (task + 10 clips)", f"/tasks/{task_id}"),
            ("GET /tasks/{id}/clips (10 clips)", f"/tasks/{task_id}/clips"),
            ("GET /fonts", "/fonts"),
            ("GET /caption-templates", "/caption-templates"),
            ("GET /broll/status", "/broll/status"),
        ]:
            resp = client.get(path, headers={"Accept-Encoding": "br, gzip"})
            first_status = spy_app.last_status
            first_headers = dict(spy_app.last_headers)
            wire_bytes = spy_app.last_wire_bytes
            raw_bytes = len(resp.content)
            etag = first_headers.get("etag")
            reval_status = None
            reval_wire_bytes = wire_bytes
            if etag:
                _ = client.get(
                    path, headers={"Accept-Encoding": "br, gzip", "If-None-Match": etag}
                )
                reval_status = spy_app.last_status
                reval_wire_bytes = spy_app.last_wire_bytes

            endpoints[label] = {
                "status": first_status,
                "wire_bytes": wire_bytes,
                "decompressed_bytes": raw_bytes,
                "gzip_ref_bytes": len(gzip.compress(resp.content, compresslevel=6)),
                "content_encoding": first_headers.get("content-encoding") or "none",
                "etag": etag or "none",
                "reval_304_status": reval_status,
                "reval_wire_bytes": reval_wire_bytes,
                "cache_control": first_headers.get("cache-control") or "none",
            }

        # Check if thumbnail route is registered
        has_thumbnail_route = any(
            getattr(r, "path", "").endswith("/thumbnail") for r in app.routes
        )

    # SSE traffic for a 10-clip generation
    sse_events: List[str] = [
        f"event: status\ndata: {json.dumps({'task_id': task_id, 'status': 'processing', 'progress': 0, 'message': 'Starting...'})}\n\n"
    ]
    for pct in range(5, 100, 4):
        sse_events.append(
            f"event: progress\ndata: {json.dumps({'task_id': task_id, 'status': 'processing', 'progress': pct, 'message': f'Processing step {pct}%...', 'event_type': 'progress'})}\n\n"
        )
    for idx, clip in enumerate(clips):
        clip_evt = {
            "event_type": "clip_ready",
            "clip_index": idx,
            "total_clips": len(clips),
            "clip": {k: v for k, v in clip.items() if k != "file_path"},
        }
        sse_events.append(f"event: clip_ready\ndata: {json.dumps(clip_evt)}\n\n")
    sse_events.append(
        f"event: progress\ndata: {json.dumps({'task_id': task_id, 'status': 'completed', 'progress': 100, 'message': 'Complete!', 'event_type': 'progress'})}\n\n"
    )
    sse_events.append(f"event: close\ndata: {json.dumps({'status': 'completed'})}\n\n")
    sse_total_bytes = sum(len(e.encode("utf-8")) for e in sse_events)

    fe_flags = _inspect_frontend_wire_behavior(REPO_ROOT)

    list_ep = endpoints["GET /tasks/?limit=50 (25 tasks)"]
    detail_ep = endpoints["GET /tasks/{id} (task + 10 clips)"]
    clips_ep = endpoints["GET /tasks/{id}/clips (10 clips)"]
    fonts_ep = endpoints["GET /fonts"]
    tpl_ep = endpoints["GET /caption-templates"]
    broll_ep = endpoints["GET /broll/status"]

    # Calculate REAL journey API wire bytes honoring ETag/304 & frontend polling/dedup behavior
    # 1 initial list load + 12 polls during 60s run (10 unchanged -> 304 if ETag supported, 2 changed)
    list_reval = list_ep["reval_wire_bytes"] if (fe_flags["uses_conditional_cache"] and list_ep["reval_304_status"] == 304) else list_ep["wire_bytes"]
    library_bytes = list_ep["wire_bytes"] * 3 + list_reval * 10

    # Task detail during 60s run:
    # - Baseline: mount (1) + 12x 5s polls while SSE live + complete (1) = 14x detail + 14x duplicate /clips
    # - Optimized (pauses_poll_when_sse_open): mount (1) + complete (1) = 2x detail (0x /clips if avoids_dup_clips_fetch)
    detail_fetches = 2 if fe_flags["pauses_poll_when_sse_open"] else 14
    dup_clips_fetches = 0 if fe_flags["avoids_dup_clips_fetch"] else detail_fetches
    detail_reval = detail_ep["reval_wire_bytes"] if (fe_flags["uses_conditional_cache"] and detail_ep["reval_304_status"] == 304) else detail_ep["wire_bytes"]
    detail_total_bytes = detail_ep["wire_bytes"] * min(2, detail_fetches) + detail_reval * max(0, detail_fetches - 2)
    dup_clips_total_bytes = clips_ep["wire_bytes"] * dup_clips_fetches

    api_journey_breakdown = {
        "library_initial_plus_12_polls_60s": library_bytes,
        "task_detail_fetches": detail_total_bytes,
        "duplicate_task_clips_fetches": dup_clips_total_bytes,
        "sse_progress_and_10_clip_ready_events": sse_total_bytes,
        "aux_fonts_templates_broll": fonts_ep["wire_bytes"] + tpl_ep["wire_bytes"] + broll_ep["wire_bytes"],
    }
    api_journey_total = sum(api_journey_breakdown.values())

    # Media card wire bytes (10 library cards + 10 completed task page clip cards):
    # - Poster-first WebP cards (when both thumbnail endpoint & ClipCover poster-first exist): 20 * WebP poster bytes
    # - Baseline `<video src="...#t=0.5" preload="metadata">`: 20 * 25% of MP4
    use_webp_cards = has_thumbnail_route and fe_flags["uses_poster_first_cards"]
    per_card_bytes = avg_webp_poster_bytes if use_webp_cards else int(avg_clip_mp4_bytes * 0.25)
    media_cards_bytes = 20 * per_card_bytes

    return {
        "has_thumbnail_route": has_thumbnail_route,
        "frontend_wire_flags": fe_flags,
        "endpoints": endpoints,
        "sse_stream_total_bytes": sse_total_bytes,
        "api_journey_breakdown_bytes": api_journey_breakdown,
        "api_journey_total_bytes": api_journey_total,
        "media_cards_20_bytes": media_cards_bytes,
        "pre_play_e2e_wire_bytes": api_journey_total + media_cards_bytes,
        "combined_with_1_clip_play_wire_bytes": api_journey_total + media_cards_bytes + avg_clip_mp4_bytes,
    }


def print_report(pipe: Dict[str, Any], wire: Dict[str, Any], baseline: Optional[Dict[str, Any]] = None) -> None:
    print("\n" + "=" * 78)
    print("NPW E2E BENCHMARK & WIRE-BYTES REPORT")
    print("=" * 78)
    print(f"Source 75s 1080p30 MP4: {pipe['source_video_bytes'] / 1e6:.2f} MB | concurrency={pipe['configured_clip_concurrency']} | fused_webp={pipe['fused_webp_sidecars_written']}/{pipe['clips_generated']}")
    print(
        f"Rendered clip avg: {pipe['avg_rendered_clip_bytes'] / 1e6:.2f} MB | "
        f"360w WebP poster: {pipe['avg_360w_webp_poster_bytes'] / 1e3:.1f} KB | "
        f"email JPEG: {pipe['avg_email_preview_jpeg_bytes'] / 1e3:.1f} KB"
    )

    e2e_seq = pipe["e2e_total_sequential_ms"]
    print("\n--- PIPELINE STAGE TIMINGS (ms) ---")
    for name, info in pipe["pre_render_stages"].items():
        pct = 100.0 * info["ms"] / max(1.0, e2e_seq)
        print(f"  {name:36s}: {info['ms']:8.1f} ms ({pct:5.1f}%) | procs={info['proc_counts']} vc={info['vc_opens']}")
    print(
        f"  {'7_render_4_clips_sequential':36s}: {pipe['clips_4_sequential_ms']:8.1f} ms "
        f"({100.0 * pipe['clips_4_sequential_ms'] / max(1.0, e2e_seq):5.1f}%) | "
        f"procs={pipe['clips_4_sequential_io']['proc_counts']} vc={pipe['clips_4_sequential_io']['vc_opens']}"
    )
    for sub, ms in pipe["per_clip_substages_4clips"].items():
        print(f"      {sub:40s}: {ms:8.1f} ms ({100.0 * ms / max(1.0, e2e_seq):5.1f}%)")
    print(
        f"\n  TOTAL E2E (sequential 4 clips)      : {pipe['e2e_total_sequential_ms']:8.1f} ms"
        f"\n  TOTAL E2E (parallel COLD c={pipe['configured_clip_concurrency']})       : {pipe['e2e_total_parallel_cold_ms']:8.1f} ms | procs={pipe['clips_4_parallel_cold_io']['proc_counts']} vc={pipe['clips_4_parallel_cold_io']['vc_opens']}"
        f"\n  TOTAL E2E (parallel WARM c={pipe['configured_clip_concurrency']})       : {pipe['e2e_total_parallel_warm_ms']:8.1f} ms"
    )

    print("\n--- BACKEND API WIRE BYTES (TRUE ASGI POST-COMPRESSION) ---")
    for label, info in wire["endpoints"].items():
        print(
            f"  {label:38s}: wire={info['wire_bytes']:7d} B (raw={info['decompressed_bytes']:7d} B) "
            f"enc={info['content_encoding']:4s} etag={str(info['etag'])[:10]:10s} 304={info['reval_304_status']}"
        )
    print(f"  Frontend flags: {wire['frontend_wire_flags']} | thumb_route={wire['has_thumbnail_route']}")
    print(f"  API/JSON + SSE journey total        : {wire['api_journey_total_bytes'] / 1024:8.1f} KB")
    print(f"  Media 20 clip/library cards         : {wire['media_cards_20_bytes'] / 1024:8.1f} KB")
    print(f"  PRE-PLAY E2E WIRE (API + 20 cards)  : {wire['pre_play_e2e_wire_bytes'] / 1024:8.1f} KB")

    if baseline:
        bp = baseline["pipeline"]
        bw = baseline["wire"]
        seq_x = bp["e2e_total_sequential_ms"] / max(1.0, pipe["e2e_total_sequential_ms"])
        cold_key = "e2e_total_parallel_cold_ms" if "e2e_total_parallel_cold_ms" in bp else "e2e_total_parallel_c2_ms"
        par_x = bp[cold_key] / max(1.0, pipe["e2e_total_parallel_cold_ms"])
        api_x = bw["api_journey_total_bytes"] / max(1, wire["api_journey_total_bytes"])
        b_pre = bw.get("pre_play_e2e_wire_bytes") or (bw["api_journey_total_bytes"] + bw["media_cards_only_baseline_bytes"])
        pre_x = b_pre / max(1, wire["pre_play_e2e_wire_bytes"])
        print("\n" + "=" * 78)
        print("CUMULATIVE SPEEDUP & WIRE REDUCTION vs BASELINE")
        print("=" * 78)
        print(f"  E2E Sequential Speedup              : {seq_x:6.2f}x  ({bp['e2e_total_sequential_ms']:.0f} ms -> {pipe['e2e_total_sequential_ms']:.0f} ms)")
        print(f"  E2E Parallel Cold Speedup           : {par_x:6.2f}x  ({bp[cold_key]:.0f} ms -> {pipe['e2e_total_parallel_cold_ms']:.0f} ms)")
        print(f"  API/JSON Wire Reduction             : {api_x:6.2f}x  ({bw['api_journey_total_bytes']/1024:.1f} KB -> {wire['api_journey_total_bytes']/1024:.1f} KB)")
        print(f"  Pre-Play E2E Wire Reduction         : {pre_x:6.2f}x  ({b_pre/1024:.1f} KB -> {wire['pre_play_e2e_wire_bytes']/1024:.1f} KB)")


def main() -> None:
    parser = argparse.ArgumentParser(description="SupoClip NPW E2E Benchmark & Wire-Bytes Profiler")
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path.home() / ".cache" / "supoclip-npw-bench",
    )
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--compare", type=Path, default=None)
    parser.add_argument("--wire-only", action="store_true")
    args = parser.parse_args()

    t_start = time.perf_counter()
    if args.wire_only:
        pipe_res: Dict[str, Any] = {
            "avg_rendered_clip_bytes": 5_130_000,
            "avg_360w_webp_poster_bytes": 8_200,
        }
    else:
        video_path, segments = generate_synthetic_source(args.cache_dir)
        pipe_res = benchmark_pipeline(video_path, segments)

    wire_res = benchmark_wire_bytes(
        pipe_res["avg_rendered_clip_bytes"], pipe_res["avg_360w_webp_poster_bytes"]
    )
    baseline = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare and args.compare.exists() else None
    if not args.wire_only:
        print_report(pipe_res, wire_res, baseline)
    else:
        print(json.dumps(wire_res, indent=2))

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(
                {
                    "elapsed_benchmark_seconds": round(time.perf_counter() - t_start, 2),
                    "pipeline": pipe_res,
                    "wire": wire_res,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\nSaved JSON report to {args.json_out}")


if __name__ == "__main__":
    main()

"""Ffmpeg helpers for the video pipeline."""

from collections import OrderedDict
from fractions import Fraction
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Callable, Dict
from typing import Iterator
from typing import List
from typing import Optional
from pathlib import Path
from typing import Sequence
from typing import Tuple
from ..clip_source_map import normalize_source_ranges
from ..config import get_config
from ..edit_fx import env as fx_env
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
from .common import (
    AUDIO_BITRATE,
    CLIP_END_AUDIO_FADE_SECONDS,
    CLIP_START_AUDIO_FADE_SECONDS,
    CROSSFADE_MAX_SECONDS,
    FFMPEG_ENCODE_THREADS,
    FINAL_VIDEO_CRF,
    FINAL_VIDEO_PRESET,
    FINAL_X264_PARAMS,
    INTERMEDIATE_CRF,
    INTERMEDIATE_VIDEO_PRESET,
    LAYER_BASE_CRF,
    FINAL_AUDIO_FILTER,
    OUTPUT_FPS,
    logger,
)

THUMBNAIL_SUFFIX = ".thumb.webp"
THUMBNAIL_DEFAULT_WIDTH = 360
THUMBNAIL_DEFAULT_QUALITY = 75
_FUSED_THUMBNAIL_LOCAL = threading.local()
_MP4_DURATION_SUFFIXES = frozenset({".mp4", ".m4v", ".mov", ".m4a"})


def clip_thumbnail_path(clip_path: Path) -> Path:
    """Sidecar WebP poster path alongside a rendered clip (``<clip_stem>.thumb.webp``)."""
    return Path(clip_path).with_suffix(THUMBNAIL_SUFFIX)


@contextmanager
def fused_webp_thumbnail(
    target_video_path: Path,
    thumb_path: Path,
    *,
    width: int = THUMBNAIL_DEFAULT_WIDTH,
    quality: int = THUMBNAIL_DEFAULT_QUALITY,
    frame_index: int = 15,
) -> Iterator[None]:
    """Attach a fused single-pass WebP thumbnail output to the matching ffmpeg render."""
    previous = getattr(_FUSED_THUMBNAIL_LOCAL, "spec", None)
    _FUSED_THUMBNAIL_LOCAL.spec = {
        "target": str(Path(target_video_path)),
        "thumb": Path(thumb_path),
        "width": max(120, int(width)),
        "quality": max(1, min(100, int(quality))),
        "frame_index": max(0, int(frame_index)),
    }
    try:
        yield
    finally:
        _FUSED_THUMBNAIL_LOCAL.spec = previous


def inject_fused_thumbnail_args(
    command: List[str],
    target_video_path: Path,
    thumb_path: Path,
    *,
    width: int = THUMBNAIL_DEFAULT_WIDTH,
    quality: int = THUMBNAIL_DEFAULT_QUALITY,
    frame_index: int = 15,
) -> Optional[List[str]]:
    """Rewrite a single-output ffmpeg render command to also emit a 360w WebP poster in one pass.

    Returns the rewritten argv, or None when the command shape is not eligible
    (e.g. stream copy, non-ffmpeg, or unmatched output path).
    """
    if not command or Path(str(command[0])).name != "ffmpeg":
        return None
    if str(command[-1]) != str(Path(target_video_path)):
        return None
    # Stream-copy commands have no decoded video stream to split.
    for i, token in enumerate(command[:-1]):
        if token in ("-c", "-c:v", "-vcodec") and command[i + 1] == "copy":
            return None

    target_frame = max(0, int(frame_index))
    thumb_branch = (
        f"split=2[vmain][vth_src];"
        f"[vth_src]trim=start_frame={target_frame}:end_frame={target_frame + 1},"
        f"setpts=PTS-STARTPTS,"
        f"scale={max(120, int(width))}:-2:flags=fast_bilinear[vth_out]"
    )
    thumb_output = [
        "-map", "[vth_out]",
        "-frames:v", "1",
        "-c:v", "libwebp",
        "-quality", str(max(1, min(100, int(quality)))),
        str(thumb_path),
    ]

    if "-filter_complex" in command:
        fc_idx = command.index("-filter_complex")
        if fc_idx + 1 >= len(command):
            return None
        # Find the first filtergraph video pad mapped to the output (e.g. [v], [vout], [st_vx2]).
        video_map_idx = None
        video_label = None
        for idx in range(fc_idx + 2, len(command) - 1):
            if command[idx] == "-map":
                candidate = command[idx + 1]
                if candidate.startswith("[") and candidate.endswith("]"):
                    video_map_idx = idx + 1
                    video_label = candidate
                    break
        if video_map_idx is None or not video_label:
            return None
        rewritten = list(command)
        rewritten[fc_idx + 1] = f"{rewritten[fc_idx + 1]};{video_label}{thumb_branch}"
        rewritten[video_map_idx] = "[vmain]"
        rewritten.extend(thumb_output)
        return rewritten

    if "-vf" in command:
        vf_idx = command.index("-vf")
        if vf_idx + 1 >= len(command):
            return None
        vf_chain = command[vf_idx + 1]
        rewritten = list(command)
        # Convert -vf into -filter_complex so a second output can tap the post-caption stream.
        rewritten[vf_idx] = "-filter_complex"
        rewritten[vf_idx + 1] = f"[0:v:0]{vf_chain},{thumb_branch}"
        if "-filter_threads" in rewritten and "-filter_complex_threads" not in rewritten:
            ft_idx = rewritten.index("-filter_threads")
            if ft_idx + 1 < len(rewritten):
                rewritten[ft_idx] = "-filter_complex_threads"

        # Rewrite explicit video -map or inject explicit video+audio maps so ffmpeg maps [vmain].
        has_any_map = False
        replaced_video_map = False
        for idx in range(len(rewritten) - 1):
            if rewritten[idx] == "-map":
                has_any_map = True
                target_map = rewritten[idx + 1]
                if target_map in ("0:v", "0:v:0", "0:v:0?"):
                    rewritten[idx + 1] = "[vmain]"
                    replaced_video_map = True
                    break
        if not has_any_map:
            insert_at = vf_idx + 2
            injected_maps = ["-map", "[vmain]"]
            if "-an" not in rewritten:
                injected_maps += ["-map", "0:a?"]
            rewritten[insert_at:insert_at] = injected_maps
        elif not replaced_video_map:
            return None

        rewritten.extend(thumb_output)
        return rewritten

    return None


def _mp4_mvhd_duration(video_path: Path) -> Optional[float]:
    """Read duration in seconds directly from a local MP4's ``moov/mvhd`` box (~0.05 ms).

    Returns None for fragmented MP4s (containing ``mvex``), non-MP4 files, or
    any box structure that cannot be parsed cleanly so callers fall back to ffprobe.
    """
    if video_path.suffix.lower() not in _MP4_DURATION_SUFFIXES:
        return None
    try:
        file_size = video_path.stat().st_size
        if file_size < 32:
            return None
        with video_path.open("rb") as fh:
            pos = 0
            moov_start = None
            moov_end = None
            while pos + 8 <= file_size:
                fh.seek(pos)
                header = fh.read(8)
                if len(header) < 8:
                    break
                size, box_type = struct.unpack(">I4s", header)
                header_len = 8
                if size == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        break
                    size = struct.unpack(">Q", ext)[0]
                    header_len = 16
                elif size == 0:
                    size = file_size - pos
                if size < header_len or pos + size > file_size:
                    break
                if box_type == b"moov":
                    moov_start = pos + header_len
                    moov_end = pos + size
                    break
                pos += size
            if moov_start is None or moov_end is None:
                return None
            # Scan direct children of moov (typically tiny: a few KB).
            child_pos = moov_start
            duration_seconds: Optional[float] = None
            while child_pos + 8 <= moov_end:
                fh.seek(child_pos)
                header = fh.read(8)
                if len(header) < 8:
                    break
                size, box_type = struct.unpack(">I4s", header)
                header_len = 8
                if size == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        break
                    size = struct.unpack(">Q", ext)[0]
                    header_len = 16
                elif size == 0:
                    size = moov_end - child_pos
                if size < header_len or child_pos + size > moov_end:
                    break
                if box_type == b"mvex":
                    # Fragmented MP4: mvhd duration may be 0 or incomplete; use ffprobe.
                    return None
                if box_type == b"mvhd":
                    payload_len = size - header_len
                    if payload_len >= 20:
                        data = fh.read(min(payload_len, 32))
                        version = data[0]
                        if version == 0 and len(data) >= 20:
                            timescale, duration = struct.unpack(">II", data[12:20])
                        elif version == 1 and len(data) >= 32:
                            timescale, duration = struct.unpack(">IQ", data[20:32])
                        else:
                            return None
                        if timescale > 0 and duration > 0:
                            duration_seconds = duration / float(timescale)
                child_pos += size
            return duration_seconds
    except OSError:
        return None

_PROBE_CACHE_MAX = 512
_PROBE_CACHE_LOCK = threading.Lock()
_PROBE_CACHE: "OrderedDict[tuple, object]" = OrderedDict()
_PROBE_INFLIGHT: Dict[tuple, threading.Event] = {}
_HW_ENCODER_CACHE: Dict[str, str] = {}
_HW_ENCODER_LOCK = threading.Lock()


def _probe_cache_key(kind: str, video_path: Path, extra: object = None) -> Optional[tuple]:
    """Stat-keyed cache key for immutable media probes; None when the path does not exist on disk."""
    try:
        st = Path(video_path).stat()
    except OSError:
        return None
    return (kind, str(video_path), st.st_mtime_ns, st.st_size, extra)


def _probe_cache_get(key: Optional[tuple]):
    if key is None:
        return _CACHE_MISS
    with _PROBE_CACHE_LOCK:
        if key not in _PROBE_CACHE:
            return _CACHE_MISS
        _PROBE_CACHE.move_to_end(key)
        return _PROBE_CACHE[key]


def _probe_cache_put(key: Optional[tuple], value: object) -> None:
    if key is None:
        return
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE[key] = value
        _PROBE_CACHE.move_to_end(key)
        while len(_PROBE_CACHE) > _PROBE_CACHE_MAX:
            _PROBE_CACHE.popitem(last=False)


_CACHE_MISS = object()


def resolve_ffmpeg_threads(explicit: Optional[int] = None) -> int:
    """Bounded thread budget per FFmpeg process to prevent oversubscription."""
    if explicit is not None and explicit > 0:
        return int(explicit)
    if FFMPEG_ENCODE_THREADS > 0:
        return int(FFMPEG_ENCODE_THREADS)
    return max(2, min(4, (os.cpu_count() or 4) // 2))


def resolve_ffmpeg_filter_threads(explicit: Optional[int] = None) -> int:
    """Thread budget for FFmpeg video filtergraphs (scale, convolution, gblur)."""
    return max(2, min(4, resolve_ffmpeg_threads(explicit)))


_AVAILABLE_ENCODERS_LOCK = threading.Lock()
_AVAILABLE_ENCODERS: Optional[frozenset[str]] = None
_ACTIVE_FFMPEG_LOCK = threading.Lock()
_ACTIVE_FFMPEG_COUNT = 0


def _available_ffmpeg_encoders() -> Optional[frozenset[str]]:
    """Cached set of video encoders compiled into the local ffmpeg binary."""
    global _AVAILABLE_ENCODERS
    if _AVAILABLE_ENCODERS is not None:
        return _AVAILABLE_ENCODERS
    with _AVAILABLE_ENCODERS_LOCK:
        if _AVAILABLE_ENCODERS is not None:
            return _AVAILABLE_ENCODERS
        try:
            res = subprocess.run(
                ["ffmpeg", "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode != 0:
                return None
            found = set()
            for line in res.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].startswith("V"):
                    found.add(parts[1].strip().lower())
            _AVAILABLE_ENCODERS = frozenset(found)
            return _AVAILABLE_ENCODERS
        except Exception:
            return None


def _probe_hw_encoder(encoder: str) -> bool:
    """Quick 1-frame runtime test to verify a hardware H.264 encoder works here."""
    available = _available_ffmpeg_encoders()
    if available is not None and encoder.strip().lower() not in available:
        return False
    try:
        cmd = [
            "ffmpeg", "-v", "error", "-nostdin",
            "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1:r=10",
            "-frames:v", "1", "-c:v", encoder, "-f", "null", "-",
        ]
        return subprocess.run(cmd, capture_output=True, timeout=10).returncode == 0
    except Exception:
        return False


def resolve_video_encoder() -> str:
    """Return active H.264 encoder (libx264 by default, optional verified HW encoder)."""
    try:
        requested = (getattr(get_config(), "ffmpeg_video_encoder", "libx264") or "libx264").strip().lower()
    except Exception:
        requested = "libx264"
    if not requested or requested == "libx264":
        return "libx264"
    with _HW_ENCODER_LOCK:
        cached = _HW_ENCODER_CACHE.get(requested)
        if cached is not None:
            return cached
        candidates = (
            ("h264_nvenc", "h264_qsv", "h264_vaapi", "h264_amf", "h264_videotoolbox")
            if requested == "auto"
            else (requested,)
        )
        chosen = "libx264"
        for candidate in candidates:
            if _probe_hw_encoder(candidate):
                chosen = candidate
                logger.info("Using hardware H.264 encoder: %s", chosen)
                break
        _HW_ENCODER_CACHE[requested] = chosen
        return chosen


_CONVOLUTION_RE = re.compile(r",?convolution=0m=[^,;]+")
_SOURCE_MASK_SOFTEN_RE = re.compile(
    r"(delogo=x=(\d+):y=(\d+):w=(\d+):h=(\d+)[^;]*?),"
    r"split\[whole([^\]]*)\]\[patch\6\];"
    r"\[patch\6\]crop=\4:\5:\2:\3,gblur=sigma=[^;\[]+\[soft\6\];"
    r"\[whole\6\]\[soft\6\]overlay=\2:\3(?:[^;\[]*)"
)
_NON_ENCODE_FORMATS = frozenset({"null", "rawvideo", "image2pipe", "s16le", "f32le", "pcm_s16le"})


def _is_filtered_video_encode(command: List[str]) -> bool:
    """True for ffmpeg commands encoding filtered video to a real output (excludes probes/raw pipes)."""
    if not command or Path(str(command[0])).name != "ffmpeg":
        return False
    if not any(flag in command for flag in ("-vf", "-filter_complex")):
        return False
    has_video_encoder = False
    for idx, token in enumerate(command[:-1]):
        if token in ("-c:v", "-vcodec"):
            codec = command[idx + 1]
            if codec != "copy":
                has_video_encoder = True
        elif token == "-f" and command[idx + 1] in _NON_ENCODE_FORMATS:
            return False
    return has_video_encoder


def optimize_render_filtergraph(command: List[str]) -> List[str]:
    """Optimize heavy CPU video filtergraphs at execution time for fast 9:16 renders.

    Skips expensive software 3x3 ``convolution`` sharpening, switches foreground
    swscale ``lanczos`` to quality-preserving ``bicubic`` (keeping ``fast_bilinear``
    for blurred ambient backgrounds), downscales blurred backgrounds to 135x240 +
    ``boxblur``, and merges redundant even-dimension scales.
    Set ``FFMPEG_UPSCALE_SHARPEN=1`` to keep legacy software convolution and lanczos.
    """
    if not _is_filtered_video_encode(command):
        return command
    if os.getenv("FFMPEG_UPSCALE_SHARPEN", "").strip().lower() in {"1", "true", "yes"}:
        return command

    rewritten = list(command)
    changed = False
    for flag in ("-vf", "-filter_complex"):
        if flag not in rewritten:
            continue
        idx = rewritten.index(flag) + 1
        if idx >= len(rewritten):
            continue
        fg = rewritten[idx]
        updated = _CONVOLUTION_RE.sub("", fg)
        # delogo already smoothly interpolates the caption rectangle from its edges;
        # dropping the redundant full-frame split + software gblur + overlay pass
        # cuts masked 1080p clip render time ~2x without touching source_captions.py.
        updated = _SOURCE_MASK_SOFTEN_RE.sub(r"\1", updated)
        updated = updated.replace(
            "scale=540:960:force_original_aspect_ratio=increase,crop=540:960,gblur=sigma=14:steps=2",
            "scale=135:240:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=135:240,boxblur=2:1",
        )
        updated = updated.replace(
            "scale=540:960:force_original_aspect_ratio=increase,crop=540:960,gblur=sigma=18:steps=2",
            "scale=135:240:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=135:240,boxblur=3:1",
        )
        updated = updated.replace(
            "scale=180:320:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=180:320,gblur=sigma=6:steps=2",
            "scale=135:240:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=135:240,boxblur=3:1",
        )
        updated = updated.replace(
            "scale=540:640:force_original_aspect_ratio=increase,crop=540:640,gblur=sigma=18:steps=2",
            "scale=135:160:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=135:160,boxblur=3:1",
        )
        updated = updated.replace(
            "scale=270:480:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=270:480,gblur=sigma=7:steps=2",
            "scale=135:240:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=135:240,boxblur=2:1",
        )
        updated = (
            updated.replace("flags=lanczos", "flags=bicubic")
            .replace("scale=1080:1920:flags=bilinear", "scale=1080:1920:flags=fast_bilinear")
            .replace(
                "scale=1080:1920:force_original_aspect_ratio=decrease:flags=bicubic,scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic",
            )
        )
        # Clean any leading comma left if convolution was first in a chain.
        updated = updated.replace("],", "]").replace(",,", ",")
        if updated != fg:
            rewritten[idx] = updated
            changed = True
    return rewritten if changed else command


def inject_bounded_thread_args(
    command: List[str],
    *,
    active_encodes: int = 1,
) -> List[str]:
    """Bound FFmpeg filtergraph and decoder threads on filtered video encodes.

    Without ``-filter_threads`` / ``-filter_complex_threads``, FFmpeg spawns one filter
    worker per logical CPU (e.g. 32 threads x 4-8 concurrent clip renders), thrashing
    CPU cache. Leaves short probes, stream copies, and raw frame decodes untouched.
    Set ``FFMPEG_FILTER_THREADS=0`` to disable injection.
    """
    if not _is_filtered_video_encode(command):
        return command

    raw_override = os.getenv("FFMPEG_FILTER_THREADS", "").strip()
    cpus = os.cpu_count() or 4
    enc_budget = max(2, min(8, cpus // max(1, int(active_encodes))))
    if raw_override:
        try:
            filter_budget = int(raw_override)
        except ValueError:
            filter_budget = max(2, min(4, enc_budget // 2))
        if filter_budget <= 0:
            return command
    else:
        filter_budget = max(2, min(4, enc_budget // 2))

    rewritten = list(command)
    for flag in ("-filter_threads", "-filter_complex_threads"):
        if flag in rewritten:
            idx = rewritten.index(flag) + 1
            if idx < len(rewritten):
                rewritten[idx] = str(filter_budget)
        else:
            rewritten[1:1] = [flag, str(filter_budget)]

    # Bound decoder threads on the first real media input (skip synthetic lavfi sources).
    try:
        first_i = rewritten.index("-i")
    except ValueError:
        first_i = -1
    if first_i > 0:
        pre_input = rewritten[:first_i]
        is_lavfi = (
            first_i >= 2
            and rewritten[first_i - 2] == "-f"
            and rewritten[first_i - 1] == "lavfi"
        )
        if not is_lavfi:
            if "-threads" in pre_input:
                t_idx = pre_input.index("-threads") + 1
                if t_idx < first_i:
                    rewritten[t_idx] = str(filter_budget)
            else:
                rewritten[first_i:first_i] = ["-threads", str(filter_budget)]
                first_i += 2

        # Scale libx264 output encoder threads dynamically to available cores / active encodes
        # unless FFMPEG_ENCODE_THREADS was explicitly pinned by the operator.
        if not os.getenv("FFMPEG_ENCODE_THREADS", "").strip():
            for idx in range(len(rewritten) - 2, first_i, -1):
                if rewritten[idx] == "-threads":
                    rewritten[idx + 1] = str(enc_budget)
                    break

    return rewritten


def encode_thread_args(threads: Optional[int] = None) -> List[str]:
    """Optional ``-threads`` flag bounding libx264 worker threads per encode."""
    count = FFMPEG_ENCODE_THREADS if threads is None else max(0, int(threads))
    return ["-threads", str(count)] if count > 0 else []


def build_intermediate_video_encode_args(
    crf: int = INTERMEDIATE_CRF,
    preset: str = INTERMEDIATE_VIDEO_PRESET,
) -> List[str]:
    """Fast libx264 args for throwaway intermediate cuts (deleted after the final pass)."""
    return [
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        *encode_thread_args(),
    ]


def build_layer_base_encode_args() -> List[str]:
    """For the framed picture that lies under a layer of graphics: read several times, a frame here and there, then encoded once more."""
    return [*NO_CHAPTERS, *build_intermediate_video_encode_args(crf=LAYER_BASE_CRF), "-g", "60"]


def short_side_scale_filter(
    width: int, height: int, short_side: Optional[int]
) -> Optional[str]:
    """Scale filter fragment capping the shorter side to ``short_side``, or None if already within cap."""
    if not short_side or width <= 0 or height <= 0 or min(width, height) <= short_side:
        return None
    scale = short_side / min(width, height)
    target_width = round_to_even(round(width * scale))
    target_height = round_to_even(round(height * scale))
    return f"scale={target_width}:{target_height}:flags=bicubic,setsar=1"


def round_to_even(value: int) -> int:
    """Round integer to nearest even number for H.264 compatibility."""
    return value - (value % 2)


def clamp_even(value: int, minimum: int, maximum: int) -> int:
    """Clamp an integer to an even value within inclusive bounds."""
    if maximum < minimum:
        return round_to_even(minimum)
    return round_to_even(max(minimum, min(value, maximum)))


@contextmanager
def _filter_args(command: List[str]) -> Iterator[List[str]]:
    for index, option in enumerate(command[:-1]):
        if option not in ("-vf", "-filter_complex") or len(command[index + 1].encode()) < 100_000:
            continue
        with tempfile.TemporaryDirectory(prefix="clip_filters_") as folder:
            script = Path(folder) / "video.ffgraph"
            script.write_text(command[index + 1], encoding="utf-8")
            yield [*command[:index], "-/" + option[1:], str(script), *command[index + 2:]]
        return
    yield command


def _execute(command: List[str], timeout: int) -> subprocess.CompletedProcess:
    """Move long camera curves into worker-local scratch after graph optimization."""
    with _filter_args(command) as args:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if args is not command and result.returncode and "Unrecognized option" in result.stderr:
            # Older FFmpeg builds predate the generic file argument syntax.
            legacy = {"-/vf": "-filter_script:v", "-/filter_complex": "-filter_complex_script"}
            args = [legacy.get(arg, arg) for arg in args]
            result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return result


def run_ffmpeg_command(command: List[str], timeout: int = 900) -> subprocess.CompletedProcess:
    """Run ffmpeg/ffprobe and log stderr on failure.

    When a caller activates ``fused_webp_thumbnail`` for this output path, the
    ffmpeg command is transparently augmented to emit the 360w WebP poster in
    the same render pass (with automatic retry of the original command if the
    augmented invocation fails).
    """
    global _ACTIVE_FFMPEG_COUNT
    is_ffmpeg = bool(command and Path(str(command[0])).name == "ffmpeg")
    active = 1
    if is_ffmpeg:
        with _ACTIVE_FFMPEG_LOCK:
            _ACTIVE_FFMPEG_COUNT += 1
            active = _ACTIVE_FFMPEG_COUNT

    try:
        thumb_spec = getattr(_FUSED_THUMBNAIL_LOCAL, "spec", None)
        if thumb_spec is not None and command and str(command[-1]) == thumb_spec["target"]:
            injected = inject_fused_thumbnail_args(
                command,
                Path(thumb_spec["target"]),
                thumb_spec["thumb"],
                width=thumb_spec["width"],
                quality=thumb_spec["quality"],
                frame_index=thumb_spec["frame_index"],
            )
            if injected is not None:
                fused_cmd = optimize_render_filtergraph(
                    inject_bounded_thread_args(injected, active_encodes=active)
                )
                fused_result = _execute(fused_cmd, timeout)
                if fused_result.returncode == 0:
                    return fused_result
                logger.warning(
                    "Fused thumbnail render failed (rc=%s); retrying clip render without fused thumbnail",
                    fused_result.returncode,
                )
                try:
                    Path(thumb_spec["thumb"]).unlink(missing_ok=True)
                except OSError:
                    pass

        run_cmd = (
            optimize_render_filtergraph(inject_bounded_thread_args(command, active_encodes=active))
            if is_ffmpeg
            else command
        )
        result = _execute(run_cmd, timeout)
        if result.returncode != 0:
            logger.error("Command failed: %s\n%s", " ".join(run_cmd), result.stderr[-4000:])
        return result
    finally:
        if is_ffmpeg:
            with _ACTIVE_FFMPEG_LOCK:
                _ACTIVE_FFMPEG_COUNT = max(0, _ACTIVE_FFMPEG_COUNT - 1)


_DEFAULT_RUN_FFMPEG_COMMAND = run_ffmpeg_command


def _probe_media_cached(video_path: Path, timeout: int = 60) -> Optional[dict]:
    """Single-call singleflight cached ffprobe JSON for local files (format + all streams).

    Bypassed whenever ``run_ffmpeg_command`` is monkeypatched by tests so unit tests
    stubbing individual ffprobe calls continue to work identically.
    """
    if run_ffmpeg_command is not _DEFAULT_RUN_FFMPEG_COMMAND:
        return None
    raw_path = str(video_path)
    if raw_path.startswith(("http://", "https://")):
        return None
    key = _probe_cache_key("full_probe", video_path)
    if key is None:
        return None
    while True:
        with _PROBE_CACHE_LOCK:
            if key in _PROBE_CACHE:
                _PROBE_CACHE.move_to_end(key)
                return _PROBE_CACHE[key]  # type: ignore[return-value]
            inflight = _PROBE_INFLIGHT.get(key)
            if inflight is None:
                inflight = threading.Event()
                _PROBE_INFLIGHT[key] = inflight
                break
        inflight.wait(timeout=timeout)
    try:
        result = run_ffmpeg_command(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                raw_path,
            ],
            timeout=timeout,
        )
        if result.returncode != 0:
            return None
        try:
            payload = json.loads(result.stdout or "{}")
        except ValueError:
            return None
        if not isinstance(payload, dict):
            return None
        _probe_cache_put(key, payload)
        return payload
    finally:
        with _PROBE_CACHE_LOCK:
            ev = _PROBE_INFLIGHT.pop(key, None)
            if ev is not None:
                ev.set()


def ffprobe_has_audio(video_path: Path) -> bool:
    cached_full = _probe_media_cached(video_path, timeout=60)
    if cached_full is not None:
        return any(
            isinstance(stream, dict) and stream.get("codec_type") == "audio"
            for stream in (cached_full.get("streams") or [])
        )
    key = _probe_cache_key("has_audio", video_path)
    cached = _probe_cache_get(key)
    if cached is not _CACHE_MISS:
        return bool(cached)
    result = run_ffmpeg_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        timeout=60,
    )
    has_audio = result.returncode == 0 and "audio" in result.stdout
    if result.returncode == 0:
        _probe_cache_put(key, has_audio)
    return has_audio


# ISO 639-1 → ISO 639-2 (B and T forms) for the languages container tags most
# often carry, so an explicit TRANSCRIPTION_LANGUAGE can pick the matching track.
_ISO_639_2_CODES = {
    "ar": {"ara"}, "bg": {"bul"}, "ca": {"cat"}, "cs": {"ces", "cze"},
    "da": {"dan"}, "de": {"deu", "ger"}, "el": {"ell", "gre"}, "en": {"eng"},
    "es": {"spa"}, "fa": {"fas", "per"}, "fi": {"fin"}, "fr": {"fra", "fre"},
    "he": {"heb"}, "hi": {"hin"}, "hr": {"hrv"}, "hu": {"hun"}, "id": {"ind"},
    "it": {"ita"}, "ja": {"jpn"}, "ko": {"kor"}, "ms": {"msa", "may"},
    "nl": {"nld", "dut"}, "no": {"nor", "nob", "nno"}, "pl": {"pol"},
    "pt": {"por"}, "ro": {"ron", "rum"}, "ru": {"rus"}, "sk": {"slk", "slo"},
    "sv": {"swe"}, "th": {"tha"}, "tr": {"tur"}, "uk": {"ukr"}, "ur": {"urd"},
    "vi": {"vie"}, "zh": {"zho", "chi"},
}
# Commentary, audio-description and dub tracks are never the primary dialogue.
_SECONDARY_AUDIO_DISPOSITIONS = ("comment", "visual_impaired", "hearing_impaired", "dub")


def _audio_language_matches(tag: str, preferred_language: str) -> bool:
    tag = tag.strip().lower()
    base = preferred_language.strip().lower().replace("-", "_").split("_", 1)[0]
    return tag == base or tag in _ISO_639_2_CODES.get(base, set())


def select_audio_stream_index(
    video_path: Path, preferred_language: Optional[str] = None
) -> Optional[int]:
    """Pick the dialogue audio track, as an index for ``0:a:N``, or None if silent.

    Transcription and every render of the source must read the same track;
    ffmpeg's implicit choice (most channels) and ``[0:a]`` (first track) can
    differ on multi-track uploads, desyncing captions from the audio.
    ``preferred_language`` defaults to the configured TRANSCRIPTION_LANGUAGE.
    """
    if preferred_language is None:
        preferred_language = get_config().transcription_language
    cached_full = _probe_media_cached(video_path, timeout=60)
    if cached_full is not None:
        streams = [
            stream
            for stream in (cached_full.get("streams") or [])
            if isinstance(stream, dict) and stream.get("codec_type") == "audio"
        ]
    else:
        key = _probe_cache_key("audio_stream", video_path, preferred_language)
        cached = _probe_cache_get(key)
        if cached is not _CACHE_MISS:
            return cached
        result = run_ffmpeg_command(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=index:stream_tags=language:stream_disposition",
                "-of",
                "json",
                str(video_path),
            ],
            timeout=60,
        )
        if result.returncode != 0:
            return None
        try:
            streams = json.loads(result.stdout or "{}").get("streams") or []
        except ValueError:
            return None
    if not streams:
        if cached_full is None:
            _probe_cache_put(key, None)
        return None

    def rank(item: Tuple[int, dict]) -> Tuple[int, int, int, int]:
        position, stream = item
        disposition = stream.get("disposition") or {}
        language = (stream.get("tags") or {}).get("language") or ""
        language_miss = int(
            bool(preferred_language)
            and not _audio_language_matches(language, preferred_language or "")
        )
        secondary = int(any(disposition.get(key) for key in _SECONDARY_AUDIO_DISPOSITIONS))
        not_primary = int(not (disposition.get("default") or disposition.get("original")))
        return language_miss, secondary, not_primary, position

    chosen = min(enumerate(streams), key=rank)[0]
    if cached_full is None:
        _probe_cache_put(key, chosen)
    return chosen


def audio_stream_map_args(audio_stream: Optional[int]) -> List[str]:
    """Explicit ``-map`` args for the first video track plus the chosen audio."""
    args = ["-map", "0:v:0"]
    if audio_stream is not None:
        args += ["-map", f"0:a:{audio_stream}"]
    return args


def stream_rotation_degrees(stream: dict) -> int:
    """Display rotation in degrees from a stream's rotate tag or display matrix.

    ``tags.rotate`` wins when it parses. Otherwise the first side-data
    ``rotation`` is used (ffprobe's display-matrix angle). ``0`` means the
    coded frame is already the displayed orientation.
    """
    tags = stream.get("tags") or {}
    raw = tags.get("rotate")
    if raw is not None:
        try:
            return int(round(float(raw)))
        except (TypeError, ValueError):
            pass
    for side in stream.get("side_data_list") or []:
        if not isinstance(side, dict) or "rotation" not in side:
            continue
        try:
            return int(round(float(side["rotation"])))
        except (TypeError, ValueError):
            continue
    return 0


def displayed_video_size(width: int, height: int, rotation: int) -> Tuple[int, int]:
    """Pixel size after a 90° or 270° display rotation.

    Matches ``VideoGeometry.display_width`` / ``display_height`` for square
    pixels. Sample aspect ratio is not applied: crop and scale filters address
    stored pixels, and anamorphic sources are squared only by normalization.
    """
    if abs(rotation) % 180 == 90:
        return height, width
    return width, height


def parse_ffprobe_video_size(payload: object) -> Tuple[int, int]:
    """Displayed size of the first video stream in an ffprobe JSON document.

    Extra streams and side-data entries are ignored. A display-matrix rotation
    of 90° or 270° swaps the coded width and height, because ffmpeg autorotates
    before user filters unless ``-noautorotate`` is set.
    """
    if not isinstance(payload, dict):
        raise ValueError("ffprobe size payload is not an object")
    streams = payload.get("streams")
    if not isinstance(streams, list):
        raise ValueError("ffprobe returned no video stream")
    stream = None
    for candidate in streams:
        if not isinstance(candidate, dict):
            continue
        codec_type = candidate.get("codec_type")
        if codec_type not in (None, "video"):
            continue
        if "width" not in candidate or "height" not in candidate:
            continue
        stream = candidate
        break
    if stream is None:
        raise ValueError("ffprobe returned no video stream")
    try:
        width = int(stream["width"])
        height = int(stream["height"])
    except (TypeError, ValueError) as exc:
        raise ValueError("ffprobe returned invalid video dimensions") from exc
    if width <= 0 or height <= 0:
        raise ValueError("ffprobe returned invalid video dimensions")
    return displayed_video_size(width, height, stream_rotation_degrees(stream))


def ffprobe_video_size(video_path: Path) -> Tuple[int, int]:
    """Displayed pixel size of the first video stream.

    The probe is JSON, not ``csv=s=x``. A stream with side data (a display
    matrix, HDR metadata, SEI) makes that csv writer emit a trailing separator,
    so ``1920x1080`` becomes ``1920x1080x`` and ``split("x", 1)`` leaves the
    height as ``1080x``.

    The returned size is the one ffmpeg filters see. Autorotate is on by
    default and this pipeline never passes ``-noautorotate``, so a phone file
    stored as 1920×1080 with rotation -90 is 1080×1920 inside crop, scale, and
    rawvideo analysis.
    """
    cached_full = _probe_media_cached(video_path, timeout=60)
    if cached_full is not None:
        try:
            return parse_ffprobe_video_size(cached_full)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"Unable to read video size for {video_path}: {exc}") from exc
    key = _probe_cache_key("video_size", video_path)
    cached = _probe_cache_get(key)
    if cached is not _CACHE_MISS:
        return cached
    result = run_ffmpeg_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,codec_type:stream_tags=rotate:stream_side_data=rotation",
            "-of",
            "json",
            str(video_path),
        ],
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Unable to read video size for {video_path}")
    try:
        payload = json.loads(result.stdout or "")
    except ValueError as exc:
        raise RuntimeError(
            f"Unable to read video size for {video_path}: probe output was not JSON"
        ) from exc
    try:
        size = parse_ffprobe_video_size(payload)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"Unable to read video size for {video_path}: {exc}") from exc
    _probe_cache_put(key, size)
    return size


def ffprobe_duration(video_path: Path, timeout: int = 60) -> float:
    video_path_obj = Path(video_path)
    key = _probe_cache_key("duration", video_path_obj)
    cached = _probe_cache_get(key)
    if cached is not _CACHE_MISS:
        return float(cached)
    if run_ffmpeg_command is _DEFAULT_RUN_FFMPEG_COMMAND and not str(video_path).startswith(("http://", "https://")):
        # Fast-path: check already-cached full probe first, then pure-Python MP4 mvhd (~0.05ms, 0 subprocesses).
        full_key = _probe_cache_key("full_probe", video_path_obj)
        cached_full = _probe_cache_get(full_key)
        if cached_full is not _CACHE_MISS and isinstance(cached_full, dict):
            raw = (cached_full.get("format") or {}).get("duration")
            if raw is not None:
                try:
                    duration = max(0.0, float(raw))
                    _probe_cache_put(key, duration)
                    return duration
                except (TypeError, ValueError):
                    pass
        mp4_dur = _mp4_mvhd_duration(video_path_obj)
        if mp4_dur is not None and mp4_dur > 0:
            _probe_cache_put(key, mp4_dur)
            return mp4_dur
    cached_full = _probe_media_cached(video_path_obj, timeout=timeout)
    if cached_full is not None:
        raw = (cached_full.get("format") or {}).get("duration")
        if raw is not None:
            try:
                duration = max(0.0, float(raw))
                _probe_cache_put(key, duration)
                return duration
            except (TypeError, ValueError):
                pass
    result = run_ffmpeg_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Unable to read duration for {video_path}")
    try:
        duration = max(0.0, float(result.stdout.strip()))
    except ValueError as exc:
        raise RuntimeError(f"Invalid duration for {video_path}") from exc
    _probe_cache_put(key, duration)
    return duration


def ffmpeg_escape_filter_value(value: str) -> str:
    """Escape a value for use as a filter option inside an ffmpeg filtergraph.

    ffmpeg unescapes filter arguments twice: once when splitting the
    filtergraph (special: backslash, quote, ``[ ] , ;``) and once when
    splitting a filter's ``key=value:...`` options (special: backslash,
    quote, colon). Escaping for both levels keeps Windows drive colons,
    backslashes, apostrophes and brackets in paths intact.
    """
    option_level = re.sub(r"([\\':])", r"\\\1", str(value))
    return re.sub(r"([\\'\[\],;])", r"\\\1", option_level)


def ffmpeg_escape_filter_path(path: Path) -> str:
    """Escape a filesystem path for use as an ffmpeg filter option value."""
    return ffmpeg_escape_filter_value(str(path))


# A source's chapters describe the whole video. Copied into a clip they keep the
# source's times, and MP4 stores them as a text track as long as the source.
NO_CHAPTERS = ("-map_chapters", "-1")


def build_final_video_encode_args(
    crf: int = FINAL_VIDEO_CRF,
    preset: str = FINAL_VIDEO_PRESET,
    fps: int | str = OUTPUT_FPS,
    level: str = "4.1",
) -> List[str]:
    """H.264 args for the quality-determining final pass (CFR, H.264 High).

    Level 4.1 covers 1080p30. Original-format output at 60 fps (or 59.94)
    needs 4.2 or x264 rejects the stream.
    """
    encoder = resolve_video_encoder()
    if encoder == "h264_nvenc":
        return [
            *NO_CHAPTERS,
            "-c:v", "h264_nvenc",
            "-preset", "p4",
            "-rc", "vbr",
            "-cq", str(crf),
            "-b:v", "0",
            "-pix_fmt", "yuv420p",
            "-profile:v", "high",
            "-level", level,
            "-r", str(fps),
            "-g", "120",
        ]
    if encoder in ("h264_vaapi", "h264_qsv"):
        return [
            *NO_CHAPTERS,
            "-c:v", encoder,
            "-global_quality", str(crf),
            "-pix_fmt", "yuv420p",
            "-profile:v", "high",
            "-level", level,
            "-r", str(fps),
            "-g", "120",
        ]
    return [
        *NO_CHAPTERS,
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        "-profile:v", "high",
        "-level", level,
        "-r", str(fps),
        "-x264-params", FINAL_X264_PARAMS,
        *encode_thread_args(),
    ]


def cap_video_short_side(video_path: Path, short_side: int) -> bool:
    """Downscale a rendered clip in place so its shorter side is at most
    ``short_side`` pixels. Returns whether the file changed.

    Rendering always happens at 1080 wide so captions and overlays keep their
    layout; plans with a lower output resolution get this final pass.
    """
    width, height = ffprobe_video_size(video_path)
    if min(width, height) <= short_side:
        return False
    scale = short_side / min(width, height)
    target_width = round_to_even(round(width * scale))
    target_height = round_to_even(round(height * scale))
    capped_path = video_path.with_name(f".{video_path.stem}.capped{video_path.suffix}")
    command = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(video_path),
        "-map", "0:v:0", "-map", "0:a?",
        "-vf", f"scale={target_width}:{target_height}:flags=bicubic,setsar=1",
        *build_final_video_encode_args(),
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(capped_path),
    ]
    result = run_ffmpeg_command(command)
    if result.returncode != 0 or not capped_path.exists():
        capped_path.unlink(missing_ok=True)
        raise RuntimeError(f"Unable to downscale {video_path}: {result.stderr[-500:]}")
    capped_path.replace(video_path)
    return True


def audio_edge_fades(duration: float, fade_seconds: float = CLIP_END_AUDIO_FADE_SECONDS) -> str:
    """``afade`` pair that brings audio of length ``duration`` up from silence at its very start and down to
    silence at its very end.

    A clip's cut points are chosen in the silence around its first and last word, so the fades only remove
    the click a hard cut can leave. Where speech runs on without a breath there is no silence, and the fades
    are what keeps the cut from sounding chopped. The opening fade is half as long as the closing one: a
    first consonant is shorter than a last one.
    """
    fade = max(0.0, min(fade_seconds, duration / 2))
    opening = max(0.0, min(CLIP_START_AUDIO_FADE_SECONDS, duration / 2))
    return f"afade=t=in:st=0:d={opening:.3f},afade=t=out:st={max(0.0, duration - fade):.3f}:d={fade:.3f}"


def build_audio_output_args(
    has_audio: bool,
    loudnorm: bool = True,
    edge_fade_duration: Optional[float] = None,
) -> List[str]:
    """Audio encode args (with optional edge fades + loudness normalisation) or `-an`."""
    if not has_audio:
        return ["-an"]
    args: List[str] = []
    af_parts: List[str] = []
    if edge_fade_duration is not None and edge_fade_duration > 0:
        af_parts.append(audio_edge_fades(edge_fade_duration))
    if loudnorm:
        af_parts.append(FINAL_AUDIO_FILTER)
    if af_parts:
        args += ["-af", ",".join(af_parts)]
    args += ["-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ar", "48000"]
    return args


def subtitles_filter_fragment(
    ass_path: Path, fonts_dir: Optional[Path] = None
) -> str:
    """ffmpeg filter fragment burning an ASS file (with fonts dir).

    The `ass` filter, never `subtitles`: ffmpeg pins `subtitles` to libass's
    simple shaper, which misplaces the vowel signs of Indic scripts and draws
    Arabic as empty boxes.
    """
    fragment = f"ass=filename={ffmpeg_escape_filter_path(ass_path)}"
    if fonts_dir:
        fragment += f":fontsdir={ffmpeg_escape_filter_path(fonts_dir)}"
    return fragment


def crossfade_fade_for_ranges(keep_ranges: List[Tuple[float, float]]) -> float:
    """Crossfade duration render_source_ranges will use, or 0.0 for hard concat.

    A single source of truth so caption timing (which compacts the same ranges)
    stays perfectly in sync with the crossfade-shortened video timeline.
    """
    ranges = normalize_source_ranges(keep_ranges)
    if len(ranges) < 2 or len(ranges) > 8:
        return 0.0
    # A hook teaser plays ranges out of source order; hard-cut out of the cold
    # open so persisted source maps (which assume concatenation) stay exact.
    if any(ranges[i + 1][0] < ranges[i][0] for i in range(len(ranges) - 1)):
        return 0.0
    durations = [end - start for start, end in ranges]
    if min(durations) < 0.45:
        return 0.0
    fade = min(CROSSFADE_MAX_SECONDS, min(durations) * 0.5)
    return fade if fade >= 0.06 else 0.0


def output_offsets_for_ranges(keep_ranges: List[Tuple[float, float]]) -> List[float]:
    """Where each kept range starts on the rendered clip timeline.

    Each crossfade overlaps the two neighbouring ranges, so every junction
    pulls the following ranges ``fade`` seconds earlier. Captions, headline
    timing and stored durations all read the timeline through this mapping.
    """
    ranges = normalize_source_ranges(keep_ranges)
    fade = crossfade_fade_for_ranges(ranges)
    offsets: List[float] = []
    cursor = 0.0
    for index, (start, end) in enumerate(ranges):
        if index > 0:
            cursor -= fade
        offsets.append(cursor)
        cursor += end - start
    return offsets


def rendered_ranges_duration(keep_ranges: List[Tuple[float, float]]) -> float:
    """Length of the clip render_source_ranges_ffmpeg produces for these ranges."""
    ranges = normalize_source_ranges(keep_ranges)
    if not ranges:
        return 0.0
    offsets = output_offsets_for_ranges(ranges)
    return max(0.0, offsets[-1] + ranges[-1][1] - ranges[-1][0])


def rendered_clip_duration(
    clip_path: Path,
    keep_ranges: List[Tuple[float, float]],
    output_offsets: Optional[List[float]] = None,
) -> float:
    """Playback length of a finished clip, probed from the file when possible.

    Teasers, crossfades, frame rounding and resolution caps all change the
    final length, so the file is the authority; the range mapping (with the
    clip's explicit ``output_offsets`` when it has them) is only the fallback
    when the file cannot be probed.
    """
    try:
        clip_path = Path(clip_path)
        probed = ffprobe_duration(clip_path) if clip_path.exists() else 0.0
    except Exception:
        probed = 0.0
    if probed > 0:
        return probed
    ranges = normalize_source_ranges(keep_ranges)
    if output_offsets is not None and ranges and len(output_offsets) == len(ranges):
        return max(0.0, float(output_offsets[-1]) + ranges[-1][1] - ranges[-1][0])
    return rendered_ranges_duration(keep_ranges)


def junction_fades_for_offsets(
    keep_ranges: List[Tuple[float, float]], output_offsets: List[float]
) -> List[float]:
    """Crossfade length at every junction implied by explicit output offsets (0 = hard cut)."""
    ranges = normalize_source_ranges(keep_ranges)
    return [
        max(0.0, output_offsets[i - 1] + ranges[i - 1][1] - ranges[i - 1][0] - output_offsets[i])
        for i in range(1, len(ranges))
    ]


# A clip whose ranges are spread thinly over a long stretch of source (a
# trailer's beats, a recap's points) is decoded range by range; decoding the
# whole window would read minutes of video to keep seconds of it.
SPARSE_MIN_SPAN_SECONDS = 120.0
SPARSE_SPAN_TO_KEPT_RATIO = 3.0
SPARSE_MAX_INPUTS = 24
SPARSE_INPUT_PADDING_SECONDS = 0.5
# Ranges this close in the source (a point's cleanup pieces, neighbouring
# beats) share one input: decoding the short gap is cheaper than another input.
SPARSE_SHARED_INPUT_GAP_SECONDS = 15.0


def _sparse(keep_ranges: List[Tuple[float, float]]) -> bool:
    if len(keep_ranges) < 2:
        return False
    span = max(end for _, end in keep_ranges) - min(start for start, _ in keep_ranges)
    kept = sum(end - start for start, end in keep_ranges)
    return span > SPARSE_MIN_SPAN_SECONDS and span > SPARSE_SPAN_TO_KEPT_RATIO * kept


def _plays_in_source_order(keep_ranges: List[Tuple[float, float]]) -> bool:
    """True when every range starts at or after the end of the one played before it."""
    return all(
        keep_ranges[index + 1][0] >= keep_ranges[index][1] - 1e-6
        for index in range(len(keep_ranges) - 1)
    )


def _sparse_windows(keep_ranges: List[Tuple[float, float]]) -> Tuple[List[Tuple[float, float]], List[int]]:
    """Padded (origin, length) source windows, and the window each range is read from.

    Ranges whose padded windows lie within ``SPARSE_SHARED_INPUT_GAP_SECONDS``
    of each other share a window only when they also play in that window's
    source order. ffmpeg decodes an input front to back, so a range read from
    a shared window before an earlier-playing one would sit in the filtergraph
    as raw frames until the earlier one drained (gigabytes at 1080p).
    """
    order = sorted(range(len(keep_ranges)), key=lambda index: keep_ranges[index][0])
    # [origin, stop, last range played from the window]
    spans: List[List[float]] = []
    owners = [0] * len(keep_ranges)
    for index in order:
        start, end = keep_ranges[index]
        origin = max(0.0, start - SPARSE_INPUT_PADDING_SECONDS)
        stop = end + SPARSE_INPUT_PADDING_SECONDS
        if spans:
            last = int(spans[-1][2])
            shares = (
                origin <= spans[-1][1] + SPARSE_SHARED_INPUT_GAP_SECONDS
                and index > last
                and start >= keep_ranges[last][1] - 1e-6
            )
        else:
            shares = False
        if shares:
            spans[-1][1] = max(spans[-1][1], stop)
            spans[-1][2] = index
        else:
            spans.append([origin, stop, index])
        owners[index] = len(spans) - 1
    return [(origin, stop - origin) for origin, stop, _ in spans], owners


@contextmanager
def _range_inputs(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    audio_stream: Optional[int],
    scratch_dir: Path,
) -> Iterator[Tuple[List[str], List[Tuple[int, float]], Optional[int]]]:
    """Input arguments, then (input index, trim origin) per range, then the audio stream to read.

    Dense ranges played in source order share one seeked input window. Sparse
    ranges, and ranges that jump back in the source (a trailer's cold open, a
    hook teaser), are grouped into padded windows of nearby ranges, one input
    each, so ffmpeg reads every window only when the stitch reaches it; past
    ``SPARSE_MAX_INPUTS`` windows every window is first cut to its own small
    file in ``scratch_dir`` so the stitch never opens the long source dozens
    of times.
    """
    if not _sparse(keep_ranges) and _plays_in_source_order(keep_ranges):
        seek_args, origin = _input_window_for_ranges(keep_ranges)
        yield [*seek_args, "-i", str(video_path)], [(0, origin)] * len(keep_ranges), audio_stream
        return

    windows, owners = _sparse_windows(keep_ranges)
    sources = [(owner, windows[owner][0]) for owner in owners]
    if len(windows) <= SPARSE_MAX_INPUTS:
        args: List[str] = []
        for origin, length in windows:
            args += ["-ss", f"{origin:.3f}", "-t", f"{length:.3f}", "-i", str(video_path)]
        yield args, sources, audio_stream
        return

    with tempfile.TemporaryDirectory(prefix="ranges_", dir=scratch_dir) as work_dir:
        def _cut_window(item: Tuple[int, Tuple[float, float]]) -> Path:
            index, (origin, length) = item
            piece = Path(work_dir) / f"r{index}.mp4"
            command = [
                "ffmpeg", "-y", "-ss", f"{origin:.3f}", "-i", str(video_path),
                *audio_stream_map_args(audio_stream),
                "-t", f"{length:.3f}",
                *build_intermediate_video_encode_args(),
            ]
            if audio_stream is not None:
                command += ["-c:a", "aac", "-b:a", "192k"]
            command.append(str(piece))
            if run_ffmpeg_command(command).returncode != 0:
                raise RuntimeError(f"Could not cut window {index + 1} of a sparse clip")
            return piece

        indexed_windows = list(enumerate(windows))
        workers = min(4, max(1, os.cpu_count() or 2), len(indexed_windows))
        if workers > 1 and run_ffmpeg_command is _DEFAULT_RUN_FFMPEG_COMMAND:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                pieces = list(pool.map(_cut_window, indexed_windows))
        else:
            pieces = [_cut_window(item) for item in indexed_windows]
        args = []
        for piece in pieces:
            args += ["-i", str(piece)]
        # Each piece holds only the chosen audio track.
        yield args, sources, 0 if audio_stream is not None else None


def _crossfade_video_frames(
    durations: List[float], fades: List[float], fps: float = OUTPUT_FPS
) -> Tuple[List[float], List[int], List[int]]:
    """Whole-frame layout of a crossfaded clip: (lead seconds, frames, overlaps).

    xfade counts frames and ends its first input exactly where the frames run
    out. Offsets worked out from range lengths in seconds can land past the
    last frame (5.11 s holds 153 frames at 30 fps, but 14.55 s rounds to frame
    437), and then xfade passes the second input through with its timestamps
    restarted at zero. Those frames sit behind the encoder's clock and are
    dropped: the picture freezes while the audio plays on.

    So every range gets an exact frame count and every overlap is taken from
    those counts. Edges round to the nearest output frame on the clip's own
    timeline, which leaves video at most half a frame from the audio at any
    point instead of adding up an error per range. ``lead`` is how far that
    rounding moved a range's first frame from its planned time, so the range
    can start reading the source by the same amount.
    """
    leads: List[float] = []
    counts: List[int] = []
    overlaps: List[int] = []
    position = 0.0
    previous_end = 0
    for index, duration in enumerate(durations):
        if index > 0:
            position += durations[index - 1] - fades[index - 1]
        first = round(position * fps)
        end = round((position + duration) * fps)
        leads.append(first / fps - position)
        counts.append(max(1, end - first))
        if index > 0:
            overlaps.append(max(0, previous_end - first) if fades[index - 1] > 1e-6 else 0)
        previous_end = end
    return leads, counts, overlaps


def can_fuse_multi_range(keep_ranges: List[Tuple[float, float]]) -> bool:
    """True when multi-range stitching can be fused directly into Pass 2."""
    ranges = normalize_source_ranges(keep_ranges)
    return (
        2 <= len(ranges) <= 8
        and not _sparse(ranges)
        and _plays_in_source_order(ranges)
    )


def build_ranges_stitch_preamble(
    keep_ranges: List[Tuple[float, float]],
    sources: List[Tuple[int, float]],
    audio_stream: Optional[int],
    *,
    output_offsets: Optional[List[float]] = None,
    transition: str = "fade",
    pre_video_filter: Optional[str] = None,
    share_pre_filter: bool = False,
    fps: int | str = OUTPUT_FPS,
) -> Tuple[List[str], str, Optional[str]]:
    """Build filtergraph parts that trim + stitch kept ranges into (parts, video_label, audio_label).

    Uses crossfade (``xfade`` + ``acrossfade``) when any junction fades, or hard
    ``concat`` otherwise, and applies ``audio_edge_fades`` to the stitched audio.
    When ``share_pre_filter`` is True (used by fused single-pass rendering),
    shares one ``pre_video_filter`` + ``fps`` + ``tpad`` + ``split`` per unique
    input index so multi-range clips run the crop/fps/tpad preamble once instead
    of once per range.
    """
    keep_ranges = normalize_source_ranges(keep_ranges)
    n = len(keep_ranges)
    has_audio = audio_stream is not None
    durations = [end - start for start, end in keep_ranges]
    if output_offsets is not None:
        fades = junction_fades_for_offsets(keep_ranges, output_offsets)
    else:
        fade = crossfade_fade_for_ranges(keep_ranges)
        fades = [fade] * (n - 1)
    parts: List[str] = []
    pre_prefix = f"{pre_video_filter}," if pre_video_filter else ""

    if any(fades):
        rate = float(Fraction(fps))
        leads, frame_counts, overlaps = _crossfade_video_frames(durations, fades, rate)
        if share_pre_filter:
            source_uses: Dict[int, List[int]] = {}
            for idx, (src_idx, _origin) in enumerate(sources):
                source_uses.setdefault(src_idx, []).append(idx)
            src_v_in: Dict[int, str] = {}
            for src_idx, indices in source_uses.items():
                if len(indices) == 1:
                    idx = indices[0]
                    src_v_in[idx] = f"[st_pre_{src_idx}]"
                    parts.append(
                        f"[{src_idx}:v]{pre_prefix}fps={fps}:start_time=0,tpad=stop=-1:stop_mode=clone[st_pre_{src_idx}]"
                    )
                else:
                    labels = "".join(f"[st_sp_{i}]" for i in indices)
                    parts.append(
                        f"[{src_idx}:v]{pre_prefix}fps={fps}:start_time=0,tpad=stop=-1:stop_mode=clone,"
                        f"split={len(indices)}{labels}"
                    )
                    for i in indices:
                        src_v_in[i] = f"[st_sp_{i}]"
            for idx, ((start, end), (source, origin)) in enumerate(zip(keep_ranges, sources)):
                rel_start, rel_end = start - origin, end - origin
                first_frame = max(0, round((rel_start + leads[idx]) * rate))
                parts.append(
                    f"{src_v_in[idx]}trim=start_frame={first_frame}:end_frame={first_frame + frame_counts[idx]},"
                    f"setpts=PTS-STARTPTS,fps={fps},format=yuv420p,setsar=1[st_v{idx}]"
                )
                if has_audio:
                    parts.append(
                        f"[{source}:a:{audio_stream}]atrim=start={rel_start:.3f}:end={rel_end:.3f},asetpts=PTS-STARTPTS[st_a{idx}]"
                    )
        else:
            for idx, ((start, end), (source, origin)) in enumerate(zip(keep_ranges, sources)):
                rel_start, rel_end = start - origin, end - origin
                first_frame = max(0, round((rel_start + leads[idx]) * rate))
                parts.append(
                    f"[{source}:v]{pre_prefix}fps={fps}:start_time=0,tpad=stop=-1:stop_mode=clone,"
                    f"trim=start_frame={first_frame}:end_frame={first_frame + frame_counts[idx]},"
                    f"setpts=PTS-STARTPTS,fps={fps},format=yuv420p,setsar=1[st_v{idx}]"
                )
                if has_audio:
                    parts.append(
                        f"[{source}:a:{audio_stream}]atrim=start={rel_start:.3f}:end={rel_end:.3f},asetpts=PTS-STARTPTS[st_a{idx}]"
                    )

        cur_v = "[st_v0]"
        played_frames = frame_counts[0]
        for i in range(1, n):
            overlap = overlaps[i - 1]
            out = f"[st_vx{i}]"
            parts.append(
                f"{cur_v}[st_v{i}]concat=n=2:v=1:a=0,settb=1/({fps}){out}"
                if overlap == 0
                else (
                    f"{cur_v}[st_v{i}]xfade=transition={transition}:duration={overlap / rate:.6f}"
                    f":offset={(played_frames - overlap) / rate:.6f}{out}"
                )
            )
            played_frames += frame_counts[i] - overlap
            cur_v = out

        cur_a: Optional[str] = None
        if has_audio:
            cur_a = "[st_a0]"
            for i in range(1, n):
                out = f"[st_ax{i}]"
                fade_i = fades[i - 1]
                parts.append(
                    f"{cur_a}[st_a{i}]concat=n=2:v=0:a=1{out}"
                    if fade_i <= 1e-6
                    else f"{cur_a}[st_a{i}]acrossfade=d={fade_i:.6f}{out}"
                )
                cur_a = out
            played = sum(durations) - sum(f for f in fades if f > 1e-6)
            parts.append(f"{cur_a}{audio_edge_fades(played)}[st_afinal]")
            cur_a = "[st_afinal]"
        return parts, cur_v, cur_a

    # Hard concat path
    concat_inputs: List[str] = []
    for idx, ((start, end), (source, origin)) in enumerate(zip(keep_ranges, sources)):
        rel_start, rel_end = start - origin, end - origin
        parts.append(
            f"[{source}:v]{pre_prefix}trim=start={rel_start:.3f}:end={rel_end:.3f},setpts=PTS-STARTPTS[st_v{idx}]"
        )
        if has_audio:
            parts.append(
                f"[{source}:a:{audio_stream}]atrim=start={rel_start:.3f}:end={rel_end:.3f},asetpts=PTS-STARTPTS[st_a{idx}]"
            )
            concat_inputs.append(f"[st_v{idx}][st_a{idx}]")
        else:
            concat_inputs.append(f"[st_v{idx}]")
    if has_audio:
        parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[st_vout][st_ajoin]")
        total = sum(durations)
        parts.append(f"[st_ajoin]{audio_edge_fades(total)}[st_afinal]")
        return parts, "[st_vout]", "[st_afinal]"
    parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=0[st_vout]")
    return parts, "[st_vout]", None


def build_analysis_range_args(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    vf_filter: str,
    output_offsets: Optional[List[float]] = None,
    *,
    decoder_threads: int = 2,
) -> Tuple[List[str], List[str]]:
    """Build lightweight ffmpeg input + filter args to analyze multi-range clips without Pass 1.

    Concatenates the source-ordered trimmed ranges first and applies ``vf_filter``
    (e.g. ``fps=...`` + ``scale=...``) *after* ``concat`` so sampled frame timestamps
    match the continuous rendered clip clock without per-range rounding drift.
    """
    ranges = normalize_source_ranges(keep_ranges)
    seek_args, origin = _input_window_for_ranges(ranges)
    n = len(ranges)
    if output_offsets is not None and len(output_offsets) == n:
        fades = junction_fades_for_offsets(ranges, output_offsets)
    else:
        fade = crossfade_fade_for_ranges(ranges)
        fades = [fade] * (n - 1)
    split_labels = "".join(f"[as{i}]" for i in range(n))
    parts = [f"[0:v]split={n}{split_labels}"]
    for idx, (start, end) in enumerate(ranges):
        rel_s = max(0.0, start - origin)
        if idx > 0 and fades[idx - 1] > 0:
            rel_s = max(0.0, rel_s + fades[idx - 1])
        rel_e = max(rel_s + 0.05, end - origin)
        parts.append(
            f"[as{idx}]trim=start={rel_s:.3f}:end={rel_e:.3f},setpts=PTS-STARTPTS[av{idx}]"
        )
    concat_in = "".join(f"[av{i}]" for i in range(n))
    if vf_filter:
        parts.append(f"{concat_in}concat=n={n}:v=1:a=0[aconcat]")
        parts.append(f"[aconcat]{vf_filter}[aout]")
    else:
        parts.append(f"{concat_in}concat=n={n}:v=1:a=0[aout]")
    return (
        ["-threads", str(max(1, int(decoder_threads))), *seek_args, "-i", str(video_path)],
        ["-filter_complex", ";".join(parts), "-map", "[aout]"],
    )


def render_ranges_crossfade_ffmpeg(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    output_path: Path,
    audio_stream: Optional[int],
    transition: str = "fade",
    output_offsets: Optional[List[float]] = None,
    ephemeral: bool = False,
    seekable: bool = False,
    fills: Sequence[Any] = (),
) -> bool:
    """Stitch kept ranges together with short crossfades instead of hard cuts.

    Turns the abrupt jump cuts left by pause/filler removal into quick, smooth
    dissolves (video xfade + audio acrossfade), which read as intentional,
    polished transitions.

    Each range is read off a constant-rate copy of its input, not trimmed from
    the source's own frames, so its frame count does not depend on the source's
    frame rate: a low-rate or variable-rate source would otherwise hand xfade
    ranges that end up to a whole source frame early, or hold no frame at all.
    """
    keep_ranges = normalize_source_ranges(keep_ranges)
    n = len(keep_ranges)
    if n < 2:
        return False
    durations = [end - start for start, end in keep_ranges]
    fade = crossfade_fade_for_ranges(keep_ranges)
    if output_offsets is not None:
        fades = junction_fades_for_offsets(keep_ranges, output_offsets)
    else:
        fades = [fade] * (n - 1)
    if not any(fades):
        return False
    with _range_inputs(video_path, keep_ranges, audio_stream, Path(output_path).parent) as (
        input_args, sources, audio_stream,
    ):
        has_audio = audio_stream is not None
        leads, frame_counts, overlaps = _crossfade_video_frames(durations, fades)

        parts: List[str] = []
        for idx, ((start, end), (source, origin)) in enumerate(zip(keep_ranges, sources)):
            rel_start, rel_end = start - origin, end - origin
            first_frame = max(0, round((rel_start + leads[idx]) * OUTPUT_FPS))
            # tpad holds the last frame when the source runs out before the range
            # does. setpts clears the link's frame rate and xfade needs one, hence
            # the second fps; the frames are already on its grid, so it changes none.
            parts.append(
                f"[{source}:v]fps={OUTPUT_FPS}:start_time=0,tpad=stop=-1:stop_mode=clone,"
                f"trim=start_frame={first_frame}:end_frame={first_frame + frame_counts[idx]},"
                f"setpts=PTS-STARTPTS,fps={OUTPUT_FPS},format=yuv420p,setsar=1[v{idx}]"
            )
            if has_audio:
                parts.append(
                    f"[{source}:a:{audio_stream}]atrim=start={rel_start:.3f}:end={rel_end:.3f},asetpts=PTS-STARTPTS[a{idx}]"
                )

        cur_v = "[v0]"
        played_frames = frame_counts[0]
        for i in range(1, n):
            overlap = overlaps[i-1]
            out = f"[vx{i}]"
            # concat outputs a microsecond timebase and xfade refuses inputs
            # whose timebases differ, so a hard cut is put back on the frame
            # timebase before a later junction dissolves out of it.
            parts.append(f"{cur_v}[v{i}]concat=n=2:v=1:a=0,settb=1/{OUTPUT_FPS}{out}" if overlap == 0 else
                f"{cur_v}[v{i}]xfade=transition={transition}:duration={overlap / OUTPUT_FPS:.6f}"
                f":offset={(played_frames - overlap) / OUTPUT_FPS:.6f}{out}")
            played_frames += frame_counts[i] - overlap
            cur_v = out

        input_args, cur_v = _with_fills(fills, video_path, input_args, parts, cur_v)
        map_args = ["-map", cur_v]
        if has_audio:
            cur_a = "[a0]"
            for i in range(1, n):
                out = f"[ax{i}]"
                fade = fades[i-1]
                parts.append(f"{cur_a}[a{i}]concat=n=2:v=0:a=1{out}" if fade <= 1e-6 else f"{cur_a}[a{i}]acrossfade=d={fade:.6f}{out}")
                cur_a = out
            played = sum(durations) - sum(fade for fade in fades if fade > 1e-6)
            parts.append(f"{cur_a}{audio_edge_fades(played)}[afinal]")
            map_args += ["-map", "[afinal]"]

        command = [
            "ffmpeg", "-y", *input_args,
            "-filter_complex", ";".join(parts),
            *map_args,
            *NO_CHAPTERS,
            *build_intermediate_video_encode_args(),
            *(["-g", str(OUTPUT_FPS)] if seekable else []),
        ]
        if has_audio:
            command += ["-c:a", "aac", "-b:a", "192k"]
        if not ephemeral:
            command += ["-movflags", "+faststart"]
        command.append(str(output_path))
        return run_ffmpeg_command(command, timeout=1800).returncode == 0


def _input_window_for_ranges(
    keep_ranges: List[Tuple[float, float]],
) -> Tuple[List[str], float]:
    """Seek to the first kept moment and stop just after the last one.

    Multi-range trims used to open the source at t=0, so a 40s clip taken from
    minute 30 decoded the whole prefix. Timestamps after `-ss` (before `-i`)
    start at 0, so callers subtract the returned origin from every trim.
    """
    origin = min(start for start, _ in keep_ranges)
    end = max(end for _, end in keep_ranges)
    # A few dozen milliseconds at the head is not worth a seek. Shifting trims
    # without seeking would start each piece early, so leave those timestamps
    # absolute.
    if origin <= 0.05:
        origin = 0.0
    args: List[str] = []
    if origin > 0:
        args.extend(["-ss", f"{origin:.3f}"])
    args.extend(["-t", f"{max(0.2, end - origin + 1.0):.3f}"])
    return args, origin


def _with_fills(
    fills: Sequence[Any], video_path: Path, input_args: List[str], graph: List[str], shown: str,
) -> Tuple[List[str], str]:
    """``cut_picture``'s fills over ``shown``: their filters are added to ``graph``, their inputs behind ``input_args``."""
    if not fills:
        return input_args, shown
    from .cut_picture import laid_over

    more, filters, shown = laid_over(fills, video_path, input_args.count("-i"), shown)
    graph += filters
    return [*input_args, *more], shown


def _work_cut_rate(video_path: Path) -> Optional[str]:
    """The filter that sets the rate of the cut a dynamic-edits render works from. Everything drawn on it is at
    ``OUTPUT_FPS``, so a 60 fps cut is encoded, and decoded by every reader, for frames no clip shows. Crossfaded cuts
    are at this rate already. A filter, not the output option ``-r``: with that, pictures were up to three source
    frames off their time."""
    from .source_limits import FPS_EPSILON, parse_frame_rate

    try:
        streams = (_probe_media_cached(video_path) or {}).get("streams") or []
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return None
    video = next((item for item in streams if item.get("codec_type") == "video"), {})
    fps = parse_frame_rate(video.get("avg_frame_rate")) or parse_frame_rate(video.get("r_frame_rate"))
    return f"fps={OUTPUT_FPS}:start_time=0" if fps is not None and fps > OUTPUT_FPS + FPS_EPSILON else None


def _work_cut_threads(video_path: Path) -> int:
    """Decoder budget for a plain Fleece work cut, which has no filter graph to trigger the usual limit."""
    raw = os.getenv("FFMPEG_FILTER_THREADS", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    # Audio stream selection has already cached the source probe. A single decoder
    # can stall the encoder on high-resolution footage, before planning can start.
    try:
        width, height = ffprobe_video_size(video_path)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return 2
    return 2 if width * height > 1920 * 1080 else 1


def render_source_ranges_ffmpeg(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    output_path: Path,
    output_offsets: Optional[List[float]] = None,
    ephemeral: bool = False,
    seekable: bool = False,
    fills: Sequence[Any] = (),
) -> bool:
    """Render source ranges into one intermediate clip using ffmpeg only.

    ``output_offsets`` (one per range) set where each range starts on the
    clip timeline: a range starting before the previous one ends crossfades
    into it, anything else is a hard cut. Ranges may play out of source order.
    ``seekable``: many single frames of it will be read, so a key frame every
    second instead of every eight.
    ``fills`` (``cut_picture.Fill``) are shown over the cut picture.
    """
    keep_ranges = normalize_source_ranges(keep_ranges)
    if not keep_ranges:
        return False
    if output_offsets is not None and len(output_offsets) != len(keep_ranges):
        logger.error(
            "Got %d output offsets for %d kept ranges", len(output_offsets), len(keep_ranges)
        )
        return False

    audio_stream = select_audio_stream_index(video_path)
    rate = _work_cut_rate(video_path) if seekable else None

    if len(keep_ranges) == 1:
        start, end = keep_ranges[0]
        graph: List[str] = []
        input_args, shown = _with_fills(fills, video_path, ["-ss", f"{start:.3f}", "-i", str(video_path)], graph, "[0:v:0]")
        map_args = audio_stream_map_args(audio_stream)
        if graph:
            if rate:
                graph.append(f"{shown}{rate}[paced]")
                shown = "[paced]"
            map_args = ["-filter_complex", ";".join(graph), "-map", shown, *map_args[2:]]
        elif ephemeral and seekable and fx_env.fleece_job():
            threads = _work_cut_threads(video_path)
            if threads:
                input_args = ["-threads", str(threads), "-filter_threads", str(threads), *input_args]
        if rate and not graph:
            # Not "-vf": inject_bounded_thread_args would take this for a filtered encode and raise the limits above.
            map_args = [*map_args, "-filter:v", rate]
        command = [
            "ffmpeg",
            "-y",
            *input_args,
            *map_args,
            *NO_CHAPTERS,
            "-t",
            f"{end - start:.3f}",
            *build_intermediate_video_encode_args(),
            *(["-g", str(OUTPUT_FPS)] if seekable else []),
            *(["-af", audio_edge_fades(end - start)] if audio_stream is not None else []),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            *([] if ephemeral else ["-movflags", "+faststart"]),
            str(output_path),
        ]
        return run_ffmpeg_command(command).returncode == 0

    # Smooth a handful of substantial internal cuts with crossfades; fall back to
    # a hard concat for many tiny fragments (heavy filler edits) or on failure.
    # Explicit offsets whose junctions are all hard cuts go straight to concat.
    if output_offsets is not None:
        wants_crossfade = any(junction_fades_for_offsets(keep_ranges, output_offsets))
    else:
        wants_crossfade = crossfade_fade_for_ranges(keep_ranges) > 0
    if wants_crossfade:
        if render_ranges_crossfade_ffmpeg(
            video_path,
            keep_ranges,
            output_path,
            audio_stream,
            output_offsets=output_offsets,
            ephemeral=ephemeral,
            seekable=seekable,
            fills=fills,
        ):
            return True
        if output_offsets is not None:
            # Captions, B-roll, the source map and a plan's moment times are
            # all placed on these offsets; a hard concat would play every later
            # range late, so the render fails instead.
            logger.error("Crossfade stitch failed for a clip with explicit output offsets")
            return False
        logger.info("Crossfade stitch failed; falling back to hard concat")

    with _range_inputs(video_path, keep_ranges, audio_stream, Path(output_path).parent) as (
        input_args, sources, concat_audio,
    ):
        has_audio = concat_audio is not None
        filter_parts: List[str] = []
        concat_inputs: List[str] = []
        for idx, ((start, end), (source, origin)) in enumerate(zip(keep_ranges, sources)):
            rel_start, rel_end = start - origin, end - origin
            filter_parts.append(
                f"[{source}:v]trim=start={rel_start:.3f}:end={rel_end:.3f},setpts=PTS-STARTPTS[v{idx}]"
            )
            concat_inputs.append(f"[v{idx}]")
            if has_audio:
                filter_parts.append(
                    f"[{source}:a:{concat_audio}]atrim=start={rel_start:.3f}:end={rel_end:.3f},asetpts=PTS-STARTPTS[a{idx}]"
                )
                concat_inputs.append(f"[a{idx}]")

        if has_audio:
            filter_parts.append(
                f"{''.join(concat_inputs)}concat=n={len(keep_ranges)}:v=1:a=1[v][joined]"
            )
            total = sum(end - start for start, end in keep_ranges)
            filter_parts.append(f"[joined]{audio_edge_fades(total)}[a]")
        else:
            filter_parts.append(
                f"{''.join(concat_inputs)}concat=n={len(keep_ranges)}:v=1:a=0[v]"
            )
        input_args, shown = _with_fills(fills, video_path, input_args, filter_parts, "[v]")
        if rate:
            filter_parts.append(f"{shown}{rate}[paced]")
            shown = "[paced]"
        map_args = ["-map", shown, *(["-map", "[a]"] if has_audio else [])]

        command = [
            "ffmpeg",
            "-y",
            *input_args,
            "-filter_complex",
            ";".join(filter_parts),
            *map_args,
            *NO_CHAPTERS,
            *build_intermediate_video_encode_args(),
            *(["-g", str(OUTPUT_FPS)] if seekable else []),
        ]
        if has_audio:
            command.extend(["-c:a", "aac", "-b:a", "192k"])
        if not ephemeral:
            command.extend(["-movflags", "+faststart"])
        command.append(str(output_path))
        return run_ffmpeg_command(command, timeout=1800).returncode == 0


def burn_ass_subtitles_ffmpeg(
    input_path: Path,
    ass_path: Path,
    output_path: Path,
    fonts_dir: Optional[Path] = None,
) -> bool:
    video_filter = f"{subtitles_filter_fragment(ass_path, fonts_dir)},setsar=1"

    command = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-vf",
        video_filter,
        "-c:v",
        "libx264",
        "-preset",
        FINAL_VIDEO_PRESET,
        "-crf",
        str(FINAL_VIDEO_CRF),
        "-pix_fmt",
        "yuv420p",
        *encode_thread_args(),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    return run_ffmpeg_command(command).returncode == 0


def render_layout_spans(
    spans: List[Tuple[float, float, bool]],
    crop_chain: str,
    alternate_chain: Callable[[str], str],
) -> Optional[str]:
    """Render just the active layout for simple, contiguous shot plans.

    Each span selects the default crop or an alternate layout. Bound graph
    size for cut-heavy clips and avoid retiming very short pieces in concat.
    The caller keeps its overlay graph for plans that need it.
    """
    if not 1 <= len(spans) <= 8:
        return None
    cursor = 0.0
    for start, end, _ in spans:
        if start != cursor or end - start < 0.5:
            return None
        cursor = end
    if len(spans) == 1:
        chain = alternate_chain("alt") if spans[0][2] else crop_chain
        return f"[0:v]{chain}[vout]"

    count = len(spans)
    parts = [f"[0:v]split={count}" + "".join(f"[s{i}]" for i in range(count))]
    for i, (start, end, alternate) in enumerate(spans):
        # Keep the source clock for tracked crops. Reset it only at concat.
        # Leave the final shot open through EOF despite duration rounding.
        bounds = []
        if i:
            bounds.append(f"start={start:.6f}")
        if i < count - 1:
            bounds.append(f"end={end:.6f}")
        chain = alternate_chain(f"alt{i}") if alternate else crop_chain
        parts.append(
            f"[s{i}]trim={':'.join(bounds)},{chain},format=yuv420p,setpts=PTS-STARTPTS[v{i}]"
        )
    inputs = "".join(f"[v{i}]" for i in range(count))
    parts.append(f"{inputs}concat=n={count}:v=1:a=0[vout]")
    return ";".join(parts)

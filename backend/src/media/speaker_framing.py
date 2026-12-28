"""Active-speaker framing for multi-person shots, driven by diarization.

On a single-camera wide shot of a podcast or interview, the default vertical
crop can only show one person at a time. This module uses the transcript's
speaker labels to decide *who* is talking, matches each diarized speaker to a
face position on screen by correlating mouth-region motion with their speech,
and hard-cuts to the active speaker on each turn. Sustained crosstalk switches
to two face-centred panels that fill the vertical frame.

Scope, deliberately conservative so a wrong guess never ships:
- Only shots where two or more faces are visible together (wide shots) get
  speaker cuts. Single-face shots of a multi-camera edit keep a per-shot face
  crop.
- Clips with content shots (no faces: slides, tweets, screen recordings) are
  left to the scene-aware compositor in ``reframing``; the caller only asks
  for speaker framing when its layout plan is all faces.
- When the speaker-to-face mapping is ambiguous, solo sections fall back to
  dominant-face tracking. Showing both of two stable faces during overlap
  does not need an identity mapping.
"""

from itertools import permutations
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import subprocess

import cv2
import numpy as np

from .common import FACE_PRESENCE_MIN_AREA, UPSCALE_SHARPEN_FILTER, VERTICAL_SCALE_CHAIN, logger
from .ffmpeg import clamp_even, render_layout_spans, round_to_even
from .timeline import get_words_for_keep_ranges
from .transcription import load_cached_transcript_data

SPEAKER_MIN_TURN_SECONDS = 1.2
SPEAKER_CUT_LEAD_SECONDS = 0.15
SPEAKER_SCENE_SNAP_SECONDS = 0.3
SPEAKER_ANALYSIS_FPS = 10.0
SPEAKER_DETECT_EVERY = 3
SPEAKER_PROC_WIDTH = 480
SPEAKER_MOTION_CELL = 8
WIDE_SHOT_MIN_RATE = 0.4
WIDE_SHOT_MIN_SECONDS = 1.0
CLUSTER_MIN_SUPPORT = 0.25
MIN_SPEAKER_SHARE = 0.12
MAPPING_MIN_MARGIN = 0.1
MIN_SPEAKER_SAMPLE_FRAMES = 8
MIN_SEGMENT_SECONDS = 0.4
SHOT_CONTRADICTION_MARGIN = 0.2
MAX_FRAMED_SPEAKERS = 4
MAX_FACE_CLUSTERS = 6
OVERLAP_MIN_SECONDS = 0.6
OVERLAP_WORD_GAP_SECONDS = 0.25
OVERLAP_RELEASE_SECONDS = 0.35
OVERLAP_CLUSTER_MIN_SUPPORT = 0.6


def build_speaker_turns(
    words: Sequence[Dict[str, Any]],
    duration: Optional[float] = None,
    *,
    min_turn: float = SPEAKER_MIN_TURN_SECONDS,
    lead: float = SPEAKER_CUT_LEAD_SECONDS,
) -> List[Dict[str, Any]]:
    """Turn clip-relative diarized words into a gap-free speaker-turn timeline.

    Consecutive words by the same speaker form a run. Runs shorter than
    ``min_turn`` (a quick "yeah" or "right") are absorbed by the surrounding
    speaker so the frame doesn't flicker. Each cut lands ``lead`` seconds before
    the new speaker's first word, never earlier than the previous speaker's last
    word. Returns [] unless at least two speakers remain.
    """
    runs: List[Dict[str, Any]] = []
    for word in words:
        speaker = word.get("speaker")
        start, end = float(word["start"]), float(word["end"])
        if end <= start:
            continue
        if speaker is None:
            if runs:
                runs[-1]["end"] = max(runs[-1]["end"], end)
            continue
        if runs and runs[-1]["speaker"] == speaker:
            runs[-1]["end"] = max(runs[-1]["end"], end)
            continue
        runs.append({"speaker": str(speaker), "start": start, "end": end})

    def coalesce(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        merged: List[Dict[str, Any]] = []
        for item in items:
            if merged and merged[-1]["speaker"] == item["speaker"]:
                merged[-1]["end"] = max(merged[-1]["end"], item["end"])
            else:
                merged.append(dict(item))
        return merged

    runs = coalesce(runs)
    while len(runs) > 1:
        shortest = min(range(len(runs)), key=lambda i: runs[i]["end"] - runs[i]["start"])
        if runs[shortest]["end"] - runs[shortest]["start"] >= min_turn:
            break
        # Absorb into the previous speaker (or the next one for the first run).
        neighbour = shortest - 1 if shortest > 0 else 1
        lo, hi = sorted((shortest, neighbour))
        runs[lo] = {
            "speaker": runs[neighbour]["speaker"],
            "start": runs[lo]["start"],
            "end": max(runs[lo]["end"], runs[hi]["end"]),
        }
        del runs[hi]
        runs = coalesce(runs)

    if len({run["speaker"] for run in runs}) < 2:
        return []

    turns: List[Dict[str, Any]] = []
    for index, run in enumerate(runs):
        start = 0.0 if index == 0 else turns[-1]["end"]
        if index + 1 < len(runs):
            following = runs[index + 1]["start"]
            end = max(following - lead, min(run["end"], following))
        else:
            end = max(run["end"], duration or run["end"])
        turns.append({"speaker": run["speaker"], "start": start, "end": max(start, end)})
    if duration is not None:
        turns = [
            {**turn, "end": min(turn["end"], duration)}
            for turn in turns
            if turn["start"] < duration
        ]
        if turns:
            turns[-1]["end"] = duration
    return turns


def build_clip_speaker_turns(
    video_path: Path,
    keep_ranges: Sequence[Tuple[float, float]],
    output_offsets: Optional[List[float]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Speaker turns and diarized words for a clip, on the output timeline.

    ``output_offsets`` are the clip's explicit range starts (workflow clips);
    without them the renderer's default crossfades apply.
    Returns ([], []) when the transcript has no usable speaker labels; with ``AIM_FRAMING`` the words without labels,
    for the model that looks at the picture needs to know what is said.
    """
    transcript_data = load_cached_transcript_data(video_path)
    if not transcript_data:
        return [], []
    words = get_words_for_keep_ranges(transcript_data, list(keep_ranges), output_offsets)
    if not words or not any(word.get("speaker") for word in words):
        from ..edit_fx.env import aim_enabled

        return [], words if words and aim_enabled() else []
    return build_speaker_turns(words), words


def _merge_boxes(boxes: List[Tuple[float, float, float, float]]) -> List[Tuple[float, float, float, float]]:
    """Drop boxes whose centre falls inside a larger box (duplicate detections)."""
    kept: List[Tuple[float, float, float, float]] = []
    for box in sorted(boxes, key=lambda b: b[2] * b[3], reverse=True):
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        if any(k[0] <= cx <= k[0] + k[2] and k[1] <= cy <= k[1] + k[3] for k in kept):
            continue
        kept.append(box)
    return kept


def _detect_all_faces(frame_bgr, face_detector, cascades) -> List[Tuple[float, float, float, float]]:
    """All face boxes (x, y, w, h) in a frame: YuNet when available, else Haar.

    The Haar fallback adds the profile cascade (both directions): podcast
    guests usually face each other, which frontal-only detection misses.
    """
    h, w = frame_bgr.shape[:2]
    boxes: List[Tuple[float, float, float, float]] = []
    use_haar = face_detector is None
    if face_detector is not None:
        try:
            for fx, fy, fw, fh, _ in face_detector.detect(frame_bgr):
                if fw > 10 and fh > 10:
                    boxes.append((float(fx), float(fy), float(fw), float(fh)))
        except Exception:
            boxes = []
            use_haar = True
    if use_haar:
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        min_side = max(14, int(w * 0.04))
        detect_kwargs = dict(
            scaleFactor=1.15,
            minNeighbors=4,
            minSize=(min_side, min_side),
            maxSize=(int(w * 0.7), int(h * 0.7)),
        )
        frontal, profile = cascades
        for fx, fy, fw, fh in frontal.detectMultiScale(gray, **detect_kwargs):
            boxes.append((float(fx), float(fy), float(fw), float(fh)))
        if profile is not None and not profile.empty():
            for fx, fy, fw, fh in profile.detectMultiScale(gray, **detect_kwargs):
                boxes.append((float(fx), float(fy), float(fw), float(fh)))
            flipped = cv2.flip(gray, 1)
            for fx, fy, fw, fh in profile.detectMultiScale(flipped, **detect_kwargs):
                boxes.append((float(w - fx - fw), float(fy), float(fw), float(fh)))
    frame_area = float(max(1, w * h))
    return _merge_boxes(
        [b for b in boxes if (b[2] * b[3]) / frame_area >= FACE_PRESENCE_MIN_AREA]
    )


def analyze_speaker_clip(
    input_path: Path,
    width: int,
    height: int,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Optional[Dict[str, Any]]:
    """One low-res decode: all faces (every few frames), a coarse per-cell
    motion grid (every frame) and scene cuts. Coordinates are in source px."""
    from .face_detection import open_profile_haar_cascade
    from .ffmpeg import build_analysis_range_args, resolve_ffmpeg_threads
    from .frame_pack import fast_decode_input_args
    from .reframing import _open_face_detectors, _scene_cuts_from_diffs

    if width <= 0 or height <= 0:
        return None
    proc_w = round_to_even(min(SPEAKER_PROC_WIDTH, width))
    proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
    frame_bytes = proc_w * proc_h * 3
    scale = width / float(proc_w)
    grid_h, grid_w = max(1, proc_h // SPEAKER_MOTION_CELL), max(1, proc_w // SPEAKER_MOTION_CELL)

    vf_base = f"fps={SPEAKER_ANALYSIS_FPS:.3f},scale={proc_w}:{proc_h}:flags=bilinear"
    decode_args = fast_decode_input_args()
    if keep_ranges and len(keep_ranges) >= 2:
        in_args, flt_args = build_analysis_range_args(
            input_path,
            list(keep_ranges),
            vf_base,
            list(output_offsets) if output_offsets is not None else None,
        )
        command = [
            "ffmpeg", "-v", "error", "-an", "-sn",
            *decode_args,
            *in_args,
            *flt_args,
            "-pix_fmt", "bgr24", "-f", "rawvideo",
            "-threads", str(resolve_ffmpeg_threads()), "-",
        ]
    else:
        seek_args: List[str] = []
        if clip_duration is not None:
            seek_args = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{clip_duration:.3f}"]
        command = [
            "ffmpeg", "-v", "error", "-an", "-sn",
            *decode_args,
            *seek_args,
            "-i", str(input_path),
            "-vf", vf_base,
            "-pix_fmt", "bgr24", "-f", "rawvideo",
            "-threads", str(resolve_ffmpeg_threads()), "-",
        ]
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except Exception as exc:
        logger.warning("Speaker framing: ffmpeg spawn failed (%s)", exc)
        return None

    face_detector, frontal = _open_face_detectors()
    profile = open_profile_haar_cascade() if face_detector is None else None
    face_samples: List[Tuple[float, List[Tuple[float, float, float, float]]]] = []
    motion: List[np.ndarray] = []
    diffs: List[Tuple[float, float]] = []
    prev_gray = None
    prev_small = None
    index = 0
    try:
        while True:
            raw = proc.stdout.read(frame_bytes)
            if not raw or len(raw) < frame_bytes:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(proc_h, proc_w, 3)
            t = index / SPEAKER_ANALYSIS_FPS
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.int16)
            if prev_gray is None:
                cells = np.zeros((grid_h, grid_w), dtype=np.float32)
            else:
                delta = np.abs(gray - prev_gray)[: grid_h * SPEAKER_MOTION_CELL, : grid_w * SPEAKER_MOTION_CELL]
                cells = delta.reshape(grid_h, SPEAKER_MOTION_CELL, grid_w, SPEAKER_MOTION_CELL).mean(axis=(1, 3)).astype(np.float32)
            motion.append(cells)
            prev_gray = gray
            small = cv2.resize(frame, (32, 18)).astype(np.int16)
            if prev_small is not None:
                diffs.append((t, float(np.mean(np.abs(small - prev_small)))))
            prev_small = small
            if index % SPEAKER_DETECT_EVERY == 0:
                faces = _detect_all_faces(frame, face_detector, (frontal, profile))
                face_samples.append(
                    (t, [(x * scale, y * scale, bw * scale, bh * scale) for x, y, bw, bh in faces])
                )
            index += 1
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        proc.wait()
        if face_detector is not None:
            try:
                face_detector.close()
            except Exception:
                pass

    if not motion:
        return None
    return {
        "face_samples": face_samples,
        "motion": np.stack(motion),
        "motion_fps": SPEAKER_ANALYSIS_FPS,
        "motion_cell": SPEAKER_MOTION_CELL * scale,
        "scene_cuts": _scene_cuts_from_diffs(diffs),
    }


_DEFAULT_ANALYZE_SPEAKER_CLIP = analyze_speaker_clip


def analyze_speaker_motion(
    input_path: Path,
    width: int,
    height: int,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Optional[Dict[str, Any]]:
    """Fast greyscale-only 10fps motion grid decode (no face detection) when faces are already known."""
    from .ffmpeg import build_analysis_range_args, resolve_ffmpeg_threads
    from .frame_pack import fast_decode_input_args

    if width <= 0 or height <= 0:
        return None
    proc_w = round_to_even(min(SPEAKER_PROC_WIDTH, width))
    proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
    frame_bytes = proc_w * proc_h
    scale = width / float(proc_w)
    grid_h, grid_w = max(1, proc_h // SPEAKER_MOTION_CELL), max(1, proc_w // SPEAKER_MOTION_CELL)

    vf_base = f"fps={SPEAKER_ANALYSIS_FPS:.3f},scale={proc_w}:{proc_h}:flags=fast_bilinear,format=gray"
    decode_args = fast_decode_input_args(duration_hint=clip_duration)
    if keep_ranges and len(keep_ranges) >= 2:
        in_args, flt_args = build_analysis_range_args(
            input_path,
            list(keep_ranges),
            vf_base,
            list(output_offsets) if output_offsets is not None else None,
        )
        command = [
            "ffmpeg", "-v", "error", "-an", "-sn",
            *decode_args,
            *in_args,
            *flt_args,
            "-pix_fmt", "gray", "-f", "rawvideo",
            "-threads", str(resolve_ffmpeg_threads()), "-",
        ]
    else:
        seek_args: List[str] = []
        if clip_duration is not None:
            seek_args = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{clip_duration:.3f}"]
        command = [
            "ffmpeg", "-v", "error", "-an", "-sn",
            *decode_args,
            *seek_args,
            "-i", str(input_path),
            "-vf", vf_base,
            "-pix_fmt", "gray", "-f", "rawvideo",
            "-threads", str(resolve_ffmpeg_threads()), "-",
        ]
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except Exception as exc:
        logger.warning("Speaker motion decode failed (%s)", exc)
        return None

    motion: List[np.ndarray] = []
    prev_gray = None
    try:
        while True:
            raw = proc.stdout.read(frame_bytes)
            if not raw or len(raw) < frame_bytes:
                break
            gray = np.frombuffer(raw, dtype=np.uint8).reshape(proc_h, proc_w).astype(np.int16)
            if prev_gray is None:
                cells = np.zeros((grid_h, grid_w), dtype=np.float32)
            else:
                delta = np.abs(gray - prev_gray)[: grid_h * SPEAKER_MOTION_CELL, : grid_w * SPEAKER_MOTION_CELL]
                cells = delta.reshape(grid_h, SPEAKER_MOTION_CELL, grid_w, SPEAKER_MOTION_CELL).mean(axis=(1, 3)).astype(np.float32)
            motion.append(cells)
            prev_gray = gray
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        proc.wait()

    if not motion:
        return None
    return {
        "motion": np.stack(motion),
        "motion_fps": SPEAKER_ANALYSIS_FPS,
        "motion_cell": SPEAKER_MOTION_CELL * scale,
    }


def split_shots(scene_cuts: Sequence[float], duration: float) -> List[Tuple[float, float]]:
    bounds = [0.0, *sorted(c for c in scene_cuts if 0.0 < c < duration), duration]
    return [(a, b) for a, b in zip(bounds, bounds[1:]) if b > a]


def find_wide_shots(
    face_samples: Sequence[Tuple[float, List[Tuple[float, float, float, float]]]],
    shots: Sequence[Tuple[float, float]],
    crop_w: int,
) -> List[Tuple[float, float]]:
    """Shots where two or more horizontally separated faces are on screen together."""
    wide: List[Tuple[float, float]] = []
    for start, end in shots:
        if end - start < WIDE_SHOT_MIN_SECONDS:
            continue
        samples = [faces for t, faces in face_samples if start <= t < end]
        if not samples:
            continue
        multi = 0
        for faces in samples:
            centers = sorted(x + w / 2 for x, _, w, _ in faces)
            if len(centers) >= 2 and centers[-1] - centers[0] >= crop_w * 0.5:
                multi += 1
        if multi / len(samples) >= WIDE_SHOT_MIN_RATE:
            wide.append((start, end))
    return wide


def cluster_face_positions(
    face_samples: Sequence[Tuple[float, List[Tuple[float, float, float, float]]]],
    wide_shots: Sequence[Tuple[float, float]],
    crop_w: int,
) -> List[Dict[str, float]]:
    """Stable horizontal face positions across the wide shots, left to right.

    Faces are grouped by gaps in their x centres; groups seen in fewer than
    ``CLUSTER_MIN_SUPPORT`` of the wide-shot samples are treated as noise.
    """
    in_wide = [
        (t, faces) for t, faces in face_samples
        if any(a <= t < b for a, b in wide_shots)
    ]
    if not in_wide:
        return []
    points = sorted(
        (x + w / 2, y + h / 2, w, h, sample_index)
        for sample_index, (_, faces) in enumerate(in_wide)
        for x, y, w, h in faces
    )
    groups: List[List[Tuple[float, float, float, float, int]]] = [[points[0]]]
    for point in points[1:]:
        if point[0] - groups[-1][-1][0] > crop_w * 0.25:
            groups.append([point])
        else:
            groups[-1].append(point)

    clusters: List[Dict[str, float]] = []
    for group in groups:
        support = len({p[4] for p in group}) / len(in_wide)
        if support < CLUSTER_MIN_SUPPORT:
            continue
        clusters.append(
            {
                "cx": float(np.median([p[0] for p in group])),
                "cy": float(np.median([p[1] for p in group])),
                "w": float(np.median([p[2] for p in group])),
                "h": float(np.median([p[3] for p in group])),
                "support": support,
            }
        )
    return clusters


def wide_shot_cluster_hits(
    face_samples: Sequence[Tuple[float, List[Tuple[float, float, float, float]]]],
    shot: Tuple[float, float],
    clusters: Sequence[Dict[str, float]],
    crop_w: int,
) -> List[float]:
    """Share of the shot's samples with a face at each cluster's position."""
    samples = [faces for t, faces in face_samples if shot[0] <= t < shot[1]]
    if not samples:
        return [0.0 for _ in clusters]
    tolerance = crop_w * 0.25
    return [
        sum(
            1 for faces in samples
            if any(abs(x + w / 2 - cluster["cx"]) <= tolerance for x, _, w, _ in faces)
        ) / len(samples)
        for cluster in clusters
    ]


def mouth_motion_series(analysis: Dict[str, Any], cluster: Dict[str, float]) -> np.ndarray:
    """Per-frame motion in the lower half of a face (where the mouth moves)."""
    motion = analysis["motion"]
    cell = analysis["motion_cell"]
    _, grid_h, grid_w = motion.shape
    x0 = cluster["cx"] - cluster["w"] * 0.35
    x1 = cluster["cx"] + cluster["w"] * 0.35
    y0 = cluster["cy"] + cluster["h"] * 0.05
    y1 = cluster["cy"] + cluster["h"] * 0.6
    c0 = int(np.clip(np.floor(x0 / cell), 0, grid_w - 1))
    c1 = int(np.clip(np.ceil(x1 / cell), c0 + 1, grid_w))
    r0 = int(np.clip(np.floor(y0 / cell), 0, grid_h - 1))
    r1 = int(np.clip(np.ceil(y1 / cell), r0 + 1, grid_h))
    return motion[:, r0:r1, c0:c1].mean(axis=(1, 2))


def assign_speakers_to_clusters(
    activity: Dict[str, List[float]],
    *,
    min_margin: float = MAPPING_MIN_MARGIN,
) -> Optional[Dict[str, int]]:
    """Pick the speaker→face mapping whose faces move most while they talk.

    ``activity[speaker][cluster]`` is the cluster's mouth motion while that
    speaker talks, relative to its average while anyone talks (1.0 = no
    difference). Every injective mapping is scored; the best must beat the
    runner-up by ``min_margin`` per speaker, and each assigned face must be
    more active than its own average, otherwise the mapping is ambiguous and
    None is returned. Speaker cuts are for podcasts and interviews: larger
    panels (more than ``MAX_FRAMED_SPEAKERS`` speakers or
    ``MAX_FACE_CLUSTERS`` faces) fall back, which also bounds the search to a
    few hundred mappings.
    """
    speakers = list(activity)
    if len(speakers) < 2 or len(speakers) > MAX_FRAMED_SPEAKERS:
        return None
    n_clusters = len(next(iter(activity.values())))
    if n_clusters < 2 or n_clusters > MAX_FACE_CLUSTERS:
        return None
    if len(speakers) > n_clusters:
        return None

    best_score, runner_up = float("-inf"), float("-inf")
    best_combo: Tuple[int, ...] = ()
    for combo in permutations(range(n_clusters), len(speakers)):
        score = sum(activity[s][c] for s, c in zip(speakers, combo))
        if score > best_score:
            best_score, runner_up, best_combo = score, best_score, combo
        elif score > runner_up:
            runner_up = score
    if (best_score - runner_up) / len(speakers) < min_margin:
        return None
    mapping = dict(zip(speakers, best_combo))
    if any(activity[s][c] <= 1.0 for s, c in mapping.items()):
        return None
    return mapping


def build_speaker_activity(
    analysis: Dict[str, Any],
    clusters: Sequence[Dict[str, float]],
    words: Sequence[Dict[str, Any]],
    wide_shots: Sequence[Tuple[float, float]],
    scene_cuts: Sequence[float],
    baseline_shots: Optional[Sequence[Tuple[float, float]]] = None,
) -> Dict[str, List[float]]:
    """Relative mouth activity per (speaker, face cluster) inside wide shots.

    Each value is the cluster's mouth motion while that speaker talks in
    ``wide_shots``, divided by the cluster's mean motion while anyone talks in
    ``baseline_shots`` (default: the same shots). A pooled baseline lets a
    single shot be checked even when only one person speaks in it.
    """
    fps = analysis["motion_fps"]
    n_frames = analysis["motion"].shape[0]
    frame_times = np.arange(n_frames) / fps

    def shot_mask(shots: Sequence[Tuple[float, float]]) -> np.ndarray:
        mask = np.zeros(n_frames, dtype=bool)
        for a, b in shots:
            mask |= (frame_times >= a) & (frame_times < b)
        for cut in scene_cuts:
            mask &= np.abs(frame_times - cut) > 0.25
        mask[0] = False  # the first frame has no predecessor to diff against
        return mask

    usable = shot_mask(wide_shots)
    baseline_usable = usable if baseline_shots is None else shot_mask(baseline_shots)

    frame_speakers = [set() for _ in range(n_frames)]
    for word in words:
        speaker = word.get("speaker")
        if speaker is None:
            continue
        lo = max(0, int(np.ceil(float(word["start"]) * fps)))
        hi = min(n_frames, int(np.floor(float(word["end"]) * fps)) + 1)
        for frame_index in range(lo, hi):
            frame_speakers[frame_index].add(str(speaker))

    # Crosstalk cannot establish who belongs to which face. Learn the mapping
    # from solo speech instead of letting the last overlapping word win.
    frame_speaker = [next(iter(s)) if len(s) == 1 else None for s in frame_speakers]
    has_speaker = np.array([s is not None for s in frame_speaker])
    speaking = has_speaker & usable
    baseline_speaking = has_speaker & baseline_usable
    if speaking.sum() < MIN_SPEAKER_SAMPLE_FRAMES:
        return {}
    talk_counts: Dict[str, int] = {}
    for index in np.flatnonzero(speaking):
        talk_counts[frame_speaker[index]] = talk_counts.get(frame_speaker[index], 0) + 1
    total = float(sum(talk_counts.values()))
    speakers = [
        s for s, count in talk_counts.items()
        if count / total >= MIN_SPEAKER_SHARE and count >= MIN_SPEAKER_SAMPLE_FRAMES
    ]

    series = [mouth_motion_series(analysis, cluster) for cluster in clusters]
    activity: Dict[str, List[float]] = {}
    for speaker in sorted(speakers):
        mask = speaking & np.array([s == speaker for s in frame_speaker])
        row: List[float] = []
        for values in series:
            baseline = float(values[baseline_speaking].mean()) if baseline_speaking.any() else 0.0
            row.append(float(values[mask].mean()) / baseline if baseline > 1e-6 else 1.0)
        activity[speaker] = row
    return activity


def shot_contradicts_mapping(
    analysis: Dict[str, Any],
    clusters: Sequence[Dict[str, float]],
    words: Sequence[Dict[str, Any]],
    shot: Tuple[float, float],
    wide_shots: Sequence[Tuple[float, float]],
    scene_cuts: Sequence[float],
    mapping: Dict[str, int],
) -> bool:
    """Whether a wide shot's own mouth activity disagrees with the mapping.

    Catches a reverse angle that swaps the guests' sides while faces still sit
    at the clustered positions: there, a speaker's mapped face moves clearly
    less than another face while they talk. Shots with too little speech to
    judge are kept.
    """
    activity = build_speaker_activity(
        analysis, clusters, words, [shot], scene_cuts, baseline_shots=wide_shots
    )
    for speaker, row in activity.items():
        if speaker not in mapping or len(row) < 2:
            continue
        own = row[mapping[speaker]]
        best_other = max(value for index, value in enumerate(row) if index != mapping[speaker])
        if best_other - own >= SHOT_CONTRADICTION_MARGIN:
            return True
    return False


def shot_trajectory_pieces(
    face_samples: Sequence[Tuple[float, List[Tuple[float, float, float, float]]]],
    shot: Tuple[float, float],
    width: int,
    height: int,
    crop_w: int,
) -> Optional[List[Tuple[float, float, float, float]]]:
    """Smoothly tracked crop for a single-face shot whose subject moves.

    Reuses the default tracker (``build_crop_trajectory``) on the shot's
    dominant face. Returns linear pieces (start, end, x0, x1) covering the
    shot, or None when the subject is still enough for a static crop.
    """
    from .reframing import build_crop_trajectory, trajectory_has_movement

    start, end = shot
    track: List[Tuple[float, Optional[float], float]] = []
    widths = {}
    for t, faces in face_samples:
        if not start <= t < end:
            continue
        if faces:
            x, _, w, h = max(faces, key=lambda f: f[2] * f[3])
            widths[t] = w
            track.append((t, x + w / 2, (w * h) / float(max(1, width * height))))
        else:
            track.append((t, None, 0.0))
    keys = build_crop_trajectory(track, width, crop_w, face_widths=widths) if len(track) >= 3 else []
    if not keys or not trajectory_has_movement(keys, crop_w):
        return None
    keys = [(min(max(t, start), end), x) for t, x in keys]
    keys[0] = (start, keys[0][1])
    pieces: List[Tuple[float, float, float, float]] = []
    for (t0, x0), (t1, x1) in zip(keys, keys[1:]):
        if t1 > t0:
            pieces.append((t0, t1, float(x0), float(x1)))
    if keys[-1][0] < end:
        pieces.append((keys[-1][0], end, float(keys[-1][1]), float(keys[-1][1])))
    return pieces or None


def apply_tracked_shots(
    segments: Sequence[Tuple[float, float, int]],
    tracked: Dict[Tuple[float, float], List[Tuple[float, float, float, float]]],
) -> List[Tuple[float, float, float, float]]:
    """Turn constant segments into linear pieces, swapping in the tracked
    trajectory wherever a segment overlaps a tracked single-face shot."""
    pieces: List[Tuple[float, float, float, float]] = []
    for a, b, x in segments:
        cursor = a
        for (shot_start, shot_end), shot_pieces in sorted(tracked.items()):
            lo, hi = max(a, shot_start), min(b, shot_end)
            if hi <= lo:
                continue
            if lo > cursor:
                pieces.append((cursor, lo, float(x), float(x)))
            for p0, p1, x0, x1 in shot_pieces:
                c0, c1 = max(p0, lo), min(p1, hi)
                if c1 <= c0:
                    continue
                span = p1 - p0

                def at(t: float) -> float:
                    return x0 + (x1 - x0) * ((t - p0) / span if span > 0 else 0.0)

                pieces.append((c0, c1, at(c0), at(c1)))
            cursor = hi
        if b > cursor:
            pieces.append((cursor, b, float(x), float(x)))
    return pieces


def _snap(value: float, cuts: Sequence[float], window: float) -> float:
    near = [c for c in cuts if abs(c - value) <= window]
    return min(near, key=lambda c: abs(c - value)) if near else value


def build_speaker_segments(
    turns: Sequence[Dict[str, Any]],
    mapping: Dict[str, int],
    cluster_x: Sequence[int],
    shots: Sequence[Tuple[float, float]],
    wide_shots: Sequence[Tuple[float, float]],
    shot_x: Dict[Tuple[float, float], int],
    scene_cuts: Sequence[float],
    duration: float,
) -> List[Tuple[float, float, int]]:
    """Piecewise-constant crop-x segments covering the clip.

    Inside wide shots the crop follows the speaker turns (cuts snapped onto
    nearby scene cuts); other shots keep their own face-centred crop. Turns by a
    speaker without an on-screen face hold the previous framing.
    """
    boundaries = {0.0, duration}
    for turn in turns[1:]:
        boundaries.add(_snap(float(turn["start"]), scene_cuts, SPEAKER_SCENE_SNAP_SECONDS))
    for start, end in shots:
        boundaries.update((start, end))
    points = sorted(b for b in boundaries if 0.0 <= b <= duration)

    def speaker_at(t: float) -> Optional[str]:
        for turn in turns:
            if turn["start"] <= t < turn["end"]:
                return turn["speaker"]
        return turns[-1]["speaker"] if turns else None

    first_mapped = next((cluster_x[mapping[t["speaker"]]] for t in turns if t["speaker"] in mapping), cluster_x[0])
    pieces: List[List[Any]] = []  # [start, end, x, shot_index]
    held_x = first_mapped
    for a, b in zip(points, points[1:]):
        if b - a <= 1e-6:
            continue
        mid = (a + b) / 2
        shot_index = next((i for i, (s, e) in enumerate(shots) if s <= mid < e), -1)
        if any(s <= mid < e for s, e in wide_shots):
            speaker = speaker_at(mid)
            x = cluster_x[mapping[speaker]] if speaker in mapping else held_x
            held_x = x
        else:
            shot = shots[shot_index] if shot_index >= 0 else None
            x = shot_x.get(shot, held_x) if shot else held_x
        pieces.append([a, b, x, shot_index])

    # Fold timing slivers (a turn boundary just missing a scene cut) into a
    # neighbour from the SAME shot. A genuinely short shot keeps its own crop:
    # extending another shot's framing across a camera change could crop the
    # visible face out.
    index = 0
    while index < len(pieces):
        piece = pieces[index]
        if piece[1] - piece[0] < MIN_SEGMENT_SECONDS:
            if index > 0 and pieces[index - 1][3] == piece[3]:
                pieces[index - 1][1] = piece[1]
                del pieces[index]
                continue
            if index + 1 < len(pieces) and pieces[index + 1][3] == piece[3]:
                pieces[index + 1][0] = piece[0]
                del pieces[index]
                continue
        index += 1

    segments: List[Tuple[float, float, int]] = []
    for a, b, x, _ in pieces:
        if segments and segments[-1][2] == x:
            segments[-1] = (segments[-1][0], b, x)
        else:
            segments.append((a, b, x))
    return segments


def build_crop_x_expression(pieces: Sequence[Tuple[float, float, float, float]]) -> str:
    """Crop-x expression from linear pieces (start, end, x_start, x_end).

    Each piece is gated by a time window, so constant pieces give hard cuts and
    sloped ones a tracked pan. ffmpeg's expression parser recurses once per
    chained operator and rejects roughly 100 terms in a row, so the sum is
    grouped as a balanced tree: nesting grows with log2(pieces). The result is
    rounded to an even x for clean chroma subsampling.
    """
    if not pieces:
        return "0"
    if len(pieces) == 1 and pieces[0][2] == pieces[0][3]:
        return str(int(round(pieces[0][2] / 2.0)) * 2)

    terms: List[str] = []
    last = len(pieces) - 1
    for index, (a, b, x0, x1) in enumerate(pieces):
        if index == 0:
            window = f"(1-gte(t\\,{b:.3f}))"  # also covers ffmpeg's t=NAN init
        elif index == last:
            window = f"gte(t\\,{a:.3f})"
        else:
            window = f"(gte(t\\,{a:.3f})-gte(t\\,{b:.3f}))"
        if abs(x1 - x0) < 0.5 or b - a <= 1e-3:
            value = f"{int(round(x0))}"
        else:
            value = f"({x0:.1f}+({x1 - x0:.1f})*(t-{a:.3f})/{b - a:.3f})"
        terms.append(f"{window}*{value}")

    def join(items: List[str]) -> str:
        if len(items) <= 4:
            return "+".join(items)
        middle = len(items) // 2
        return f"({join(items[:middle])})+({join(items[middle:])})"

    # ffmpeg evaluates x once with t=NAN while configuring; (t-a) in a sloped
    # piece would make the whole sum NaN, so answer with the first x there.
    first_x = int(round(pieces[0][2] / 2.0)) * 2
    return f"if(isnan(t)\\,{first_x}\\,trunc(({join(terms)})/2)*2)"


def build_step_x_expression(segments: Sequence[Tuple[float, float, int]]) -> str:
    """Hard-cut crop-x expression for constant segments (start, end, x)."""
    return build_crop_x_expression([(a, b, float(x), float(x)) for a, b, x in segments])


def _merge_intervals(
    intervals: Sequence[Tuple[float, float]], gap: float = 0.0
) -> List[Tuple[float, float]]:
    merged: List[Tuple[float, float]] = []
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if merged and a <= merged[-1][1] + gap:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def _gap_has_speech(
    start: float, end: float, intervals: Sequence[Tuple[float, float]]
) -> bool:
    """Whether any interval overlaps the open pause (start, end)."""
    if end <= start:
        return False
    return any(b > start and a < end for a, b in intervals)


def _merge_speaker_intervals(
    intervals: Sequence[Tuple[float, float]],
    other: Sequence[Tuple[float, float]],
    gap: float,
) -> List[Tuple[float, float]]:
    """Merge one speaker's words across short pauses.

    A pause is bridged only when the other speaker has no words inside it.
    Filling a gap that the other speaker occupies turns ordinary turn-taking
    into overlap that never happened.
    """
    merged = _merge_intervals(intervals)
    if gap <= 0 or len(merged) < 2:
        return merged
    blockers = _merge_intervals(other)
    result: List[Tuple[float, float]] = [merged[0]]
    for start, end in merged[1:]:
        prev_start, prev_end = result[-1]
        if start <= prev_end + gap and not _gap_has_speech(prev_end, start, blockers):
            result[-1] = (prev_start, max(prev_end, end))
        else:
            result.append((start, end))
    return result


def find_speaker_overlaps(
    words: Sequence[Dict[str, Any]],
    speakers: Sequence[str],
    clusters: Sequence[Dict[str, float]],
    analysis: Dict[str, Any],
    wide_shots: Sequence[Tuple[float, float]],
) -> List[Tuple[float, float]]:
    """Sustained two-person speech, bounded by shots that show both faces.

    Word timing is the primary signal. Some diarizers assign only one label
    at a time even during crosstalk, so independently active mouth regions can
    also request a split. That fallback requires speech, a clear quiet/talking
    contrast for both mouths, and sustained activity; a scene cut or a brief
    acknowledgement must not trigger a new layout.
    """
    if len(speakers) != 2 or len(clusters) != 2:
        return []
    raw_speech = {
        speaker: [
            (float(w["start"]), float(w["end"]))
            for w in words
            if str(w.get("speaker")) == speaker
        ]
        for speaker in speakers
    }
    other_speaker = {speakers[0]: speakers[1], speakers[1]: speakers[0]}
    # Bridge each speaker's own breaths, but not a gap the other person fills.
    # The overlap windows below are what get the 250 ms flicker merge.
    speech = {
        speaker: _merge_speaker_intervals(
            raw_speech[speaker],
            raw_speech[other_speaker[speaker]],
            OVERLAP_WORD_GAP_SECONDS,
        )
        for speaker in speakers
    }
    timed = [
        (max(a, c), min(b, d))
        for a, b in speech[speakers[0]] for c, d in speech[speakers[1]]
        if min(b, d) > max(a, c)
    ]
    overlaps: List[Tuple[float, float]] = []
    for start, end in wide_shots:
        candidates = [(max(a, start), min(b, end)) for a, b in timed if a < end and b > start]
        if analysis.get("motion_fps") and analysis.get("motion_cell"):
            fps = analysis["motion_fps"]
            times = np.arange(analysis["motion"].shape[0]) / fps
            in_shot = (times >= start) & (times < end)
            for cut in analysis.get("scene_cuts", []):
                in_shot &= np.abs(times - cut) > 0.25
            speaking = np.zeros(len(times), dtype=bool)
            for ranges in speech.values():
                for a, b in ranges:
                    speaking |= (times >= a) & (times < b)
            both_active = in_shot & speaking
            common_motion = np.median(analysis["motion"], axis=(1, 2))
            for cluster in clusters:
                # Remove motion shared across the frame so a camera pan or
                # exposure change cannot make both mouths appear active.
                values = np.maximum(0.0, mouth_motion_series(analysis, cluster) - common_motion)
                baseline = values[in_shot & speaking]
                if len(baseline) < MIN_SPEAKER_SAMPLE_FRAMES:
                    both_active[:] = False
                    break
                quiet, talking = np.percentile(baseline, [20, 80])
                if talking - quiet < 0.5 or talking < quiet * 1.35:
                    both_active[:] = False
                    break
                both_active &= values > quiet + (talking - quiet) * 0.5
            indices = np.flatnonzero(both_active)
            candidates.extend((i / fps, (i + 1) / fps) for i in indices)

        observed = _merge_intervals(candidates)
        sustained = []
        for a, b in _merge_intervals(observed, OVERLAP_WORD_GAP_SECONDS):
            support = sum(max(0.0, min(b, d) - max(a, c)) for c, d in observed)
            if b - a >= OVERLAP_MIN_SECONDS - 1e-6 and support >= (b - a) * 0.6:
                sustained.append((a, b))
        # Keep panel order stable (left guest above right guest) and hold the
        # layout briefly after crosstalk. Never carry it over a camera cut.
        overlaps.extend(_merge_intervals([
            (a, min(end, b + OVERLAP_RELEASE_SECONDS)) for a, b in sustained
        ]))
    return overlaps


def build_stacked_overlap_filter(
    crop_chain: str,
    width: int,
    height: int,
    clusters: Sequence[Dict[str, float]],
    overlaps: Sequence[Tuple[float, float]],
    panels=None,
    duration: Optional[float] = None,
) -> str:
    """Full-bleed 1080x1920: two independent 1080x960 crops during overlap."""
    crops = []
    for face in sorted(clusters, key=lambda c: c["cx"])[:2]:
        # Match the panel's 9:8 aspect ratio in source pixels. Leave room for
        # the head and shoulders, with the face in the upper part of its panel.
        preferred_w = max(width / 2, face["w"] * 2.5, face["h"] * 2.5 * 9 / 8)
        panel_w = round_to_even(int(min(width, height * 9 / 8, preferred_w)))
        panel_h = min(round_to_even(height), round_to_even(int(panel_w * 8 / 9)))
        x = clamp_even(int(face["cx"] - panel_w / 2), 0, width - panel_w)
        y = clamp_even(int(face["cy"] - panel_h * 0.4), 0, height - panel_h)
        if panels is not None:
            panels.append([x, y, panel_w, panel_h])
        crops.append(
            f"crop={panel_w}:{panel_h}:{x}:{y},"
            f"scale=1080:960:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1"
        )

    def stack(tag: str) -> str:
        return (
            f"split=2[{tag}ts][{tag}bs];"
            f"[{tag}ts]{crops[0]}[{tag}top];"
            f"[{tag}bs]{crops[1]}[{tag}bottom];"
            f"[{tag}top][{tag}bottom]vstack=inputs=2"
        )

    if duration is not None and duration > 0:
        spans = []
        cursor = 0.0
        for a, b in _merge_intervals(overlaps):
            if a > cursor:
                spans.append((cursor, a, False))
            spans.append((a, b, True))
            cursor = b
        if cursor < duration:
            spans.append((cursor, duration, False))
        if cursor <= duration:
            graph = render_layout_spans(spans, crop_chain, stack)
            if graph:
                return graph

    branches = [
        f"[0:v]split=2[solo_src][pair_src];[solo_src]{crop_chain}[solo]",
        f"[pair_src]{stack('pair')}[stack]",
    ]

    def enabled(intervals: Sequence[Tuple[float, float]]) -> str:
        terms = [f"(gte(t\\,{a:.3f})-gte(t\\,{b:.3f}))" for a, b in intervals]
        if len(terms) <= 4:
            return "+".join(terms) or "0"
        mid = len(intervals) // 2
        return f"({enabled(intervals[:mid])})+({enabled(intervals[mid:])})"

    branches.append(f"[solo][stack]overlay=0:0:enable='{enabled(overlaps)}'[vout]")
    return ";".join(branches)


def build_speaker_filter_plan(
    input_path: Path,
    width: int,
    height: int,
    crop_w: int,
    crop_h: int,
    duration: float,
    turns: Sequence[Dict[str, Any]],
    words: Sequence[Dict[str, Any]],
    *,
    report=None,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
    face_samples: Optional[Sequence[Tuple[float, List[Tuple[float, float, float, float]]]]] = None,
    scene_cuts: Optional[Sequence[float]] = None,
) -> Optional[Tuple[str, str]]:
    """Return (filter, vf/complex), or None to use the default face layout.

    The optional report exposes the validated time ranges for reuse in mixed clips.
    When ``face_samples`` and ``scene_cuts`` from the primary analysis are provided,
    non-wide clips exit immediately without decoding, and wide shots decode only
    greyscale motion instead of rerunning YuNet.
    """
    labelled = {str(w["speaker"]) for w in words if w.get("speaker") is not None}
    if (len(turns) < 2 and len(labelled) < 2) or crop_w >= width or duration <= 0:
        return None
    analyze_kwargs: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        analyze_kwargs["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            analyze_kwargs["output_offsets"] = output_offsets
    elif clip_duration is not None:
        analyze_kwargs["clip_start"] = clip_start
        analyze_kwargs["clip_duration"] = clip_duration
    if (
        face_samples is not None
        and scene_cuts is not None
        and analyze_speaker_clip is _DEFAULT_ANALYZE_SPEAKER_CLIP
    ):
        shots = split_shots(scene_cuts, duration)
        wide_shots = find_wide_shots(face_samples, shots, crop_w)
        if not wide_shots:
            return None
        clusters = cluster_face_positions(face_samples, wide_shots, crop_w)
        if len(clusters) < 2:
            return None
        motion_only = analyze_speaker_motion(input_path, width, height, **analyze_kwargs)
        if not motion_only:
            return None
        analysis = {
            **motion_only,
            "face_samples": list(face_samples),
            "scene_cuts": list(scene_cuts),
        }
    else:
        analysis = analyze_speaker_clip(input_path, width, height, **analyze_kwargs)
        if not analysis:
            return None
        face_samples = analysis["face_samples"]
        scene_cuts = analysis["scene_cuts"]
        shots = split_shots(scene_cuts, duration)

        wide_shots = find_wide_shots(face_samples, shots, crop_w)
        if not wide_shots:
            return None
        clusters = cluster_face_positions(face_samples, wide_shots, crop_w)
        if len(clusters) < 2:
            return None
    # Clusters are pooled across wide shots; a shot from another angle (or
    # after the guests move) may not have faces where the clusters say. Only
    # shots that actually show faces at two or more cluster positions count.
    wide_shots = [
        shot for shot in wide_shots
        if sum(
            rate >= WIDE_SHOT_MIN_RATE
            for rate in wide_shot_cluster_hits(face_samples, shot, clusters, crop_w)
        ) >= 2
    ]
    if not wide_shots:
        return None
    activity = build_speaker_activity(analysis, clusters, words, wide_shots, scene_cuts)
    mapping = assign_speakers_to_clusters(activity)
    if not mapping:
        logger.info("Speaker cuts skipped: speaker-to-face mapping ambiguous (%s)", activity)
    # Speaker cuts only where every mapped face is on screen; other wide shots
    # get the per-shot face crop like any other shot.
    mapped = [clusters[i] for i in sorted(set((mapping or {}).values()))]
    # A sporadic Haar hit on a hand or microphone must not disable an otherwise
    # stable two-person layout. Without an identity mapping require stronger
    # positional support than the solo-speaker mapper does.
    overlap_clusters = mapped if len(mapped) == 2 else [
        c for c in clusters if c["support"] >= OVERLAP_CLUSTER_MIN_SUPPORT
    ]
    overlap_shots = [
        shot for shot in wide_shots
        if len(overlap_clusters) == 2 and all(
            rate >= WIDE_SHOT_MIN_RATE
            for rate in wide_shot_cluster_hits(face_samples, shot, overlap_clusters, crop_w)
        )
    ]
    wide_shots = [
        shot for shot in wide_shots
        if all(
            rate >= WIDE_SHOT_MIN_RATE
            for rate in wide_shot_cluster_hits(face_samples, shot, mapped, crop_w)
        )
    ]
    # Mapping is pooled over all wide shots; drop shots whose own activity
    # contradicts it (e.g. a reverse angle that swaps the guests' sides).
    validated = [
        shot for shot in wide_shots
        if mapping and not shot_contradicts_mapping(
            analysis, clusters, words, shot, wide_shots, scene_cuts, mapping
        )
    ]
    if len(validated) < len(wide_shots):
        logger.info(
            "Speaker framing: %d wide shot(s) contradict the mapping; using face crops there",
            len(wide_shots) - len(validated),
        )
    wide_shots = validated
    # With exactly two stable faces, displaying both does not require knowing
    # which label belongs to which face (e.g. an entirely overlapping clip).
    speakers = sorted(labelled)
    overlaps = find_speaker_overlaps(words, speakers, overlap_clusters, analysis, overlap_shots)
    if not wide_shots and not overlaps:
        return None

    max_x = max(0, width - crop_w)
    cluster_x = [clamp_even(int(c["cx"] - crop_w / 2), 0, max_x) for c in clusters]
    if mapping and len(set(cluster_x[i] for i in mapping.values())) < 2 and not overlaps:
        return None
    shot_x: Dict[Tuple[float, float], int] = {}
    for shot in shots:
        centres = [
            x + w / 2
            for t, faces in face_samples
            if faces and shot[0] <= t < shot[1]
            for x, _, w, _ in [max(faces, key=lambda f: f[2] * f[3])]
        ]
        if centres:
            shot_x[shot] = clamp_even(int(np.median(centres) - crop_w / 2), 0, max_x)

    segments = build_speaker_segments(
        turns, mapping or {}, cluster_x, shots, wide_shots, shot_x, scene_cuts, duration
    )
    if len(segments) < 2 and not overlaps:
        return None
    # Shots without speaker cuts keep the default smooth face tracking when
    # their subject moves, instead of a single static crop.
    tracked: Dict[Tuple[float, float], List[Tuple[float, float, float, float]]] = {}
    for shot in shots:
        if shot in wide_shots:
            continue
        shot_pieces = shot_trajectory_pieces(face_samples, shot, width, height, crop_w)
        if shot_pieces:
            tracked[shot] = shot_pieces
    pieces = apply_tracked_shots(segments, tracked)
    logger.info(
        "Speaker framing: %d speaker(s) mapped to faces, %d framing segment(s), "
        "%d tracked shot(s)",
        len(mapping or {}), len(segments), len(tracked),
    )
    if tracked:
        from .motion_crop import pan_curve, precision_crop

        # Interpolate each tracked shot independently. Speaker changes in
        # the underlying plan must remain instantaneous.
        expr = build_step_x_expression(segments)
        for (a, b), path in tracked.items():
            keys = [(t, x) for t, _, x, _ in path] + [(path[-1][1], path[-1][3])]
            expr = f"if(gte(t\\,{a:.6f})-gte(t\\,{b:.6f})\\,{pan_curve(keys)}\\,{expr})"
        crop_chain = precision_crop(width, height, crop_w, crop_h, expr) + "," + VERTICAL_SCALE_CHAIN
    else:
        crop_chain = f"crop={crop_w}:{crop_h}:x='{build_step_x_expression(segments)}':y=0,{VERTICAL_SCALE_CHAIN}"
    panels = []
    result = (crop_chain, "vf")
    if overlaps:
        logger.info("Speaker framing: %d stacked overlap section(s)", len(overlaps))
        result = (build_stacked_overlap_filter(crop_chain, width, height, overlap_clusters, overlaps, panels, duration), "complex")
    if report is not None:
        from .framing_report import foreground
        bounds = sorted({t for a, b, *_ in pieces for t in (a, b)} | {t for a, b in overlaps for t in (a, b)})
        rows = []
        for start, end in zip(bounds, bounds[1:]):
            mid = (start + end) / 2
            if any(a <= mid < b for a, b in overlaps):
                row = dict(foreground(start, end, "pair", "speaker_overlap", 1920), panels=panels)
            else:
                piece = next((p for p in pieces if p[0] <= mid < p[1]), None)
                if piece is None:
                    continue  # a sliver between two pieces
                a, b, x0, x1 = piece
                left, right = np.interp([start, end], [a, b], [x0, x1]).round().astype(int).tolist()
                row = foreground(start, end, "speaker", "speaker_crop", 1920, [left, 0, crop_w, crop_h])
                if left != right:
                    row["end_x"] = right
            rows.append(row)
        report.update(foregrounds=rows, mapped_ranges=wide_shots + overlaps)
    return result


_DEFAULT_BUILD_SPEAKER_FILTER_PLAN = build_speaker_filter_plan

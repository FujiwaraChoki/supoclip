"""Reframing helpers for the video pipeline."""

from typing import Any
from typing import Dict
from typing import List
from typing import Mapping
from typing import Optional
from typing import Sequence
from pathlib import Path
from typing import Tuple
from typing import Union
import cv2
import numpy as np
import re
import shutil
import math
import os
import subprocess
import tempfile
from ..edit_fx import env as fx_env
from .capture import open_video
from .common import (
    HOOK_TITLE_SECONDS,
    FACE_PRESENCE_MIN_AREA,
    FACE_PRESENCE_RATE,
    FACE_RATE_WINDOW,
    FINAL_AUDIO_FILTER,
    KENBURNS_FOCUS_Y,
    FIT_DETAIL_MARGIN_FRAC,
    FIT_MAX_FOREGROUND_H,
    FIT_MAX_ZOOM_LEVELS,
    FIT_VISIBLE_LEVELS,
    FIT_ZOOM_HOLD_SECONDS,
    KENBURNS_MIN_SECONDS,
    KENBURNS_SUPERSAMPLE_H,
    KENBURNS_SUPERSAMPLE_W,
    KENBURNS_ZOOM_DELTA,
    LAYOUT_SNAP_WINDOW,
    MIN_LAYOUT_SECONDS,
    OUTPUT_FPS,
    UPSCALE_SHARPEN_FILTER,
    VERTICAL_SCALE_CHAIN,
    logger,
)
from .framing_report import foreground, scene_foregrounds
from .motion_crop import pan_curve, precision_crop, simplify_path
from .people_path import follow_people
from .reveal import revealed
from .face_detection import open_haar_cascade, open_yunet_detector
from .scene_context import (
    ContextAnalyzer,
    SceneEvidence,
    build_context_layout_plan,
    stabilize_layout_plan,
    context_scene_cuts,
)
from .ffmpeg import (
    render_layout_spans,
    _range_inputs,
    build_analysis_range_args,
    build_audio_output_args,
    build_final_video_encode_args,
    build_layer_base_encode_args,
    build_ranges_stitch_preamble,
    clamp_even,
    ffmpeg_escape_filter_path,
    ffprobe_duration,
    ffprobe_has_audio,
    ffprobe_video_size,
    rendered_ranges_duration,
    resolve_ffmpeg_filter_threads,
    resolve_ffmpeg_threads,
    round_to_even,
    run_ffmpeg_command,
    short_side_scale_filter,
    subtitles_filter_fragment,
)
from .broll_overlay import (
    broll_input_args,
    broll_overlay_graph,
    normalize_broll_overlays,
)
from .source_limits import (
    FPS_EPSILON,
    MAX_OUTPUT_FPS,
    fit_within_1080p,
    output_rate_token,
    probe_video_geometry,
)


def detect_optimal_crop_region(
    video_path: Path,
    start_time: float,
    end_time: float,
    target_ratio: float = 9 / 16,
) -> Tuple[int, int, int, int]:
    """Detect optimal crop region using improved face detection."""
    try:
        original_width, original_height = ffprobe_video_size(video_path)

        # Calculate target dimensions and ensure they're even
        if original_width / original_height > target_ratio:
            new_width = round_to_even(int(original_height * target_ratio))
            new_height = round_to_even(original_height)
        else:
            new_width = round_to_even(original_width)
            new_height = round_to_even(int(original_width / target_ratio))

        # Both offsets are clamped to zero when the crop fills the picture.
        if new_width == original_width and new_height == original_height:
            return (0, 0, new_width, new_height)

        # Try improved face detection
        face_centers = detect_faces_in_clip(video_path, start_time, end_time)

        # Calculate crop position
        if face_centers:
            # Use weighted average of face centers with temporal consistency
            total_weight = sum(
                area * confidence for _, _, area, confidence in face_centers
            )
            if total_weight > 0:
                weighted_x = (
                    sum(
                        x * area * confidence for x, y, area, confidence in face_centers
                    )
                    / total_weight
                )
                weighted_y = (
                    sum(
                        y * area * confidence for x, y, area, confidence in face_centers
                    )
                    / total_weight
                )

                # Add slight bias towards upper portion for better face framing
                weighted_y = max(0, weighted_y - new_height * 0.1)

                x_offset = max(
                    0, min(int(weighted_x - new_width // 2), original_width - new_width)
                )
                y_offset = max(
                    0,
                    min(
                        int(weighted_y - new_height // 2), original_height - new_height
                    ),
                )

                logger.info(
                    f"Face-centered crop: {len(face_centers)} faces detected with improved algorithm"
                )
            else:
                # Center crop
                x_offset = (
                    (original_width - new_width) // 2
                    if original_width > new_width
                    else 0
                )
                y_offset = (
                    (original_height - new_height) // 2
                    if original_height > new_height
                    else 0
                )
        else:
            # Center crop
            x_offset = (
                (original_width - new_width) // 2 if original_width > new_width else 0
            )
            y_offset = (
                (original_height - new_height) // 2
                if original_height > new_height
                else 0
            )
            logger.info("Using center crop (no faces detected)")

        # Ensure offsets are even too
        x_offset = round_to_even(x_offset)
        y_offset = round_to_even(y_offset)

        logger.info(
            f"Crop dimensions: {new_width}x{new_height} at offset ({x_offset}, {y_offset})"
        )
        return (x_offset, y_offset, new_width, new_height)

    except Exception as e:
        logger.error(f"Error in crop detection: {e}")
        # Fallback to center crop
        original_width, original_height = ffprobe_video_size(video_path)
        if original_width / original_height > target_ratio:
            new_width = round_to_even(int(original_height * target_ratio))
            new_height = round_to_even(original_height)
        else:
            new_width = round_to_even(original_width)
            new_height = round_to_even(int(original_width / target_ratio))

        x_offset = (
            round_to_even((original_width - new_width) // 2)
            if original_width > new_width
            else 0
        )
        y_offset = (
            round_to_even((original_height - new_height) // 2)
            if original_height > new_height
            else 0
        )

        return (x_offset, y_offset, new_width, new_height)


_FACE_GRAB_MAX_FPS = 240.0
# OpenCV's CAP_PROP_POS_MSEC seek decodes ~17 frames minimum even on all-intra streams;
# capping the sequential step at <=16 frames keeps 24-30 fps 0.5 s sampling fast while
# falling back on 50-120 fps streams where grabbing would decode more frames than seeking.
_FACE_GRAB_MAX_GAP_FRAMES = 16
# Staying within 0.35 frames of idx / fps leaves a 0.15-frame margin against OpenCV's
# int(pts * fps + 0.5) rounding flips at keyframes while allowing 1 ms MKV rounding.
_FACE_GRAB_TOLERANCE_FRAMES = 0.35
_UNINDEXED_SEEK_SUFFIXES = frozenset(
    {".ts", ".m2ts", ".mts", ".m2t", ".mpg", ".mpeg", ".vob"}
)


def _opencv_msec_frame_index(sample_time: float, fps: float) -> int:
    """Frame index OpenCV's FFmpeg backend seeks to for ``CAP_PROP_POS_MSEC``."""
    msec = max(0.0, float(sample_time)) * 1000.0
    return int((msec / 1000.0) * fps + 0.5)


def _is_opencv_capture(capture: Any) -> bool:
    return isinstance(capture, cv2.VideoCapture)


def _iter_face_sample_frames(
    capture: Any,
    video_path: Path,
    sample_times: Sequence[float],
):
    """Yield ``(sample_indices, frame_bgr)`` matching ``set(CAP_PROP_POS_MSEC) + read()``.

    On indexed CFR ``cv2.VideoCapture`` streams with consecutive sample gaps of at most
    ``_FACE_GRAB_MAX_GAP_FRAMES`` frames, seeks once to the earliest sample and steps
    with ``grab()`` while verifying ``CAP_PROP_POS_FRAMES`` and ``CAP_PROP_POS_MSEC``
    on every grabbed frame. Any drift, VFR/dropped-frame step, EOF, wide gap,
    unindexed container, or non-OpenCV capture falls back to per-sample
    ``set(CAP_PROP_POS_MSEC) + read()`` for all unvisited samples.
    """
    visited: set[int] = set()
    if (
        _is_opencv_capture(capture)
        and len(sample_times) >= 2
        and Path(video_path).suffix.lower() not in _UNINDEXED_SEEK_SUFFIXES
        and all(math.isfinite(t) for t in sample_times)
    ):
        try:
            fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
            if math.isfinite(fps) and 0.0 < fps <= _FACE_GRAB_MAX_FPS:
                by_idx: Dict[int, List[int]] = {}
                for i, t in enumerate(sample_times):
                    by_idx.setdefault(_opencv_msec_frame_index(t, fps), []).append(i)
                sorted_indices = sorted(by_idx)
                first_idx, last_idx = sorted_indices[0], sorted_indices[-1]
                dense = all(
                    b - a <= _FACE_GRAB_MAX_GAP_FRAMES
                    for a, b in zip(sorted_indices, sorted_indices[1:])
                )
                first_t_ms = max(0.0, float(sample_times[by_idx[first_idx][0]])) * 1000.0
                if (
                    dense
                    and capture.set(cv2.CAP_PROP_POS_MSEC, first_t_ms)
                    and abs(capture.get(cv2.CAP_PROP_POS_FRAMES) - first_idx) <= 0.01
                ):
                    frame_ms = 1000.0 / fps
                    tol_ms = _FACE_GRAB_TOLERANCE_FRAMES * frame_ms
                    prev_pm: Optional[float] = None
                    idx = first_idx
                    while idx <= last_idx and capture.grab():
                        pf = float(capture.get(cv2.CAP_PROP_POS_FRAMES))
                        pm = float(capture.get(cv2.CAP_PROP_POS_MSEC))
                        if (
                            not (math.isfinite(pf) and math.isfinite(pm))
                            or abs(pf - (idx + 1)) > 0.01
                            or abs(pm - idx * frame_ms) > tol_ms
                            or (prev_pm is not None and abs((pm - prev_pm) - frame_ms) > tol_ms)
                            or int((pm / 1000.0) * fps + 0.5) != idx
                        ):
                            break
                        prev_pm = pm
                        sample_indices = by_idx.get(idx)
                        if sample_indices is not None:
                            ok, frame_bgr = capture.retrieve()
                            visited.update(sample_indices)
                            if ok and frame_bgr is not None:
                                yield sample_indices, frame_bgr
                        idx += 1
        except Exception as e:
            logger.debug("Sequential face grab fell back to per-sample seek: %s", e)

    for i, sample_time in enumerate(sample_times):
        if i in visited:
            continue
        try:
            capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, sample_time) * 1000.0)
            ok, frame_bgr = capture.read()
        except Exception as e:
            logger.warning(f"Error detecting faces in frame at {sample_time}s: {e}")
            continue
        if ok and frame_bgr is not None:
            yield (i,), frame_bgr


def detect_faces_in_clip(
    video_path: Path, start_time: float, end_time: float
) -> List[Tuple[int, int, int, float]]:
    """
    Improved face detection using multiple methods and temporal consistency.
    Returns list of (x, y, area, confidence) tuples.
    """
    face_centers = []
    capture = None

    try:
        # YuNet (most accurate) with Haar as the last-resort fallback
        yunet, haar_cascade = _open_face_detectors()

        # Try to load DNN face detector (more accurate than Haar)
        dnn_net = None
        try:
            # Load OpenCV's DNN face detector
            prototxt_path = cv2.data.haarcascades.replace(
                "haarcascades", "opencv_face_detector.pbtxt"
            )
            model_path = cv2.data.haarcascades.replace(
                "haarcascades", "opencv_face_detector_uint8.pb"
            )

            # If DNN model files don't exist, we'll fall back to Haar cascade
            import os

            if os.path.exists(prototxt_path) and os.path.exists(model_path):
                dnn_net = cv2.dnn.readNetFromTensorflow(model_path, prototxt_path)
                logger.info("OpenCV DNN face detector loaded as backup")
            else:
                logger.info("OpenCV DNN face detector not available")
        except Exception:
            logger.info("OpenCV DNN face detector failed to load")

        # Sample more frames for better face detection (every 0.5 seconds)
        duration = end_time - start_time
        sample_interval = min(0.5, duration / 10)  # At least 10 samples, max every 0.5s
        sample_times = []

        current_time = start_time
        while current_time < end_time:
            sample_times.append(current_time)
            current_time += sample_interval

        # Ensure we always sample the middle and end
        if duration > 1.0:
            middle_time = start_time + duration / 2
            if middle_time not in sample_times:
                sample_times.append(middle_time)

        sample_times = [t for t in sample_times if t < end_time]
        logger.info(f"Sampling {len(sample_times)} frames for face detection")

        capture = open_video(video_path)
        if not capture.isOpened():
            logger.warning("Unable to open video for face detection: %s", video_path)
            return []

        per_sample_faces: Dict[int, List[Tuple[int, int, int, float]]] = {}
        for sample_indices, frame_bgr in _iter_face_sample_frames(
            capture, video_path, sample_times
        ):
            sample_time = sample_times[sample_indices[0]]
            try:
                height, width = frame_bgr.shape[:2]
                detected_faces = []

                # Try YuNet first (most accurate)
                if yunet is not None:
                    try:
                        for fx, fy, fw, fh, confidence in yunet.detect(frame_bgr):
                            x, y, w, h = int(fx), int(fy), int(fw), int(fh)
                            if w > 30 and h > 30:  # Minimum face size
                                detected_faces.append((x, y, w, h, confidence))
                    except Exception as e:
                        logger.warning(
                            f"YuNet detection failed for frame at {sample_time}s: {e}"
                        )

                # If YuNet didn't find faces, try DNN detector
                if not detected_faces and dnn_net is not None:
                    try:
                        blob = cv2.dnn.blobFromImage(
                            frame_bgr, 1.0, (300, 300), [104, 117, 123]
                        )
                        dnn_net.setInput(blob)
                        detections = dnn_net.forward()

                        for i in range(detections.shape[2]):
                            confidence = detections[0, 0, i, 2]
                            if confidence > 0.5:  # Confidence threshold
                                x1 = int(detections[0, 0, i, 3] * width)
                                y1 = int(detections[0, 0, i, 4] * height)
                                x2 = int(detections[0, 0, i, 5] * width)
                                y2 = int(detections[0, 0, i, 6] * height)

                                w = x2 - x1
                                h = y2 - y1

                                if w > 30 and h > 30:  # Minimum face size
                                    detected_faces.append((x1, y1, w, h, confidence))
                    except Exception as e:
                        logger.warning(
                            f"DNN detection failed for frame at {sample_time}s: {e}"
                        )

                # If still no faces found, use Haar cascade
                if not detected_faces:
                    try:
                        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)

                        faces = haar_cascade.detectMultiScale(
                            gray,
                            scaleFactor=1.05,  # More sensitive
                            minNeighbors=3,  # Less strict
                            minSize=(40, 40),  # Smaller minimum size
                            maxSize=(
                                int(width * 0.7),
                                int(height * 0.7),
                            ),  # Maximum size limit
                        )

                        for x, y, w, h in faces:
                            # Estimate confidence based on face size and position
                            face_area = w * h
                            relative_size = face_area / (width * height)
                            confidence = min(
                                0.9, 0.3 + relative_size * 2
                            )  # Rough confidence estimate
                            detected_faces.append((x, y, w, h, confidence))
                    except Exception as e:
                        logger.warning(
                            f"Haar cascade detection failed for frame at {sample_time}s: {e}"
                        )

                # Process detected faces
                frame_centers: List[Tuple[int, int, int, float]] = []
                for x, y, w, h, confidence in detected_faces:
                    face_center_x = x + w // 2
                    face_center_y = y + h // 2
                    face_area = w * h

                    # Filter out very small or very large faces
                    frame_area = width * height
                    relative_area = face_area / frame_area

                    if (
                        0.005 < relative_area < 0.3
                    ):  # Face should be 0.5% to 30% of frame
                        frame_centers.append(
                            (face_center_x, face_center_y, face_area, confidence)
                        )

                for sample_i in sample_indices:
                    per_sample_faces[sample_i] = frame_centers

            except Exception as e:
                logger.warning(f"Error detecting faces in frame at {sample_time}s: {e}")
                continue

        for i in range(len(sample_times)):
            if i in per_sample_faces:
                face_centers.extend(per_sample_faces[i])

        # Remove outliers (faces that are very far from the median position)
        if len(face_centers) > 2:
            face_centers = filter_face_outliers(face_centers)

        logger.info(f"Detected {len(face_centers)} reliable face centers")
        return face_centers

    except Exception as e:
        logger.error(f"Error in face detection: {e}")
        return []
    finally:
        if capture is not None:
            capture.release()


def filter_face_outliers(
    face_centers: List[Tuple[int, int, int, float]],
) -> List[Tuple[int, int, int, float]]:
    """Remove face detections that are outliers (likely false positives)."""
    if len(face_centers) < 3:
        return face_centers

    try:
        # Calculate median position
        x_positions = [x for x, y, area, conf in face_centers]
        y_positions = [y for x, y, area, conf in face_centers]

        median_x = np.median(x_positions)
        median_y = np.median(y_positions)

        # Calculate standard deviation
        std_x = np.std(x_positions)
        std_y = np.std(y_positions)

        # Filter out faces that are more than 2 standard deviations away
        filtered_faces = []
        for face in face_centers:
            x, y, area, conf = face
            if abs(x - median_x) <= 2 * std_x and abs(y - median_y) <= 2 * std_y:
                filtered_faces.append(face)

        logger.info(
            f"Filtered {len(face_centers)} -> {len(filtered_faces)} faces (removed outliers)"
        )
        return (
            filtered_faces if filtered_faces else face_centers
        )  # Return original if all filtered

    except Exception as e:
        logger.warning(f"Error filtering face outliers: {e}")
        return face_centers


def count_scene_cuts(video_path: Path, threshold: float = 0.35) -> int:
    """Count likely scene cuts in a clip using ffmpeg's scene score."""
    result = run_ffmpeg_command(
        [
            "ffmpeg",
            "-i",
            str(video_path),
            "-filter:v",
            f"select='gt(scene,{threshold})',showinfo",
            "-f",
            "null",
            "-",
        ],
        timeout=300,
    )
    if result.returncode != 0:
        return 0
    return len(re.findall(r"pts_time:", result.stderr))


def parse_motion_metadata(path: Path) -> Tuple[List[float], List[float]]:
    times: List[float] = []
    values: List[float] = []
    current_time: Optional[float] = None
    for line in path.read_text(errors="ignore").splitlines():
        time_match = re.search(r"pts_time:([0-9.]+)", line)
        if time_match:
            current_time = float(time_match.group(1))
            continue
        value_match = re.search(r"lavfi\.signalstats\.YAVG=([0-9.]+)", line)
        if value_match and current_time is not None:
            times.append(current_time)
            values.append(float(value_match.group(1)))
            current_time = None
    return times, values


def smooth_values(values: List[float], window: int = 15) -> List[float]:
    if not values:
        return []
    smoothed: List[float] = []
    half = window // 2
    for idx in range(len(values)):
        start = max(0, idx - half)
        end = min(len(values), idx + half + 1)
        smoothed.append(sum(values[start:end]) / (end - start))
    return smoothed


def build_speaker_timeline_from_motion(
    times: List[float],
    left_values: List[float],
    right_values: List[float],
    min_duration: float = 1.0,
) -> List[Dict[str, Any]]:
    if not times or len(left_values) != len(right_values):
        return []

    def normalize(values: List[float]) -> List[float]:
        mean_value = sum(values) / max(len(values), 1)
        return [value / mean_value if mean_value > 0 else 0.0 for value in values]

    left = smooth_values(normalize(left_values))
    right = smooth_values(normalize(right_values))
    if not left or not right:
        return []

    margin = 1.15
    current = 0 if left[0] >= right[0] else 1
    speakers: List[int] = []
    for left_value, right_value in zip(left, right):
        if current == 0 and right_value > left_value * margin:
            current = 1
        elif current == 1 and left_value > right_value * margin:
            current = 0
        speakers.append(current)

    segments: List[Dict[str, Any]] = []
    idx = 0
    while idx < len(speakers):
        end_idx = idx
        while end_idx + 1 < len(speakers) and speakers[end_idx + 1] == speakers[idx]:
            end_idx += 1
        seg_start = times[idx]
        seg_end = times[min(end_idx + 1, len(times) - 1)]
        if seg_end <= seg_start:
            seg_end = seg_start + 0.05
        segments.append(
            {
                "start": seg_start,
                "end": seg_end,
                "speaker": "left" if speakers[idx] == 0 else "right",
            }
        )
        idx = end_idx + 1

    merged: List[Dict[str, Any]] = []
    for segment in segments:
        if merged and segment["end"] - segment["start"] < min_duration:
            merged[-1]["end"] = segment["end"]
            continue
        if merged and merged[-1]["speaker"] == segment["speaker"]:
            merged[-1]["end"] = segment["end"]
            continue
        merged.append(segment)
    return merged


def cluster_two_face_regions(
    face_centers: List[Tuple[int, int, int, float]],
    width: int,
    height: int,
) -> Optional[Dict[str, Dict[str, int]]]:
    """Approximate left/right face regions from sampled face centers."""
    if len(face_centers) < 2:
        return None

    median_x = float(np.median([face[0] for face in face_centers]))
    left_faces = [face for face in face_centers if face[0] <= median_x]
    right_faces = [face for face in face_centers if face[0] > median_x]
    if not left_faces or not right_faces:
        return None

    def region(faces: List[Tuple[int, int, int, float]]) -> Dict[str, int]:
        center_x = int(np.median([face[0] for face in faces]))
        center_y = int(np.median([face[1] for face in faces]))
        face_size = int(np.sqrt(max(1, float(np.median([face[2] for face in faces])))))
        roi_w = max(80, int(face_size * 1.4))
        roi_h = max(70, int(face_size * 0.9))
        roi_x = clamp_even(center_x - roi_w // 2, 0, max(0, width - roi_w))
        roi_y = clamp_even(center_y, 0, max(0, height - roi_h))
        tile_w = min(width, max(160, int(face_size * 2.8)))
        tile_h = min(height, max(160, int(face_size * 2.4)))
        tile_x = clamp_even(center_x - tile_w // 2, 0, max(0, width - tile_w))
        tile_y = clamp_even(center_y - int(tile_h * 0.42), 0, max(0, height - tile_h))
        return {
            "center_x": center_x,
            "center_y": center_y,
            "roi_x": roi_x,
            "roi_y": roi_y,
            "roi_w": round_to_even(min(roi_w, width - roi_x)),
            "roi_h": round_to_even(min(roi_h, height - roi_y)),
            "tile_x": tile_x,
            "tile_y": tile_y,
            "tile_w": round_to_even(min(tile_w, width - tile_x)),
            "tile_h": round_to_even(min(tile_h, height - tile_y)),
        }

    left = region(left_faces)
    right = region(right_faces)
    if abs(right["center_x"] - left["center_x"]) < width * 0.15:
        return None
    return {"left": left, "right": right}


def build_pan_expression(
    timeline: List[Dict[str, Any]], left_x: int, right_x: int, ramp: float = 0.45
) -> str:
    """Eased crop-x expression that glides between two speaker framings.

    Instead of snapping the crop instantly at each speaker change, this ramps
    smoothly over ``ramp`` seconds, giving a natural camera-pan feel.
    """
    if not timeline:
        return str(left_x)

    def x_for(speaker: str) -> int:
        return left_x if speaker == "left" else right_x

    keys: List[Tuple[float, float]] = [(0.0, float(x_for(timeline[0]["speaker"])))]
    for segment in timeline:
        switch_t = max(0.0, float(segment["start"]))
        target = float(x_for(segment["speaker"]))
        if abs(target - keys[-1][1]) < 1.0:
            continue
        keys.append((switch_t, keys[-1][1]))  # hold previous framing until switch
        keys.append((switch_t + ramp, target))  # then ease into the new framing

    cleaned: List[Tuple[float, int]] = []
    for t, x in keys:
        if cleaned and t <= cleaned[-1][0]:
            t = cleaned[-1][0] + 0.01
        cleaned.append((t, int(round(x))))

    if len(cleaned) < 2:
        return str(int(cleaned[0][1]) if cleaned else left_x)
    return build_smooth_pan_expression(cleaned)


def detect_speaker_reframe_plan(
    clip_path: Path,
    output_format: str,
) -> Optional[Dict[str, Any]]:
    """Build a speaker-aware pan or split-screen plan for a trimmed clip."""
    try:
        width, height = ffprobe_video_size(clip_path)
        if width / max(height, 1) <= 1.2:
            return None

        scene_cuts = count_scene_cuts(clip_path)
        if scene_cuts > 2:
            logger.info("Skipping speaker reframe: %d scene cuts detected", scene_cuts)
            return None

        duration = ffprobe_duration(clip_path)
        face_centers = detect_faces_in_clip(clip_path, 0, min(duration, 12.0))
        regions = cluster_two_face_regions(face_centers, width, height)
        if output_format == "vertical_split":
            regions = _split_regions_in_panes(clip_path, width, height, duration, regions)
        if not regions:
            return None

        crop_w = round_to_even(min(width, int(height * 9 / 16)))
        left_x = clamp_even(
            regions["left"]["center_x"] - crop_w // 2,
            0,
            max(0, width - crop_w),
        )
        right_x = clamp_even(
            regions["right"]["center_x"] - crop_w // 2,
            0,
            max(0, width - crop_w),
        )

        if output_format == "vertical_split":
            return {
                "mode": "split",
                "width": width,
                "height": height,
                "regions": regions,
            }

        with tempfile.TemporaryDirectory(prefix="supoclip_motion_") as motion_dir:
            left_motion = Path(motion_dir) / "left.txt"
            right_motion = Path(motion_dir) / "right.txt"
            left = regions["left"]
            right = regions["right"]
            filter_complex = (
                f"[0:v]split=2[l][r];"
                f"[l]crop={left['roi_w']}:{left['roi_h']}:{left['roi_x']}:{left['roi_y']},"
                f"format=gray,tblend=all_mode=difference,signalstats,"
                f"metadata=mode=print:key=lavfi.signalstats.YAVG:file={ffmpeg_escape_filter_path(left_motion)}[lo];"
                f"[r]crop={right['roi_w']}:{right['roi_h']}:{right['roi_x']}:{right['roi_y']},"
                f"format=gray,tblend=all_mode=difference,signalstats,"
                f"metadata=mode=print:key=lavfi.signalstats.YAVG:file={ffmpeg_escape_filter_path(right_motion)}[ro]"
            )
            result = run_ffmpeg_command(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(clip_path),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[lo]",
                    "-f",
                    "null",
                    "-",
                    "-map",
                    "[ro]",
                    "-f",
                    "null",
                    "-",
                ],
                timeout=300,
            )
            if result.returncode != 0:
                return None
            times, left_values = parse_motion_metadata(left_motion)
            _, right_values = parse_motion_metadata(right_motion)
            timeline = build_speaker_timeline_from_motion(
                times,
                left_values,
                right_values,
            )
            if len(timeline) < 2:
                return None

        return {
            "mode": "pan",
            "width": width,
            "height": height,
            "crop_w": crop_w,
            "crop_h": height,
            "x_expression": build_pan_expression(timeline, left_x, right_x),
            "timeline": timeline,
        }
    except Exception as exc:
        logger.warning("Speaker reframe planning failed: %s", exc)
        return None


def _split_regions_in_panes(
    clip_path: Path, width: int, height: int, duration: float, regions: Optional[Dict[str, Dict[str, int]]],
) -> Optional[Dict[str, Dict[str, int]]]:
    """``vertical_split`` tiles kept inside the live picture of each half (no black box under a webcam), and,
    when only one person's face is found, tiles from the call's two panes (``call_split``)."""
    from .call_split import analyze_call_split, fit_tiles_to_panes, read_probe_frames, split_regions_from_call

    try:
        frames = read_probe_frames(clip_path, duration)
    except Exception as exc:  # noqa: BLE001 - the face tiles stand as they are
        logger.debug("Split pane probe unavailable (%s)", exc)
        return regions
    if frames is None:
        return regions
    if regions:
        return fit_tiles_to_panes(regions, frames, width, height)
    try:
        samples = analyze_vertical_clip(clip_path)[2]
    except Exception as exc:  # noqa: BLE001 - no split without faces
        logger.debug("Split face samples unavailable (%s)", exc)
        return None
    call = analyze_call_split(frames, samples, width, height)
    return split_regions_from_call(call) if call else None


def compute_vertical_crop_dims(
    width: int, height: int, target_ratio: float = 9 / 16
) -> Tuple[int, int]:
    """Even-dimensioned 9:16 crop box that fits inside a source frame."""
    if width <= 0 or height <= 0:
        return width, height
    if width / height > target_ratio:
        crop_w = round_to_even(int(height * target_ratio))
        crop_h = round_to_even(height)
    else:
        crop_w = round_to_even(width)
        crop_h = round_to_even(int(width / target_ratio))
    return (
        max(2, min(crop_w, round_to_even(width))),
        max(2, min(crop_h, round_to_even(height))),
    )


def _open_face_detectors():
    """Initialise the YuNet (preferred) + Haar (fallback) face detectors.

    Returns (face_detector_or_None, haar). The YuNet wrapper also exposes a
    MediaPipe-style ``process``/``close`` so older call sites keep working.
    """
    return open_yunet_detector(), open_haar_cascade()


_DEFAULT_OPEN_FACE_DETECTORS = _open_face_detectors


def _detect_face_boxes(frame_bgr, face_detector, haar) -> List[Tuple[float, float, float, float]]:
    """All face boxes (x, y, w, h) in a frame, largest first. Frame-pixel coordinates."""
    h, w = frame_bgr.shape[:2]
    frame_area = float(max(1, w * h))
    boxes: List[Tuple[float, float, float, float, float]] = []

    use_haar = face_detector is None
    if face_detector is not None:
        try:
            for fx, fy, fw, fh, conf in face_detector.detect(frame_bgr):
                if fw > 10 and fh > 10:
                    boxes.append((float(fw * fh * conf), float(fx), float(fy), float(fw), float(fh)))
        except Exception as exc:
            logger.debug("YuNet detection failed on frame: %s", exc)
            use_haar = True
    if use_haar:
        try:
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            min_side = max(14, int(w * 0.04))
            for (fx, fy, fw, fh) in haar.detectMultiScale(
                gray,
                scaleFactor=1.2,  # coarser scale steps -> ~2x faster
                minNeighbors=3,
                minSize=(min_side, min_side),
                maxSize=(int(w * 0.7), int(h * 0.7)),
            ):
                boxes.append((float(fw * fh), float(fx), float(fy), float(fw), float(fh)))
        except Exception:
            pass

    boxes.sort(key=lambda item: item[0], reverse=True)
    kept: List[Tuple[float, float, float, float]] = []
    for _, fx, fy, fw, fh in boxes:
        if (fw * fh) / frame_area < FACE_PRESENCE_MIN_AREA:
            continue
        cx, cy = fx + fw / 2, fy + fh / 2
        if any(k[0] <= cx <= k[0] + k[2] and k[1] <= cy <= k[1] + k[3] for k in kept):
            continue
        kept.append((fx, fy, fw, fh))
        if len(kept) >= 6:
            break
    return kept


_DEFAULT_DETECT_FACE_BOXES = _detect_face_boxes


def _detect_dominant_face(frame_bgr, face_detector, haar) -> Optional[Tuple[float, float]]:
    """Return (center_x_fraction, area_fraction) of the dominant face, or None."""
    h, w = frame_bgr.shape[:2]
    frame_area = float(max(1, w * h))
    boxes = _detect_face_boxes(frame_bgr, face_detector, haar)
    if not boxes:
        return None
    fx, fy, fw, fh = max(boxes, key=lambda box: box[2] * box[3])
    return (fx + fw / 2.0) / w, (fw * fh) / frame_area


def _scene_cuts_from_diffs(diffs: List[Tuple[float, float]]) -> List[float]:
    """Derive scene-cut timestamps from per-frame difference spikes."""
    if len(diffs) < 3:
        return []
    vals = [d for _, d in diffs]
    mean = sum(vals) / len(vals)
    std = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5
    threshold = max(14.0, mean + 3.5 * std)
    cuts: List[float] = []
    for i, (t, d) in enumerate(diffs):
        if d <= threshold:
            continue
        if (i == 0 or d >= diffs[i - 1][1]) and (
            i == len(diffs) - 1 or d >= diffs[i + 1][1]
        ):
            cuts.append(t)
    return cuts


# A scene change into (or out of) busy footage. The spike tests above and in ``context_scene_cuts`` need a cut to
# stand out from the changes around it; a cut from a calm scene to handheld footage is followed by changes almost
# as large, and a clip with many such changes raises its own threshold. But the scene looks different: the
# picture's overall colour shifts in one step and stays shifted. Measured on a cut from a night street to a lit
# room: step 52, the next three steps 35 to 42, colour shift 60; a pan inside one scene shifts it by under 10.
LOOK_CUT_SAMPLES = 3          # samples averaged either side of the step (one second at the analysis rate)
LOOK_CUT_MIN_STEP = 24.0      # mean change at the step itself, as for the other cut tests
LOOK_CUT_MIN_SHIFT = 25.0     # change of the mean colour across the step (0-255, the channel that moves most)
LOOK_CUT_REACH = 2            # the step is the largest within this many samples
# On its own the test also fires inside one shot (an explosion, lights going on, a fast pan from shade into sun):
# a third of its finds on reviewed clips had no cut. So each find is checked at the full frame rate, where a hard
# cut is one frame-to-frame change and motion is not (``interview_layout.precise_cuts``). That pass is only
# decoded when the test found something the other tests did not.
LOOK_CUT_SAME = 0.4           # seconds: a find this close to a cut already known adds nothing
LOOK_CUT_FRAME_REACH = (0.45, 0.1)   # a sampled cut lies up to one sample before its time; seconds before, after
LOOK_CUT_MAX_RATE = 1.5       # frame-accurate cuts per second above which that detector is not trusted (judder)


def _scene_cuts_from_look(times: Sequence[float], thumbs: Sequence[np.ndarray]) -> List[float]:
    """Cuts where the picture's overall colour changes in one step and stays changed (see LOOK_CUT_*)."""
    count = min(len(times), len(thumbs))
    if count < 2 * LOOK_CUT_SAMPLES:
        return []
    frames = np.stack([np.asarray(t, dtype=np.float32) for t in thumbs[:count]])
    steps = np.abs(np.diff(frames, axis=0)).reshape(count - 1, -1).mean(axis=1)   # steps[i - 1]: frame i-1 to i
    tones = frames.reshape(count, -1, frames.shape[-1]).mean(axis=1)               # mean colour per frame
    cuts: List[float] = []
    for i in range(LOOK_CUT_SAMPLES, count - LOOK_CUT_SAMPLES + 1):
        step = float(steps[i - 1])
        if step < LOOK_CUT_MIN_STEP:
            continue
        around = steps[max(0, i - 1 - LOOK_CUT_REACH):i + LOOK_CUT_REACH]
        if step < float(around.max()):
            continue
        # The median of each side: one flash frame does not move it.
        before = np.median(tones[i - LOOK_CUT_SAMPLES:i], axis=0)
        after = np.median(tones[i:i + LOOK_CUT_SAMPLES], axis=0)
        if float(np.abs(after - before).max()) >= LOOK_CUT_MIN_SHIFT:
            cuts.append(float(times[i]))
    return cuts


# A cut the tests above miss for good: between two dark shots every change is small, and in a clip of busy shots
# the threshold sits above its ordinary cuts. The arrangement of light and dark still changes at once. The
# correlation of two samples' brightness does not depend on how bright or contrasty they are: it stays high within
# a shot and drops for the one step across a cut. Confirmed at the full frame rate like the look test's finds.
# (Reviewed clips: about half of the missed hard cuts are found this way, and one in three finds is refused.)
SHAPE_CUT_MAX = 0.55          # correlation of the samples either side of the cut, at most
SHAPE_CUT_DROP = 0.25         # ... and this much below the steps before and after it


def _scene_cuts_from_shape(times: Sequence[float], thumbs: Sequence[np.ndarray]) -> List[float]:
    """Cuts where the picture's arrangement changes in one step, however dark it is (see SHAPE_CUT_*)."""
    count = min(len(times), len(thumbs))
    if count < 4:
        return []
    grey = np.stack([np.asarray(t, dtype=np.float32) for t in thumbs[:count]]).mean(axis=-1).reshape(count, -1)
    grey -= grey.mean(axis=1, keepdims=True)
    norms = np.sqrt((grey ** 2).sum(axis=1))
    # An even picture (black, white) has no arrangement to compare.
    plain = norms < 1.0 * np.sqrt(grey.shape[1])
    alike = (grey[1:] * grey[:-1]).sum(axis=1) / np.maximum(norms[1:] * norms[:-1], 1e-6)
    alike[plain[1:] | plain[:-1]] = 1.0
    cuts: List[float] = []
    for i, step in enumerate(alike):
        beside = [float(alike[j]) for j in (i - 1, i + 1) if 0 <= j < len(alike)]
        if step < SHAPE_CUT_MAX and step <= min(beside) - SHAPE_CUT_DROP:
            cuts.append(float(times[i + 1]))
    return cuts


def _look_cuts_on_real_cuts(
    input_path: Path,
    finds: Sequence[float],
    duration: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> List[float]:
    """The look test's finds that sit on a frame-accurate hard cut. None when that cannot be checked."""
    if not finds:
        return []
    from . import interview_layout
    from .interview_layout import frame_changes, precise_cuts

    before, after = LOOK_CUT_FRAME_REACH
    multi_ranges = bool(keep_ranges and len(keep_ranges) >= 2)
    # ``precise_cuts`` only inspects +/-15 frames (~0.5s) around each candidate cut. When verifying a
    # handful of single-range candidates, decode tiny local windows around ``finds`` instead of the
    # entire clip at full frame rate (~20-30x faster with identical local cut verification).
    use_local_windows = (
        not multi_ranges
        and duration > 4.0
        and frame_changes is interview_layout._DEFAULT_FRAME_CHANGES
        and Path(input_path).is_file()
    )
    if use_local_windows:
        pad_before = before + 0.70
        pad_after = after + 0.65
        raw_windows = sorted(
            (max(0.0, float(c) - pad_before), min(float(duration), float(c) + pad_after))
            for c in finds
        )
        merged: List[Tuple[float, float]] = []
        for lo, hi in raw_windows:
            if hi <= lo:
                continue
            if merged and lo <= merged[-1][1] + 0.25:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        total_span = sum(hi - lo for lo, hi in merged)
        if merged and total_span < 0.55 * float(duration):
            try:
                confirmed: List[float] = []
                for lo, hi in merged:
                    w_dur = hi - lo
                    times, thumbnails = frame_changes(
                        input_path, clip_start=clip_start + lo, clip_duration=w_dur
                    )
                    shifted_times = [t + lo for t in times]
                    local_hard = precise_cuts(shifted_times, thumbnails, [])
                    if len(local_hard) > LOOK_CUT_MAX_RATE * max(w_dur, 1.0):
                        # Repeated-frame judder in this window: cannot confirm candidates here.
                        continue
                    for c in finds:
                        if lo <= c <= hi and any(-before <= h - c <= after for h in local_hard):
                            if c not in confirmed:
                                confirmed.append(c)
                return [c for c in finds if c in confirmed]
            except Exception as exc:  # noqa: BLE001 - fall back to full check / sampled cuts
                logger.debug("Local frame-accurate cut check failed (%s); falling back", exc)

    try:
        fc_kwargs: Dict[str, Any] = {}
        if multi_ranges:
            fc_kwargs["keep_ranges"] = keep_ranges
            if output_offsets is not None:
                fc_kwargs["output_offsets"] = output_offsets
        elif clip_duration is not None:
            fc_kwargs["clip_start"] = clip_start
            fc_kwargs["clip_duration"] = clip_duration
        times, thumbnails = frame_changes(input_path, **fc_kwargs)
        hard = precise_cuts(times, thumbnails, [])
    except Exception as exc:  # noqa: BLE001 - the cuts already known stand
        logger.warning("Frame-accurate check of scene changes failed (%s); keeping the sampled cuts", exc)
        return []
    if len(hard) > LOOK_CUT_MAX_RATE * max(duration, 1.0):
        # Footage with repeated frames (judder) reads as a cut every few frames: nothing can be confirmed on it.
        return []
    return [c for c in finds if any(-before <= h - c <= after for h in hard)]


_DEFAULT_POPEN = subprocess.Popen


def analyze_vertical_clip(
    input_path: Path,
    *,
    sample_fps: float = 3.0,
    proc_width: int = 480,
    analyze_context: bool = True,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    small_frames_out: Optional[List[np.ndarray]] = None,
) -> Tuple[
    List[Tuple[float, Optional[float], float]],
    List[float],
    List[Tuple[float, List[Tuple[float, float, float, float]]]],
    List[SceneEvidence],
]:
    """Fast single-pass clip analysis: face track + scene cuts in one decode.

    Replaces slow per-sample random seeks (and a separate scene-detect pass) with
    a single sequential ffmpeg decode at low fps/resolution (reused from the
    shared ClipFramePack when already decoded), piped straight into lightweight
    face detection. Scene cuts come from frame differences computed in the same
    pass. Returns (track, scene_cuts, face_samples, context) where track entries
    are (t, center_x_in_source_px or None, area_frac) and face_samples are
    (t, [(x, y, w, h), ...]) in source pixels.

    ``analyze_context=False`` skips optical flow, text components, and histograms
    and returns an empty context list. The reaction detail pass only needs the
    finer face boxes, so it uses that mode.
    """
    if not np.isfinite(sample_fps) or sample_fps <= 0 or proc_width < 2:
        raise ValueError("Analysis requires positive sample_fps and proc_width >= 2")
    if cv2.getNumThreads() > 2:
        cv2.setNumThreads(2)

    from .frame_pack import (
        MAX_SINGLE_PACK_BYTES,
        fast_decode_input_args,
        get_clip_frame_pack,
        store_clip_frame_pack,
    )

    pack_kwargs: Dict[str, Any] = dict(
        sample_fps=sample_fps,
        proc_width=proc_width,
        clip_start=clip_start,
        clip_duration=clip_duration if not (keep_ranges and len(keep_ranges) >= 2) else None,
        keep_ranges=keep_ranges,
        output_offsets=output_offsets,
    )
    use_pack = (
        isinstance(subprocess.Popen, type)
        and issubclass(subprocess.Popen, _DEFAULT_POPEN)
        and Path(input_path).is_file()
    )
    # The same slice analyzed again (a re-plan, the gaming or reaction passes) reads the frames decoded
    # the first time; otherwise the decode streams into the analysis as before and is kept for the
    # stages after this one (call split, inner picture).
    pack = get_clip_frame_pack(input_path, create=False, **pack_kwargs) if use_pack else None
    collected: Optional[List[np.ndarray]] = [] if (use_pack and pack is None) else None

    if pack is not None:
        width, height = pack.source_width, pack.source_height
        proc_w, proc_h = pack.width, pack.height
        proc = None
        frame_bytes = proc_w * proc_h * 3
    else:
        width, height = ffprobe_video_size(input_path)
        if width <= 0 or height <= 0:
            return [], [], [], []
        proc_w = round_to_even(min(proc_width, width))
        proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
        frame_bytes = proc_w * proc_h * 3

        vf_base = f"fps={sample_fps:.3f},scale={proc_w}:{proc_h}:flags=fast_bilinear"
        decode_args = fast_decode_input_args(duration_hint=clip_duration)
        if keep_ranges and len(keep_ranges) >= 2:
            in_args, flt_args = build_analysis_range_args(
                input_path, keep_ranges, vf_base, output_offsets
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
            proc = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
        except Exception as exc:
            logger.warning("analyze_vertical_clip: ffmpeg spawn failed (%s)", exc)
            return [], [], [], []

    face_detector = None
    track: List[Tuple[float, Optional[float], float]] = []
    face_samples: List[Tuple[float, List[Tuple[float, float, float, float]]]] = []
    diffs: List[Tuple[float, float]] = []
    thumbs: List[np.ndarray] = []
    thumb_times: List[float] = []
    context_analyzer = ContextAnalyzer() if analyze_context else None
    context: List[SceneEvidence] = []
    prev_small = None
    prev_boxes: Optional[List[Tuple[float, float, float, float]]] = None
    idx = 0
    scale_x = width / proc_w
    scale_y = height / proc_h
    step_small = max(1, int(round(sample_fps)))

    def _iter_frames():
        nonlocal collected
        if pack is not None:
            for i in range(pack.count):
                yield pack.frames[i]
            return
        assert proc is not None and proc.stdout is not None
        while True:
            raw = proc.stdout.read(frame_bytes)
            if not raw:
                break
            if len(raw) < frame_bytes:
                raise RuntimeError("Video analysis decoder returned an incomplete frame")
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(proc_h, proc_w, 3)
            if collected is not None:
                if (len(collected) + 1) * frame_bytes > MAX_SINGLE_PACK_BYTES:
                    collected.clear()
                    collected = None
                else:
                    collected.append(frame)
            yield frame

    try:
        face_detector, haar = _open_face_detectors()
        default_detector = _detect_face_boxes is _DEFAULT_DETECT_FACE_BOXES
        # YuNet runs ~2x faster at 320px wide while keeping full detection recall on close/medium subjects.
        det_w = 320 if (default_detector and face_detector is not None and proc_w > 320) else proc_w
        det_h = round_to_even(max(2, int(round(det_w * proc_h / proc_w)))) if det_w != proc_w else proc_h
        det_sx = proc_w / float(det_w)
        det_sy = proc_h / float(det_h)
        for frame in _iter_frames():
            t = idx / sample_fps
            small = cv2.resize(frame, (32, 18)).astype(np.int16)
            reuse_faces = False
            if prev_small is not None:
                delta_arr = np.abs(small - prev_small)
                mean_diff = float(np.mean(delta_arr))
                max_diff = int(delta_arr.max())
                diffs.append((t, mean_diff))
                # A frame identical to the last one (a held slide, a frozen picture) has the same faces.
                # Within a continuous shot (below scene-cut threshold), stride YuNet on odd frames to
                # halve face-detection cost while reacting instantaneously on cuts and large moves.
                stride_reuse = (
                    default_detector
                    and (
                        (sample_fps <= 3.5 and idx % 2 == 1 and mean_diff < 14.0)
                        or (sample_fps > 3.5 and idx % 3 != 0 and mean_diff < 8.0 and max_diff < 40)
                    )
                )
                if prev_boxes is not None and (max_diff < 6 or stride_reuse):
                    reuse_faces = True
            prev_small = small
            thumbs.append(small)
            thumb_times.append(t)

            if reuse_faces and prev_boxes is not None:
                boxes = prev_boxes
            else:
                if det_w != proc_w:
                    det_frame = cv2.resize(frame, (det_w, det_h), interpolation=cv2.INTER_AREA)
                    raw_boxes = _detect_face_boxes(det_frame, face_detector, haar)
                    boxes = [
                        (fx * det_sx, fy * det_sy, fw * det_sx, fh * det_sy)
                        for fx, fy, fw, fh in raw_boxes
                    ]
                else:
                    boxes = _detect_face_boxes(frame, face_detector, haar)
                prev_boxes = boxes
            if context_analyzer is not None:
                context.append(context_analyzer.measure(frame, boxes, t))
            if not boxes:
                track.append((t, None, 0.0))
                face_samples.append((t, []))
            else:
                fx, fy, fw, fh = max(boxes, key=lambda box: box[2] * box[3])
                area = (fw * fh) / float(proc_w * proc_h)
                track.append((t, (fx + fw / 2.0) * scale_x, area))
                face_samples.append(
                    (t, [(bx * scale_x, by * scale_y, bw * scale_x, bh * scale_y) for bx, by, bw, bh in boxes])
                )
            if small_frames_out is not None and idx % step_small == 0:
                gray_src = (
                    context_analyzer.previous
                    if (context_analyzer is not None and context_analyzer.previous is not None)
                    else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                )
                small_frames_out.append(cv2.resize(gray_src, INNER_PICTURE_SIZE, interpolation=cv2.INTER_AREA))
            idx += 1
    finally:
        if proc is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
            proc.wait()
        if face_detector is not None:
            face_detector.close()

    if proc is not None and proc.returncode != 0:
        raise RuntimeError("Video analysis decoder failed; partial analysis discarded")
    if collected:
        store_clip_frame_pack(
            input_path, collected, source_width=width, source_height=height, **pack_kwargs
        )
    cuts = sorted(set(_scene_cuts_from_diffs(diffs)) | set(context_scene_cuts(context)))
    finds: List[float] = []
    for c in sorted({*_scene_cuts_from_look(thumb_times, thumbs), *_scene_cuts_from_shape(thumb_times, thumbs)}):
        if not any(abs(c - known) < LOOK_CUT_SAME for known in [*cuts, *finds[-1:]]):
            finds.append(c)
    if finds:
        look_kwargs: Dict[str, Any] = {}
        if keep_ranges and len(keep_ranges) >= 2:
            look_kwargs["keep_ranges"] = keep_ranges
            if output_offsets is not None:
                look_kwargs["output_offsets"] = output_offsets
        elif clip_duration is not None:
            look_kwargs["clip_start"] = clip_start
            look_kwargs["clip_duration"] = clip_duration
        confirmed = _look_cuts_on_real_cuts(input_path, finds, idx / sample_fps, **look_kwargs)
        if confirmed:
            logger.info("Scene changes the sampled tests missed: %s", [round(c, 2) for c in confirmed])
            cuts = sorted(set(cuts) | set(confirmed))
    return track, cuts, face_samples, context


_DEFAULT_ANALYZE_VERTICAL_CLIP = analyze_vertical_clip


def _median_filter(values: List[float], window: int = 3) -> List[float]:
    """Small median filter to remove single-frame detection spikes."""
    if window <= 1 or len(values) < window:
        return list(values)
    half = window // 2
    out: List[float] = []
    for i in range(len(values)):
        lo = max(0, i - half)
        hi = min(len(values), i + half + 1)
        seg = sorted(values[lo:hi])
        out.append(seg[len(seg) // 2])
    return out


def build_crop_trajectory(
    track: List[Tuple[float, Optional[float], float]],
    width: int,
    crop_w: int,
    *,
    face_widths: Optional[Dict[float, float]] = None,
    deadzone_frac: float = 0.05,
    smooth_time: float = 0.9,
    max_pan_speed_frac: float = 0.4,
) -> List[Tuple[float, float]]:
    """Turn a raw face-centre track into a smooth, eased crop-x trajectory.

    Returns keyframes [(t, x)] for the crop's left edge. The motion is produced
    by a critically-damped spring (Unity-style SmoothDamp) easing toward a
    comfort-zone target, which gives natural ease-in/ease-out with no overshoot
    and no mechanical ramp-then-stop feel. A deadzone keeps the frame still for
    small head movements; a median pre-filter removes detection spikes. Returns
    [] when there isn't enough signal to track.
    """
    if not track:
        return []
    max_x = max(0, width - crop_w)
    if max_x <= 0:
        return []

    centers: List[Optional[float]] = [c for _, c, _ in track]
    times = [t for t, _, _ in track]
    detected = sum(1 for c in centers if c is not None)
    if detected < max(3, len(centers) // 5):
        return []  # too sparse to trust — caller falls back to a static crop

    # Gap-fill missing detections: forward fill, then back fill.
    last: Optional[float] = None
    for i in range(len(centers)):
        if centers[i] is None:
            centers[i] = last
        else:
            last = centers[i]
    last = None
    for i in range(len(centers) - 1, -1, -1):
        if centers[i] is None:
            centers[i] = last
        else:
            last = centers[i]
    if any(c is None for c in centers):
        return []

    desired = [min(max(c - crop_w / 2.0, 0.0), float(max_x)) for c in centers]
    desired = _median_filter(desired, window=3)

    deadzone = max(2.0, crop_w * deadzone_frac)
    max_speed = max(1.0, width * max_pan_speed_frac)
    smooth_time = max(0.05, smooth_time)
    omega = 2.0 / smooth_time

    # Comfort-zone target: a stable goal that only moves once the subject drifts
    # past the deadzone, so the spring isn't chasing sub-deadzone jitter.
    targets: List[float] = []
    anchor = desired[0]
    for d in desired:
        if d - anchor > deadzone:
            anchor = d - deadzone
        elif anchor - d > deadzone:
            anchor = d + deadzone
        targets.append(anchor)

    # Critically-damped spring toward the comfort-zone target.
    eased: List[float] = []
    cur = float(targets[0])
    vel = 0.0
    for i, tgt in enumerate(targets):
        dt = (times[i] - times[i - 1]) if i > 0 else 0.0
        if dt <= 0:
            eased.append(cur)
            continue
        x = omega * dt
        exp_factor = 1.0 / (1.0 + x + 0.48 * x * x + 0.235 * x * x * x)
        change = cur - tgt
        max_change = max_speed * smooth_time
        change = max(-max_change, min(change, max_change))
        adj_target = cur - change
        temp = (vel + omega * change) * dt
        vel = (vel - omega * temp) * exp_factor
        out = adj_target + (change + temp) * exp_factor
        # Prevent overshoot past the target.
        if (tgt - cur > 0) == (out > tgt):
            out = tgt
            vel = (out - tgt) / dt
        cur = min(max(out, 0.0), float(max_x))
        eased.append(cur)

    # Final low-pass pass: removes residual velocity steps so the piecewise-
    # linear keyframes read as continuous, fluid motion.
    eased = smooth_values(eased, window=5)

    if face_widths:
        for index, (moment, center, _) in enumerate(track):
            box_w = face_widths.get(moment)
            if center is None or not box_w:
                continue
            # Keep the whole detected face and breathing room. The filtered position is used, so one
            # sample on another face does not pull the crop there and back. A face about as wide as
            # the window leaves no room: it keeps the deadzone, or detector noise would shake the crop.
            room = max(deadzone, (crop_w - box_w) / 2 - 0.06 * crop_w)
            target = desired[index]
            eased[index] = float(np.clip(np.clip(eased[index], target - room, target + room), 0, max_x))

    # Preserve subpixel positions and the timing of holds until rendering.
    return simplify_path(times, eased, max(.12, crop_w * .0006))


def trajectory_has_movement(keys: List[Tuple[float, float]], crop_w: int) -> bool:
    """Whether a trajectory pans enough to be worth a moving crop."""
    if len(keys) < 2:
        return False
    xs = [x for _, x in keys]
    return (max(xs) - min(xs)) >= max(8, crop_w * 0.04)


def _action_pan(samples: Sequence[SceneEvidence], width: int, crop_w: int) -> Optional[str]:
    """Follow compact action in a single uninterrupted, mostly stationary shot."""
    if any(s.face_count for s in samples):
        return None
    track = []
    for sample in samples:
        x = sample.action_x if sample.action_width <= .8 * crop_w / width and sample.camera_motion < .025 else None
        track.append((sample.time, x * width if x is not None else None, 0.0))
    if sum(x is not None for _, x, _ in track) < max(4, len(track) * .5):
        return None
    keys = build_crop_trajectory(track, width, crop_w, smooth_time=.35, deadzone_frac=.025)
    if not trajectory_has_movement(keys, crop_w):
        return None
    # Lead the spring slightly since the motion mask spans consecutive frames.
    return pan_curve([(max(0., t - .35), x) for t, x in keys if t == 0 or t > .35])


def build_smooth_pan_expression(keys: List[Tuple[float, float]]) -> str:
    """A continuous, bounded camera position, before chroma alignment."""
    return pan_curve(keys)


def build_layout_plan(
    track: List[Tuple[float, Optional[float], float]],
    scene_cuts: List[float],
    duration: float,
) -> List[Dict[str, Any]]:
    """Classify a clip into 'face' (tracked crop) and 'cover' (centred full-height crop) shots.

    Only used when the picture could not be measured (no scene context). Talking-head shots become a
    tracked crop; shots without a face fill the frame from the centre, where a 16:9 picture keeps its
    subject. Without measurements nothing can be told apart as content, so nothing is letterboxed.
    Boundaries are debounced and snapped to scene cuts.
    """
    if duration <= 0 or not track:
        return [{"start": 0.0, "end": max(0.0, duration), "kind": "cover", "reason": "analysis_unavailable", "x": 0.5}]

    times = [t for t, _, _ in track]
    present = [
        1 if (c is not None and a >= FACE_PRESENCE_MIN_AREA) else 0
        for _, c, a in track
    ]

    # Classify by face-presence RATE over a window: a real talking shot has a
    # face in many frames (even if small/spotty); a content shot has ~none.
    diffs = [times[i] - times[i - 1] for i in range(1, len(times))]
    dt = sorted(diffs)[len(diffs) // 2] if diffs else 0.25
    half = max(1, int(round(FACE_RATE_WINDOW / 2.0 / max(dt, 0.05))))
    smoothed: List[int] = []
    for i in range(len(present)):
        seg = present[max(0, i - half) : min(len(present), i + half + 1)]
        rate = sum(seg) / len(seg)
        smoothed.append(1 if rate >= FACE_PRESENCE_RATE else 0)

    # Build runs of constant layout value.
    runs: List[List[float]] = []
    run_start, run_val = 0.0, smoothed[0]
    for i in range(1, len(times)):
        if smoothed[i] != run_val:
            runs.append([run_start, times[i], run_val])
            run_start, run_val = times[i], smoothed[i]
    runs.append([run_start, duration, run_val])

    def coalesce(rs: List[List[float]]) -> List[List[float]]:
        out = [rs[0][:]]
        for r in rs[1:]:
            if r[2] == out[-1][2]:
                out[-1][1] = r[1]
            else:
                out.append(r[:])
        return out

    # Merge any run shorter than the minimum layout duration (flip + coalesce).
    runs = coalesce(runs)
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for r in runs:
            if r[1] - r[0] < MIN_LAYOUT_SECONDS:
                r[2] = 1 - r[2]
                changed = True
                break
        if changed:
            runs = coalesce(runs)

    # Snap internal boundaries to nearby scene cuts for clean switches.
    cuts = sorted(c for c in (scene_cuts or []) if 0.05 < c < duration - 0.05)
    for i in range(len(runs) - 1):
        boundary = runs[i][1]
        near = [c for c in cuts if abs(c - boundary) <= LAYOUT_SNAP_WINDOW]
        if not near:
            continue
        snapped = min(near, key=lambda c: abs(c - boundary))
        if runs[i][0] + 0.1 < snapped < runs[i + 1][1] - 0.1:
            runs[i][1] = snapped
            runs[i + 1][0] = snapped

    return [
        {"start": r[0], "end": r[1], "kind": "face", "reason": "confident_subject"} if r[2] == 1 else
        {"start": r[0], "end": r[1], "kind": "cover", "reason": "no_face", "x": 0.5}
        for r in runs
    ]


def build_scene_crop_expression(
    track: List[Tuple[float, Optional[float], float]],
    scene_cuts: List[float],
    duration: float,
    width: int,
    crop_w: int,
    face_widths: Optional[Dict[float, float]] = None,
) -> str:
    """Track each camera shot independently, with a hard reset at every cut."""
    boundaries = [0.0, *sorted({c for c in scene_cuts if 0 < c < duration}), duration]
    shots = []
    for start, end in zip(boundaries, boundaries[1:]):
        shot_track = [(t, x, area) for t, x, area in track if start <= t < end]
        keys = build_crop_trajectory(shot_track, width, crop_w, face_widths=face_widths)
        if keys:
            # Hold the first/last detected positions to the shot boundaries;
            # never extrapolate an initial movement backwards over a cut.
            keys = [(start, keys[0][1]), *[(t, x) for t, x in keys if start < t < end], (end, keys[-1][1])]
            expression = build_smooth_pan_expression(keys)
        else:
            centers = [x for _, x, _ in shot_track if x is not None]
            center = float(np.median(centers)) if centers else width / 2
            expression = str(clamp_even(int(center - crop_w / 2), 0, width - crop_w))
        shots.append((end, expression))
    result = shots[-1][1]
    for end, expression in reversed(shots[:-1]):
        result = f"if(lt(t\\,{end:.3f})\\,{expression}\\,{result})"
    return result


def range_joins(keep_ranges: Optional[Sequence[Tuple[float, float]]], output_offsets: Optional[Sequence[float]] = None) -> List[float]:
    """Where one kept passage of a clip meets the next, in seconds of the clip."""
    if not keep_ranges or len(keep_ranges) < 2:
        return []
    from .ffmpeg import output_offsets_for_ranges

    offsets = output_offsets if output_offsets is not None and len(output_offsets) == len(keep_ranges) else output_offsets_for_ranges(list(keep_ranges))
    return [float(offset) for offset in list(offsets)[1:]]


PASSAGE_APART = 2.5          # seconds of the recording between two passages: what is seen after that is another shot
PASSAGE_LEAST = 1.0          # ... if it lasts this long


def new_passages(plan: Sequence[Dict[str, Any]], cuts: Sequence[float], keep_ranges: Optional[Sequence[Tuple[float, float]]],
                 output_offsets: Optional[Sequence[float]] = None) -> List[float]:
    """The joins that are aimed at like cuts. A race goes on before the same green field, so nobody finds a cut there, and yet the
    runners are somewhere else. In a speaker's shot, whose face is followed anyway, a join is only a join."""
    found: List[float] = []
    for join, before, after in zip(range_joins(keep_ranges, output_offsets), keep_ranges or (), list(keep_ranges or ())[1:]):
        shot = next((entry for entry in plan if entry["start"] <= join < entry["end"]), None)
        edges = [] if shot is None else [shot["start"], shot["end"], *cuts, *found]
        if shot is not None and shot["kind"] != "face" and not -0.05 <= after[0] - before[1] < PASSAGE_APART and all(abs(join - edge) >= PASSAGE_LEAST for edge in edges):
            found.append(join)
    return found


JOIN_SHIFT = 0.03             # of the width: a face that moves less than this over a join is followed as before


def joins_that_move(track: Sequence[Tuple[float, Optional[float], float]], joins: Sequence[float], cuts: Sequence[float], width: int) -> List[float]:
    """The joins at which the tracked face is suddenly somewhere else: the crop jumps with it and does not pan after it."""
    edges, found = sorted({0.0, *joins, *cuts}), []
    for join in joins:
        before = [x for t, x, _ in track if x is not None and max(e for e in [0.0, *edges] if e < join) <= t < join]
        after = [x for t, x, _ in track if x is not None and join <= t < min([e for e in edges if e > join], default=float("inf"))]
        if before and after and abs(after[0] - before[-1]) > JOIN_SHIFT * width:
            found.append(join)
    return found


def kenburns_zoom_fragment(duration: float, *, out_w: int = 1080, out_h: int = 1920) -> Optional[str]:
    """Slow linear punch-in fragment producing an ``out_w``x``out_h`` [setsar-ed] stream.

    Uses multi-threaded per-frame ``scale(...,eval=frame)+crop`` instead of
    single-threaded supersampled ``zoompan`` (~4x faster on CPU with cleaner
    output and exact PTS pacing).
    """
    if duration < KENBURNS_MIN_SECONDS:
        return None
    z_expr = f"1+{KENBURNS_ZOOM_DELTA}*min(t/{duration:.3f}\\,1)"
    return (
        f"setpts=PTS-STARTPTS,"
        f"fps={OUTPUT_FPS},"
        f"scale=w='trunc({out_w}*({z_expr})/4)*4':h='trunc({out_h}*({z_expr})/2)*2':eval=frame:flags=lanczos,"
        f"crop={out_w}:{out_h}:x='(iw-{out_w})/2':y='(ih-{out_h})*{KENBURNS_FOCUS_Y}',"
        f"{UPSCALE_SHARPEN_FILTER},setsar=1"
    )


FIT_CHAIN = (
    "scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,"
    "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1"
)


CANVAS_HEIGHT = 1920
FIT_BLUR = 40           # behind a fitted picture: colours only. Less, and one reads the ghosts of its words
FitWindow = Tuple[float, float, Optional[int], Union[int, str]]


def plan_fit_windows(
    plan: List[Dict[str, Any]],
    samples: List[SceneEvidence],
    width: int,
    height: int,
) -> List[FitWindow]:
    """Readable crops for the fitted (full-frame) shots of a layout plan.

    Returns [(start, end, crop_w, x)], with crop_w None where the whole frame
    stays visible, or [] when nothing zooms. Each window contains all detail
    measured during it (for text cut by a face crop: the faces and the text
    lines), so text is never pushed off the edge. Zoom sizes come from
    FIT_VISIBLE_LEVELS. A zoom shorter than FIT_ZOOM_HOLD_SECONDS joins a
    neighbour that already shows its detail, otherwise it shows the full frame;
    a fitted shot with no fitted neighbour keeps its zoom.
    """
    if width <= 0 or height <= 0:
        return []
    min_visible = height * 1080 / FIT_MAX_FOREGROUND_H / width
    levels = [level for level in FIT_VISIBLE_LEVELS if level >= min_visible]

    def needed(left: float, right: float) -> float:
        return next((level for level in levels if right - left <= level), 1.0)

    runs: List[Dict[str, Any]] = []

    def add(start: float, end: float, left: float, right: float) -> None:
        if end <= start:
            return
        if right <= left:
            left = right = (left + right) / 2
        left = max(0.0, left - FIT_DETAIL_MARGIN_FRAC)
        right = min(1.0, right + FIT_DETAIL_MARGIN_FRAC)
        if runs and runs[-1]["end"] == start:
            run = runs[-1]
            union = (min(run["left"], left), max(run["right"], right))
            if needed(left, right) == run["level"] and needed(*union) == run["level"]:
                run.update(end=end, left=union[0], right=union[1])
                return
        runs.append({"start": start, "end": end, "left": left, "right": right,
                     "level": needed(left, right), "settled": False})

    for shot in plan:
        if shot["kind"] != "fit":
            continue
        if shot.get("protected"):
            left, right = shot["protected"]
            left, right = max(0.0, left - FIT_DETAIL_MARGIN_FRAC), min(1.0, right + FIT_DETAIL_MARGIN_FRAC)
            level = max(right - left, min(1.0, height * 9 / (16 * width)))
            # Confirmed OCR bounds are stable for this shot. Quantize upward to avoid
            # changing zoom for a few pixels of OCR jitter between camera angles.
            level = min(1.0, math.ceil(level * 20) / 20)
            runs.append({"start": shot["start"], "end": shot["end"], "left": left, "right": right,
                         "level": level, "settled": True})
            continue
        cut_text = shot.get("reason") == "text_cut_by_crop"
        inside = [s for s in samples if shot["start"] <= s.time < shot["end"]]
        if not inside:
            add(shot["start"], shot["end"], 0.0, 1.0)
            continue
        for index, sample in enumerate(inside):
            start = shot["start"] if index == 0 else sample.time
            end = inside[index + 1].time if index + 1 < len(inside) else shot["end"]
            if cut_text:
                add(start, end, sample.protect_left, sample.protect_right)
            else:
                add(start, end, sample.detail_left, sample.detail_right)

    def touching(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        return abs(a["end"] - b["start"]) < 1e-6 or abs(b["end"] - a["start"]) < 1e-6

    while True:
        short = [r for r in runs if not r["settled"] and r["end"] - r["start"] < FIT_ZOOM_HOLD_SECONDS]
        if not short:
            break
        run = min(short, key=lambda r: r["end"] - r["start"])
        index = runs.index(run)
        neighbours = [
            runs[j] for j in (index - 1, index + 1)
            if 0 <= j < len(runs) and touching(runs[j], run)
        ]
        neighbours.sort(key=lambda r: r["end"] - r["start"], reverse=True)
        host = next((
            n for n in neighbours
            if max(n["right"], run["right"]) - min(n["left"], run["left"]) <= n["level"]
        ), None)
        if not neighbours:
            # A whole fitted shot between crops (or the whole clip) changes
            # layout at its edges anyway, so its zoom causes no extra jump.
            run["settled"] = True
        elif host is not None:
            host.update(
                start=min(host["start"], run["start"]), end=max(host["end"], run["end"]),
                left=min(host["left"], run["left"]), right=max(host["right"], run["right"]),
            )
            runs.remove(run)
        elif run["level"] < 1.0:
            run["level"] = 1.0
        else:
            run["settled"] = True

    # Each size is its own filter branch, so cap how many a clip may use.
    while len({r["level"] for r in runs}) > FIT_MAX_ZOOM_LEVELS:
        smallest, next_size = sorted({r["level"] for r in runs})[:2]
        for run in runs:
            if run["level"] == smallest:
                run["level"] = next_size

    if all(r["level"] >= 1.0 for r in runs):
        return []
    merged: List[Dict[str, Any]] = []
    for run in runs:
        last = merged[-1] if merged else None
        if (
            last is not None and touching(last, run) and last["level"] == run["level"]
            and max(last["right"], run["right"]) - min(last["left"], run["left"]) <= run["level"]
        ):
            last.update(end=run["end"], left=min(last["left"], run["left"]),
                        right=max(last["right"], run["right"]))
        else:
            merged.append(dict(run))
    windows: List[FitWindow] = []
    for run in merged:
        if run["level"] >= 1.0:
            windows.append((run["start"], run["end"], None, 0))
            continue
        crop_w = round_to_even(int(width * run["level"]))
        centre = (run["left"] + run["right"]) / 2 * width
        x = clamp_even(int(centre - crop_w / 2), 0, width - crop_w)
        windows.append((run["start"], run["end"], crop_w, x))
    return windows


FACE_CROP_DRIFT = 0.03        # of the source width a tracked face crop may sit off its shot's centre

# A portrait picture set in a 16:9 frame (a Short re-published wide, between blurred or decorated bars) shows
# as two edges that run the height of the frame, stay put, and mirror each other about the centre. A crop
# that leaves that picture shows a strip of bar and cuts the picture's own captions.
INNER_PICTURE_SIZE = (320, 180)       # frames are looked at this small, one a second
INNER_EDGE_STEP = 10.0                # grey levels across the edge, in the median over time
INNER_EDGE_ROWS = 0.6                 # share of the rows that show it
INNER_WIDTH_RANGE = (0.26, 0.5)       # of the frame width, the picture between the edges
INNER_CENTRE_TOLERANCE = 0.03
INNER_MIN_FRAMES = 4
INNER_MAX_OTHER_EDGES = 1             # more lasting full-height edges than this is a still camera on a busy scene
INNER_TRACKING_ROOM = 1.25            # a picture wider than this many crop widths leaves room to follow a face


def inner_picture(frames: np.ndarray) -> Optional[Tuple[float, float]]:
    """Columns (left, right; 0-1 of the width) of a portrait picture set in a wide frame, or None.

    ``frames`` are grey frames of one stretch, shape (n, height, width).
    """
    if frames is None or len(frames) < INNER_MIN_FRAMES:
        return None
    grey = frames.astype(np.float32)
    width = grey.shape[2]
    # A step that is there in every frame: the picture moves, its border does not.
    lasting = np.median(np.abs(grey[:, :, 2:] - grey[:, :, :-2]), axis=0)
    share = (lasting > INNER_EDGE_STEP).mean(axis=0)            # per column (x + 1), the rows with a step
    strong = [int(column) for column in np.where(share >= INNER_EDGE_ROWS)[0]]
    edges: List[Tuple[float, int]] = []                          # (share, column): the best of each run
    previous = None
    for column in strong:
        if previous is not None and column - previous <= 3:
            if share[column] > edges[-1][0]:
                edges[-1] = (float(share[column]), column)
        else:
            edges.append((float(share[column]), column))
        previous = column
    best: Optional[Tuple[float, int, int]] = None
    for index, (left_share, left) in enumerate(edges):
        for right_share, right in edges[index + 1:]:
            span, centre = (right - left) / width, (left + right + 2) / 2 / width
            if (INNER_WIDTH_RANGE[0] <= span <= INNER_WIDTH_RANGE[1]
                    and abs(centre - 0.5) <= INNER_CENTRE_TOLERANCE
                    and (best is None or left_share + right_share > best[0])):
                best = (left_share + right_share, left, right)
    if best is None or len(edges) - 2 > INNER_MAX_OTHER_EDGES:
        return None
    return (best[1] + 1) / width, (best[2] + 1) / width


def read_small_frames(input_path: Path, duration: float) -> Optional[np.ndarray]:
    """One grey frame a second of ``input_path`` at INNER_PICTURE_SIZE, or None when it cannot be read."""
    from .frame_pack import fast_decode_input_args, get_clip_frame_pack

    out_w, out_h = INNER_PICTURE_SIZE
    if Path(input_path).is_file():
        pack = get_clip_frame_pack(input_path, create=False)
        if pack is not None and pack.count >= INNER_MIN_FRAMES:
            sampled = pack.sample_grey(
                max_frames=max(INNER_MIN_FRAMES, int(round(duration)) + 1),
                max_fps=1.0,
                out_width=out_w,
                out_height=out_h,
            )
            if len(sampled) >= INNER_MIN_FRAMES:
                return sampled
    try:
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", *fast_decode_input_args(), "-i", str(input_path), "-an", "-sn",
             "-vf", f"fps=1,scale={out_w}:{out_h},format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=max(60, int(duration * 2)),
        )
    except Exception:  # noqa: BLE001 - the plan stands as it is
        return None
    count = len(result.stdout) // (out_w * out_h) if result.returncode == 0 else 0
    if count < INNER_MIN_FRAMES:
        return None
    return np.frombuffer(result.stdout[:count * out_w * out_h], dtype=np.uint8).reshape(count, out_h, out_w)


def keep_crops_inside_picture(
    plan: List[Dict[str, Any]], frames: Optional[np.ndarray], share: float,
) -> List[Dict[str, Any]]:
    """``plan`` with each full-height crop kept inside the portrait picture its shot shows, if any.

    ``frames`` are ``read_small_frames`` of the clip (one a second), ``share`` the crop's width as a share of
    the source's. A shot too short to judge alone uses what the whole clip shows. A ``cover`` crop is moved
    inside the picture. A tracked ``face`` crop has no room to follow anyone in a picture about as wide as
    itself, and following a face near its edge shows the bar beside it: it becomes a still crop inside.
    """
    if frames is None or not 0 < share < 1 or not any(shot["kind"] in ("cover", "face") for shot in plan):
        return plan
    whole = inner_picture(frames)
    kept = []
    for shot in plan:
        if shot["kind"] not in ("cover", "face"):
            kept.append(shot)
            continue
        mine = frames[int(math.ceil(float(shot["start"]))):int(math.floor(float(shot["end"]))) + 1]
        inner = inner_picture(mine) if len(mine) >= INNER_MIN_FRAMES else whole
        if inner is None:
            kept.append(shot)
            continue
        left, right = inner
        wanted = float(shot.get("x", shot.get("fill_x", 0.5)))
        if right - left >= share:
            centre = min(max(wanted, left + share / 2), right - share / 2)
        else:
            centre = (left + right) / 2
        inside = {"x": centre, "fill_x": centre, "inner_picture": [round(left, 4), round(right, 4)]}
        shot = {key: value for key, value in shot.items() if key != "path"}
        if shot["kind"] == "face":
            if right - left > share * INNER_TRACKING_ROOM:
                kept.append(shot)          # a picture wide enough to follow somebody in
            else:
                kept.append({**shot, **inside, "kind": "cover"})
        else:
            kept.append({**shot, **inside} if abs(centre - wanted) > 1e-4 else shot)
    return kept





def zoomed_fit_windows(rows: Sequence[Dict[str, Any]], width: int) -> List[Tuple[float, float, float, float]]:
    """The columns of fitted shots that are zoomed to a part of the frame, like ``crop_windows``: they cut what lies
    outside, as a crop does. One that moves (its left edge is a filter expression) shows no column all the time."""
    return [
        (float(row["start"]), float(row["end"]), row["crop"][0] / width, (row["crop"][0] + row["crop"][2]) / width)
        for row in rows if row["kind"] == "fit" and row.get("crop") and row["crop"][2] < 0.98 * width
        and isinstance(row["crop"][0], (int, float))
    ]


def crop_windows(plan: List[Dict[str, Any]], share: float, width: int) -> List[Tuple[float, float, float, float]]:
    """The columns each full-height crop of ``plan`` shows: (start, end, left, right), 0-1 of the source width.

    ``share`` is the crop's width as a share of the source's. For whoever needs to know what a crop cuts
    (``media.source_captions.cut_intervals``). A tracked face crop moves, so it counts as a little narrower
    than it is, around where the shot's people are. A crop that follows people (``path``, pixels of the
    ``width``-wide source) counts with the columns it shows from beginning to end, if there are any.
    """
    windows = []
    for shot in plan:
        if shot["kind"] not in ("cover", "face") or not 0 < share < 1:
            continue
        centre = min(max(float(shot.get("x", shot.get("fill_x", 0.5))), share / 2), 1 - share / 2)
        if shot.get("path"):
            lefts = [left / width for _, left in shot["path"]]
            if max(lefts) < min(lefts) + share:
                windows.append((float(shot["start"]), float(shot["end"]), max(lefts), min(lefts) + share))
            continue
        half = share / 2 - (FACE_CROP_DRIFT if shot["kind"] == "face" else 0.0)
        windows.append((float(shot["start"]), float(shot["end"]), centre - half, centre + half))
    return windows


def cover_windows(plan: List[Dict[str, Any]], width: int, crop_w: int) -> List[FitWindow]:
    """Full-height 9:16 crops (start, end, crop_w, x) for the plan's ``cover`` shots, centred on their ``x``.

    ``x`` is an expression of time where the crop follows the shot's people (``people_path``)."""
    if crop_w >= width:
        return []
    return [
        (shot["start"], shot["end"], crop_w,
         build_smooth_pan_expression(shot["path"]) if shot.get("path") else
         clamp_even(int(float(shot["x"]) * width - crop_w / 2), 0, width - crop_w))
        for shot in plan if shot["kind"] == "cover"
    ]


def aimed_windows(plan: List[Dict[str, Any]], width: int) -> List[FitWindow]:
    """The windows of the shots that ``media.aim`` shows smaller, and moves along with what they show."""
    windows: List[FitWindow] = []
    for shot in plan:
        if shot["kind"] != "fit" or not shot.get("window"):
            continue
        level, place = shot["window"]
        crop_w = round_to_even(int(width * level))
        if crop_w >= width:
            windows.append((shot["start"], shot["end"], None, 0))
        else:
            windows.append((shot["start"], shot["end"], crop_w, build_smooth_pan_expression(place)
                            if isinstance(place, list) else clamp_even(int(place), 0, width - crop_w)))
    return windows


def build_fit_layers(
    fit_intervals: List[Tuple[float, float]],
    windows: Optional[List[FitWindow]] = None,
    source: Optional[Tuple[int, int]] = None,
) -> List[Tuple[str, List[Tuple[float, float]]]]:
    """Fitted foreground layers as (filter chain, intervals), one per crop size.

    ``source`` is the picture's width and height, needed where a window moves (``cover_windows``).
    """
    if not windows:
        return [(FIT_CHAIN, fit_intervals)]
    layers = []
    for crop_w in sorted({w for _, _, w, _ in windows}, key=lambda w: w or 0):
        mine = [window for window in windows if window[2] == crop_w]
        intervals = [(start, end) for start, end, _, _ in mine]
        if crop_w is None:
            layers.append((FIT_CHAIN, intervals))
            continue
        x_expr = str(mine[-1][3])
        for _, end, _, x in reversed(mine[:-1]):
            x_expr = f"if(lt(t\\,{end:.3f})\\,{x}\\,{x_expr})"
        sharpen = f"{UPSCALE_SHARPEN_FILTER}," if crop_w < 1080 else ""
        if source and any(isinstance(x, str) for _, _, _, x in mine):
            width, height = source
            tall = min(1920, round_to_even(int(round(1080 * height / crop_w))))
            tall = 1920 if tall >= 1890 else tall        # a 9:16 crop is a pixel or two off, which is more of a small picture
            layers.append((
                f"{precision_crop(width, height, crop_w, height, x_expr)},"
                f"scale=1080:{tall}:flags=lanczos,{sharpen}setsar=1",
                intervals,
            ))
            continue
        layers.append((
            f"crop={crop_w}:ih:x='{x_expr}':y=0,scale=1080:-2:flags=lanczos,{sharpen}setsar=1",
            intervals,
        ))
    return layers


def _enable_expr(intervals: List[Tuple[float, float]]) -> str:
    if not intervals:
        return "0"
    return "+".join(f"between(t\\,{a:.3f}\\,{b:.3f})" for a, b in intervals)


def _fit_overlays(base: str, layers: List[Tuple[str, List[Tuple[float, float]]]], gated: bool) -> str:
    """Chain [ft0].. into [fit0].. and overlay them on ``base`` into [vout]."""
    parts = [f"[ft{i}]{chain}[fit{i}]" for i, (chain, _) in enumerate(layers)]
    current = base
    for i, (_, intervals) in enumerate(layers):
        out = "[vout]" if i == len(layers) - 1 else f"[f{i}]"
        enable = f":enable='{_enable_expr(intervals)}'" if gated else ""
        parts.append(f"{current}[fit{i}]overlay=(W-w)/2:(H-h)/2{enable}{out}")
        current = out
    return ";".join(parts)


def _fit_background_chain(blur_sigma: Optional[int], tag: str = "", gate: str = "") -> str:
    from .common import dimmed_backdrop

    if blur_sigma is None:
        blur_sigma = FIT_BLUR if fx_env.aim_enabled() else 14
    enable = f":enable='{gate}'" if gate else ""
    return (
        f"[{tag}bgsrc]scale=270:480:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=270:480,"
        f"gblur=sigma={max(1, blur_sigma // 2)}:steps=2{enable}{dimmed_backdrop(enable)},"
        f"scale=1080:1920:flags=bilinear,setsar=1[{tag}bg];"
    )


def _fit_frame_chain(blur_sigma: Optional[int], tag: str = "") -> str:
    return (
        f"split=2[{tag}bgsrc][{tag}ftsrc];"
        f"{_fit_background_chain(blur_sigma, tag)}"
        f"[{tag}ftsrc]{FIT_CHAIN}[{tag}fit];"
        f"[{tag}bg][{tag}fit]overlay=(W-w)/2:(H-h)/2"
    )


def build_full_frame_filter(
    blur_sigma: Optional[int] = None, fit_windows: Optional[List[FitWindow]] = None,
    source: Optional[Tuple[int, int]] = None,
) -> str:
    """Preserve the complete source on a vertical canvas, without a crop branch.

    ``fit_windows`` (see ``plan_fit_windows``) enlarges content whose detail
    leaves empty margins; without them the whole frame is letterboxed.
    """
    if not fit_windows:
        return f"[0:v]{_fit_frame_chain(blur_sigma)}[vout]"
    background = _fit_background_chain(blur_sigma)
    # Nothing but the fit is shown here, so the last window stays on to the
    # final frame even if the stream runs past the probed duration.
    last = max(range(len(fit_windows)), key=lambda i: fit_windows[i][1])
    fit_windows = [
        (start, max(end, 1e6) if i == last else end, crop_w, x)
        for i, (start, end, crop_w, x) in enumerate(fit_windows)
    ]
    layers = build_fit_layers([(0.0, fit_windows[last][1])], fit_windows, source)
    sources = "".join(f"[ft{i}]" for i in range(len(layers)))
    return (
        f"[0:v]split={1 + len(layers)}[bgsrc]{sources};"
        f"{background}"
        + _fit_overlays("[bg]", layers, gated=len(layers) > 1)
    )


def build_vertical_compositor_filter(
    crop_chain: str,
    face_intervals: List[Tuple[float, float]],
    fit_intervals: List[Tuple[float, float]],
    blur_sigma: Optional[int] = None,
    fit_windows: Optional[List[FitWindow]] = None,
    source: Optional[Tuple[int, int]] = None,
) -> str:
    """filter_complex switching between a tracked face crop and a blurred-
    background full-frame fit over time. Produces a labelled [vout] stream.

    Render the active branch per shot when the intervals partition the
    clip. Windowed zooms and irregular plans use the gated layers below.
    """
    if not fit_windows and face_intervals and fit_intervals:
        spans = sorted(
            [(a, b, False) for a, b in face_intervals]
            + [(a, b, True) for a, b in fit_intervals]
        )

        graph = render_layout_spans(spans, crop_chain, lambda tag: _fit_frame_chain(blur_sigma, tag))
        if graph:
            return graph

    face_en = _enable_expr(face_intervals)
    fit_en = _enable_expr(fit_intervals)
    head = _fit_background_chain(blur_sigma, gate=fit_en) + f"[crsrc]{crop_chain}[face];"
    if not fit_windows:
        return (
            "[0:v]split=3[bgsrc][crsrc][ftsrc];"
            f"{head}"
            f"[ftsrc]{FIT_CHAIN}[fit];"
            f"[bg][face]overlay=0:0:enable='{face_en}'[t1];"
            f"[t1][fit]overlay=(W-w)/2:(H-h)/2:enable='{fit_en}'[vout]"
        )
    layers = build_fit_layers(fit_intervals, fit_windows, source)
    sources = "".join(f"[ft{i}]" for i in range(len(layers)))
    return (
        f"[0:v]split={2 + len(layers)}[bgsrc][crsrc]{sources};"
        f"{head}"
        f"[bg][face]overlay=0:0:enable='{face_en}'[t1];"
        + _fit_overlays("[t1]", layers, gated=True)
    )


def _described(
    kind: str, video_filter: str, mode: str, caption_y: Optional[float]
) -> Dict[str, Any]:
    return {
        "kind": kind,
        "video_filter": video_filter,
        "mode": mode,
        "caption_y": caption_y,
    }


def build_vertical_filter_plan(
    input_path: Path,
    width: int,
    height: int,
    speaker_turns: Optional[List[Dict[str, Any]]] = None,
    speaker_words: Optional[List[Dict[str, Any]]] = None,
    report: Optional[Dict[str, Any]] = None,
    allow_kenburns: bool = True,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    captions_below: float = 0.0,
    recording: Optional[Path] = None,
) -> Tuple[str, str, Optional[float]]:
    """Build the 9:16 reframing filter for the default vertical mode.

    Returns (filter, mode, caption_y). mode 'vf' is a simple crop chain; mode
    'complex' is a filter_complex producing [vout]. caption_y is a 0-1 output
    fraction that keeps captions off the detected face, or None to keep the
    template default. ``report["kind"]`` receives the layout kind.

    ``allow_kenburns=False`` (the dynamic-edits render path) leaves the slow
    punch-in out of the plan: fx-core draws an editable push instead, so a clip
    has exactly one zoom source. ``report["kenburns_eligible"]`` then says
    whether the legacy plan would have used it.
    """
    extra: Dict[str, Any] = {}
    if not allow_kenburns:
        extra["allow_kenburns"] = False
    if keep_ranges and len(keep_ranges) >= 2:
        extra["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            extra["output_offsets"] = output_offsets
    elif clip_duration is not None:
        extra["clip_start"] = clip_start
        extra["clip_duration"] = clip_duration
    if captions_below:
        extra["captions_below"] = captions_below
    if recording is not None:
        extra["recording"] = recording
    described = describe_vertical_layout(
        input_path, width, height, speaker_turns, speaker_words,
        **extra,
    )
    if report is not None:
        report["kind"] = described["kind"]
        if described.get("foregrounds"):
            report["foregrounds"] = described["foregrounds"]
        if "kenburns_eligible" in described:
            report["kenburns_eligible"] = described["kenburns_eligible"]
        if described.get("hook_center_y") is not None:
            report["hook_center_y"] = described["hook_center_y"]
        if described.get("panel_windows"):
            report["panel_windows"] = described["panel_windows"]
        if described.get("interview_segments"):
            # Per-shot kinds (pair / single / fit, stage-1 seconds): the dynamic-edits caption rows, and the studio's.
            report["interview_segments"] = described["interview_segments"]
        if described.get("gaming"):
            report["gaming"] = described["gaming"]
        if described.get("game"):
            report["game"] = True
        if described.get("words_panel"):
            report["words_panel"] = True
        if described.get("letterbox"):
            report["letterbox"] = described["letterbox"]
        if described.get("crop_windows"):
            report["crop_windows"] = described["crop_windows"]
        if described.get("camera_boxes"):
            # Camera insets (x0, y0, x1, y1 of the source frame): painting the source's captions out skips them.
            report["camera_boxes"] = described["camera_boxes"]
    return described["video_filter"], described["mode"], described["caption_y"]


def describe_vertical_layout(
    input_path: Path,
    width: int,
    height: int,
    speaker_turns: Optional[List[Dict[str, Any]]] = None,
    speaker_words: Optional[List[Dict[str, Any]]] = None,
    allow_kenburns: bool = True,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    captions_below: float = 0.0,
    recording: Optional[Path] = None,
) -> Dict[str, Any]:
    """The clip's 9:16 plan (``_describe_vertical_layout``), made on the picture without its black bars.

    A source with a film look carries black bars at the top and bottom of every frame. They are measured
    (``letterbox.detect_letterbox``), the layout is planned on the picture between them, and the plan
    starts with the crop that removes them, so it applies to the uncropped clip and the studio can replay
    it. ``letterbox`` in the result holds the (top, bottom) rows removed. A clip without bars, or one
    whose bars cannot be measured, is planned as it is.
    """
    from .letterbox import cropped_copy, detect_letterbox, plan_on_picture

    extra: Dict[str, Any] = {} if allow_kenburns else {"allow_kenburns": False}
    multi_ranges = keep_ranges if (keep_ranges and len(keep_ranges) >= 2) else None
    slice_only: Dict[str, Any] = {}
    if multi_ranges is not None:
        slice_only["keep_ranges"] = multi_ranges
        if output_offsets is not None:
            slice_only["output_offsets"] = output_offsets
        lb_dur = (
            max(0.0, float(output_offsets[-1]) + multi_ranges[-1][1] - multi_ranges[-1][0])
            if output_offsets is not None and len(output_offsets) == len(multi_ranges)
            else rendered_ranges_duration(multi_ranges)
        )
        lb_kwargs: Dict[str, Any] = {
            "clip_duration": lb_dur,
            "keep_ranges": multi_ranges,
        }
        if output_offsets is not None:
            lb_kwargs["output_offsets"] = output_offsets
    elif clip_duration is not None:
        slice_only["clip_start"] = clip_start
        slice_only["clip_duration"] = clip_duration
        lb_kwargs = {"clip_start": clip_start, "clip_duration": clip_duration}
    else:
        lb_kwargs = {}
    extra.update(slice_only)

    try:
        bars = detect_letterbox(input_path, width, height, **lb_kwargs, **({"captions_below": captions_below} if captions_below else {}),
                                **({"recording": recording} if recording is not None else {}))
    except Exception as exc:  # noqa: BLE001 - the clip is planned with its bars
        logger.warning("Letterbox check failed (%s); planning the whole frame", exc)
        bars = None
    slides: List[Any] = []
    if not bars and (beside := _words_beside_a_film(input_path, width, height, lb_kwargs)):
        return beside
    if not bars:
        described = _describe_vertical_layout(input_path, width, height, speaker_turns, speaker_words, slides_out=slides, **extra)
        described = revealed(described, input_path, width, height, lb_kwargs.get("clip_duration"), speaker_words or (), slice_only)
        return _with_slides(_without_leftovers(described, input_path, width, height, lb_kwargs, said=bool(speaker_words)), slides)
    top, bottom = bars
    picture_h = height - top - bottom
    with tempfile.TemporaryDirectory(prefix="supoclip_letterbox_") as scratch:
        picture = Path(scratch) / "picture.mp4"
        if not cropped_copy(input_path, picture, width, picture_h, top, **slice_only):
            return _describe_vertical_layout(input_path, width, height, speaker_turns, speaker_words, **extra)
        # ``picture`` already holds only the clip's kept slice(s), so plan on it from t=0.
        pic_extra = {} if allow_kenburns else {"allow_kenburns": False}
        described = _describe_vertical_layout(picture, width, picture_h, speaker_turns, speaker_words, slides_out=slides, **pic_extra)
        described = revealed(described, picture, width, picture_h, None, speaker_words or (), {})
        described = dict(_with_slides(_without_leftovers(described, picture, width, picture_h, {}, said=bool(speaker_words)), slides))
    if described.get("kind") == "gaming":
        # A game's own subtitles can sit in a bar, and the gameplay layout leaves captions off for the
        # lines they carry. Cutting the bar would leave those lines with neither.
        return _describe_vertical_layout(input_path, width, height, speaker_turns, speaker_words, **extra)
    described["video_filter"] = plan_on_picture(described["video_filter"], described["mode"], width, picture_h, top)
    described["letterbox"] = [top, bottom]
    if described.get("camera_boxes"):
        # Measured on the picture between the bars: back to rows of the whole frame.
        described["camera_boxes"] = [
            [x0, round((top + y0 * picture_h) / height, 4), x1, round((top + y1 * picture_h) / height, 4)]
            for x0, y0, x1, y1 in described["camera_boxes"]
        ]
    logger.info("Letterbox bars removed before layout: %d px top, %d px bottom", top, bottom)
    return described


def _words_beside_a_film(input_path: Path, width: int, height: int, slice_kwargs: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The layout of ``media/side_panel.py`` where the clip shows a film beside a panel with words on it, else None."""
    from . import side_panel

    if not fx_env.aim_enabled():
        return None
    try:
        found = side_panel.choose(input_path, width, height, **slice_kwargs)
        if found is None:
            return None
        duration = float(slice_kwargs["clip_duration"]) if slice_kwargs.get("clip_duration") is not None else ffprobe_duration(input_path)
    except Exception as exc:  # noqa: BLE001 - then the clip is framed like any other
        logger.warning("side_panel_failed error=%s", type(exc).__name__)
        return None
    result = _described("stack", found["video_filter"], "complex", found["caption_y"])
    result["foregrounds"] = [dict(foreground(0, duration, "stack", "words_beside_film", 1920), panels=found["crops"])]
    result["words_panel"] = True
    return result


def _slides(plan: List[Dict[str, Any]], input_path: Path, cuts: List[float], width: int, height: int,
            slice_kwargs: Dict[str, Any]) -> List[Any]:
    """The slides and drawings among the fitted shots, taken apart and set large, or the cover that a recording shows
    all the time (``media.slides``)."""
    from .frame_pack import get_clip_frame_pack
    from .slides import cover_of, slides_of

    if not fx_env.aim_enabled() or not plan:
        return []
    try:
        pack = get_clip_frame_pack(input_path, **slice_kwargs)
        if pack is None or not pack.count:
            return []
        cover = cover_of(pack.frames, plan[-1]["end"], width, height) if plan[0]["start"] < 0.05 else None
        if cover:
            logger.info("One picture from start to end, set as a card: %s", cover.blocks)
            return [cover]
        if not any(shot["kind"] == "fit" for shot in plan):
            return []
        times = [(index + 0.5) / pack.fps for index in range(pack.count)]
        found = slides_of(plan, cuts, pack.frames, times, width, height)
    except Exception as exc:  # noqa: BLE001 - they stay fitted
        logger.warning("slides_failed error=%s", type(exc).__name__, exc_info=True)
        return []
    if found:
        logger.info("Slides set anew: %s", [(round(slide.start, 1), round(slide.end, 1), slide.blocks) for slide in found])
    return found


def _with_slides(described: Dict[str, Any], slides: Sequence[Any]) -> Dict[str, Any]:
    from .slides import with_slides

    if not slides or described.get("kind") in ("gaming", "reaction", "stack", "overlap"):
        return described
    graph, mode = with_slides(described["video_filter"], described["mode"], slides)
    rows: List[Dict[str, Any]] = []
    for row in described.get("foregrounds") or []:
        pieces = [(row["start"], row["end"])]
        for slide in slides:
            pieces = [part for a, b in pieces for part in ((a, min(b, slide.start)), (max(a, slide.end), b)) if part[1] - part[0] > 0.01]
        rows += [{**row, "start": a, "end": b} for a, b in pieces]
    rows += [{**foreground(slide.start, slide.end, "slide", "cover" if slide.cover else "slide", CANVAS_HEIGHT),
              **({"card": list(slide.blocks[0][1])} if slide.cover else {})} for slide in slides]
    return {**described, "video_filter": graph, "mode": mode, "foregrounds": sorted(rows, key=lambda row: row["start"])}


def _centred(plan: List[Dict[str, Any]], input_path: Path, width: int, height: int, crop_w: int, slice_kwargs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The plan without a small speaker at the edge of a crop (``media.near``), and with crops that go along when the camera swings (``media.swing``)."""
    from .source_captions import _clip_moment_to_source_time

    if not fx_env.aim_enabled() or crop_w >= width:
        return plan
    try:
        from .near import centred
        from .swing import with_swings

        where = {key: slice_kwargs[key] for key in ("clip_start", "keep_ranges", "output_offsets") if slice_kwargs.get(key)}

        def to_source(t: float) -> float:
            return _clip_moment_to_source_time(t, **where)

        return with_swings(input_path, centred(input_path, plan, width, height, crop_w, to_source), width, crop_w, to_source)
    except Exception as exc:  # noqa: BLE001 - the plan stands as it is
        logger.warning("near_centred_failed error=%s", type(exc).__name__, exc_info=True)
        return plan


def _nearer(described: Dict[str, Any], plan: Sequence[Dict[str, Any]], input_path: Path, width: int, height: int, crop_w: int,
            slice_kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """The layout with a closer crop where somebody stands small and alone in a wide shot (``media.near``)."""
    from .source_captions import _clip_moment_to_source_time

    if not fx_env.aim_enabled() or crop_w >= width or described.get("kind") not in ("crop", "compositor"):
        return described
    try:
        from .near import find, with_near

        where = {key: slice_kwargs[key] for key in ("clip_start", "keep_ranges", "output_offsets") if slice_kwargs.get(key)}
        shots = find(input_path, plan, width, height, crop_w, lambda t: _clip_moment_to_source_time(t, **where))
        graph, mode = with_near(described["video_filter"], described["mode"], shots)
        return {**described, "video_filter": graph, "mode": mode}
    except Exception as exc:  # noqa: BLE001 - the wider crop stands
        logger.warning("near_failed error=%s", type(exc).__name__, exc_info=True)
        return described


def _without_leftovers(described: Dict[str, Any], input_path: Path, width: int, height: int, slice_kwargs: Dict[str, Any],
                       said: bool = True) -> Dict[str, Any]:
    """The layout with a closer crop where it cut through a name plate or a banner of the wide video (``media.leftovers``).
    ``said``: somebody speaks, so lines of text are subtitles, which are dealt with when the captions are made."""
    from .fleece import model_key
    from .frame_pack import get_clip_frame_pack

    if not fx_env.aim_enabled() or not model_key() or width * 16 <= height * 9:
        return described
    try:
        from .face_detection import open_yunet_detector
        from .gaming_layout import picture_cuts
        from .layout_check import drawn
        from .leftovers import filled, find, with_over
        from .near import with_near

        detector, pack = open_yunet_detector(), get_clip_frame_pack(input_path, **slice_kwargs)
        if detector is None or pack is None or not pack.count:
            return described
        duration = pack.count / pack.fps
        shots = filled(described, picture_cuts(input_path, duration, slice_kwargs), duration)
        phone = drawn(described["video_filter"], described["mode"], pack.frames, pack.fps, width, height) if shots else None
        if phone is None:
            return described
        closer, over = find(phone, pack.fps, shots, height, detector.detect, key=model_key(), model=fx_env.aim_model(), said=said)
        graph, mode = with_over(*with_near(described["video_filter"], described["mode"], closer, "lo"), over)
        return {**described, "video_filter": graph, "mode": mode}
    except Exception as exc:  # noqa: BLE001 - the rest of the plate stays
        logger.warning("leftovers_failed error=%s", type(exc).__name__, exc_info=True)
        return described


def _swings(input_path: Path, slice_kwargs: Dict[str, Any]) -> Any:
    """How the camera turned (``media.handheld``), measured when a shot asks for it, once."""
    from functools import lru_cache

    from . import handheld
    from .frame_pack import get_clip_frame_pack

    @lru_cache(maxsize=1)
    def measured() -> Any:
        try:
            pack = get_clip_frame_pack(input_path, sample_fps=handheld.SWING_FPS, proc_width=handheld.SWING_WIDTH, **slice_kwargs)
            return handheld.swings(pack.frames, pack.fps) if pack is not None and pack.count else handheld.STILL
        except Exception as exc:  # noqa: BLE001 - then it is held to stand still
            logger.warning("swings_failed error=%s", type(exc).__name__)
            return handheld.STILL

    return measured


def _aimed(plan: List[Dict[str, Any]], input_path: Path, cuts: List[float], width: int, crop_w: int,
           faces: List[Tuple[float, Any]], words: List[Dict[str, Any]], slice_kwargs: Dict[str, Any],
           away: Optional[List[Tuple[float, float]]] = None, why: str = "") -> List[Dict[str, Any]]:
    """The plan with its faceless crops placed on what each shot is about (``media.aim``), or as it is. ``away`` receives
    where a speaker is while their face is not found."""
    from .fleece import model_key
    from .frame_pack import get_clip_frame_pack

    if crop_w >= width or not fx_env.aim_enabled() or not model_key() or not plan:
        return plan
    try:
        from .aim import aim

        pack = get_clip_frame_pack(input_path, **slice_kwargs)
        if pack is None or not pack.count:
            return plan
        times = [(index + 0.5) / pack.fps for index in range(pack.count)]
        cuts = sorted([*cuts, *new_passages(plan, cuts, slice_kwargs.get("keep_ranges"), slice_kwargs.get("output_offsets"))])
        aimed = aim(plan, cuts, pack.frames, times, width, crop_w, faces=faces, words=words,
                    key=model_key(), model=fx_env.aim_model(), effort=fx_env.aim_effort(), found_away=away,
                    joins=range_joins(slice_kwargs.get("keep_ranges"), slice_kwargs.get("output_offsets")),
                    swung=_swings(input_path, slice_kwargs), **({"why": why} if why else {}))
        return stabilize_layout_plan(aimed, cuts)
    except Exception as exc:  # noqa: BLE001 - the plan stands as it is
        logger.warning("aim_failed error=%s", type(exc).__name__, exc_info=True)
        return plan


LAYOUT_BAD = 0.4             # of the clip: a layout in panels that shows the wrong thing for so long is not taken

LAYOUT_LOST = 0.8            # the same where the wrong shots can be shown as the scene plan has them


def _bad_shots(described: Dict[str, Any], input_path: Path, cuts: Sequence[float], duration: float, words: Sequence[Dict[str, Any]],
               width: int, height: int, slice_kwargs: Dict[str, Any], plan: Sequence[Dict[str, Any]] = ()) -> List[Tuple[float, float]]:
    """Where a layout in panels shows the wrong thing (``media.layout_check``), or less than the crops of the scene ``plan`` do.
    Empty when nobody can look."""
    from .fleece import model_key
    from .frame_pack import get_clip_frame_pack

    if not fx_env.aim_enabled() or not model_key():
        return []
    if (described.get("gaming") or {}).get("commented"):
        return []           # whatever the film shows at the moment: every other layout cuts through who talks about it
    try:
        from .layout_check import CALL_NOTE, bad_shots, silent_panels

        pack = get_clip_frame_pack(input_path, **slice_kwargs)
        if pack is None or not pack.count:
            return []
        other = _plan_graph(_plan_pieces([(0.0, duration)], plan), width, height, round_to_even(height * 9 / 16))[0] if plan else None
        silent = silent_panels(described, cuts, duration, words) if plan else []
        bad = bad_shots(described, cuts, pack.frames, pack.fps, duration, words, width, height, key=model_key(), model=fx_env.aim_model(), other=other,
                        note=CALL_NOTE if _is_call(described) else "")
        return sorted({*bad, *silent})
    except Exception as exc:  # noqa: BLE001 - the layout stands
        logger.warning("layout_check_failed error=%s", type(exc).__name__, exc_info=True)
        return []


def _labelled(words: Optional[Sequence[Mapping[str, Any]]]) -> List[Any]:
    """The words when anybody knows who says them, for the layouts that follow the voices."""
    return list(words or ()) if any(word.get("speaker") for word in words or ()) else []


def _is_call(described: Dict[str, Any]) -> bool:
    """Whether a panel layout is that of a video call with several callers (``gaming_layout._callers``)."""
    return bool((described.get("gaming") or {}).get("call"))


def _holds(described: Dict[str, Any], bad: Sequence[Tuple[float, float]], duration: float, most: float = LAYOUT_BAD) -> bool:
    share = sum(b - a for a, b in bad) / max(duration, 0.1)
    if share > most:
        logger.info("Layout not taken: %s shows the wrong thing for %.0f%% of the clip", described.get("kind"), 100 * share)
    return share <= most


def _plan_pieces(spans: Sequence[Tuple[float, float]], plan: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The shots of the scene plan within ``spans``, each as a crop or a window that stands on its own."""
    pieces: List[Dict[str, Any]] = []
    for low, high in spans:
        for shot in plan:
            start, end = max(low, float(shot["start"])), min(high, float(shot["end"]))
            if end - start > 0.01:
                piece = {**shot, "start": start, "end": end}
                if shot["kind"] == "face":
                    piece = {"start": start, "end": end, "kind": "cover", "reason": "confident_subject", "x": shot.get("x", shot.get("fill_x", 0.5))}
                pieces.append(piece)
    return pieces


def _plan_graph(pieces: Sequence[Dict[str, Any]], width: int, height: int, crop_w: int) -> Tuple[str, List[FitWindow]]:
    windows = sorted([(p["start"], p["end"], None, 0) for p in pieces if p["kind"] == "fit" and not p.get("window")]
                     + cover_windows(list(pieces), width, crop_w) + aimed_windows(list(pieces), width), key=lambda window: window[0])
    return build_full_frame_filter(fit_windows=windows, source=(width, height)), windows


def _mended(described: Dict[str, Any], bad: Sequence[Tuple[float, float]], plan: Sequence[Dict[str, Any]], duration: float,
            width: int, height: int, crop_w: int) -> Dict[str, Any]:
    """A layout whose ``bad`` shots show the scene plan's crops instead."""
    from .layout_check import without
    from .mixed_layout import _add_layer

    pieces = _plan_pieces(bad, plan)
    if not pieces:
        return described
    graph, windows = _plan_graph(pieces, width, height, crop_w)
    base = described["video_filter"] if described["mode"] != "vf" else f"[0:v]{described['video_filter']}[vout]"
    head, _, tail = base.rpartition("[vout]")
    layered = _add_layer(f"{head}[shotmended_base]{tail}", {"video_filter": graph}, "mended", [(p["start"], p["end"]) for p in pieces], False, duration)
    fits = [{"start": p["start"], "end": p["end"], "kind": "fit" if p["kind"] == "fit" else "single", "reason": p.get("reason", "cover")} for p in pieces]
    spans = [(p["start"], p["end"]) for p in pieces]
    rows = scene_foregrounds(pieces, windows, width, height)
    out = {**described, "video_filter": layered, "mode": "complex"}
    out["foregrounds"] = sorted(without(described.get("foregrounds") or [], spans) + rows, key=lambda row: row["start"])
    if described.get("interview_segments"):
        out["interview_segments"] = sorted(without(described["interview_segments"], spans) + fits, key=lambda row: row["start"])
    if described.get("panel_windows"):
        left = without([{"start": a, "end": b} for a, b in described["panel_windows"]], spans)
        out["panel_windows"] = [(row["start"], row["end"]) for row in left]
        if not left:
            del out["panel_windows"]
    return out


_GAMING_ALTERNATE = re.compile(r"\[gm_fit\][^;\[\]]*\[gm_alt\]")


def _aimed_spans(spans: Sequence[Tuple[float, float]], input_path: Path, width: int, height: int, duration: float,
                 words: List[Dict[str, Any]], slice_kwargs: Dict[str, Any], why: str = "") -> List[Dict[str, Any]]:
    """A scene plan for ``spans`` alone, aimed at what matters in them; the middle where nobody can look."""
    plan = [{"start": a, "end": b, "kind": "cover", "reason": "camera_absent", "x": 0.5, "fill_x": 0.5} for a, b in spans]
    try:
        from .gaming_layout import picture_cuts

        cuts = picture_cuts(input_path, duration, slice_kwargs)
    except Exception as exc:  # noqa: BLE001 - whole stretches are looked at instead
        logger.debug("No cuts for the stretches without a camera (%s)", exc)
        cuts = []
    return _aimed(plan, input_path, cuts, width, round_to_even(height * 9 / 16), [], words, slice_kwargs, why=why)


def _aimed_alternate(gaming: Dict[str, Any], input_path: Path, width: int, height: int, duration: float,
                     words: List[Dict[str, Any]], slice_kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """The seconds of a screen recording without its camera (a chart, a full-screen shot) placed like any other shot,
    instead of cut out of the middle. ``gaming`` as it was when nothing says better."""
    spans = [(a, b) for a, b in (gaming.get("gaming") or {}).get("fallback_ranges") or () if b - a > 0.2]
    if not spans or not _GAMING_ALTERNATE.search(gaming["video_filter"]):
        return gaming
    aimed = _aimed_spans(spans, input_path, width, height, duration, words, slice_kwargs)
    if not any(entry.get("aimed") for entry in aimed):
        return gaming
    windows = sorted(cover_windows(aimed, width, round_to_even(height * 9 / 16)) + aimed_windows(aimed, width))
    graph = build_full_frame_filter(fit_windows=windows, source=(width, height))
    graph = graph.replace("[0:v]", "[gm_fit]").replace("[vout]", "[gm_alt]")
    return {**gaming, "video_filter": _GAMING_ALTERNATE.sub(lambda _: graph, gaming["video_filter"], count=1)}


def _describe_vertical_layout(
    input_path: Path,
    width: int,
    height: int,
    speaker_turns: Optional[List[Dict[str, Any]]] = None,
    speaker_words: Optional[List[Dict[str, Any]]] = None,
    allow_kenburns: bool = True,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    slides_out: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    """Same plan as ``build_vertical_filter_plan``, plus a layout ``kind``. ``slides_out`` receives the shots that
    ``media.slides`` sets anew; ``_with_slides`` lays them over the plan.

    With ``allow_kenburns=False`` the two Ken Burns sites keep the plain chain
    and the result gains ``kenburns_eligible`` (True where the punch-in would
    have been used). The default leaves the plan and its keys unchanged.

    Kinds the editor keeps whole are ``reaction`` (reactor above the source),
    ``stack`` (side-by-side call tiles), ``overlap`` (two speakers at once)
    and ``interview`` (per shot: two people stacked, one cropped tight, or
    the full frame; see ``interview_layout``).
    ``crop``, ``speaker``, ``solo``, ``stage``, ``fit`` and ``compositor``
    stay on the editor's vertical or original crop.

    All-face clips use a face-aware layout when the subject would otherwise
    sit low in a full-height crop (stacked call tiles, a tight crop on one
    person, a wider stage for a small webcam face, or the whole gallery).
    Well-framed closeups keep the tracked crop.
    Clips containing content shots use the scene-aware compositor so tweets /
    graphs / slides are shown in full. With diarized speaker turns, multi-person
    wide shots that are not a video-call grid cut to whoever is talking.
    """
    from .talking_head_layout import (
        caption_y_below_subject,
        choose_talking_head_layout,
        dominant_face_bottom,
    )

    crop_w, crop_h = compute_vertical_crop_dims(width, height)
    multi_ranges = keep_ranges if (keep_ranges and len(keep_ranges) >= 2) else None
    if multi_ranges is not None:
        if output_offsets is not None and len(output_offsets) == len(multi_ranges):
            duration = max(0.0, float(output_offsets[-1]) + multi_ranges[-1][1] - multi_ranges[-1][0])
        else:
            duration = rendered_ranges_duration(multi_ranges)
        slice_kwargs: Dict[str, Any] = {"keep_ranges": multi_ranges}
        if output_offsets is not None:
            slice_kwargs["output_offsets"] = output_offsets
        effective_start = multi_ranges[0][0]
    elif clip_duration is not None:
        duration = float(clip_duration)
        slice_kwargs = {"clip_start": clip_start, "clip_duration": clip_duration}
        effective_start = clip_start
    else:
        duration = ffprobe_duration(input_path)
        slice_kwargs = {}
        effective_start = 0.0

    def described(kind: str, video_filter: str, mode: str, caption_y: Optional[float],
                  eligible: bool = False) -> Dict[str, Any]:
        result = _described(kind, video_filter, mode, caption_y)
        if not allow_kenburns:
            result["kenburns_eligible"] = eligible
        return result

    def bleed_caption(samples) -> Optional[float]:
        bottom = dominant_face_bottom(samples, height)
        if bottom is None:
            return None
        adjusted = caption_y_below_subject(bottom)
        return adjusted if adjusted > 0.805 else None

    # Narrow/portrait source: no horizontal room to crop — static fit, with a
    # slow punch-in so the frame still breathes.
    if crop_w >= width:
        sx, sy, sw, sh = detect_optimal_crop_region(
            input_path, effective_start, effective_start + min(duration, 12.0)
        )
        zoom = kenburns_zoom_fragment(duration)
        if not allow_kenburns:
            return described(
                "crop", f"crop={sw}:{sh}:{sx}:{sy},{VERTICAL_SCALE_CHAIN}", "vf", None, zoom is not None
            )
        tail = zoom or VERTICAL_SCALE_CHAIN
        return _described("crop", f"crop={sw}:{sh}:{sx}:{sy},{tail}", "vf", None)

    # --- Gaming mode (GAMING_LAYOUT=auto; off by default): media/gaming_layout.py, docs/gaming-mode.md ---
    from .gaming_layout import choose_gaming_layout, not_a_game

    in_a_call = False
    gaming = (
        choose_gaming_layout(input_path, width, height, duration, **slice_kwargs)
        if slice_kwargs
        else choose_gaming_layout(input_path, width, height, duration)
    )
    if gaming:
        gaming = _aimed_alternate(gaming, input_path, width, height, duration, list(speaker_words or ()), slice_kwargs)
        result = described("gaming", gaming["video_filter"], "complex", gaming["caption_y"])
        if gaming.get("hook_center_y") is not None:
            result["hook_center_y"] = gaming["hook_center_y"]
        result["gaming"] = gaming["gaming"]
        if gaming.get("foregrounds"):
            result["foregrounds"] = gaming["foregrounds"]
        if gaming.get("camera_boxes"):
            result["camera_boxes"] = gaming["camera_boxes"]
        bad = _bad_shots(result, input_path, [], duration, speaker_words or [], width, height, slice_kwargs)
        if _holds(result, bad, duration):
            if not bad:
                return result
            aimed = _aimed_spans(bad, input_path, width, height, duration, list(speaker_words or ()), slice_kwargs)
            return _mended(result, bad, aimed, duration, width, height, round_to_even(height * 9 / 16))
        in_a_call = _is_call(result)
    # --- end gaming mode ---

    # One fast decode pass yields the face track, face boxes, scene cuts, and 1fps small frames.
    captured_small: List[np.ndarray] = []
    try:
        analyze_kwargs: Dict[str, Any] = dict(slice_kwargs)
        if analyze_vertical_clip is _DEFAULT_ANALYZE_VERTICAL_CLIP:
            analyze_kwargs["small_frames_out"] = captured_small
        analyzed = (
            analyze_vertical_clip(input_path, **analyze_kwargs)
            if analyze_kwargs
            else analyze_vertical_clip(input_path)
        )
    except Exception as exc:
        logger.warning("Clip analysis failed (%s); filling the frame from the centre", exc)
        analyzed = ([], [], [])
    track, scene_cuts = analyzed[0], analyzed[1]
    face_samples = analyzed[2] if len(analyzed) > 2 else []
    context = analyzed[3] if len(analyzed) > 3 else []
    if track and analyze_vertical_clip is _DEFAULT_ANALYZE_VERTICAL_CLIP:
        # The analysis knows a cut to a third of a second and misses some; every shot's framing starts
        # on its first frame.
        from .exact_cuts import exact_scene_cuts

        scene_cuts, track, face_samples, context = exact_scene_cuts(
            input_path, duration, scene_cuts, track, face_samples, context, width=width, **slice_kwargs
        )
    from .screen_text import FrameReader, ocr_available
    from .source_captions import _clip_moment_to_source_time

    # Frames are read (local OCR) only for shots that hint at text: a shot is shown small only when real
    # words would be lost by the crop. Each frame is read once per clip, within a budget.
    time_mapper = (
        (
            lambda m: _clip_moment_to_source_time(
                m, clip_start=effective_start, keep_ranges=multi_ranges, output_offsets=output_offsets
            )
        )
        if slice_kwargs
        else None
    )
    reader = FrameReader(input_path, time_mapper=time_mapper) if ocr_available() else None
    plan = (
        build_context_layout_plan(context, scene_cuts, duration, crop_w / width, reader)
        if context else build_layout_plan(track, scene_cuts, duration)
    )
    turned: Dict[float, float] = {}         # how wide a head is that turned away, so that all of it stays in the crop
    if context:
        away: List[Tuple[float, float]] = []
        plan = _aimed(plan, input_path, scene_cuts, width, crop_w, face_samples, speaker_words or [], slice_kwargs, away)
        if away and track:
            from .aim import along

            before, track = track, along(track, away, scene_cuts, width)
            heads = [max(boxes, key=lambda box: box[2] * box[3])[2] for _, boxes in face_samples if boxes]
            turned = {t: float(np.median(heads)) for (t, was, _), (_, now, _) in zip(before, track) if was is None and now is not None and heads}
    if slides_out is not None and context and crop_w < width:
        slides_out += _slides(plan, input_path, scene_cuts, width, height, slice_kwargs)
    if crop_w < width and face_samples:
        try:
            plan = follow_people(plan, face_samples, scene_cuts, width, crop_w)
        except Exception as exc:  # noqa: BLE001 - the plan stands as it is
            logger.warning("Following the people of wide shots failed (%s); keeping still crops", exc)
    plan = _centred(plan, input_path, width, height, crop_w, slice_kwargs)
    if context and crop_w < width and any(shot["kind"] in ("cover", "face") for shot in plan):
        try:
            small_frames = (
                np.stack(captured_small)
                if len(captured_small) >= INNER_MIN_FRAMES
                else (None if slice_kwargs else read_small_frames(input_path, duration))
            )
            plan = keep_crops_inside_picture(plan, small_frames, crop_w / width)
        except Exception as exc:  # noqa: BLE001 - the plan stands as it is
            logger.debug("Inner picture not looked for (%s)", exc)
    logger.info("Vertical scene layout: %s", [{k: v for k, v in shot.items() if k != "path"} for shot in plan])
    try:
        fit_windows = plan_fit_windows([s for s in plan if not s.get("window")], context, width, height) if context else []
    except Exception as exc:
        logger.warning("Readable fit planning failed (%s); keeping the plain fit", exc)
        fit_windows = []
    covers = cover_windows(plan, width, crop_w) + aimed_windows(plan, width)
    if covers:
        # Live footage fills the frame: a full-height crop, drawn by the same fit layers as a readable zoom.
        fit_windows = sorted((fit_windows or [
            (s["start"], s["end"], None, 0) for s in plan if s["kind"] == "fit" and not s.get("window")
        ]) + covers)
    if fit_windows:
        logger.info("Readable fit windows (start, end, crop_w, x): %s", fit_windows)
    fit_intervals = [(s["start"], s["end"]) for s in plan if s["kind"] in ("fit", "cover")]

    def mixed(result):
        from .mixed_layout import compose_mixed_shots
        try:
            return compose_mixed_shots(result, input_path, width, height, plan, scene_cuts, duration,
                                       face_samples, speaker_turns, _labelled(speaker_words), **slice_kwargs)
        except Exception as exc:
            logger.warning("Shot-local layout unavailable (%s); using the scene plan", exc)
            return result

    face_crop = None

    def with_shots(result: Dict[str, Any]) -> Dict[str, Any]:
        # A clip that switches between frame-filling crops and fitted content gets its shots, in the interview
        # layout's terms (crop or cover = "single", fit = "fit"), so the look captions sit at mid-chest on a crop
        # and below the picture of a fitted graphic instead of across it (edit_fx.caption_rows).
        if any(s["kind"] == "fit" for s in plan) and any(s["kind"] != "fit" for s in plan):
            result["interview_segments"] = [
                {"start": float(s["start"]), "end": float(s["end"]), "kind": "fit" if s["kind"] == "fit" else "single"}
                for s in plan
            ]
        if sum(s["end"] - s["start"] for s in plan if s.get("game")) > duration / 2 and not not_a_game(input_path, slice_kwargs):
            result["game"] = True
        result["foregrounds"] = scene_foregrounds(plan, fit_windows, width, height)
        for row in result["foregrounds"]:
            if row["kind"] == "face" and face_crop is not None:
                row["crop"] = face_crop
        result["crop_windows"] = crop_windows(plan, crop_w / width, width)
        if fx_env.aim_enabled():
            result["crop_windows"] += zoomed_fit_windows(result["foregrounds"], width)
        return mixed(_nearer(result, plan, input_path, width, height, crop_w, slice_kwargs))
    # Two people who cannot share a 9:16 crop are not slide or sports content.
    # Call/stage layouts and speaker framing still apply; if both decline, that
    # shot keeps the full frame instead of a dominant-face crop.
    content_fits = [
        shot for shot in plan
        if shot["kind"] in ("fit", "cover") and shot.get("reason") != "interaction_exceeds_crop"
    ]

    # A persistent reaction inset is independent of fit intervals, camera cuts,
    # and speaker labels. Separate it before dominant-face tracking can confuse
    # the inset with the source, or a full-frame fallback discards it.
    from .reaction_layout import choose_reaction_layout, find_reactor_face

    if find_reactor_face(width, height, face_samples):
        # Tiny faces in the source wide shot need more detail than the normal
        # 480px tracking pass. Keep its detections too: a profile/occluded face
        # can be visible to only one of the two scales. The pass only reads
        # face boxes, so skip optical flow, text, and histograms.
        try:
            detailed = analyze_vertical_clip(
                input_path, proc_width=960, analyze_context=False, **slice_kwargs
            )[2]
            combined = []
            for (t, coarse), (_, fine) in zip(face_samples, detailed):
                boxes = []
                for box in sorted(list(coarse) + list(fine), key=lambda f: f[2]*f[3], reverse=True):
                    cx, cy = box[0]+box[2]/2, box[1]+box[3]/2
                    if not any(x <= cx <= x+w and y <= cy <= y+h for x, y, w, h in boxes):
                        boxes.append(box)
                combined.append((t, boxes))
            if len(combined) == len(face_samples):
                face_samples = combined
        except Exception as exc:
            logger.debug("Reaction detail analysis unavailable: %s", exc)
    reaction_slice_kw = {k: v for k, v in slice_kwargs.items() if k != "clip_duration"}
    # The tiles of a call are no video that somebody in a corner reacts to.
    reaction = None if in_a_call else choose_reaction_layout(
        input_path, width, height, duration, face_samples, scene_cuts,
        # Only what the scene plan read as content keeps the whole source frame in the source panel.
        content=[(s["start"], s["end"]) for s in plan if s["kind"] == "fit" and s.get("reason") not in ("wide_subject", "titled_speaker")],
        **reaction_slice_kw,
    )
    if reaction:
        logger.info("Reaction layout: inset %s, %d source sections", reaction['inset'], len(reaction['source_runs']))
        result = described("reaction", reaction["video_filter"], "complex", reaction["caption_y"])
        if reaction.get("foregrounds"):
            result["foregrounds"] = reaction["foregrounds"]
        if reaction.get("camera_boxes"):
            result["camera_boxes"] = reaction["camera_boxes"]
        if _holds(result, _bad_shots(result, input_path, scene_cuts, duration, speaker_words or [], width, height, slice_kwargs), duration):
            return result

    # Two webcams side by side with a seam down the middle (a call, a chat-with-strangers stream): one
    # stacked layout for the whole clip, each pane trimmed to its picture. Read from the seam, not the faces,
    # so a masked or turned-away person neither drops the stack nor makes it flip mid-shot (call_split).
    from .call_split import choose_call_split_layout

    call = choose_call_split_layout(
        input_path, width, height, duration, face_samples, **slice_kwargs
    )
    if call:
        result = described("stack", call["video_filter"], "complex", call["caption_y"])
        result["foregrounds"] = [dict(foreground(0, duration, "stack", "call_seam", 1920),
                                      panels=call.get("crops", []))]
        # The seam is found in most of the clip. A shot of one of them alone, cut in between, is not laid out in two panes.
        bad = _bad_shots(result, input_path, scene_cuts, duration, speaker_words or [], width, height, slice_kwargs)
        if _holds(result, bad, duration):
            return _mended(result, bad, plan, duration, width, height, crop_w) if bad else result

    # A sit-down interview (a two-shot, usually cut with close-ups) is composed
    # shot by shot: both people stacked, one person cropped tight, graphics
    # and b-roll in full. Without this the two-shot letterboxes the clip.
    from .interview_layout import plan_interview_layout

    try:
        interview = plan_interview_layout(
            width, height, duration, scene_cuts, face_samples, context, input_path=input_path,
            read_words=reader, titled=[(s["start"], s["end"]) for s in plan if s.get("reason") == "titled_speaker"], **slice_kwargs)
    except Exception as exc:
        logger.warning("Interview layout failed (%s); using the generic layout", exc)
        interview = None
    if interview:
        result = described(
            "interview", interview["video_filter"], "complex",
            caption_y_below_subject(interview["face_bottom"]),
        )
        if interview.get("hook_center_y") is not None:
            result["hook_center_y"] = interview["hook_center_y"]
        pairs = [(s["start"], s["end"]) for s in interview.get("segments", ()) if s["kind"] == "pair"]
        if pairs:
            result["panel_windows"] = pairs
        if interview.get("segments"):
            result["interview_segments"] = [dict(s) for s in interview["segments"]]
        result["foregrounds"] = interview.get("foregrounds", [])
        bad = _bad_shots(result, input_path, scene_cuts, duration, speaker_words or [], width, height, slice_kwargs, plan)
        if _holds(result, bad, duration, LAYOUT_LOST):
            return mixed(_mended(result, bad, plan, duration, width, height, crop_w) if bad else result)

    # A single camera can push in from a presenter beside a board to
    # the same person alone. Keep the slide only while both are visible.
    # Mixed shots, overlays and multi-person footage keep their own plans.
    if (context and not scene_cuts and sum(len(boxes) > 1 for _, boxes in face_samples) <= 1
            and sum(bool(boxes) for _, boxes in face_samples) >= .85 * len(context)
            and any(getattr(sample, "display", None) for sample in context)):
        from .presenter_layout import compose, presentations

        windows = presentations(context, face_samples, scene_cuts, duration, width, height)
        if windows:
            face_widths = {t: boxes[0][2] for t, boxes in face_samples if boxes}
            x_expr = build_scene_crop_expression(track, scene_cuts, duration, width, crop_w, face_widths)
            crop = precision_crop(width, height, crop_w, crop_h, x_expr)
            base = f"[0:v]{crop},{VERTICAL_SCALE_CHAIN}[vout]"
            result = described("presentation", compose(base, windows, width, height), "complex", .815)
            if windows[0].start == 0 and windows[0].end >= HOOK_TITLE_SECONDS:
                result["hook_center_y"] = .49
            return result

    if all(s["kind"] in ("fit", "cover") for s in plan) and content_fits:
        if all(s["kind"] == "cover" for s in plan):
            # A full-height cover fills the entire 1080x1920 canvas; when all
            # windows share one crop width, emit a direct single-stream complex
            # chain instead of paying for a hidden blurred background + overlay.
            cover_widths = {w_val for _, _, w_val, _ in fit_windows if w_val}
            if fit_windows and len(cover_widths) == 1:
                cw_val = next(iter(cover_widths))
                ordered = sorted(fit_windows, key=lambda item: item[0])
                if (len(ordered) == 1 and not scene_cuts and not plan[0].get("inner_picture")
                        and not plan[0].get("path") and not plan[0].get("aimed")):
                    pan = _action_pan(context, width, cw_val)
                    if pan:
                        crop = precision_crop(width, height, cw_val, crop_h, pan)
                        graph = f"[0:v]{crop},{VERTICAL_SCALE_CHAIN}[vout]"
                        result = described("crop", graph, "complex", None)
                        result["foregrounds"] = [foreground(0, duration, "cover", "moving_action", 1920,
                                                            [pan, 0, cw_val, crop_h])]
                        return result
                x_expr = str(ordered[-1][3])
                for _, w_end, _, wx in reversed(ordered[:-1]):
                    x_expr = f"if(lt(t\\,{w_end:.3f})\\,{wx}\\,{x_expr})"
                sharpen_tail = f",{UPSCALE_SHARPEN_FILTER}" if cw_val < 1080 else ""
                if any(shot.get("path") for shot in plan):
                    crop = precision_crop(width, height, cw_val, crop_h, x_expr)
                    return with_shots(described("crop", f"[0:v]{crop},{VERTICAL_SCALE_CHAIN}[vout]", "complex", None))
                direct_chain = (
                    f"[0:v]crop={cw_val}:ih:x='{x_expr}':y=0,"
                    f"scale=1080:-2:flags=lanczos,crop=1080:1920{sharpen_tail},setsar=1[vout]"
                )
                return with_shots(described("crop", direct_chain, "complex", None))
            return with_shots(described("crop", build_full_frame_filter(fit_windows=fit_windows, source=(width, height)), "complex", None))
        if covers:
            return with_shots(described(
                "compositor", build_full_frame_filter(fit_windows=fit_windows, source=(width, height)), "complex", 0.80))
        return with_shots(described("fit", build_full_frame_filter(fit_windows=fit_windows), "complex", 0.80))

    # choose_talking_head_layout already refuses cut-heavy clips (more than
    # four cuts). One jump cut must not drop stage, stack, or gallery layouts.
    talking = (
        choose_talking_head_layout(
            width, height, face_samples, scene_cuts, duration, input_path, **slice_kwargs
        )
        if not content_fits else None
    )
    if not content_fits and _labelled(speaker_words) and (not talking or talking["kind"] == "stack"):
        # Diarized speakers: cut to whoever is talking on multi-person wide
        # shots, including a pair that does not fit in one 9:16 crop. Slides
        # and other content shots keep the compositor below.
        from .speaker_framing import _DEFAULT_BUILD_SPEAKER_FILTER_PLAN, build_speaker_filter_plan

        speaker_report = {}
        try:
            speaker_extra: Dict[str, Any] = dict(slice_kwargs)
            if build_speaker_filter_plan is _DEFAULT_BUILD_SPEAKER_FILTER_PLAN:
                speaker_extra["face_samples"] = face_samples
                speaker_extra["scene_cuts"] = scene_cuts
            speaker_plan = build_speaker_filter_plan(
                input_path, width, height, crop_w, crop_h, duration,
                speaker_turns or [], speaker_words, report=speaker_report, **speaker_extra,
            )
        except Exception as exc:
            logger.warning("Speaker framing failed (%s); tracking dominant face", exc)
            speaker_plan = None
        if speaker_plan:
            speaker_filter, speaker_mode = speaker_plan
            if not talking or speaker_mode == "complex":
                # Overlap gets full-bleed panels even if the wide shot looks
                # like a call. Put captions between the two faces.
                caption_y = 0.5 if speaker_mode == "complex" else bleed_caption(face_samples)
                kind = "overlap" if speaker_mode == "complex" else "speaker"
                return {**described(kind, speaker_filter, speaker_mode, caption_y),
                        "foregrounds": speaker_report.get("foregrounds", [])}
    if talking:
        logger.info(
            "Face-aware vertical layout: %s (upscale %.2fx, caption_y %.2f)",
            talking["kind"], talking["upscale"], talking["caption_y"],
        )
        result = described(
            talking["kind"], talking["video_filter"], "complex", talking["caption_y"]
        )
        if talking["kind"] == "fit":
            result["foregrounds"] = [foreground(0, duration, "fit", "gallery", 1080 * height / width, [0, 0, width, height])]
        elif talking["kind"] == "stack":
            result["foregrounds"] = [dict(foreground(0, duration, "stack", "webcam_pair", 1600),
                                          panels=talking.get("panels", []))]
        elif talking.get("foregrounds"):
            result["foregrounds"] = talking["foregrounds"]
        return result
    if all(s["kind"] == "fit" for s in plan):
        return with_shots(described("fit", build_full_frame_filter(fit_windows=fit_windows), "complex", 0.80))

    face_widths = {**turned, **{t: max(boxes, key=lambda box: box[2] * box[3])[2] for t, boxes in face_samples if boxes}}
    keys = build_crop_trajectory(track, width, crop_w, face_widths=face_widths) if track else []
    # A cut by itself is not camera motion. Ken Burns stays available unless
    # the face trajectory actually pans. Real pans still reset at each cut.
    moving = bool(keys and trajectory_has_movement(keys, crop_w))
    static_x = 0
    # Faces in a few shots of many: the clip as a whole has no trajectory, but each of those shots has a face.
    sparse = bool(not keys and scene_cuts and any(x is not None for _, x, _ in track))
    if moving or sparse:
        resets = list(scene_cuts)
        if fx_env.aim_enabled():
            resets = sorted({*scene_cuts, *joins_that_move(track, range_joins(keep_ranges, output_offsets), scene_cuts, width)})
        x_expr = (
            build_scene_crop_expression(track, resets, duration, width, crop_w, face_widths)
            if resets else build_smooth_pan_expression(keys)
        )
        moving = True
        crop_chain = precision_crop(width, height, crop_w, crop_h, x_expr) + "," + VERTICAL_SCALE_CHAIN
    else:
        if keys:
            static_x = clamp_even(
                int(np.median([x for _, x in keys])), 0, max(0, width - crop_w)
            )
        else:
            sx, _, _, _ = detect_optimal_crop_region(
                input_path, effective_start, effective_start + min(duration, 12.0)
            )
            static_x = clamp_even(sx, 0, max(0, width - crop_w))
        crop_chain = f"crop={crop_w}:{crop_h}:{static_x}:0,{VERTICAL_SCALE_CHAIN}"

    face_crop = [x_expr if moving else static_x, 0, crop_w, crop_h]
    face_shots = [foreground(s["start"], s["end"], "face", s.get("reason", "face"), 1920, face_crop)
                  for s in plan if s["kind"] == "face"]
    if not fit_intervals:
        # Static, all-face clip: add the slow Ken Burns punch-in. (The moving
        # tracked crop and the compositor path keep the plain chain — they
        # already have motion, and zoompan's re-timing would fight overlays.)
        if not moving:
            still = {"foregrounds": face_shots, "crop_windows": [(0.0, float(duration), static_x / width, (static_x + crop_w) / width)]}
            zoom = kenburns_zoom_fragment(duration)
            if not allow_kenburns:
                return {**described("crop", crop_chain, "vf", bleed_caption(face_samples), zoom is not None),
                        **still}
            if zoom:
                return {**described(
                    "crop",
                    f"crop={crop_w}:{crop_h}:{static_x}:0,{zoom}",
                    "vf",
                    bleed_caption(face_samples),
                ), **still}
            return {**described("crop", crop_chain, "vf", bleed_caption(face_samples)), **still}
        return {**described("crop", crop_chain, "vf", bleed_caption(face_samples)), "foregrounds": face_shots}

    face_intervals = [(s["start"], s["end"]) for s in plan if s["kind"] == "face"]
    logger.info(
        "Scene-aware vertical layout: %d face shot(s), %d content shot(s)",
        len(face_intervals), len(fit_intervals),
    )
    return with_shots(described(
        "compositor",
        build_vertical_compositor_filter(
            crop_chain, face_intervals, fit_intervals, fit_windows=fit_windows, source=(width, height)
        ),
        "complex",
        bleed_caption(face_samples),
    ))


def _try_native_complex_cap(graph: str, final_w: int, final_h: int) -> Optional[str]:
    """Scale relative-overlay 1080x1920 complex graphs natively to final_w:final_h.

    Applies to ``build_full_frame_filter``, ``build_vertical_compositor_filter``,
    and direct single-stream cover crops (including graphs preceded by a
    source-space ``[painted]`` caption mask); leaves absolute-coordinate layouts
    (interview, reaction, stack, gaming) untouched.
    """
    prefix = ""
    body = graph
    marker = "[painted];"
    if marker in graph:
        idx = graph.index(marker) + len(marker)
        prefix = graph[:idx]
        body = graph[idx:]
    if "scale=1080:1920" not in body and "scale=1080:-2" not in body:
        return None
    if any(tok in body for tok in ("zoompan", "eval=frame", "vstack", "hstack", "pad=", "drawbox=", "scale=1080:960")):
        return None
    for m in re.finditer(r"overlay=([^:\[\];,]+:[^:\[\];,]+)", body):
        if m.group(1) not in ("0:0", "(W-w)/2:(H-h)/2"):
            return None
    scaled_body = (
        body
        .replace("scale=1080:1920", f"scale={final_w}:{final_h}")
        .replace("scale=1080:-2", f"scale={final_w}:-2")
        .replace("crop=1080:1920", f"crop={final_w}:{final_h}")
    )
    return prefix + scaled_body


def _short_side_target_dims(out_w: int, out_h: int, max_short_side: Optional[int]) -> Tuple[int, int]:
    if not max_short_side or min(out_w, out_h) <= max_short_side:
        return out_w, out_h
    ratio = max_short_side / float(min(out_w, out_h))
    return round_to_even(round(out_w * ratio)), round_to_even(round(out_h * ratio))


def _pan_encode_settings(path: Path, graph: str) -> dict:
    """Avoid repeating frames on tracked pans. Keep fixed-rate effects on their own clock."""
    if ":exact=1" not in graph or "zoompan=" in graph or "eval=frame" in graph:
        return {}
    geometry = probe_video_geometry(path)
    if not geometry or not geometry.fps or geometry.fps < 20:
        return {}
    rate = min(MAX_OUTPUT_FPS, geometry.fps)
    return {"fps": output_rate_token(rate), "level": "4.2" if rate > 30 else "4.1"}


def _drops_frames(source_fps: Optional[float], encode: Dict[str, Any]) -> bool:
    """Whether the encoder would throw away some of the source's frames (60 fps footage in a 30 fps clip)."""
    return "fps" not in encode and source_fps is not None and source_fps > OUTPUT_FPS + FPS_EPSILON


def _at_output_rate(graph: str, mode: str) -> str:
    """``graph`` on the clip's frames only. Otherwise every crop, scale, caption and logo is also drawn on the frames the
    encoder then drops. Times stay in seconds, so moving crops and captions keep their clock."""
    rate = f"fps={OUTPUT_FPS}:start_time=0"
    if mode != "complex":
        return f"{rate},{graph}"
    reads = graph.count("[0:v]")
    if not reads:
        return graph
    labels = [f"[rate{index}]" for index in range(reads)]
    split = f",split={reads}" if reads > 1 else ""
    label = iter(labels)
    return f"[0:v]{rate}{split}{''.join(labels)};" + re.sub(r"\[0:v\]", lambda _match: next(label), graph)


def _speaker_pan_chain(plan: dict) -> str:
    # Older saved pan plans lack source dimensions. Keep their original
    # filter because the extra guard pixels may extend beyond the picture.
    if not plan.get("width") or not plan.get("height"):
        return f"crop={plan['crop_w']}:{plan['crop_h']}:x='{plan['x_expression']}':y=0,{VERTICAL_SCALE_CHAIN}"
    crop = precision_crop(plan["width"], plan["height"], plan["crop_w"], plan["crop_h"], plan["x_expression"])
    return f"{crop},{VERTICAL_SCALE_CHAIN}"


def render_reframed_clip_ffmpeg(
    input_path: Path,
    output_path: Path,
    output_format: str,
    subtitle_ass_path: Optional[Path] = None,
    fonts_dir: Optional[Path] = None,
    speaker_turns: Optional[List[Dict[str, Any]]] = None,
    speaker_words: Optional[List[Dict[str, Any]]] = None,
    vertical_plan: Optional[Tuple[str, str]] = None,
    speaker_plan: Optional[Dict[str, Any]] = None,
    broll_overlays: Optional[List[Dict[str, Any]]] = None,
    fx_request: Optional[Any] = None,
    fx_report: Optional[Dict[str, Any]] = None,
    max_short_side: Optional[int] = None,
    input_start: Optional[float] = None,
    input_duration: Optional[float] = None,
    input_audio_stream: Optional[int] = None,
    input_ranges: Optional[List[Tuple[float, float]]] = None,
    input_output_offsets: Optional[List[float]] = None,
    normalize_copied_audio: bool = False,
    logo: Optional[Any] = None,
) -> Tuple[bool, int, int]:
    """Render the final framed clip and (optionally) burn subtitles in one pass.

    ``logo`` (``brand_logo.LogoOverlay``) is drawn over everything else, captions included.

    Collapsing reframing + subtitle burn + optional short-side cap into a single
    encode avoids extra generations of re-encode loss. When ``input_start`` and
    ``input_duration`` (single range) or ``input_ranges`` (multi-range cleanup)
    are supplied, ffmpeg reads the source directly in one pass, skipping the
    intermediate Pass 1 extraction encode.
    """
    width, height = ffprobe_video_size(input_path)
    filter_threads = str(resolve_ffmpeg_filter_threads())
    geometry = (
        probe_video_geometry(input_path)
        if (output_format == "original" or Path(input_path).is_file())
        else None
    )
    input_fps = getattr(geometry, "fps", None)
    is_hdr = bool(geometry and getattr(geometry, "hdr", False))
    hdr_tonemap = (
        "zscale=t=linear:npl=100,format=gbrpf32le,"
        "zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
        "zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
        if is_hdr
        else None
    )
    hdr_color_args = (
        ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
        if is_hdr
        else []
    )
    if output_format in {"vertical_pan", "vertical_split"} and (
        input_start is not None or input_duration is not None or input_ranges
    ):
        raise ValueError(f"Direct source slicing is not supported for output_format={output_format!r}")
    direct_multi = bool(
        input_ranges and len(input_ranges) >= 2 and not broll_overlays and fx_request is None
    )
    direct_slice = (
        (not direct_multi)
        and fx_request is None
        and input_start is not None
        and input_duration is not None
    )
    if direct_multi:
        has_audio = input_audio_stream is not None
        input_prefix: List[str] = ["-threads", "2"]
        audio_map_args: List[str] = []
        audio_args = build_audio_output_args(has_audio)
    elif direct_slice:
        has_audio = input_audio_stream is not None
        input_prefix = [
            "-threads", "2",
            "-ss", f"{max(0.0, float(input_start)):.3f}",
            "-t", f"{float(input_duration):.3f}",
        ]
        audio_map_args = ["-map", f"0:a:{input_audio_stream}"] if has_audio else []
        audio_args = build_audio_output_args(has_audio, edge_fade_duration=float(input_duration))
    else:
        has_audio = ffprobe_has_audio(input_path)
        input_prefix = ["-threads", "2"]
        audio_map_args = ["-map", "0:a?"]
        audio_args = build_audio_output_args(has_audio)
    subs = (
        subtitles_filter_fragment(subtitle_ass_path, fonts_dir)
        if subtitle_ass_path and fx_request is None
        else None
    )
    captioned = subs is not None

    def with_logo(frame_width: int, frame_height: int) -> Optional[str]:
        """The subtitles and the logo, for frames of this size at the end of a chain."""
        if logo is None:
            return subs
        from ..brand_logo import overlay_filters

        return overlay_filters(subs, logo, frame_width, frame_height, Path(output_path).parent, source=input_path)

    clip_dur_for_broll = (
        float(input_duration)
        if direct_slice
        else (ffprobe_duration(input_path) if broll_overlays else 0.0)
    )
    overlays = (
        normalize_broll_overlays(broll_overlays, clip_dur_for_broll)
        if broll_overlays
        else []
    )

    def _run_fused_multi_range(
        video_chain: str,
        chain_mode: str,
        out_w: int,
        out_h: int,
        encode_kwargs: Optional[Dict[str, Any]] = None,
        out_label: Optional[str] = None,
    ) -> Tuple[bool, int, int]:
        assert input_ranges is not None
        # Lift a static leading crop (no time-varying expressions) ahead of
        # fps/tpad/xfade so crossfades process 3x fewer pixels (606x1080 vs 1920x1080).
        pre_crop: Optional[str] = None
        remaining_chain = video_chain
        if chain_mode == "vf" and video_chain:
            m = re.match(
                r"^(crop=\d+:(?:\d+|ih):(?:x=')?\d+'?:(?:y=)?\d+),(.*)$",
                video_chain,
            )
            if m:
                pre_crop = m.group(1)
                remaining_chain = m.group(2)
        elif chain_mode == "complex" and video_chain.startswith("[0:v]crop="):
            m = re.match(
                r"^\[0:v\](crop=\d+:(?:\d+|ih):(?:x=')?\d+'?:(?:y=)?\d+),(.*)$",
                video_chain,
            )
            if m and "[0:v]" not in m.group(2):
                pre_crop = m.group(1)
                remaining_chain = f"[0:v]{m.group(2)}"
        with _range_inputs(input_path, input_ranges, input_audio_stream, Path(output_path).parent) as (
            range_input_args, sources, resolved_audio,
        ):
            preamble_parts, src_v, src_a = build_ranges_stitch_preamble(
                input_ranges,
                sources,
                resolved_audio,
                output_offsets=input_output_offsets,
                pre_video_filter=pre_crop,
                share_pre_filter=True,
                fps=(encode_kwargs or {}).get("fps", OUTPUT_FPS),
            )
            if chain_mode == "complex":
                reads = remaining_chain.count("[0:v]")
                if reads > 1:
                    split_labels = [f"[st_vdup{i}]" for i in range(reads)]
                    label_iter = iter(split_labels)
                    body_graph = (
                        f"{src_v}split={reads}{''.join(split_labels)};"
                        + re.sub(r"\[0:v\]", lambda _m: next(label_iter), remaining_chain)
                    )
                else:
                    body_graph = remaining_chain.replace("[0:v]", src_v)
                full_parts = [*preamble_parts, body_graph]
                v_label = out_label or ("[v]" if body_graph.endswith("[v]") else "[vout]")
            else:
                if remaining_chain:
                    full_parts = [*preamble_parts, f"{src_v}{remaining_chain}[v]"]
                    v_label = "[v]"
                else:
                    full_parts = list(preamble_parts)
                    v_label = src_v
            map_args = ["-map", v_label]
            if src_a is not None:
                full_parts.append(f"{src_a}{FINAL_AUDIO_FILTER}[st_anorm]")
                map_args += ["-map", "[st_anorm]"]
                multi_audio_args = build_audio_output_args(True, loudnorm=False)
            else:
                multi_audio_args = ["-an"]
            command = [
                "ffmpeg", "-y", "-filter_complex_threads", filter_threads,
                "-threads", "2", *range_input_args,
                "-filter_complex", ";".join(full_parts),
                *map_args,
                *build_final_video_encode_args(**(encode_kwargs or {})),
                *hdr_color_args,
                *multi_audio_args,
                "-movflags", "+faststart",
                str(output_path),
            ]
            return run_ffmpeg_command(command, timeout=1800).returncode == 0, out_w, out_h

    def composited(head: str, head_label: str, out_w: int, out_h: int, tail: str = "", **encode) -> bool:
        if fx_request is not None:
            # P3 burns the ASS above the effects, so the head carries no subtitles
            # (otherwise the hook title would also be burned under P2's zoom).
            return _render_fx_chain(
                input_path, output_path, head, head_label, out_w, out_h, overlays,
                subtitle_ass_path, fonts_dir, fx_request, fx_report, tail=tail,
                encode_args=build_final_video_encode_args(**encode), has_audio=has_audio,
                max_short_side=max_short_side, logo=logo,
            )
        graph, label = broll_overlay_graph(head_label, overlays, out_w, out_h)
        cap_scale = short_side_scale_filter(out_w, out_h, max_short_side)
        post = ",".join(part for part in (hdr_tonemap, with_logo(out_w, out_h), tail, cap_scale) if part)
        if post:
            graph = f"{graph};{label}{post}[v]"
            label = "[v]"
        graph = f"{head};{graph}"
        if _drops_frames(input_fps, encode):
            graph = _at_output_rate(graph, "complex")
        command = [
            "ffmpeg", "-y", "-filter_complex_threads", filter_threads, *input_prefix, "-i", str(input_path),
            *broll_input_args(overlays),
            "-filter_complex", graph,
            "-map", label, *audio_map_args,
            *build_final_video_encode_args(**encode),
            *hdr_color_args,
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        return run_ffmpeg_command(command).returncode == 0

    def _cap_suffix(out_w: int, out_h: int) -> str:
        cap_scale = short_side_scale_filter(out_w, out_h, max_short_side)
        return f",{cap_scale}" if cap_scale else ""

    if output_format == "original":
        display_width = geometry.display_width if geometry else width
        display_height = geometry.display_height if geometry else height
        source_fps = geometry.fps if geometry else None
        capped_width, capped_height = fit_within_1080p(display_width, display_height)
        needs_scale = (capped_width, capped_height) != (display_width, display_height)
        needs_fps = source_fps is not None and source_fps > MAX_OUTPUT_FPS + FPS_EPSILON
        out_w, out_h = round_to_even(capped_width), round_to_even(capped_height)
        if overlays or fx_request is not None:
            # Always scale to the display size: on a non-square-pixel source
            # the coded frame is not the size the overlay is built for.
            ok = composited(
                f"[0:v]scale={out_w}:{out_h}:flags=lanczos,setsar=1[base]", "[base]", out_w, out_h,
                tail="setsar=1",
            )
            return ok, out_w, out_h
        # A source already within 1080p/60 SDR (and any plan short-side cap) can be copied.
        cap_scale = short_side_scale_filter(out_w, out_h, max_short_side)
        burned = with_logo(out_w, out_h)
        if not direct_slice and not direct_multi and not burned and not needs_scale and not needs_fps and not cap_scale and not is_hdr:
            if normalize_copied_audio and has_audio:
                # The intermediate has edge fades but no loudness adjustment. Studio uses it
                # for playback and applies the user's volume to it on export.
                # Cap the mux at the input duration. Decoding a padded AAC frame can
                # otherwise extend the timeline. A short audio track must not trim video.
                duration = ffprobe_duration(input_path)
                command = [
                    "ffmpeg", "-y", "-i", str(input_path), "-map", "0:v:0", "-map", "0:a:0",
                    "-c:v", "copy", *audio_args,
                    *(["-t", f"{duration:.6f}"] if duration > 0 else []),
                    "-movflags", "+faststart", str(output_path),
                ]
                return run_ffmpeg_command(command).returncode == 0, out_w, out_h
            shutil.copyfile(input_path, output_path)
            return True, round_to_even(display_width), round_to_even(display_height)
        filters: List[str] = []
        if needs_scale:
            filters.append(f"scale={out_w}:{out_h}:flags=lanczos,setsar=1")
        if hdr_tonemap:
            filters.append(hdr_tonemap)
        if needs_fps and not captioned:
            filters.append(f"fps={MAX_OUTPUT_FPS}")
        if burned:
            filters.append(burned)
        if cap_scale:
            filters.append(cap_scale)
        elif not needs_scale:
            filters.append("setsar=1")
        if captioned:
            encode_fps: int | str = OUTPUT_FPS
            encode_level = "4.1"
        elif needs_fps or source_fps is None:
            encode_fps = MAX_OUTPUT_FPS if needs_fps else OUTPUT_FPS
            encode_level = "4.2" if needs_fps else "4.1"
        else:
            # 59.94 stays 60000/1001. Rounding it to 60 would drop or duplicate
            # frames on an NTSC master that is already inside the cap.
            encode_fps = output_rate_token(source_fps)
            encode_level = "4.2" if source_fps > 30 + FPS_EPSILON else "4.1"
        if direct_multi:
            # Crossfaded stitches normalize video to OUTPUT_FPS (30 fps), whereas hard-cut
            # multi-range stitches keep the source frame rate.
            assert input_ranges is not None
            if input_output_offsets is not None and len(input_output_offsets) == len(input_ranges):
                from .ffmpeg import junction_fades_for_offsets

                has_fades = any(f > 1e-6 for f in junction_fades_for_offsets(input_ranges, input_output_offsets))
            else:
                from .ffmpeg import crossfade_fade_for_ranges

                has_fades = crossfade_fade_for_ranges(input_ranges) > 1e-6
            multi_fps = OUTPUT_FPS if has_fades else encode_fps
            multi_level = "4.1" if has_fades else encode_level
            return _run_fused_multi_range(
                ",".join(filters), "vf", out_w, out_h, {"fps": multi_fps, "level": multi_level}
            )
        map_args = ["-map", "0:v:0", *audio_map_args] if direct_slice else []
        command = [
            "ffmpeg", "-y", "-filter_threads", filter_threads, *input_prefix, "-i", str(input_path),
            *map_args,
            "-vf", ",".join(filters),
            *build_final_video_encode_args(fps=encode_fps, level=encode_level),
            *hdr_color_args,
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        return run_ffmpeg_command(command).returncode == 0, out_w, out_h

    # A caller that already built the split or pan plan (the editor) skips a
    # second face pass and renders that exact layout.
    if speaker_plan is not None:
        plan = speaker_plan
    else:
        plan = (
            detect_speaker_reframe_plan(input_path, output_format)
            if output_format in {"vertical_pan", "vertical_split"}
            else None
        )

    if plan and plan["mode"] == "split":
        left = plan["regions"]["left"]
        right = plan["regions"]["right"]
        stacked = (
            f"[0:v]split=2[l][r];"
            f"[l]crop={left['tile_w']}:{left['tile_h']}:{left['tile_x']}:{left['tile_y']},"
            f"scale=1080:960:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[lv];"
            f"[r]crop={right['tile_w']}:{right['tile_h']}:{right['tile_x']}:{right['tile_y']},"
            f"scale=1080:960:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[rv];"
            f"[lv][rv]vstack,setsar=1"
        )
        if overlays or fx_request is not None:
            return composited(f"{stacked}[base]", "[base]", 1080, 1920), 1080, 1920
        burned = with_logo(1080, 1920)
        video_filter = f"{stacked}{f',{burned}' if burned else ''}{_cap_suffix(1080, 1920)}[v]"
        if _drops_frames(input_fps, {}):
            video_filter = _at_output_rate(video_filter, "complex")
        command = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-filter_complex", video_filter,
            "-map", "[v]", "-map", "0:a?",
            *build_final_video_encode_args(),
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        return run_ffmpeg_command(command).returncode == 0, 1080, 1920

    if plan and plan["mode"] == "pan":
        video_filter = _speaker_pan_chain(plan)
        encode = {} if fx_request is not None else _pan_encode_settings(input_path, video_filter)
        if overlays or fx_request is not None:
            return composited(f"[0:v]{video_filter}[base]", "[base]", 1080, 1920, **encode), 1080, 1920
        if burned := with_logo(1080, 1920):
            video_filter = f"{video_filter},{burned}"
        video_filter = f"{video_filter}{_cap_suffix(1080, 1920)}"
        if _drops_frames(input_fps, encode):
            video_filter = _at_output_rate(video_filter, "vf")
        command = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-vf", video_filter,
            *build_final_video_encode_args(**encode),
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        return run_ffmpeg_command(command).returncode == 0, 1080, 1920

    # Default "vertical": face-aware for low webcams and calls, tracked crop
    # for a well-framed closeup, blurred full-frame fit for content shots.
    if output_format == "vertical_fit":
        video_filter, mode = build_full_frame_filter(), "complex"
    elif vertical_plan is not None:
        video_filter, mode = vertical_plan
    else:
        plan_slice_kwargs: Dict[str, Any] = {}
        if direct_multi and input_ranges:
            plan_slice_kwargs["keep_ranges"] = input_ranges
            if input_output_offsets is not None:
                plan_slice_kwargs["output_offsets"] = input_output_offsets
        elif direct_slice and input_start is not None and input_duration is not None:
            plan_slice_kwargs["clip_start"] = float(input_start)
            plan_slice_kwargs["clip_duration"] = float(input_duration)
        video_filter, mode, _caption_y = build_vertical_filter_plan(
            input_path, width, height, speaker_turns, speaker_words,
            # The chain's analysis decodes the head at 6 fps: no zoompan on the FX path.
            **({"allow_kenburns": False} if fx_request is not None else {}),
            **plan_slice_kwargs,
        )
    encode = {} if fx_request is not None else _pan_encode_settings(input_path, video_filter)
    if overlays or fx_request is not None:
        if mode == "complex":
            return composited(video_filter, "[vout]", 1080, 1920, **encode), 1080, 1920
        return composited(f"[0:v]{video_filter}[base]", "[base]", 1080, 1920, **encode), 1080, 1920
    if mode == "complex":
        cap_scale = short_side_scale_filter(1080, 1920, max_short_side)
        final_w, final_h = _short_side_target_dims(1080, 1920, max_short_side)
        native_complex = (
            _try_native_complex_cap(video_filter, final_w, final_h)
            if cap_scale is not None
            else None
        )
        effective_complex = native_complex if native_complex is not None else video_filter
        post_cap = None if native_complex is not None else cap_scale
        # A native cap already composes the smaller frame.
        burned = with_logo(1080, 1920) if native_complex is None else with_logo(final_w, final_h)
        post = ",".join(part for part in (hdr_tonemap, burned, post_cap) if part)
        if post:
            graph = f"{effective_complex};[vout]{post}[v]"
            map_label = "[v]"
        else:
            graph = effective_complex
            map_label = "[vout]"
        if direct_multi:
            return _run_fused_multi_range(graph, "complex", 1080, 1920, encode, out_label=map_label)
        if _drops_frames(input_fps, encode):
            graph = _at_output_rate(graph, "complex")
        command = [
            "ffmpeg", "-y", "-filter_complex_threads", filter_threads, *input_prefix, "-i", str(input_path),
            "-filter_complex", graph,
            "-map", map_label, *audio_map_args,
            *build_final_video_encode_args(**encode),
            *hdr_color_args,
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        return run_ffmpeg_command(command).returncode == 0, 1080, 1920

    # For simple vertical -vf chains with a lower short-side cap (e.g. 720p),
    # scale directly to final_w:final_h instead of upscaling to 1080x1920,
    # sharpening/burning at 1080p, and downscaling a second time.
    cap_scale = short_side_scale_filter(1080, 1920, max_short_side)
    final_w, final_h = _short_side_target_dims(1080, 1920, max_short_side)
    direct_capped = (
        cap_scale is not None
        and "scale=1080:1920:flags=lanczos" in video_filter
        and "zoompan" not in video_filter
        and "eval=frame" not in video_filter
    )
    direct_kb_capped = (
        cap_scale is not None
        and "eval=frame" in video_filter
        and "trunc(1080*(" in video_filter
        and "crop=1080:1920:" in video_filter
    )
    if direct_capped:
        video_filter = video_filter.replace(
            "scale=1080:1920:flags=lanczos",
            f"scale={final_w}:{final_h}:flags=lanczos",
            1,
        )
        if hdr_tonemap:
            video_filter = f"{video_filter},{hdr_tonemap}"
        if burned := with_logo(final_w, final_h):
            video_filter = f"{video_filter},{burned}"
    elif direct_kb_capped:
        video_filter = (
            video_filter
            .replace("trunc(1080*(", f"trunc({final_w}*(", 1)
            .replace("trunc(1920*(", f"trunc({final_h}*(", 1)
            .replace("crop=1080:1920:x='(iw-1080)/2':y='(ih-1920)*",
                     f"crop={final_w}:{final_h}:x='(iw-{final_w})/2':y='(ih-{final_h})*", 1)
        )
        if hdr_tonemap:
            video_filter = f"{video_filter},{hdr_tonemap}"
        if burned := with_logo(final_w, final_h):
            video_filter = f"{video_filter},{burned}"
    else:
        if hdr_tonemap:
            video_filter = f"{video_filter},{hdr_tonemap}"
        if burned := with_logo(1080, 1920):
            video_filter = f"{video_filter},{burned}"
        if cap_scale:
            video_filter = f"{video_filter},{cap_scale}"
    if direct_multi:
        return _run_fused_multi_range(video_filter, "vf", 1080, 1920, encode)
    if _drops_frames(input_fps, encode):
        video_filter = _at_output_rate(video_filter, "vf")
    map_args = ["-map", "0:v:0", *audio_map_args] if direct_slice else []
    command = [
        "ffmpeg", "-y", "-filter_threads", filter_threads, *input_prefix, "-i", str(input_path),
        *map_args,
        "-vf", video_filter,
        *build_final_video_encode_args(**encode),
        *hdr_color_args,
        *audio_args,
        "-movflags", "+faststart",
        str(output_path),
    ]
    return run_ffmpeg_command(command).returncode == 0, 1080, 1920


def _render_fx_chain(
    input_path: Path,
    output_path: Path,
    head: str,
    head_label: str,
    out_w: int,
    out_h: int,
    overlays: List[Dict[str, Any]],
    subtitle_ass_path: Optional[Path],
    fonts_dir: Optional[Path],
    fx_request: Any,
    fx_report: Optional[Dict[str, Any]],
    *,
    tail: str,
    encode_args: List[str],
    has_audio: bool,
    max_short_side: Optional[int] = None,
    logo: Optional[Any] = None,
) -> bool:
    """One ``run_fx_chain`` render of a ``composited()`` branch. Per-render files go next to the output."""
    from .fx_chain import run_fx_chain

    options = fx_report if fx_report is not None else {}
    if options.get("intermediate") and "libx264" in encode_args:
        # Another layer is drawn over this render and encoded again, and until then it is read several times. Without the entropy coding
        # and the filters of the finished file it takes half the time to write and to read, and at this CRF it is closer to the source.
        encode_args = build_layer_base_encode_args()
    result = run_fx_chain(
        input_path=input_path,
        output_path=output_path,
        head=head,
        head_label=head_label,
        out_w=out_w,
        out_h=out_h,
        broll_overlays=overlays,
        broll_inputs=broll_input_args(overlays),
        subtitle_ass_path=subtitle_ass_path,
        fonts_dir=fonts_dir,
        request=fx_request,
        mode=options.get("mode") or "full",
        scratch_dir=Path(output_path).parent,
        tail=tail,
        encode_args=encode_args,
        has_audio=has_audio,
        should_cancel=options.get("should_cancel"),
        max_short_side=max_short_side,
        **({"logo": logo} if logo is not None else {}),
    )
    options["result"] = result
    return bool(result.ok)


def caption_probe_plan(
    input_path: Path, output_format: str, vertical_plan=None, speaker_plan: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """The same composition as the final render, without subtitles or stock footage. ``speaker_plan`` is a split or pan
    plan already made for it."""
    if output_format == "vertical_fit":
        return build_full_frame_filter(), "complex"
    if output_format in {"vertical_split", "vertical_pan"}:
        plan = speaker_plan or detect_speaker_reframe_plan(input_path, output_format)
        if plan and plan["mode"] == "split":
            left, right = plan["regions"]["left"], plan["regions"]["right"]
            return (f"[0:v]split=2[a][b];[a]crop={left['tile_w']}:{left['tile_h']}:{left['tile_x']}:{left['tile_y']},scale=1080:960:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[top];[b]crop={right['tile_w']}:{right['tile_h']}:{right['tile_x']}:{right['tile_y']},scale=1080:960:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[bottom];[top][bottom]vstack,setsar=1[vout]", "complex")
        if plan and plan["mode"] == "pan":
            return _speaker_pan_chain(plan), "vf"
    if vertical_plan is not None:
        return vertical_plan
    width, height = ffprobe_video_size(input_path)
    video_filter, mode, _ = build_vertical_filter_plan(input_path, width, height)
    return video_filter, mode

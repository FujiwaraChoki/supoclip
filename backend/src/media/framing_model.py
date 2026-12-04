"""Unified learned framing, layout & safe-zone ONNX inference (cv2.dnn).

Runs two compact ONNX models bundled under ``src/media/models/`` without adding
any runtime dependencies beyond OpenCV and NumPy:

1. ``framing_scene_v1.onnx`` (EfficientNet-B0 spatial-aware multi-head, 320x192):
   Predicts per-frame scene class, framing policy (face / cover / fit), optimal
   horizontal crop center (focus_x), safe hook/caption Y centers, and a 16-bin
   vertical obstruction profile.

2. ``framing_detector_v1.onnx`` (YOLO11n, 512x320):
   Detects semantic framing regions: ``primary_subject``, ``facecam``,
   ``hud_element``, ``burned_text``, ``content_region``, and ``visual_focus``.

Controlled by ``FRAMING_MODEL`` (default ``auto``; set to ``off`` to disable and
keep heuristic-only framing). When the ONNX weights are absent or loading fails,
callers fall back silently to the heuristic pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .common import logger

FRAMING_MODEL_ENV = "FRAMING_MODEL"

MODELS_DIR = Path(__file__).parent / "models"
SCENE_MODEL_PATH = MODELS_DIR / "framing_scene_v1.onnx"
DETECTOR_MODEL_PATH = MODELS_DIR / "framing_detector_v1.onnx"

SCENE_CLASSES: Tuple[str, ...] = (
    "talking_head",
    "multi_person",
    "gameplay",
    "reaction",
    "content_fit",
    "broll_action",
)

FRAMING_CLASSES: Tuple[str, ...] = (
    "face",
    "cover",
    "fit",
)

DETECTOR_CLASSES: Tuple[str, ...] = (
    "primary_subject",
    "facecam",
    "hud_element",
    "burned_text",
    "content_region",
    "visual_focus",
)

SCENE_INPUT_W = 320
SCENE_INPUT_H = 192
OBSTRUCTION_BINS = 16
SCENE_OUTPUT_DIM = len(SCENE_CLASSES) + len(FRAMING_CLASSES) + 3 + OBSTRUCTION_BINS  # 28

DETECTOR_INPUT_W = 512
DETECTOR_INPUT_H = 320
DETECTOR_CONF_THRESHOLD = 0.28
DETECTOR_NMS_THRESHOLD = 0.45

_IMAGENET_MEAN = np.array((0.485, 0.456, 0.406), dtype=np.float32).reshape(1, 1, 3)
_IMAGENET_STD = np.array((0.229, 0.224, 0.225), dtype=np.float32).reshape(1, 1, 3)

_THREAD_LOCAL = threading.local()


@dataclass(frozen=True)
class DetectedRegion:
    """One normalized semantic region box in [0, 1] frame coordinates."""

    label: str
    score: float
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(0.0, self.y2 - self.y1)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def cx(self) -> float:
        return 0.5 * (self.x1 + self.x2)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y1 + self.y2)

    def as_tuple(self) -> Tuple[float, float, float, float]:
        return (self.x1, self.y1, self.x2, self.y2)


@dataclass(frozen=True)
class FrameAnalysis:
    """Unified framing prediction for a single decoded video frame."""

    scene: str
    scene_probs: Dict[str, float]
    framing: str
    framing_probs: Dict[str, float]
    focus_x: float
    safe_hook_y: float
    safe_caption_y: float
    y_obstruction: Tuple[float, ...]
    boxes: Tuple[DetectedRegion, ...] = ()

    @property
    def fit_prob(self) -> float:
        return float(self.framing_probs.get("fit", 0.0))

    def boxes_of(self, label: str, min_score: float = DETECTOR_CONF_THRESHOLD) -> List[DetectedRegion]:
        return [b for b in self.boxes if b.label == label and b.score >= min_score]


def framing_model_enabled() -> bool:
    """Return True unless explicitly disabled via FRAMING_MODEL=off/0/false."""
    raw = os.environ.get(FRAMING_MODEL_ENV, "auto").strip().lower()
    return raw not in {"off", "0", "false", "no", "disabled"}


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - float(np.max(logits))
    exp = np.exp(shifted)
    return exp / max(1e-9, float(np.sum(exp)))


def _sigmoid(x: np.ndarray) -> np.ndarray:
    clipped = np.clip(x, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def _letterbox(
    frame_rgb: np.ndarray,
    target_w: int,
    target_h: int,
    pad_color: int = 114,
) -> Tuple[np.ndarray, float, float, float]:
    """Resize with aspect preservation and symmetric padding (matches Ultralytics)."""
    h, w = frame_rgb.shape[:2]
    scale = min(target_w / float(w), target_h / float(h))
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    resized = cv2.resize(frame_rgb, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    pad_x = (target_w - new_w) * 0.5
    pad_y = (target_h - new_h) * 0.5
    top = int(round(pad_y - 0.1))
    bottom = int(round(pad_y + 0.1))
    left = int(round(pad_x - 0.1))
    right = int(round(pad_x + 0.1))
    canvas = cv2.copyMakeBorder(
        resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(pad_color, pad_color, pad_color)
    )
    if canvas.shape[0] != target_h or canvas.shape[1] != target_w:
        canvas = cv2.resize(canvas, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
    return canvas, scale, float(left), float(top)


class FramingModelAnalyzer:
    """Thread-local wrapper running the scene + region-detector ONNX models."""

    def __init__(
        self,
        scene_model_path: Path = SCENE_MODEL_PATH,
        detector_model_path: Path = DETECTOR_MODEL_PATH,
        conf_threshold: float = DETECTOR_CONF_THRESHOLD,
        nms_threshold: float = DETECTOR_NMS_THRESHOLD,
    ):
        self._scene_net = None
        self._detector_net = None
        self._conf_threshold = float(conf_threshold)
        self._nms_threshold = float(nms_threshold)

        if Path(scene_model_path).is_file():
            self._scene_net = cv2.dnn.readNetFromONNX(str(scene_model_path))
        if Path(detector_model_path).is_file():
            self._detector_net = cv2.dnn.readNetFromONNX(str(detector_model_path))

        if self._scene_net is None and self._detector_net is None:
            raise FileNotFoundError(
                f"No framing ONNX models found in {Path(scene_model_path).parent}"
            )

    @property
    def has_scene(self) -> bool:
        return self._scene_net is not None

    @property
    def has_detector(self) -> bool:
        return self._detector_net is not None

    def predict_scene(self, frame_bgr: np.ndarray) -> Tuple[str, Dict[str, float], str, Dict[str, float], float, float, float, Tuple[float, ...]]:
        """Run the compact 320x192 spatial-aware scene & framing head."""
        if self._scene_net is None:
            return (
                "broll_action",
                {k: 1.0 / len(SCENE_CLASSES) for k in SCENE_CLASSES},
                "cover",
                {k: 1.0 / len(FRAMING_CLASSES) for k in FRAMING_CLASSES},
                0.5,
                0.14,
                0.78,
                tuple(0.0 for _ in range(OBSTRUCTION_BINS)),
            )
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (SCENE_INPUT_W, SCENE_INPUT_H), interpolation=cv2.INTER_AREA)
        arr = (resized.astype(np.float32) / 255.0 - _IMAGENET_MEAN) / _IMAGENET_STD
        blob = np.ascontiguousarray(arr.transpose(2, 0, 1)[None, ...])
        self._scene_net.setInput(blob)
        raw = self._scene_net.forward().reshape(-1)
        if raw.size < SCENE_OUTPUT_DIM:
            raise RuntimeError(f"Unexpected framing scene output size: {raw.size}")

        s_probs = _softmax(raw[0:6])
        f_probs = _softmax(raw[6:9])
        focus_x = float(_sigmoid(raw[9]))
        safe_hook_y = float(_sigmoid(raw[10]))
        safe_caption_y = float(_sigmoid(raw[11]))
        y_obs = tuple(float(v) for v in _sigmoid(raw[12:28]))

        scene_name = SCENE_CLASSES[int(np.argmax(s_probs))]
        framing_name = FRAMING_CLASSES[int(np.argmax(f_probs))]
        return (
            scene_name,
            {name: float(p) for name, p in zip(SCENE_CLASSES, s_probs)},
            framing_name,
            {name: float(p) for name, p in zip(FRAMING_CLASSES, f_probs)},
            float(np.clip(focus_x, 0.05, 0.95)),
            float(np.clip(safe_hook_y, 0.07, 0.35)),
            float(np.clip(safe_caption_y, 0.58, 0.89)),
            y_obs,
        )

    def detect_regions(
        self,
        frame_bgr: np.ndarray,
        conf_threshold: Optional[float] = None,
    ) -> Tuple[DetectedRegion, ...]:
        """Run the 512x320 YOLO11n semantic region detector."""
        if self._detector_net is None:
            return ()
        h, w = frame_bgr.shape[:2]
        if h <= 0 or w <= 0:
            return ()
        conf_thr = self._conf_threshold if conf_threshold is None else float(conf_threshold)

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        canvas, scale, pad_x, pad_y = _letterbox(rgb, DETECTOR_INPUT_W, DETECTOR_INPUT_H)
        blob = np.ascontiguousarray((canvas.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...])
        self._detector_net.setInput(blob)
        out = self._detector_net.forward()
        # Standard Ultralytics ONNX shape: [1, 4 + num_classes, N] -> transpose to [N, 4 + num_classes]
        preds = np.squeeze(out, axis=0)
        if preds.ndim != 2:
            return ()
        if preds.shape[0] == 4 + len(DETECTOR_CLASSES):
            preds = preds.T
        if preds.shape[1] != 4 + len(DETECTOR_CLASSES):
            return ()

        scores_mat = preds[:, 4:]
        cls_ids = np.argmax(scores_mat, axis=1)
        confs = scores_mat[np.arange(len(preds)), cls_ids]
        keep = confs >= conf_thr
        if not np.any(keep):
            return ()

        boxes_xywh = preds[keep, :4]
        cls_ids = cls_ids[keep]
        confs = confs[keep]

        # Convert center-xywh in letterboxed space back to normalized original frame [x1, y1, x2, y2]
        cx, cy, bw, bh = boxes_xywh[:, 0], boxes_xywh[:, 1], boxes_xywh[:, 2], boxes_xywh[:, 3]
        x1 = np.clip((cx - bw * 0.5 - pad_x) / scale / w, 0.0, 1.0)
        y1 = np.clip((cy - bh * 0.5 - pad_y) / scale / h, 0.0, 1.0)
        x2 = np.clip((cx + bw * 0.5 - pad_x) / scale / w, 0.0, 1.0)
        y2 = np.clip((cy + bh * 0.5 - pad_y) / scale / h, 0.0, 1.0)

        results: List[DetectedRegion] = []
        # Per-class NMS so overlapping semantic boxes (e.g., facecam + primary_subject) both survive
        for cls_idx in np.unique(cls_ids):
            mask = cls_ids == cls_idx
            c_x1, c_y1, c_x2, c_y2 = x1[mask], y1[mask], x2[mask], y2[mask]
            c_confs = confs[mask]
            nms_boxes = [
                [float(a * 1000.0), float(b * 1000.0), float((c - a) * 1000.0), float((d - b) * 1000.0)]
                for a, b, c, d in zip(c_x1, c_y1, c_x2, c_y2)
            ]
            indices = cv2.dnn.NMSBoxes(nms_boxes, [float(s) for s in c_confs], conf_thr, self._nms_threshold)
            if len(indices) == 0:
                continue
            label = DETECTOR_CLASSES[int(cls_idx)]
            for raw_i in np.array(indices).reshape(-1):
                i = int(raw_i)
                if (c_x2[i] - c_x1[i]) < 0.015 or (c_y2[i] - c_y1[i]) < 0.015:
                    continue
                results.append(
                    DetectedRegion(
                        label=label,
                        score=float(c_confs[i]),
                        x1=float(c_x1[i]),
                        y1=float(c_y1[i]),
                        x2=float(c_x2[i]),
                        y2=float(c_y2[i]),
                    )
                )
        results.sort(key=lambda r: r.score, reverse=True)
        return tuple(results)

    def analyze_frame(self, frame_bgr: np.ndarray, *, run_detector: bool = True) -> FrameAnalysis:
        """Analyze one BGR frame, optionally skipping the detector for non-keyframe samples."""
        scene, s_probs, framing, f_probs, focus_x, safe_hy, safe_cy, y_obs = self.predict_scene(frame_bgr)
        boxes = self.detect_regions(frame_bgr) if (run_detector and self._detector_net is not None) else ()
        return FrameAnalysis(
            scene=scene,
            scene_probs=s_probs,
            framing=framing,
            framing_probs=f_probs,
            focus_x=focus_x,
            safe_hook_y=safe_hy,
            safe_caption_y=safe_cy,
            y_obstruction=y_obs,
            boxes=boxes,
        )


def open_framing_model(
    scene_model_path: Path = SCENE_MODEL_PATH,
    detector_model_path: Path = DETECTOR_MODEL_PATH,
) -> Optional[FramingModelAnalyzer]:
    """Load the thread-local framing model analyzer, or return None if disabled/unavailable."""
    if not framing_model_enabled():
        return None
    cache_key = (str(scene_model_path), str(detector_model_path))
    cache = getattr(_THREAD_LOCAL, "framing_model_cache", None)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    if not Path(scene_model_path).is_file() and not Path(detector_model_path).is_file():
        return None
    try:
        analyzer = FramingModelAnalyzer(scene_model_path, detector_model_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Framing ONNX model unavailable (%s); using heuristic framing", exc)
        return None
    if cache is None:
        cache = {}
        _THREAD_LOCAL.framing_model_cache = cache
    cache[cache_key] = analyzer
    return analyzer


def choose_safe_overlay_y(
    obstructions: Sequence[Tuple[float, ...]],
    predicted_ys: Sequence[float],
    *,
    kind: str,
    default_y: float,
    obstruction_threshold: float = 0.55,
) -> Optional[float]:
    """Pick an unobstructed vertical center for a hook title or caption track.

    Returns None when the default placement is already clear (so layouts keep
    their established visual rhythm), or returns an adjusted normalized Y when
    the learned obstruction profile shows faces, burned-in text, or HUD sitting
    under the default band.
    """
    valid_obs = [np.asarray(o, dtype=np.float32) for o in obstructions if len(o) == OBSTRUCTION_BINS]
    if not valid_obs:
        return None
    # Use 75th percentile across sampled frames so transient flashes don't dominate,
    # while persistent faces/subtitles/titles are reliably avoided.
    profile = np.percentile(np.stack(valid_obs, axis=0), 75, axis=0)

    def band_obstruction(center_y: float) -> float:
        i0 = max(0, int((center_y - 0.045) * OBSTRUCTION_BINS))
        i1 = min(OBSTRUCTION_BINS - 1, int((center_y + 0.045) * OBSTRUCTION_BINS))
        return float(np.max(profile[i0 : i1 + 1]))

    default_occ = band_obstruction(default_y)
    if default_occ < obstruction_threshold:
        return None

    lo, hi = (0.09, 0.30) if kind == "hook" else (0.64, 0.86)
    pred_prior = float(np.median(predicted_ys)) if predicted_ys else default_y
    pred_prior = float(np.clip(pred_prior, lo, hi))

    best_y = default_y
    best_cost = default_occ
    for cand in np.linspace(lo, hi, 23):
        occ = band_obstruction(float(cand))
        # Prefer positions close to the model's predicted safe Y and not wildly far from default
        cost = occ + 0.15 * abs(float(cand) - pred_prior) + 0.10 * abs(float(cand) - default_y)
        if cost < best_cost - 0.08:
            best_cost = cost
            best_y = float(cand)

    if abs(best_y - default_y) < 0.03:
        return None
    return round(best_y, 4)

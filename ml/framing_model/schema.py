"""Shared taxonomy and tensor layout for SupoClip's Unified Framing & Layout models.

Two compact ONNX models work together inside ``cv2.dnn`` (no extra runtime dependencies):

1. ``framing_scene_v1.onnx`` (input: 1x3x192x320 RGB ImageNet-normalized):
   Outputs a single flat float32 tensor of shape ``[1, 28]``:
   - ``[0:6]``   scene_logits   (6 classes: SCENE_CLASSES)
   - ``[6:9]``   framing_logits (3 classes: FRAMING_CLASSES -> face / cover / fit)
   - ``[9]``     focus_x_logit  (sigmoid -> [0, 1] ideal horizontal center for 9:16 cover crop)
   - ``[10]``    safe_hook_y    (sigmoid -> [0, 1] ideal top hook-title center Y)
   - ``[11]``    safe_caption_y (sigmoid -> [0, 1] ideal caption center Y)
   - ``[12:28]`` y_obstruction  (16 bins over y in [0, 1], sigmoid -> obstruction probability)

2. ``framing_detector_v1.onnx`` (input: 1x3x320x512 RGB [0, 1], letterboxed YOLO11n):
   Standard anchor-free detection head predicting boxes for 6 semantic region classes
   (DETECTOR_CLASSES).
"""

from __future__ import annotations

SCENE_CLASSES: tuple[str, ...] = (
    "talking_head",
    "multi_person",
    "gameplay",
    "reaction",
    "content_fit",
    "broll_action",
)

FRAMING_CLASSES: tuple[str, ...] = (
    "face",
    "cover",
    "fit",
)

DETECTOR_CLASSES: tuple[str, ...] = (
    "primary_subject",
    "facecam",
    "hud_element",
    "burned_text",
    "content_region",
    "visual_focus",
)

SCENE_TO_ID = {name: idx for idx, name in enumerate(SCENE_CLASSES)}
FRAMING_TO_ID = {name: idx for idx, name in enumerate(FRAMING_CLASSES)}
DETECTOR_TO_ID = {name: idx for idx, name in enumerate(DETECTOR_CLASSES)}

SCENE_INPUT_WIDTH = 320
SCENE_INPUT_HEIGHT = 192
OBSTRUCTION_BINS = 16
SCENE_OUTPUT_DIM = len(SCENE_CLASSES) + len(FRAMING_CLASSES) + 3 + OBSTRUCTION_BINS  # 28

DETECTOR_INPUT_WIDTH = 512
DETECTOR_INPUT_HEIGHT = 320

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)

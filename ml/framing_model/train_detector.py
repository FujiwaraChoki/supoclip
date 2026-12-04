"""Train SupoClip's compact semantic region detector (framing_detector_v1.onnx).

Uses YOLO11n trained at 16:9-friendly 512x320 resolution on our 6 semantic
framing region classes (primary_subject, facecam, hud_element, burned_text,
content_region, visual_focus), evaluates on the held-out test split, and exports
a clean opset-12 ONNX model verified directly in OpenCV ``cv2.dnn``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

import cv2
import numpy as np
from ultralytics import YOLO

from schema import (
    DETECTOR_CLASSES,
    DETECTOR_INPUT_HEIGHT,
    DETECTOR_INPUT_WIDTH,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-yaml", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--export-onnx", type=Path, required=True)
    parser.add_argument("--base-weights", type=str, default="yolo11n.pt")
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--batch", type=int, default=64)
    args = parser.parse_args()

    model = YOLO(args.base_weights)
    train_results = model.train(
        data=str(args.data_yaml),
        epochs=args.epochs,
        imgsz=[DETECTOR_INPUT_HEIGHT, DETECTOR_INPUT_WIDTH],
        rect=False,
        batch=args.batch,
        device=0,
        workers=8,
        project=str(args.project.resolve()),
        name="framing_detector_v1",
        exist_ok=True,
        cos_lr=True,
        patience=15,
        lr0=0.004,
        lrf=0.05,
        fliplr=0.5,
        flipud=0.0,  # Vertical flip breaks top/bottom caption & HUD priors
        degrees=0.0,  # Video frames are axis-aligned
        mosaic=0.4,
        close_mosaic=10,
        scale=0.35,
        hsv_h=0.012,
        hsv_s=0.45,
        hsv_v=0.35,
        verbose=True,
    )

    save_dir = Path(model.trainer.save_dir)
    best_pt = save_dir / "weights" / "best.pt"
    best_model = YOLO(str(best_pt))

    print("\nEvaluating best detector on held-out TEST split...", flush=True)
    test_res = best_model.val(
        data=str(args.data_yaml),
        split="test",
        imgsz=[DETECTOR_INPUT_HEIGHT, DETECTOR_INPUT_WIDTH],
        batch=32,
        device=0,
    )
    per_class = {}
    for idx, cls_name in enumerate(DETECTOR_CLASSES):
        if idx < len(test_res.box.ap50):
            per_class[cls_name] = {
                "ap50": round(float(test_res.box.ap50[idx]), 4),
                "ap50_95": round(float(test_res.box.ap[idx]), 4),
            }
    metrics = {
        "mAP50": round(float(test_res.box.map50), 4),
        "mAP50_95": round(float(test_res.box.map), 4),
        "precision": round(float(test_res.box.mp), 4),
        "recall": round(float(test_res.box.mr), 4),
        "per_class": per_class,
    }
    print("Detector TEST metrics:", json.dumps(metrics, indent=2), flush=True)
    (args.project / "framing_detector_v1" / "test_metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8"
    )

    exported = best_model.export(
        format="onnx",
        imgsz=[DETECTOR_INPUT_HEIGHT, DETECTOR_INPUT_WIDTH],
        opset=12,
        simplify=True,
        dynamic=False,
    )
    args.export_onnx.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(exported), args.export_onnx)

    # Verify directly in OpenCV cv2.dnn
    net = cv2.dnn.readNetFromONNX(str(args.export_onnx))
    dummy = np.zeros((1, 3, DETECTOR_INPUT_HEIGHT, DETECTOR_INPUT_WIDTH), dtype=np.float32)
    net.setInput(dummy)
    out = net.forward()
    size_mb = args.export_onnx.stat().st_size / (1024 * 1024)
    print(f"Detector ONNX verified in cv2.dnn: output_shape={out.shape}, size={size_mb:.2f} MB", flush=True)
    assert out.ndim == 3 and out.shape[1] == 4 + len(DETECTOR_CLASSES), f"Unexpected detector shape: {out.shape}"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

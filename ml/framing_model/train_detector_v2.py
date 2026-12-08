"""Train upgraded v2 semantic region detector (YOLO11s at 640x384).

Upgrades from YOLO11n (512x320) to YOLO11s (640x384) trained on Qwen4-35B-A3B
teacher labels for higher recall on small HUD elements, burned-in subtitles,
and readable content regions. Exports opset-12 ONNX verified in cv2.dnn.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

import cv2
import numpy as np
from ultralytics import YOLO

from schema import DETECTOR_CLASSES

V2_WIDTH = 640
V2_HEIGHT = 384


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-yaml", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--export-onnx", type=Path, required=True)
    parser.add_argument("--base-weights", type=str, default="yolo11s.pt")
    parser.add_argument("--epochs", type=int, default=80)
    parser.add_argument("--batch", type=int, default=48)
    args = parser.parse_args()

    model = YOLO(args.base_weights)
    model.train(
        data=str(args.data_yaml),
        epochs=args.epochs,
        imgsz=V2_WIDTH,
        rect=False,
        batch=args.batch,
        device=0,
        workers=8,
        project=str(args.project.resolve()),
        name="framing_detector_v2",
        exist_ok=True,
        cos_lr=True,
        patience=18,
        lr0=0.003,
        lrf=0.05,
        fliplr=0.5,
        flipud=0.0,
        degrees=0.0,
        mosaic=0.45,
        close_mosaic=12,
        scale=0.35,
        hsv_h=0.012,
        hsv_s=0.45,
        hsv_v=0.35,
        verbose=True,
    )

    save_dir = Path(model.trainer.save_dir)
    best_pt = save_dir / "weights" / "best.pt"
    best_model = YOLO(str(best_pt))

    print("\nEvaluating best v2 detector on held-out TEST split...", flush=True)
    test_res = best_model.val(
        data=str(args.data_yaml),
        split="test",
        imgsz=V2_WIDTH,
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
    print("Detector v2 TEST metrics:", json.dumps(metrics, indent=2), flush=True)
    (save_dir / "test_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    exported = best_model.export(
        format="onnx",
        imgsz=[V2_HEIGHT, V2_WIDTH],
        opset=12,
        simplify=True,
        dynamic=False,
    )
    args.export_onnx.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(exported), args.export_onnx)

    net = cv2.dnn.readNetFromONNX(str(args.export_onnx))
    net.setInput(np.zeros((1, 3, V2_HEIGHT, V2_WIDTH), dtype=np.float32))
    out = net.forward()
    size_mb = args.export_onnx.stat().st_size / (1024 * 1024)
    print(f"Detector v2 ONNX verified in cv2.dnn: output_shape={out.shape}, size={size_mb:.2f} MB", flush=True)
    assert out.ndim == 3 and out.shape[1] == 4 + len(DETECTOR_CLASSES), f"Unexpected shape: {out.shape}"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

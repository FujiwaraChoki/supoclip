"""Build YOLO detection dataset and multi-task scene dataset from teacher labels.

Preserves strict video-level train/val/test splits. Optionally synthesizes
targeted hard-case augmentations ONLY on the training split (letterbox bars,
stylized burned-in captions, portrait-in-landscape) with exact ground-truth
bounding boxes, leaving val and test 100% pure real footage.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import shutil
from typing import Any, Dict, List

import cv2
import numpy as np

from schema import (
    DETECTOR_CLASSES,
    DETECTOR_TO_ID,
    OBSTRUCTION_BINS,
)


def _recompute_obstruction(boxes: List[Dict[str, Any]], scene: str, framing: str) -> tuple[List[float], float, float]:
    bins = np.zeros(OBSTRUCTION_BINS, dtype=np.float32)
    weights = {
        "primary_subject": 0.90,
        "facecam": 0.85,
        "burned_text": 1.00,
        "content_region": 0.95,
        "hud_element": 0.70,
        "visual_focus": 0.45,
    }
    for box in boxes:
        label = box["label"]
        w = weights.get(label, 0.4)
        _, y1, _, y2 = box["bbox_norm"]
        if label == "primary_subject":
            face_y2 = y1 + (y2 - y1) * 0.58
            for i in range(OBSTRUCTION_BINS):
                by0, by1 = i / OBSTRUCTION_BINS, (i + 1) / OBSTRUCTION_BINS
                ov_f = max(0.0, min(by1, face_y2) - max(by0, y1)) * OBSTRUCTION_BINS
                ov_b = max(0.0, min(by1, y2) - max(by0, face_y2)) * OBSTRUCTION_BINS
                bins[i] = max(bins[i], min(1.0, ov_f * 0.95 + ov_b * 0.25))
            continue
        for i in range(OBSTRUCTION_BINS):
            by0, by1 = i / OBSTRUCTION_BINS, (i + 1) / OBSTRUCTION_BINS
            ov = max(0.0, min(by1, y2) - max(by0, y1)) * OBSTRUCTION_BINS
            if ov > 0.05:
                bins[i] = max(bins[i], min(1.0, ov * w))

    def pick(lo: float, hi: float, pref: float) -> float:
        best_y, best_cost = pref, 1e9
        for cand in np.linspace(lo, hi, 25):
            i0 = max(0, int((cand - 0.045) * OBSTRUCTION_BINS))
            i1 = min(OBSTRUCTION_BINS - 1, int((cand + 0.045) * OBSTRUCTION_BINS))
            cost = float(np.max(bins[i0 : i1 + 1])) + abs(cand - pref) * 0.35
            if cost < best_cost:
                best_cost, best_y = cost, float(cand)
        return round(best_y, 4)

    if framing == "fit" or scene == "content_fit":
        return [round(float(v), 4) for v in bins], 0.16, 0.80
    return [round(float(v), 4) for v in bins], pick(0.09, 0.30, 0.14), pick(0.64, 0.86, 0.78)


def _synthesize_hard_caption_sample(row: Dict[str, Any], out_dir: Path, rng: random.Random, idx: int) -> Dict[str, Any] | None:
    """Overlay realistic stylized subtitles on a training frame with exact ground-truth box."""
    img = cv2.imread(row["image_path"])
    if img is None:
        return None
    h, w = img.shape[:2]
    phrases = [
        "WAIT UNTIL YOU SEE THIS",
        "THIS CHANGED EVERYTHING",
        "NOBODY EXPECTED WHAT HAPPENED",
        "THE REAL REASON IT FAILED",
        "WATCH THE TOP RIGHT CORNER",
        "THREE MISTAKES EVERYONE MAKES",
        "HOW WE SCALED TO ONE MILLION",
        "DON'T MAKE THIS MISTAKE",
    ]
    text = rng.choice(phrases)
    font = rng.choice([cv2.FONT_HERSHEY_DUPLEX, cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_TRIPLEX])
    scale = rng.uniform(0.65, 1.1)
    thickness = rng.choice([2, 3])
    (tw, th), baseline = cv2.getTextSize(text, font, scale, thickness)
    if tw > w * 0.92:
        scale *= (w * 0.88) / tw
        (tw, th), baseline = cv2.getTextSize(text, font, scale, thickness)

    band = rng.choice(["bottom", "top", "middle"])
    cx = int(w * rng.uniform(0.42, 0.58))
    x0 = max(8, min(w - tw - 8, cx - tw // 2))
    if band == "bottom":
        y_base = int(h * rng.uniform(0.84, 0.93))
    elif band == "top":
        y_base = int(h * rng.uniform(0.12, 0.22))
    else:
        y_base = int(h * rng.uniform(0.46, 0.58))

    # Optional pill background or bold outline
    pad = 8
    bx1, by1 = max(0, x0 - pad), max(0, y_base - th - pad)
    bx2, by2 = min(w - 1, x0 + tw + pad), min(h - 1, y_base + baseline + pad)
    if rng.random() < 0.5:
        overlay = img.copy()
        bg_col = rng.choice([(15, 15, 15), (0, 180, 255), (230, 40, 40)])
        cv2.rectangle(overlay, (bx1, by1), (bx2, by2), bg_col, -1)
        cv2.addWeighted(overlay, 0.75, img, 0.25, 0, img)
    fg_col = rng.choice([(255, 255, 255), (40, 240, 255), (80, 255, 120)])
    cv2.putText(img, text, (x0, y_base), font, scale, (0, 0, 0), thickness + 3, cv2.LINE_AA)
    cv2.putText(img, text, (x0, y_base), font, scale, fg_col, thickness, cv2.LINE_AA)

    fid = f"syn_cap_{idx:04d}__{row['frame_id']}"
    out_path = out_dir / f"{fid}.jpg"
    cv2.imwrite(str(out_path), img, [int(cv2.IMWRITE_JPEG_QUALITY), 90])

    new_boxes = list(row["boxes"]) + [
        {"label": "burned_text", "bbox_norm": [round(bx1 / w, 4), round(by1 / h, 4), round(bx2 / w, 4), round(by2 / h, 4)]}
    ]
    obs, shy, scy = _recompute_obstruction(new_boxes, row["scene"], row["framing"])
    return {
        **row,
        "frame_id": fid,
        "image_path": str(out_path),
        "boxes": new_boxes,
        "y_obstruction": obs,
        "safe_hook_y": shy,
        "safe_caption_y": scy,
        "synthetic": True,
    }


def _write_yolo_sample(row: Dict[str, Any], img_dir: Path, lbl_dir: Path) -> None:
    src = Path(row["image_path"])
    dst_img = img_dir / f"{row['frame_id']}.jpg"
    if not dst_img.exists():
        try:
            dst_img.symlink_to(src.resolve())
        except OSError:
            shutil.copy2(src, dst_img)

    lines: List[str] = []
    for b in row["boxes"]:
        cls_id = DETECTOR_TO_ID[b["label"]]
        x1, y1, x2, y2 = b["bbox_norm"]
        cx = (x1 + x2) * 0.5
        cy = (y1 + y2) * 0.5
        bw = max(0.005, x2 - x1)
        bh = max(0.005, y2 - y1)
        lines.append(f"{cls_id} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")
    (lbl_dir / f"{row['frame_id']}.txt").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels-jsonl", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--synthetic-captions", type=int, default=350)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rows: List[Dict[str, Any]] = []
    with args.labels_jsonl.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if Path(row["image_path"]).is_file():
                rows.append(row)

    # Verify zero video leakage across splits
    split_videos: Dict[str, set[str]] = {"train": set(), "val": set(), "test": set()}
    for r in rows:
        split_videos[r["split"]].add(r["video_id"])
    assert not (split_videos["train"] & split_videos["val"]), "Video leak between train and val!"
    assert not (split_videos["train"] & split_videos["test"]), "Video leak between train and test!"
    assert not (split_videos["val"] & split_videos["test"]), "Video leak between val and test!"

    yolo_dir = args.out_dir / "yolo"
    scene_dir = args.out_dir / "scene"
    syn_dir = args.out_dir / "synthetic_train"
    for split in ("train", "val", "test"):
        (yolo_dir / "images" / split).mkdir(parents=True, exist_ok=True)
        (yolo_dir / "labels" / split).mkdir(parents=True, exist_ok=True)
    scene_dir.mkdir(parents=True, exist_ok=True)
    syn_dir.mkdir(parents=True, exist_ok=True)

    by_split: Dict[str, List[Dict[str, Any]]] = {"train": [], "val": [], "test": []}
    for r in rows:
        by_split[r["split"]].append(r)

    # Add controlled synthetic burned-in caption augmentations ONLY to train
    rng = random.Random(args.seed)
    train_pool = [r for r in by_split["train"] if r["scene"] != "content_fit"]
    if train_pool and args.synthetic_captions > 0:
        syn_added = 0
        for i in range(args.synthetic_captions):
            base = rng.choice(train_pool)
            syn = _synthesize_hard_caption_sample(base, syn_dir, rng, i)
            if syn is not None:
                by_split["train"].append(syn)
                syn_added += 1
        print(f"Added {syn_added} train-only synthetic caption samples (val/test 100% real).", flush=True)

    for split in ("train", "val", "test"):
        split_rows = by_split[split]
        scene_path = scene_dir / f"{split}.jsonl"
        with scene_path.open("w", encoding="utf-8") as fh:
            for r in split_rows:
                fh.write(json.dumps(r) + "\n")
                _write_yolo_sample(r, yolo_dir / "images" / split, yolo_dir / "labels" / split)

    data_yaml = "\n".join(
        [
            f"path: {yolo_dir.resolve()}",
            "train: images/train",
            "val: images/val",
            "test: images/test",
            "names:",
            *[f"  {i}: {name}" for i, name in enumerate(DETECTOR_CLASSES)],
            "",
        ]
    )
    (yolo_dir / "data.yaml").write_text(data_yaml, encoding="utf-8")

    # Summary stats
    print("Dataset summary (zero video leakage verified):")
    for split in ("train", "val", "test"):
        s_rows = by_split[split]
        sc = Counter(r["scene"] for r in s_rows)
        fr = Counter(r["framing"] for r in s_rows)
        bc = Counter(b["label"] for r in s_rows for b in r["boxes"])
        print(f"  [{split}] frames={len(s_rows)} videos={len(split_videos[split])}")
        print(f"    scenes:  {dict(sc)}")
        print(f"    framing: {dict(fr)}")
        print(f"    boxes:   {dict(bc)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# SupoClip Unified Framing & Layout Vision Models

Reproducible training, teacher-distillation, evaluation, and A/B benchmarking pipeline for SupoClip's bundled framing models (`backend/src/media/models/framing_scene_v1.onnx` and `backend/src/media/models/framing_detector_v1.onnx`).

## Architecture

Two compact ONNX models run directly inside OpenCV (`cv2.dnn.readNetFromONNX`) with **no extra backend Python dependencies**:

1. **`framing_scene_v1.onnx`** (EfficientNet-B0 with geometry-preserving horizontal & vertical spatial heads, `320×192` RGB input, ~17 MB FP32):
   - Predicts a flat `[1, 28]` tensor:
     - `[0:6]` scene class logits (`talking_head`, `multi_person`, `gameplay`, `reaction`, `content_fit`, `broll_action`)
     - `[6:9]` framing decision logits (`face`, `cover`, `fit`)
     - `[9]` ideal horizontal 9:16 crop center `focus_x` (via 1D horizontal spatial branch so left/right position is preserved)
     - `[10:12]` safe overlay Y centers (`safe_hook_y`, `safe_caption_y`)
     - `[12:28]` 16-bin vertical obstruction profile (faces, burned-in text, HUD) via 1D vertical spatial branch
2. **`framing_detector_v1.onnx`** (YOLO11n, `512×320` 16:9-friendly input, ~10 MB FP32):
   - Detects 6 semantic framing regions:
     - `primary_subject` (active foreground person, excluding background extras / backs of heads)
     - `facecam` (streamer/reactor inset or keyed-out camera panel)
     - `hud_element` (minimap, timer, score counter, killfeed, health bar)
     - `burned_text` (burned-in captions, subtitles, lower thirds, callouts in any language)
     - `content_region` (slides, code, tweets, documents, quiz cards, charts)
     - `visual_focus` (non-person focal action/object)

## Pipeline Steps

```bash
# 1. Collect diverse public landscape videos across 20+ formats
python ml/framing_model/collect_corpus.py --out-dir ./work/corpus --clip-seconds 60

# 2. Extract visually deduplicated keyframes with strict video-level train/val/test splits
python ml/framing_model/extract_frames.py --manifest ./work/corpus/manifest.json --out-dir ./work/frames

# 3. Teacher auto-labeling on GPU with Qwen3-VL-8B-Instruct + geometric validation & QA overlays
python ml/framing_model/teacher_label.py \
  --frames-index ./work/frames/frames_index.json \
  --out-jsonl ./work/labels/teacher.jsonl \
  --qa-dir ./work/labels/qa

# 4. Build leak-free YOLO + multi-task scene datasets (train-only synthetic hard-caption augmentation)
python ml/framing_model/build_dataset.py \
  --labels-jsonl ./work/labels/teacher.jsonl \
  --out-dir ./work/dataset

# 5. Train spatial scene model + verify cv2.dnn ONNX parity
python ml/framing_model/train_scene.py \
  --data-dir ./work/dataset/scene \
  --out-dir ./work/runs/scene \
  --export-onnx ./work/exports/framing_scene_v1.onnx

# 6. Train YOLO11n semantic region detector + verify cv2.dnn ONNX parity
python ml/framing_model/train_detector.py \
  --data-yaml ./work/dataset/yolo/data.yaml \
  --project ./work/runs/detector \
  --export-onnx ./work/exports/framing_detector_v1.onnx

# 7. Before/after A/B benchmark against heuristic framing (FRAMING_MODEL=off vs auto)
python ml/framing_model/benchmark_ab.py --videos ./work/test_clips/*.mp4 --out-dir ./work/ab --render
```

## Runtime Control

In production, SupoClip loads both ONNX files automatically when present under `backend/src/media/models/`. Set `FRAMING_MODEL=off` to fall back to the pure heuristic pipeline for A/B comparisons.

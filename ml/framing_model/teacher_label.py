"""Teacher auto-labeling with Qwen3-VL-8B-Instruct on GPU.

Produces structured framing, layout, crop-center, and semantic bounding-box
annotations for every extracted frame, plus geometric sanity checks and QA
visualization overlays so annotations can be visually audited before training.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image
import torch
from transformers import AutoModelForImageTextToText, AutoProcessor

from schema import (
    DETECTOR_CLASSES,
    FRAMING_CLASSES,
    OBSTRUCTION_BINS,
    SCENE_CLASSES,
)

TEACHER_PROMPT = """You are a senior short-form vertical (9:16) video editor analyzing a 16:9 video frame.
Return ONLY valid JSON (no markdown fences, no commentary) with this exact schema:
{
  "scene": "talking_head" | "multi_person" | "gameplay" | "reaction" | "content_fit" | "broll_action",
  "framing": "face" | "cover" | "fit",
  "focus_x": <float 0.0..1.0>,
  "boxes": [
    {"label": "primary_subject" | "facecam" | "hud_element" | "burned_text" | "content_region" | "visual_focus", "bbox": [x1, y1, x2, y2]}
  ]
}

Strict definitions:
- scene:
  - "talking_head": single main speaker/presenter on camera.
  - "multi_person": 2+ main speakers (interview, podcast desk, panel, split webcam call).
  - "gameplay": video game footage (with or without a streamer camera).
  - "reaction": creator/reactor PiP or split reacting to another video/image/meme.
  - "content_fit": dense readable full-width content (slides, code IDE, document, spreadsheet, tweet/post, quiz card, chart/diagram) that MUST be shown full-width ("fit") so text/data is not cut off.
  - "broll_action": wide shot, sports, vlog B-roll, cooking/product demo, scenery without a dominant talking head.
- framing:
  - "face": confident close/medium person(s) to track with a full-height 9:16 crop.
  - "cover": live footage, gameplay, B-roll, sports, or wide shot that should fill 9:16 height centered at focus_x.
  - "fit": ONLY when the viewer needs the full horizontal width to read text, slides, code, charts, quiz cards, or call grids. Never use "fit" for ordinary talking heads, interviews, or gameplay with a single subtitle line.
- focus_x: ideal horizontal center (0.0=left, 1.0=right) for a 9:16 full-height crop focusing on the active subject or action (never a wall or empty background).
- boxes (all coordinates integers in 0..1000 normalized to [x1, y1, x2, y2]):
  - "primary_subject": head+upper body of each foreground speaker/subject (skip blurry background extras or backs of heads).
  - "facecam": webcam inset rectangle OR keyed-out streamer/reactor panel over gameplay/screen (group side-by-side duo cams into one facecam box if adjacent).
  - "hud_element": important game/stream HUD (minimap, timer, score counter, killfeed, health bar, chat panel).
  - "burned_text": burned-in captions, subtitles, lower thirds, on-screen titles/callouts (any language).
  - "content_region": bounding box of readable slides, code, tweets, quiz cards, charts, or UI panels.
  - "visual_focus": primary non-person action/object (game crosshair/character, sports ball/player, food dish, product demo).
Limit to at most 10 most important boxes. Return compact JSON only."""


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    snippet = text[start : end + 1]
    try:
        return json.loads(snippet)
    except json.JSONDecodeError:
        # Try fixing trailing commas
        cleaned = re.sub(r",\s*([}\]])", r"\1", snippet)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return None


def _compute_obstruction_and_safe_y(
    boxes: List[Dict[str, Any]],
    scene: str,
    framing: str,
) -> Tuple[List[float], float, float]:
    """Derive 16-bin vertical obstruction profile and safe hook/caption Y centers."""
    bins = np.zeros(OBSTRUCTION_BINS, dtype=np.float32)

    # Weights for how strongly each region should NOT be covered by hook title or captions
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
        x1, y1, x2, y2 = box["bbox_norm"]
        # For primary_subject, the upper 55% (face/eyes/mouth) is critical to keep clear;
        # lower chest/torso is much safer for captions!
        if label == "primary_subject":
            face_y2 = y1 + (y2 - y1) * 0.58
            for i in range(OBSTRUCTION_BINS):
                by0, by1 = i / OBSTRUCTION_BINS, (i + 1) / OBSTRUCTION_BINS
                ov_face = max(0.0, min(by1, face_y2) - max(by0, y1)) / (1.0 / OBSTRUCTION_BINS)
                ov_body = max(0.0, min(by1, y2) - max(by0, face_y2)) / (1.0 / OBSTRUCTION_BINS)
                bins[i] = max(bins[i], min(1.0, ov_face * 0.95 + ov_body * 0.25))
            continue

        # Weight horizontally-centered regions higher since 9:16 crops center on the frame
        for i in range(OBSTRUCTION_BINS):
            by0, by1 = i / OBSTRUCTION_BINS, (i + 1) / OBSTRUCTION_BINS
            ov = max(0.0, min(by1, y2) - max(by0, y1)) / (1.0 / OBSTRUCTION_BINS)
            if ov > 0.05:
                bins[i] = max(bins[i], min(1.0, ov * w))

    # Pick safe hook title Y in top band [0.08 .. 0.32] (prefer ~0.14 if unobstructed)
    def pick_safe_y(lo: float, hi: float, preferred: float) -> float:
        best_y = preferred
        best_cost = 1e9
        for cand in np.linspace(lo, hi, 25):
            # Evaluate a window of +-0.045 around candidate center
            idx_lo = max(0, int((cand - 0.045) * OBSTRUCTION_BINS))
            idx_hi = min(OBSTRUCTION_BINS - 1, int((cand + 0.045) * OBSTRUCTION_BINS))
            occ = float(np.max(bins[idx_lo : idx_hi + 1]))
            dist_pen = abs(cand - preferred) * 0.35
            cost = occ + dist_pen
            if cost < best_cost:
                best_cost = cost
                best_y = float(cand)
        return round(best_y, 4)

    if framing == "fit" or scene == "content_fit":
        # Fitted 16:9 sits in vertical center (~0.34..0.66); top/bottom blur bands are ideal
        safe_hook_y = 0.16
        safe_caption_y = 0.80
    else:
        safe_hook_y = pick_safe_y(0.09, 0.30, 0.14)
        safe_caption_y = pick_safe_y(0.64, 0.86, 0.78)

    return [round(float(v), 4) for v in bins], safe_hook_y, safe_caption_y


def _validate_and_normalize(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    scene = str(raw.get("scene", "")).strip().lower()
    if scene not in SCENE_CLASSES:
        return None
    framing = str(raw.get("framing", "")).strip().lower()
    if framing not in FRAMING_CLASSES:
        framing = "fit" if scene == "content_fit" else ("face" if scene in ("talking_head", "multi_person") else "cover")
    # Enforce consistency: content_fit -> fit
    if scene == "content_fit":
        framing = "fit"

    try:
        focus_x = float(raw.get("focus_x", 0.5))
    except (TypeError, ValueError):
        focus_x = 0.5
    focus_x = float(np.clip(focus_x, 0.05, 0.95))

    clean_boxes: List[Dict[str, Any]] = []
    for item in (raw.get("boxes") or []):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label", "")).strip().lower()
        if label not in DETECTOR_CLASSES:
            continue
        bbox = item.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in bbox)
        except (TypeError, ValueError):
            continue
        # Detect whether teacher returned 0..1000 or 0..1
        scale = 1000.0 if max(x1, y1, x2, y2) > 1.5 else 1.0
        x1, y1, x2, y2 = x1 / scale, y1 / scale, x2 / scale, y2 / scale
        if x1 > x2:
            x1, x2 = x2, x1
        if y1 > y2:
            y1, y2 = y2, y1
        x1 = float(np.clip(x1, 0.0, 1.0))
        y1 = float(np.clip(y1, 0.0, 1.0))
        x2 = float(np.clip(x2, 0.0, 1.0))
        y2 = float(np.clip(y2, 0.0, 1.0))
        bw, bh = x2 - x1, y2 - y1
        # Filter degenerate boxes
        if bw < 0.02 or bh < 0.02 or (bw * bh) < 0.0008:
            continue
        if bw > 0.99 and bh > 0.99 and label not in ("content_region", "visual_focus"):
            continue
        clean_boxes.append(
            {
                "label": label,
                "bbox_norm": [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)],
            }
        )
        if len(clean_boxes) >= 12:
            break

    # Refine focus_x if primary_subject or visual_focus exists and focus_x was default 0.5
    obstruction, safe_hook_y, safe_caption_y = _compute_obstruction_and_safe_y(clean_boxes, scene, framing)
    return {
        "scene": scene,
        "framing": framing,
        "focus_x": round(focus_x, 4),
        "safe_hook_y": safe_hook_y,
        "safe_caption_y": safe_caption_y,
        "y_obstruction": obstruction,
        "boxes": clean_boxes,
    }


def _draw_qa_overlay(image_path: Path, ann: Dict[str, Any], out_path: Path) -> None:
    img = cv2.imread(str(image_path))
    if img is None:
        return
    h, w = img.shape[:2]
    colors = {
        "primary_subject": (60, 230, 80),
        "facecam": (255, 190, 40),
        "hud_element": (255, 110, 230),
        "burned_text": (60, 80, 255),
        "content_region": (240, 220, 60),
        "visual_focus": (50, 180, 255),
    }
    for b in ann["boxes"]:
        x1, y1, x2, y2 = b["bbox_norm"]
        c = colors.get(b["label"], (200, 200, 200))
        p1, p2 = (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h))
        cv2.rectangle(img, p1, p2, c, 2)
        cv2.putText(img, b["label"], (p1[0] + 2, max(14, p1[1] + 14)), 0, 0.45, c, 1, cv2.LINE_AA)
    fx = int(ann["focus_x"] * w)
    cv2.line(img, (fx, 0), (fx, h), (0, 255, 255), 1)
    hy = int(ann["safe_hook_y"] * h)
    cy = int(ann["safe_caption_y"] * h)
    cv2.line(img, (0, hy), (w, hy), (0, 200, 100), 1)
    cv2.line(img, (0, cy), (w, cy), (255, 140, 0), 1)
    cv2.rectangle(img, (0, 0), (w, 22), (20, 20, 20), -1)
    cv2.putText(
        img,
        f"{ann['scene']} | {ann['framing']} | fx={ann['focus_x']:.2f} | boxes={len(ann['boxes'])}",
        (6, 16), 0, 0.5, (255, 255, 255), 1, cv2.LINE_AA,
    )
    cv2.imwrite(str(out_path), img, [int(cv2.IMWRITE_JPEG_QUALITY), 88])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames-index", type=Path, required=True)
    parser.add_argument("--out-jsonl", type=Path, required=True)
    parser.add_argument("--qa-dir", type=Path, default=None)
    parser.add_argument("--model-id", type=str, default="Qwen/Qwen3-VL-8B-Instruct")
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--max-frames", type=int, default=0, help="0 = label all frames")
    parser.add_argument("--max-new-tokens", type=int, default=320)
    args = parser.parse_args()

    frames = json.loads(args.frames_index.read_text(encoding="utf-8"))
    if args.max_frames > 0:
        frames = frames[: args.max_frames]

    args.out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    if args.qa_dir:
        args.qa_dir.mkdir(parents=True, exist_ok=True)

    # Resume support: skip already labeled frame_ids
    done_ids: set[str] = set()
    if args.out_jsonl.is_file():
        with args.out_jsonl.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    done_ids.add(json.loads(line)["frame_id"])
                except Exception:
                    pass
    todo = [f for f in frames if f["frame_id"] not in done_ids]
    print(f"Total frames: {len(frames)}, already labeled: {len(done_ids)}, remaining: {len(todo)}", flush=True)
    if not todo:
        return 0

    free_bytes, total_bytes = torch.cuda.mem_get_info(0)
    free_gb = free_bytes / (1024 ** 3)
    use_4bit = free_gb < 20.0
    print(
        f"Loading teacher model {args.model_id} "
        f"({'4-bit NF4' if use_4bit else 'bf16'}, free VRAM={free_gb:.1f} GiB)...",
        flush=True,
    )
    t_load = time.time()
    processor = AutoProcessor.from_pretrained(args.model_id)
    processor.tokenizer.padding_side = "left"
    load_kwargs: Dict[str, Any] = {"device_map": {"": 0}}
    if use_4bit:
        from transformers import BitsAndBytesConfig
        load_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
        )
    else:
        load_kwargs["dtype"] = torch.bfloat16
    model = AutoModelForImageTextToText.from_pretrained(args.model_id, **load_kwargs)
    model.eval()
    print(f"Loaded in {time.time() - t_load:.1f}s", flush=True)

    t0 = time.time()
    ok_count = 0
    fail_count = 0
    qa_saved = 0

    with args.out_jsonl.open("a", encoding="utf-8") as out_fh:
        for start in range(0, len(todo), args.batch_size):
            batch = todo[start : start + args.batch_size]
            pil_images: List[Image.Image] = []
            valid_batch: List[Dict[str, Any]] = []
            for rec in batch:
                p = Path(rec["image_path"])
                if not p.is_file():
                    continue
                img = Image.open(p).convert("RGB")
                # Resize teacher view to 448px wide (exact 16:9 multiple of 28) for fast VLM batching
                if img.width > 448:
                    nh = max(28, int(round(img.height * (448 / img.width))) // 28 * 28)
                    img = img.resize((448, nh), Image.Resampling.BILINEAR)
                pil_images.append(img)
                valid_batch.append(rec)

            if not valid_batch:
                continue

            texts = []
            for img in pil_images:
                messages = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image", "image": img},
                            {"type": "text", "text": TEACHER_PROMPT},
                        ],
                    }
                ]
                texts.append(processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True))

            inputs = processor(
                text=texts,
                images=pil_images,
                padding=True,
                return_tensors="pt",
            ).to(model.device)

            with torch.inference_mode():
                generated = model.generate(
                    **inputs,
                    max_new_tokens=args.max_new_tokens,
                    do_sample=False,
                )

            prompt_len = inputs["input_ids"].shape[1]
            decoded = processor.batch_decode(
                generated[:, prompt_len:], skip_special_tokens=True, clean_up_tokenization_spaces=False
            )

            for rec, raw_text in zip(valid_batch, decoded):
                parsed = _extract_json(raw_text)
                ann = _validate_and_normalize(parsed) if parsed else None
                if ann is None:
                    fail_count += 1
                    continue
                row = {**rec, **ann}
                out_fh.write(json.dumps(row) + "\n")
                ok_count += 1
                if args.qa_dir and qa_saved < 40 and ok_count % max(1, len(todo) // 40) == 0:
                    _draw_qa_overlay(Path(rec["image_path"]), ann, args.qa_dir / f"qa_{qa_saved:02d}_{rec['frame_id']}.jpg")
                    qa_saved += 1
            out_fh.flush()

            done_now = start + len(batch)
            if done_now % (args.batch_size * 5) == 0 or done_now >= len(todo):
                elapsed = time.time() - t0
                rate = (ok_count + fail_count) / max(0.1, elapsed)
                eta = (len(todo) - done_now) / max(0.01, rate)
                print(
                    f"  labeled {done_now}/{len(todo)} (ok={ok_count}, fail={fail_count}) | "
                    f"{rate:.2f} img/s | ETA {eta/60:.1f}m",
                    flush=True,
                )

    print(f"Teacher labeling complete: ok={ok_count}, fail={fail_count} in {(time.time()-t0)/60:.1f}m", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

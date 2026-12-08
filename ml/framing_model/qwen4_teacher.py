"""High-throughput teacher auto-labeling with Qwen/Qwen4-35B-A3B-FP8 on 80GB+ GPU.

Designed to run on an H100/A100 80GB or RTX Pro 6000 96GB GPU (e.g., Google
Colab Pro+ / Ultra) using ``vLLM`` offline batched multimodal inference (or
``transformers`` fallback) to generate sharper v2 framing, HUD, burned-in text,
facecam, and content-region labels across the entire extracted frame corpus.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

from schema import (
    DETECTOR_CLASSES,
    FRAMING_CLASSES,
    OBSTRUCTION_BINS,
    SCENE_CLASSES,
)

QWEN4_TEACHER_PROMPT = """You are a senior short-form vertical (9:16) video editor analyzing a 16:9 frame.
Return ONLY valid compact JSON (no markdown, no explanation):
{
  "scene": "talking_head" | "multi_person" | "gameplay" | "reaction" | "content_fit" | "broll_action",
  "framing": "face" | "cover" | "fit",
  "focus_x": <float 0.0..1.0>,
  "boxes": [
    {"label": "primary_subject" | "facecam" | "hud_element" | "burned_text" | "content_region" | "visual_focus", "bbox": [x1, y1, x2, y2]}
  ]
}

Precise rules (pay extra attention to small HUD elements, burned-in subtitles, and readable content):
- scene:
  - "talking_head": single foreground speaker/presenter.
  - "multi_person": 2+ foreground speakers (interview, podcast, panel, split webcam call).
  - "gameplay": video game footage (with or without streamer camera).
  - "reaction": creator PiP/overlay reacting to another video, tweet, meme, or webpage.
  - "content_fit": dense readable full-width content (slides, code IDE, document, webpage, tweet/Reddit post, quiz/trivia card, chart/graph) whose full width MUST be preserved ("fit").
  - "broll_action": wide shot, sports, vlog B-roll, cooking/product demo, scenery.
- framing:
  - "face": confident close/medium foreground speaker(s) for a full-height 9:16 crop.
  - "cover": live footage, gameplay, sports, or B-roll filling 9:16 height centered at focus_x.
  - "fit": ONLY when full horizontal width is required to read slides, code, quiz cards, charts, or webpages. Never use "fit" for talking heads or live footage with just a subtitle line or background posters.
- focus_x: ideal horizontal center (0.0..1.0) for a 9:16 full-height crop on the main subject/action (never empty background or back of a head).
- boxes (integers 0..1000 normalized [x1, y1, x2, y2], up to 12 most important boxes):
  - "primary_subject": head + upper torso of each foreground speaker/person (skip blurry extras or backs of heads).
  - "facecam": webcam rectangle OR keyed-out streamer/reactor panel (merge adjacent side-by-side duo cams into one box).
  - "hud_element": EVERY visible game/stream HUD element (minimap, health/ammo bar, timer, score/killfeed, hotbar, chat overlay). Be thorough!
  - "burned_text": EVERY burned-in caption, subtitle line (any language), lower third, countdown badge, or on-screen title banner. Be thorough!
  - "content_region": exact bounding box of readable slides, code panes, quiz cards, charts, tweets, or articles.
  - "visual_focus": primary non-person focal object/action (game character/crosshair, ball/play, dish, product).
Return ONLY compact JSON."""


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    text = text.strip()
    # Strip any thinking tags if emitted
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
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
        cleaned = re.sub(r",\s*([}\]])", r"\1", snippet)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return None


def _compute_obstruction_and_safe_y(
    boxes: List[Dict[str, Any]], scene: str, framing: str
) -> Tuple[List[float], float, float]:
    bins = np.zeros(OBSTRUCTION_BINS, dtype=np.float32)
    weights = {
        "primary_subject": 0.90,
        "facecam": 0.85,
        "burned_text": 1.00,
        "content_region": 0.95,
        "hud_element": 0.72,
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

    def pick_safe_y(lo: float, hi: float, preferred: float) -> float:
        best_y, best_cost = preferred, 1e9
        for cand in np.linspace(lo, hi, 25):
            i0 = max(0, int((cand - 0.045) * OBSTRUCTION_BINS))
            i1 = min(OBSTRUCTION_BINS - 1, int((cand + 0.045) * OBSTRUCTION_BINS))
            cost = float(np.max(bins[i0 : i1 + 1])) + abs(cand - preferred) * 0.35
            if cost < best_cost:
                best_cost, best_y = cost, float(cand)
        return round(best_y, 4)

    if framing == "fit" or scene == "content_fit":
        return [round(float(v), 4) for v in bins], 0.16, 0.80
    return [round(float(v), 4) for v in bins], pick_safe_y(0.09, 0.30, 0.14), pick_safe_y(0.64, 0.86, 0.78)


def _validate_and_normalize(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    scene = str(raw.get("scene", "")).strip().lower()
    if scene not in SCENE_CLASSES:
        return None
    framing = str(raw.get("framing", "")).strip().lower()
    if framing not in FRAMING_CLASSES:
        framing = "fit" if scene == "content_fit" else ("face" if scene in ("talking_head", "multi_person") else "cover")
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
        scale = 1000.0 if max(x1, y1, x2, y2) > 1.5 else 1.0
        x1, y1, x2, y2 = x1 / scale, y1 / scale, x2 / scale, y2 / scale
        if x1 > x2:
            x1, x2 = x2, x1
        if y1 > y2:
            y1, y2 = y2, y1
        x1, y1 = float(np.clip(x1, 0.0, 1.0)), float(np.clip(y1, 0.0, 1.0))
        x2, y2 = float(np.clip(x2, 0.0, 1.0)), float(np.clip(y2, 0.0, 1.0))
        bw, bh = x2 - x1, y2 - y1
        if bw < 0.015 or bh < 0.015 or (bw * bh) < 0.0005:
            continue
        if bw > 0.99 and bh > 0.99 and label not in ("content_region", "visual_focus"):
            continue
        clean_boxes.append({"label": label, "bbox_norm": [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)]})
        if len(clean_boxes) >= 14:
            break

    obs, shy, scy = _compute_obstruction_and_safe_y(clean_boxes, scene, framing)
    return {
        "scene": scene,
        "framing": framing,
        "focus_x": round(focus_x, 4),
        "safe_hook_y": shy,
        "safe_caption_y": scy,
        "y_obstruction": obs,
        "boxes": clean_boxes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames-index", type=Path, required=True)
    parser.add_argument("--frames-root", type=Path, default=Path("."))
    parser.add_argument("--out-jsonl", type=Path, required=True)
    parser.add_argument("--model-id", type=str, default="Qwen/Qwen4-35B-A3B-FP8")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--max-frames", type=int, default=0)
    args = parser.parse_args()

    frames = json.loads(args.frames_index.read_text(encoding="utf-8"))
    if args.max_frames > 0:
        frames = frames[: args.max_frames]
    args.out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    done_ids: set[str] = set()
    if args.out_jsonl.is_file():
        with args.out_jsonl.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        done_ids.add(json.loads(line)["frame_id"])
                    except Exception:
                        pass
    todo = [f for f in frames if f["frame_id"] not in done_ids]
    print(f"Qwen4 teacher: total={len(frames)}, done={len(done_ids)}, remaining={len(todo)}", flush=True)
    if not todo:
        return 0

    from vllm import LLM, SamplingParams
    from transformers import AutoProcessor

    processor = AutoProcessor.from_pretrained(args.model_id, trust_remote_code=True)
    llm = LLM(
        model=args.model_id,
        max_model_len=4096,
        gpu_memory_utilization=0.90,
        limit_mm_per_prompt={"image": 1},
        trust_remote_code=True,
    )
    sampling = SamplingParams(temperature=0.0, max_tokens=320)

    t0 = time.time()
    ok_count = 0
    fail_count = 0

    with args.out_jsonl.open("a", encoding="utf-8") as out_fh:
        for start in range(0, len(todo), args.batch_size):
            batch = todo[start : start + args.batch_size]
            vllm_inputs = []
            valid_recs = []
            for rec in batch:
                p = args.frames_root / rec["image_path"]
                if not p.is_file():
                    continue
                img = Image.open(p).convert("RGB")
                if img.width > 560:
                    nh = max(28, int(round(img.height * (560 / img.width))) // 28 * 28)
                    img = img.resize((560, nh), Image.Resampling.BILINEAR)
                messages = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image", "image": img},
                            {"type": "text", "text": QWEN4_TEACHER_PROMPT},
                        ],
                    }
                ]
                try:
                    prompt = processor.apply_chat_template(
                        messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
                    )
                except TypeError:
                    prompt = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
                vllm_inputs.append({"prompt": prompt, "multi_modal_data": {"image": img}})
                valid_recs.append(rec)

            if not valid_recs:
                continue
            outputs = llm.generate(vllm_inputs, sampling_params=sampling, use_tqdm=False)
            for rec, out in zip(valid_recs, outputs):
                raw_text = out.outputs[0].text if out.outputs else ""
                parsed = _extract_json(raw_text)
                ann = _validate_and_normalize(parsed) if parsed else None
                if ann is None:
                    fail_count += 1
                    continue
                out_fh.write(json.dumps({**rec, **ann}) + "\n")
                ok_count += 1
            out_fh.flush()

            done_now = start + len(batch)
            elapsed = time.time() - t0
            rate = (ok_count + fail_count) / max(0.1, elapsed)
            eta = (len(todo) - done_now) / max(0.01, rate)
            print(
                f"  qwen4 labeled {done_now}/{len(todo)} (ok={ok_count}, fail={fail_count}) | "
                f"{rate:.2f} img/s | ETA {eta/60:.1f}m",
                flush=True,
            )

    print(f"Qwen4 teacher labeling done: ok={ok_count}, fail={fail_count} in {(time.time()-t0)/60:.1f}m", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

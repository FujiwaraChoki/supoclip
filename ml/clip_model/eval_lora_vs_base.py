"""Evaluate Base Zero-Shot vs Fine-Tuned Multimodal Clip-Editor LoRA on held-out test videos.

Measures agreement against Qwen4-35B-A3B multimodal teacher targets on unseen videos:
- Strict JSON validity rate
- Opening sentence index exact match & within-1 accuracy
- Closing sentence index exact match & within-1 accuracy
- Publish-ready binary accuracy
- Virality score MAE
- Grounded hook non-empty & concise (<= 10 words) rate
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image
import torch
from peft import PeftModel
from transformers import AutoModelForImageTextToText, AutoProcessor, BitsAndBytesConfig

from src.media.multimodal_clip_editor import parse_clip_verdict


def _load_images(rel_paths: List[str], root: Path) -> List[Image.Image]:
    imgs: List[Image.Image] = []
    for rel in rel_paths:
        p = root / rel
        if p.is_file():
            im = Image.open(p).convert("RGB")
            if im.width > 392:
                nh = max(28, int(round(im.height * (392 / im.width))) // 28 * 28)
                im = im.resize((392, nh), Image.Resampling.BILINEAR)
            imgs.append(im)
    return imgs


@torch.no_grad()
def _predict_one(model, processor, row: Dict[str, Any], root: Path) -> Dict[str, Any]:
    imgs = _load_images(row.get("images", []), root)
    msgs = row["messages"]
    user_content = [{"type": "image", "image": im} for im in imgs] + [
        {"type": "text", "text": msgs[1]["content"]}
    ]
    conv = [msgs[0], {"role": "user", "content": user_content}]
    try:
        prompt_txt = processor.apply_chat_template(
            conv, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
    except TypeError:
        prompt_txt = processor.apply_chat_template(conv, tokenize=False, add_generation_prompt=True)

    inputs = processor(text=[prompt_txt], images=imgs if imgs else None, return_tensors="pt").to(model.device)
    out = model.generate(**inputs, max_new_tokens=320, do_sample=False)
    gen_ids = out[:, inputs["input_ids"].shape[1] :]
    raw = processor.batch_decode(gen_ids, skip_special_tokens=True)[0].strip()
    parsed = parse_clip_verdict(raw)
    return {"raw": raw, "parsed": parsed}


def _score_predictions(rows: List[Dict[str, Any]], preds: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)
    valid = 0
    open_exact = 0
    open_near = 0
    close_exact = 0
    close_near = 0
    pub_match = 0
    vir_abs_err: List[float] = []
    hook_ok = 0

    for row, pred in zip(rows, preds):
        gt = json.loads(row["messages"][2]["content"])
        p = pred.get("parsed")
        if not isinstance(p, dict):
            continue
        valid += 1
        if p["opening_sentence"] == gt["opening_sentence"]:
            open_exact += 1
        if abs(int(p["opening_sentence"]) - int(gt["opening_sentence"])) <= 1:
            open_near += 1
        if p["closing_sentence"] == gt["closing_sentence"]:
            close_exact += 1
        if abs(int(p["closing_sentence"]) - int(gt["closing_sentence"])) <= 1:
            close_near += 1
        if bool(p["publish_ready"]) == bool(gt["publish_ready"]):
            pub_match += 1
        vir_abs_err.append(abs(float(p["virality_score"]) - float(gt["virality_score"])))
        hook_words = (p.get("hook") or "").split()
        if 2 <= len(hook_words) <= 10:
            hook_ok += 1

    denom = max(1, n)
    vdenom = max(1, valid)
    return {
        "n_test": n,
        "valid_json_rate": round(valid / denom, 4),
        "opening_exact_acc": round(open_exact / denom, 4),
        "opening_within_1_acc": round(open_near / denom, 4),
        "closing_exact_acc": round(close_exact / denom, 4),
        "closing_within_1_acc": round(close_near / denom, 4),
        "publish_ready_acc": round(pub_match / denom, 4),
        "virality_mae": round(sum(vir_abs_err) / vdenom, 4) if vir_abs_err else None,
        "concise_hook_rate": round(hook_ok / denom, 4),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-jsonl", type=Path, required=True)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--model-id", type=str, default="Qwen/Qwen3-VL-8B-Instruct")
    parser.add_argument("--adapter-dir", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, required=True)
    args = parser.parse_args()

    rows = [json.loads(l) for l in args.test_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    processor = AutoProcessor.from_pretrained(args.model_id, trust_remote_code=True)
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    base_model = AutoModelForImageTextToText.from_pretrained(
        args.model_id,
        quantization_config=bnb_config,
        device_map="auto",
        trust_remote_code=True,
    )
    base_model.eval()

    print(f"Evaluating base zero-shot ({args.model_id}) on {len(rows)} held-out test clips...", flush=True)
    base_preds = [_predict_one(base_model, processor, r, args.dataset_root) for r in rows]
    base_metrics = _score_predictions(rows, base_preds)
    print("Base zero-shot metrics:", json.dumps(base_metrics, indent=2), flush=True)

    print(f"Loading LoRA adapter from {args.adapter_dir}...", flush=True)
    lora_model = PeftModel.from_pretrained(base_model, str(args.adapter_dir))
    lora_model.eval()
    lora_preds = [_predict_one(lora_model, processor, r, args.dataset_root) for r in rows]
    lora_metrics = _score_predictions(rows, lora_preds)
    print("Fine-tuned LoRA metrics:", json.dumps(lora_metrics, indent=2), flush=True)

    result = {
        "model_id": args.model_id,
        "adapter_dir": str(args.adapter_dir),
        "base_zero_shot": base_metrics,
        "finetuned_lora": lora_metrics,
        "examples": [
            {
                "teacher_gt": json.loads(r["messages"][2]["content"]),
                "base_pred": bp["parsed"],
                "lora_pred": lp["parsed"],
            }
            for r, bp, lp in zip(rows[:5], base_preds[:5], lora_preds[:5])
        ],
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Saved comparison -> {args.out_json}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

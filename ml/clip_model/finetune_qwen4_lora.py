"""QLoRA fine-tuning script for SupoClip's Multimodal Clip Editor (Qwen4-35B-A3B).

Trains a lightweight LoRA adapter (r=16, alpha=32) on multimodal clip-review
examples (4 keyframes + audio energy + numbered opening/closing sentences ->
strict JSON verdict) produced by ``eval_qwen4_clip_editor.py`` or curated human
editor reviews.

Hardware:
  - Recommended: 80GB+ GPU (H100 / A100 / RTX Pro 6000) with ``Qwen/Qwen4-35B-A3B``
    in 4-bit NF4 (~22 GB VRAM for base + LoRA + grad checkpointing).
  - Also supports smaller multimodal Qwen backbones (e.g. ``Qwen/Qwen3-VL-8B-Instruct``)
    for single 24–32 GB GPUs via ``--model-id``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image
import torch
from torch.utils.data import Dataset
from transformers import (
    AutoModelForImageTextToText,
    AutoProcessor,
    BitsAndBytesConfig,
    Trainer,
    TrainingArguments,
)
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training


class MultimodalClipSFTDataset(Dataset):
    def __init__(self, jsonl_path: Path, dataset_root: Path):
        self.rows = [json.loads(l) for l in jsonl_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.root = dataset_root

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> Dict[str, Any]:
        row = self.rows[idx]
        imgs: List[Image.Image] = []
        for rel in row.get("images", []):
            p = self.root / rel
            if p.is_file():
                im = Image.open(p).convert("RGB")
                if im.width > 392:
                    nh = max(28, int(round(im.height * (392 / im.width))) // 28 * 28)
                    im = im.resize((392, nh), Image.Resampling.BILINEAR)
                imgs.append(im)
        return {"messages": row["messages"], "images": imgs}


class MultimodalCollator:
    def __init__(self, processor):
        self.processor = processor

    def __call__(self, examples: List[Dict[str, Any]]) -> Dict[str, torch.Tensor]:
        texts: List[str] = []
        all_images: List[Image.Image] = []
        prompt_lens: List[int] = []

        for ex in examples:
            msgs = ex["messages"]
            imgs = ex["images"]
            user_content = [{"type": "image", "image": im} for im in imgs] + [
                {"type": "text", "text": msgs[1]["content"]}
            ]
            conv_full = [
                msgs[0],
                {"role": "user", "content": user_content},
                msgs[2],
            ]
            conv_prompt = [msgs[0], {"role": "user", "content": user_content}]
            try:
                full_txt = self.processor.apply_chat_template(
                    conv_full, tokenize=False, add_generation_prompt=False, enable_thinking=False
                )
                prompt_txt = self.processor.apply_chat_template(
                    conv_prompt, tokenize=False, add_generation_prompt=True, enable_thinking=False
                )
            except TypeError:
                full_txt = self.processor.apply_chat_template(conv_full, tokenize=False, add_generation_prompt=False)
                prompt_txt = self.processor.apply_chat_template(conv_prompt, tokenize=False, add_generation_prompt=True)
            texts.append(full_txt)
            all_images.extend(imgs)
            prompt_ids = self.processor(text=[prompt_txt], images=imgs if imgs else None, return_tensors="pt")["input_ids"]
            prompt_lens.append(int(prompt_ids.shape[1]))

        batch = self.processor(
            text=texts,
            images=all_images if all_images else None,
            padding=True,
            return_tensors="pt",
        )
        labels = batch["input_ids"].clone()
        pad_id = self.processor.tokenizer.pad_token_id
        for i, plen in enumerate(prompt_lens):
            labels[i, :plen] = -100
        if pad_id is not None:
            labels[labels == pad_id] = -100
        batch["labels"] = labels
        return batch


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train-jsonl", type=Path, required=True)
    parser.add_argument("--val-jsonl", type=Path, required=True)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--model-id", type=str, default="Qwen/Qwen4-35B-A3B")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--lr", type=float, default=1.5e-4)
    parser.add_argument("--grad-accum", type=int, default=8)
    args = parser.parse_args()

    processor = AutoProcessor.from_pretrained(args.model_id, trust_remote_code=True)
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    model = AutoModelForImageTextToText.from_pretrained(
        args.model_id,
        quantization_config=bnb_config,
        device_map="auto",
        trust_remote_code=True,
    )
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    if hasattr(model, "enable_input_require_grads"):
        model.enable_input_require_grads()
    lora_cfg = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
        bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    train_ds = MultimodalClipSFTDataset(args.train_jsonl, args.dataset_root)
    val_ds = MultimodalClipSFTDataset(args.val_jsonl, args.dataset_root)

    train_args = TrainingArguments(
        output_dir=str(args.out_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_steps=3,
        bf16=True,
        logging_steps=5,
        eval_strategy="epoch",
        save_strategy="epoch",
        load_best_model_at_end=True,
        remove_unused_columns=False,
        optim="paged_adamw_8bit",
        report_to="none",
    )
    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=MultimodalCollator(processor),
    )
    trainer.train()
    final_dir = args.out_dir / "lora_adapter"
    model.save_pretrained(str(final_dir))
    processor.save_pretrained(str(final_dir))
    print(f"Saved trained LoRA adapter -> {final_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

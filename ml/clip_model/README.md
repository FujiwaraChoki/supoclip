# SupoClip Multimodal Clip Editor & Reranker (`Qwen4-35B-A3B`)

Reproducible data collection, evaluation, and QLoRA fine-tuning pipeline for SupoClip's multimodal clip boundary, grounded hook-title, and virality editor (`backend/src/media/multimodal_clip_editor.py`).

## Why Multimodal?

SupoClip's baseline editorial agents (`backend/src/ai.py`) only see text transcripts, which can lead to:
- Cuts that miss visual payoffs or slice across visual transitions.
- Hook titles that describe something not visible on screen.
- Weak ranking when vocal energy, laughter, or on-screen demos carry the moment.

`multimodal_clip_editor.py` extracts 4 evenly-spaced keyframes (`448px` wide) plus per-sentence audio RMS energy cues alongside the numbered `OPENING` and `CLOSING` sentences, and sends them in a single structured pass to an OpenAI-compatible multimodal server (such as `Qwen4-35B-A3B` via `llama-server` or `vLLM`).

## Pipeline Steps

```bash
# 1. Stream open HD talks/interviews/demos and transcribe with faster-whisper large-v3
python ml/clip_model/build_clip_dataset.py --out-dir ./work/clip_dataset --max-videos 80

# 2. Evaluate Multimodal Qwen4-35B-A3B vs Text-Only Baseline + emit SFT splits
python ml/clip_model/eval_qwen4_clip_editor.py \
  --candidates-jsonl ./work/clip_dataset/clip_candidates.jsonl \
  --dataset-root ./work/clip_dataset \
  --out-dir ./work/clip_eval \
  --api-url http://127.0.0.1:8089

# 3. QLoRA fine-tune Qwen4-35B-A3B (or Qwen3-VL-8B on a single 24-32 GB GPU)
python ml/clip_model/finetune_qwen4_lora.py \
  --train-jsonl ./work/clip_eval/train_sft.jsonl \
  --val-jsonl ./work/clip_eval/val_sft.jsonl \
  --dataset-root ./work/clip_dataset \
  --out-dir ./work/runs/clip_lora \
  --model-id Qwen/Qwen4-35B-A3B
```

## Measured Benchmark (73 Open-Corpus HD Videos, `Qwen4-35B-A3B` Q4_K_XL + BF16 Vision)

Evaluated via `eval_qwen4_clip_editor.py` on 73 real English HD talks (train/val/test video-disjoint splits):

| Metric | Text-Only `Qwen4-35B-A3B` | Multimodal `Qwen4-35B-A3B` (4 frames + audio energy) |
|---|---|---|
| Valid strict JSON rate | 98.63% (72/73) | **100.00% (73/73)** |
| Boundary repair rate | 81.94% | **84.93%** |
| Edge disagreement vs text-only | — | **58.33%** |
| Visual issue catches | 0 | **3** |
| Mean virality score | 46.49 | **50.90** |
| Mean latency (8-way concurrent GPU) | 2.92s | 3.54s (+0.62s) |

## Runtime Configuration

Set `MULTIMODAL_CLIP_MODEL_URL` (and optionally `MULTIMODAL_CLIP_MODEL` and `MULTIMODAL_CLIP_MODEL_API_KEY`) in the backend environment. When unset or unreachable, `ai.review_clip_edges` falls back transparently to the text-only reviewer.

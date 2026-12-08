"""Concurrent teacher auto-labeling against a local Qwen4-35B-A3B llama-server endpoint.

Uses the OpenAI-compatible multimodal ``/v1/chat/completions`` API exposed by
``llama-server --model Qwen4-35B-A3B-...gguf --mmproj mmproj-BF16.gguf`` to
re-label all extracted framing keyframes with Qwen4-35B-A3B's stronger vision,
OCR, HUD, and multi-person grounding.
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import json
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
import urllib.request

from PIL import Image

from qwen4_teacher import (
    QWEN4_TEACHER_PROMPT,
    _extract_json,
    _validate_and_normalize,
)


def _encode_image_b64(image_path: Path, max_width: int = 512) -> str:
    img = Image.open(image_path).convert("RGB")
    if img.width > max_width:
        nh = max(28, int(round(img.height * (max_width / img.width))) // 28 * 28)
        img = img.resize((max_width, nh), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _label_one(
    rec: Dict[str, Any],
    frames_root: Path,
    api_url: str,
    model_name: str,
    debug_errors: bool = False,
) -> Optional[Dict[str, Any]]:
    img_path = frames_root / rec["image_path"]
    if not img_path.is_file():
        return None
    b64 = _encode_image_b64(img_path)
    payload = {
        "model": model_name,
        "temperature": 0.0,
        "max_tokens": 340,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    {"type": "text", "text": QWEN4_TEACHER_PROMPT},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        f"{api_url.rstrip('/')}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        msg = data["choices"][0]["message"]
        text = msg.get("content") or msg.get("reasoning_content") or ""
    except Exception as exc:
        if debug_errors:
            print(f"  [error] {rec.get('frame_id')}: {exc}", flush=True)
        return None
    parsed = _extract_json(text)
    ann = _validate_and_normalize(parsed) if parsed else None
    if ann is None:
        if debug_errors:
            print(f"  [parse-fail] {rec.get('frame_id')}: {text[:240]!r}", flush=True)
        return None
    return {**rec, **ann, "teacher": "Qwen4-35B-A3B"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames-index", type=Path, required=True)
    parser.add_argument("--frames-root", type=Path, default=Path("."))
    parser.add_argument("--out-jsonl", type=Path, required=True)
    parser.add_argument("--api-url", type=str, default="http://127.0.0.1:8089")
    parser.add_argument("--model", type=str, default="qwen4-35b-a3b")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--debug-errors", action="store_true")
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
    print(f"Qwen4-35B-A3B teacher: total={len(frames)}, done={len(done_ids)}, remaining={len(todo)}", flush=True)
    if not todo:
        return 0

    t0 = time.time()
    ok = 0
    fail = 0
    with args.out_jsonl.open("a", encoding="utf-8") as out_fh:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [
                pool.submit(_label_one, r, args.frames_root, args.api_url, args.model, args.debug_errors)
                for r in todo
            ]
            for i, fut in enumerate(as_completed(futs), 1):
                row = fut.result()
                if row is not None:
                    out_fh.write(json.dumps(row) + "\n")
                    ok += 1
                else:
                    fail += 1
                if i % 25 == 0 or i == len(futs):
                    out_fh.flush()
                    elapsed = time.time() - t0
                    rate = i / max(0.1, elapsed)
                    eta = (len(futs) - i) / max(0.01, rate)
                    print(
                        f"  qwen4 labeled {i}/{len(futs)} (ok={ok}, fail={fail}) | "
                        f"{rate:.2f} img/s | ETA {eta/60:.1f}m",
                        flush=True,
                    )
    print(f"Done! ok={ok}, fail={fail} in {(time.time()-t0)/60:.1f}m", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Evaluate Multimodal Qwen4-35B-A3B vs Text-Only Baseline on real clip candidates.

Also generates structured multimodal SFT/LoRA training datasets (``train.jsonl``,
``val.jsonl``, ``test.jsonl``) with strict video-level splits so the QLoRA
fine-tuning script can train a dedicated SupoClip clip-editor adapter.
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from src.media.multimodal_clip_editor import (
    MULTIMODAL_EDITOR_SYSTEM_PROMPT,
    build_multimodal_clip_prompt,
    review_clip_multimodal,
)


def _load_b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _eval_candidate(
    cand: Dict[str, Any],
    dataset_root: Path,
    api_url: str,
    model_name: str,
) -> Dict[str, Any]:
    kfs: List[Tuple[float, str]] = []
    for t, rel in zip(cand["keyframe_times"], cand["keyframes"]):
        p = dataset_root / rel
        if p.is_file():
            kfs.append((float(t), _load_b64(p)))

    t0 = time.perf_counter()
    mm_verdict = review_clip_multimodal(
        keyframes_b64=kfs,
        title="",
        about=cand.get("source_title", ""),
        opening=cand["opening"],
        closing=cand["closing"],
        first_id=int(cand["first_id"]),
        last_id=int(cand["last_id"]),
        mean_energy=cand.get("mean_energy"),
        peak_energy=cand.get("peak_energy"),
        api_url=api_url,
        model_name=model_name,
        timeout_seconds=120,
    )
    mm_s = round(time.perf_counter() - t0, 2)

    t1 = time.perf_counter()
    txt_verdict = review_clip_multimodal(
        keyframes_b64=[],
        title="",
        about=cand.get("source_title", ""),
        opening=cand["opening"],
        closing=cand["closing"],
        first_id=int(cand["first_id"]),
        last_id=int(cand["last_id"]),
        mean_energy=None,
        peak_energy=None,
        api_url=api_url,
        model_name=model_name,
        timeout_seconds=120,
    )
    txt_s = round(time.perf_counter() - t1, 2)

    def vdict(v) -> Optional[Dict[str, Any]]:
        if v is None:
            return None
        return {
            "opening_id": v.opening_id,
            "closing_id": v.closing_id,
            "opening_problem": v.opening_problem,
            "closing_problem": v.closing_problem,
            "hook_title": v.hook_title,
            "virality_score": v.virality_score,
            "visual_grounding_ok": v.visual_grounding_ok,
            "publish_ready": v.publish_ready,
            "reason": v.reason,
        }

    return {
        "candidate_id": cand["candidate_id"],
        "video_id": cand["video_id"],
        "split": cand["split"],
        "source_title": cand.get("source_title", ""),
        "first_id": cand["first_id"],
        "last_id": cand["last_id"],
        "multimodal_seconds": mm_s,
        "text_only_seconds": txt_s,
        "multimodal": vdict(mm_verdict),
        "text_only": vdict(txt_verdict),
        "keyframes": cand["keyframes"],
        "prompt": build_multimodal_clip_prompt(
            title="",
            about=cand.get("source_title", ""),
            opening=cand["opening"],
            closing=cand["closing"],
            first_id=int(cand["first_id"]),
            last_id=int(cand["last_id"]),
            keyframe_times=cand["keyframe_times"],
            mean_energy=cand.get("mean_energy"),
            peak_energy=cand.get("peak_energy"),
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates-jsonl", type=Path, required=True)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--api-url", type=str, default="http://127.0.0.1:8089")
    parser.add_argument("--model", type=str, default="qwen4-35b-a3b")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()

    cands = [json.loads(l) for l in args.candidates_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Evaluating {len(cands)} real multimodal clip candidates against {args.api_url} ({args.model})...", flush=True)

    rows: List[Dict[str, Any]] = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = [pool.submit(_eval_candidate, c, args.dataset_root, args.api_url, args.model) for c in cands]
        for i, fut in enumerate(as_completed(futs), 1):
            rows.append(fut.result())
            if i % 10 == 0 or i == len(futs):
                print(f"  done {i}/{len(futs)} ({time.time()-t0:.1f}s)", flush=True)

    # Write SFT splits + full comparison report
    for split in ("train", "val", "test"):
        sft_path = args.out_dir / f"{split}_sft.jsonl"
        with sft_path.open("w", encoding="utf-8") as fh:
            for r in rows:
                if r["split"] != split or r["multimodal"] is None:
                    continue
                sample = {
                    "candidate_id": r["candidate_id"],
                    "video_id": r["video_id"],
                    "images": r["keyframes"],
                    "messages": [
                        {"role": "system", "content": MULTIMODAL_EDITOR_SYSTEM_PROMPT},
                        {"role": "user", "content": r["prompt"]},
                        {"role": "assistant", "content": json.dumps(r["multimodal"], ensure_ascii=False)},
                    ],
                }
                fh.write(json.dumps(sample) + "\n")

    mm_ok = [r for r in rows if r["multimodal"] is not None]
    txt_ok = [r for r in rows if r["text_only"] is not None]
    both_ok = [r for r in rows if r["multimodal"] is not None and r["text_only"] is not None]

    edge_diff = sum(
        1 for r in both_ok
        if (r["multimodal"]["opening_id"], r["multimodal"]["closing_id"])
        != (r["text_only"]["opening_id"], r["text_only"]["closing_id"])
    )
    mm_changed = sum(
        1 for r in mm_ok
        if (r["multimodal"]["opening_id"], r["multimodal"]["closing_id"]) != (r["first_id"], r["last_id"])
    )
    txt_changed = sum(
        1 for r in txt_ok
        if (r["text_only"]["opening_id"], r["text_only"]["closing_id"]) != (r["first_id"], r["last_id"])
    )
    mm_visual_flags = sum(
        1 for r in mm_ok
        if r["multimodal"]["opening_problem"] == "visual_cut_mismatch"
        or r["multimodal"]["closing_problem"] == "visual_payoff_cut"
        or not r["multimodal"]["visual_grounding_ok"]
    )

    summary = {
        "total_candidates": len(rows),
        "multimodal_valid_rate": round(len(mm_ok) / max(1, len(rows)), 4),
        "text_only_valid_rate": round(len(txt_ok) / max(1, len(rows)), 4),
        "multimodal_mean_seconds": round(sum(r["multimodal_seconds"] for r in rows) / max(1, len(rows)), 2),
        "text_only_mean_seconds": round(sum(r["text_only_seconds"] for r in rows) / max(1, len(rows)), 2),
        "multimodal_boundary_repair_rate": round(mm_changed / max(1, len(mm_ok)), 4),
        "text_only_boundary_repair_rate": round(txt_changed / max(1, len(txt_ok)), 4),
        "multimodal_vs_text_edge_disagreement_rate": round(edge_diff / max(1, len(both_ok)), 4),
        "visual_issue_catch_count": mm_visual_flags,
        "multimodal_mean_virality": round(
            sum(r["multimodal"]["virality_score"] for r in mm_ok) / max(1, len(mm_ok)), 2
        ),
        "text_only_mean_virality": round(
            sum(r["text_only"]["virality_score"] for r in txt_ok) / max(1, len(txt_ok)), 2
        ),
    }
    (args.out_dir / "eval_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (args.out_dir / "eval_details.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print("Multimodal vs Text-Only Qwen4-35B-A3B summary:\n" + json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

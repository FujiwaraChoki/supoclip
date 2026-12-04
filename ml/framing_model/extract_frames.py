"""Extract visually diverse keyframes and create leak-free video-level splits.

Every frame inherits its parent video's split (train / val / test), stratified
by corpus bucket so no frames from any evaluation video ever appear in training.
Per-video deduplication avoids flooding the dataset with near-identical frames
from static shots while keeping shot changes and framing transitions.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import random
import subprocess
from typing import Dict, List

import cv2
import numpy as np


def _extract_video_frames(
    video_path: Path,
    out_dir: Path,
    video_id: str,
    bucket: str,
    max_frames: int,
    sample_fps: float,
    min_diff: float,
    out_width: int,
) -> List[Dict[str, object]]:
    """Decode a video sequentially and save deduplicated JPEG keyframes."""
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if probe.returncode != 0 or "x" not in probe.stdout:
        return []
    src_w, src_h = (int(v) for v in probe.stdout.strip().splitlines()[0].split("x"))
    if src_w < 320 or src_h < 180:
        return []

    out_h = max(2, int(round(out_width * src_h / src_w)) // 2 * 2)
    frame_bytes = out_width * out_h * 3
    cmd = [
        "ffmpeg", "-v", "error", "-an", "-sn",
        "-i", str(video_path),
        "-vf", f"fps={sample_fps:.3f},scale={out_width}:{out_h}:flags=area",
        "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    candidates: List[tuple[float, float, np.ndarray, np.ndarray]] = []
    idx = 0
    try:
        while True:
            raw = proc.stdout.read(frame_bytes)
            if not raw or len(raw) < frame_bytes:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(out_h, out_width, 3).copy()
            t = idx / sample_fps
            idx += 1
            # Skip near-black / near-white fade frames
            mean_val = float(frame.mean())
            std_val = float(frame.std())
            if mean_val < 12.0 or mean_val > 245.0 or std_val < 10.0:
                continue
            thumb = cv2.resize(frame, (48, 27), interpolation=cv2.INTER_AREA).astype(np.float32)
            candidates.append((t, std_val, thumb, frame))
    finally:
        if proc.stdout:
            proc.stdout.close()
        proc.wait()

    if not candidates:
        return []

    # Greedy farthest-from-selected / minimum-diff filtering to keep diverse shots
    selected_thumbs: List[np.ndarray] = []
    selected: List[tuple[float, np.ndarray]] = []
    for t, _std, thumb, frame in candidates:
        if not selected_thumbs:
            selected_thumbs.append(thumb)
            selected.append((t, frame))
            continue
        min_d = min(float(np.mean(np.abs(thumb - prev))) for prev in selected_thumbs)
        if min_d >= min_diff:
            selected_thumbs.append(thumb)
            selected.append((t, frame))

    # If still over budget, evenly subsample across time; if too few (static shot), add evenly spaced frames
    if len(selected) > max_frames:
        step = len(selected) / max_frames
        selected = [selected[int(i * step)] for i in range(max_frames)]
    elif len(selected) < min(4, len(candidates)):
        step = len(candidates) / min(4, len(candidates))
        selected = [(candidates[int(i * step)][0], candidates[int(i * step)][3]) for i in range(min(4, len(candidates)))]

    records: List[Dict[str, object]] = []
    for f_idx, (t, frame) in enumerate(selected):
        fname = f"{bucket}__{video_id}__{f_idx:03d}.jpg"
        fpath = out_dir / fname
        cv2.imwrite(str(fpath), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        records.append(
            {
                "frame_id": f"{bucket}__{video_id}__{f_idx:03d}",
                "video_id": video_id,
                "bucket": bucket,
                "time": round(t, 2),
                "width": out_width,
                "height": out_h,
                "image_path": str(fpath),
            }
        )
    return records


def _assign_video_splits(
    manifest: List[Dict[str, object]],
    seed: int = 42,
    val_frac: float = 0.14,
    test_frac: float = 0.14,
) -> Dict[str, str]:
    """Stratify video IDs by bucket into train / val / test with zero overlap."""
    rng = random.Random(seed)
    by_bucket: Dict[str, List[str]] = defaultdict(list)
    for row in manifest:
        by_bucket[str(row["bucket"])].append(str(row["video_id"]))

    split_map: Dict[str, str] = {}
    for bucket, vids in sorted(by_bucket.items()):
        vids = list(dict.fromkeys(vids))
        rng.shuffle(vids)
        n = len(vids)
        n_test = max(1, int(round(n * test_frac))) if n >= 4 else 0
        n_val = max(1, int(round(n * val_frac))) if n >= 3 else 0
        for idx, vid in enumerate(vids):
            if idx < n_test:
                split_map[vid] = "test"
            elif idx < n_test + n_val:
                split_map[vid] = "val"
            else:
                split_map[vid] = "train"
    return split_map


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--max-frames-per-video", type=int, default=28)
    parser.add_argument("--sample-fps", type=float, default=1.0)
    parser.add_argument("--min-diff", type=float, default=9.0)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    split_map = _assign_video_splits(manifest, seed=args.seed)

    all_records: List[Dict[str, object]] = []
    for i, entry in enumerate(manifest, 1):
        vpath = Path(entry["path"])
        if not vpath.is_file():
            continue
        vid = str(entry["video_id"])
        bucket = str(entry["bucket"])
        recs = _extract_video_frames(
            vpath,
            args.out_dir,
            vid,
            bucket,
            max_frames=args.max_frames_per_video,
            sample_fps=args.sample_fps,
            min_diff=args.min_diff,
            out_width=args.width,
        )
        split = split_map[vid]
        for r in recs:
            r["split"] = split
        all_records.extend(recs)
        if i % 15 == 0 or i == len(manifest):
            print(f"  extracted {i}/{len(manifest)} videos -> {len(all_records)} frames", flush=True)

    counts = defaultdict(int)
    for r in all_records:
        counts[str(r["split"])] += 1
    out_index = args.out_dir / "frames_index.json"
    out_index.write_text(json.dumps(all_records, indent=2), encoding="utf-8")
    print(f"Done! {len(all_records)} frames -> {dict(counts)} ({out_index})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

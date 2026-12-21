"""Measure SupoClip's local action selector against independently timed excerpts.

Run from backend with python -m scripts.benchmark_moments manifest.json.
Each manifest row has a relative video path plus reference start/end seconds.
No transcript, hosted inference, title, edit profile or final rendering is used.
This is a timing diagnostic, separate from blind ratings of finished edits.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import mean

import numpy as np

from src.clip_duration import clip_duration
from src.media.ffmpeg import ffprobe_duration
from src.media.highlights import action_windows, scan_moments


def measure(duration: float, start: float, end: float, pick: tuple[float, float] | None) -> dict:
    """Compare to every possible whole-second start at the same selected length."""
    if not (math.isfinite(duration) and 0 <= start < end <= duration):
        raise ValueError("Invalid reference interval.")
    if pick is None:
        return {"pick": None, "iou": 0., "expected": 0., "overlap": False, "expected_overlap": 0.}
    a, b = pick
    if not 0 <= a < b <= duration:
        raise ValueError("Invalid selected interval.")
    length = b - a
    intersection = max(0., min(b, end) - max(a, start))
    placements = np.arange(math.floor(duration - length) + 1)
    overlaps = np.maximum(0., np.minimum(placements + length, end) - np.maximum(placements, start))
    return {
        "pick": [a, b],
        "iou": intersection / (length + (end - start) - intersection),
        "expected": float(np.mean(overlaps / (length + (end - start) - overlaps))),
        "overlap": intersection > 0.,
        "expected_overlap": float(np.mean(overlaps > 0.)),
    }


def summarize(rows: list[dict]) -> dict:
    if not rows:
        raise ValueError("No sources.")
    deltas = np.array([r["iou"] - r["expected"] for r in rows])
    rng = np.random.default_rng(0)
    # Bootstrap whole sources, not individual seconds or overlapping windows.
    boot = [np.mean(rng.choice(deltas, size=len(rows))) for _ in range(5000)]
    return {
        "sources": len(rows), "abstained": sum(r["pick"] is None for r in rows),
        "overlaps": sum(r["overlap"] for r in rows),
        "expected_overlaps": sum(r["expected_overlap"] for r in rows),
        "mean_iou": mean(r["iou"] for r in rows), "mean_expected": mean(r["expected"] for r in rows),
        "mean_gain": float(deltas.mean()), "gain_interval": np.quantile(boot, [.025, .975]).tolist(),
    }


def evaluate(manifest: Path) -> dict:
    rows, seen = [], set()
    for index, item in enumerate(json.loads(manifest.read_text())):
        path = manifest.parent / item["video"]
        with path.open("rb") as video:
            digest = hashlib.file_digest(video, "sha256").digest()
        if digest in seen:
            raise ValueError("Use one reference per distinct source.")
        seen.add(digest)
        duration = ffprobe_duration(path)
        if duration <= 0:
            raise ValueError("Could not determine duration.")
        moments = scan_moments(path, duration)
        windows = action_windows(moments, duration, clip_duration("short"), [], [], 1)
        pick = windows[0][:2] if windows else None
        rows.append({"index": index, **measure(duration, item["start"], item["end"], pick)})
    return {"summary": summarize(rows), "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    print(json.dumps(evaluate(parser.parse_args().manifest), indent=2, allow_nan=False))

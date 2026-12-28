"""Geometry of the selected foreground, in source pixels and 1080x1920 canvas pixels."""

from functools import lru_cache
import hashlib
import logging
import os
from pathlib import Path
import re


@lru_cache(maxsize=1)
def worker_revision():
    revision = os.getenv("WORKER_REVISION", "")
    if re.fullmatch(r"[0-9a-fA-F]{7,64}", revision):
        return revision.lower()
    # Images built from just the backend context have no git metadata. The same
    # source fingerprint can be recomputed on an archived worker checkout.
    digest = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return "media-" + digest.hexdigest()[:16]


def foreground(start, end, kind, reason, height, crop=None):
    height = min(1920, max(2, round(height / 2) * 2))
    shot = {"start": round(start, 6), "end": round(end, 6), "kind": kind, "reason": reason,
            "foreground_height": height, "foreground_share": round(height / 1920, 4)}
    if crop is not None:
        shot["crop"] = list(crop)
    return shot


def scene_foregrounds(plan, windows, width, height):
    shots = []
    for shot in plan:
        a, b = shot["start"], shot["end"]
        if shot["kind"] == "face":
            shots.append(foreground(a, b, "face", shot.get("reason", "face"), 1920))
            continue
        for start, end, cw, x in windows or [(a, b, None, 0)]:
            start, end = max(start, a), min(end, b)
            if end > start:
                cw = cw or width
                shots.append(foreground(start, end, shot["kind"], shot.get("reason", shot["kind"]),
                                        1080 * height / cw, [x, 0, cw, height]))
    return shots


def for_plan(plan, duration, output_format):
    kind = plan.get("kind") or "generated"
    shots = plan.get("foregrounds") or [foreground(0, duration, kind, kind, 1920)]
    result = report(shots, output_format, plan.get("gaming"))
    if plan.get("letterbox"):
        # Source windows are measured inside the active picture, after these rows are removed.
        result["source_letterbox"] = plan["letterbox"]
    return result


def report(shots, output_format, gaming=None):
    from .gaming_layout import gaming_layout_mode

    by_reason = {}
    for shot in shots:
        if shot["foreground_share"] < 0.5:
            reason = shot["reason"]
            by_reason[reason] = by_reason.get(reason, 0.0) + shot["end"] - shot["start"]
    return {"worker_revision": worker_revision(), "output_format": output_format,
            "gaming_mode": gaming_layout_mode(), "canvas": [1080, 1920], "shots": shots,
            "tiny_foreground_seconds": round(sum(by_reason.values()), 3),
            "tiny_seconds_by_reason": {k: round(v, 3) for k, v in by_reason.items()},
            **({"gaming": gaming} if gaming else {})}


def log_render(layout_report):
    framing = (layout_report or {}).get("vertical_layout", {}).get("framing")
    if framing:
        logging.getLogger(__name__).info("Vertical framing rendered", extra={
            "framing_output_format": framing["output_format"],
            "framing_revision": framing["worker_revision"],
            "framing_gaming_mode": framing["gaming_mode"],
            "framing_tiny_seconds": framing["tiny_foreground_seconds"],
            "framing_tiny_by_reason": framing["tiny_seconds_by_reason"],
        })
